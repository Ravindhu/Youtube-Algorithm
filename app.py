"""GrowPlay server: a parent-curated, per-device video portal.

Implements the HTTP API described in project-v17.md. Videos are only ever
served from rows that a parent-approved theme curated, after Claude has
scored them (see skills/growplay-curator/SKILL.md).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import sqlite3
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Iterator, Literal, Optional
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

log = logging.getLogger("growplay")

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
SKILL_PATH = BASE_DIR / "skills" / "growplay-curator" / "SKILL.md"

DB_PATH = Path(os.environ.get("GROWPLAY_DB", str(BASE_DIR / "growplay.db")))
PARENT_PIN = os.environ.get("PARENT_PIN", "")
YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY", "")
CLAUDE_MODEL = os.environ.get("GROWPLAY_CLAUDE_MODEL", "claude-haiku-5-5")
APK_VERSION_CODE = int(os.environ.get("APK_VERSION_CODE", "2"))
APK_VERSION_NAME = os.environ.get("APK_VERSION_NAME", "1.1")
APK_URL = os.environ.get("APK_URL", "")

DEFAULT_TZ = "Asia/Kolkata"
DEFAULT_LANG = "en"
SEARCH_DAILY_CAP = 10          # live search.list calls per device per day
LOCAL_SEARCH_MIN = 4           # serve from cache when this many local matches exist
COMMENT_TTL = timedelta(days=7)
CURATION_TTL = timedelta(hours=int(os.environ.get("CURATION_CACHE_HOURS", "24")))
PIN_MAX_FAILS = 5
PIN_WINDOW_SEC = 15 * 60
CUE_BATCH = 45                 # transcript lines per Claude call
SHORT_MAX_SEC = 60

CHECK_REJECT_MESSAGE = "This link doesn't match your learning themes yet."
SEARCH_GATE_MESSAGE = "Let's search for a skill, story, or how something works."
SHORTS_LOCKED_MESSAGE = "Daily Shorts limit reached. Pick a full lesson from Home."

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
DEVICE_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
HHMM_RE = r"^([01]\d|2[0-3]):[0-5]\d$"
LANG_RE = r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})?$"
ISO_DURATION_RE = re.compile(r"^P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$")

DEFAULT_RUBRIC = (
    "Embracing challenges, learning from mistakes, effort praise, or curiosity. "
    "Prefer non-monetized educational, museum, library, and public-school channels."
)

DEFAULT_THEMES = [
    {
        "id": "growth-mindset",
        "name": "Growth Mindset",
        "search_query": "growth mindset learning for kids",
        "rubric": DEFAULT_RUBRIC,
        "tags": ["Effort", "Mistakes", "Curiosity", "Grit"],
    },
    {
        "id": "ai-vibe-coding",
        "name": "AI Vibe Coding",
        "search_query": "AI vibe coding beginner projects coding with AI for kids",
        "rubric": "Beginner-friendly AI-assisted coding, natural-language app building, project ideas, and safe use of AI coding tools. Prefer practical tutorials, clear demonstrations, and reputable educational channels.",
        "tags": ["AI Coding", "Projects", "Prompts", "Beginner"],
        "min_score": 7,
    },
    {
        "id": "algorithmic-trading",
        "name": "Algorithmic Trading",
        "search_query": "algorithmic trading beginner Python coding for kids teens",
        "rubric": "Educational introductions to algorithmic trading, market data, backtesting, Python automation, and risk management. Exclude investment promises, live-money trading, gambling, and speculative hype.",
        "tags": ["Python", "Backtesting", "Data", "Risk"],
        "min_score": 7,
    },
    {
        "id": "business-management",
        "name": "Business Management",
        "search_query": "business management basics for kids teens entrepreneurship",
        "rubric": "Age-appropriate business management, leadership, planning, budgeting, operations, teamwork, and decision-making. Prefer practical examples and reputable educational channels.",
        "tags": ["Leadership", "Planning", "Budgeting", "Operations"],
        "min_score": 7,
    },
    {
        "id": "ecommerce-business",
        "name": "E-commerce Business",
        "search_query": "ecommerce business beginner online store for kids teens",
        "rubric": "Beginner-friendly e-commerce concepts, online stores, pricing, customers, logistics, marketing, and responsible business operations. Exclude scams, get-rich-quick claims, and live-money selling advice.",
        "tags": ["Store", "Marketing", "Customers", "Logistics"],
        "min_score": 7,
    },
    {
        "id": "software-development",
        "name": "Software Development",
        "search_query": "software development beginner coding projects for kids teens",
        "rubric": "Beginner-friendly software development, debugging, testing, version control, app design, and building real projects. Prefer clear explanations and reputable educational channels.",
        "tags": ["Coding", "Debugging", "Testing", "Projects"],
        "min_score": 7,
    },
    {
        "id": "programming-languages",
        "name": "Programming Languages",
        "search_query": "programming languages beginner Python JavaScript Java C++ for kids teens",
        "rubric": "Clear introductions to programming languages, syntax, comparisons, and beginner exercises. Prefer practical examples, reputable educational channels, and safe coding projects.",
        "tags": ["Python", "JavaScript", "Java", "C++"],
        "min_score": 7,
    },
    {
        "id": "ai-technology",
        "name": "AI Technology",
        "search_query": "artificial intelligence technology beginner explained for kids teens",
        "rubric": "Age-appropriate explanations of AI, machine learning, generative AI, responsible use, bias, privacy, and real-world applications. Prefer reputable educational channels and avoid hype.",
        "tags": ["Machine Learning", "Generative AI", "Safety", "Applications"],
        "min_score": 7,
    },
    {
        "id": "innovation",
        "name": "Innovation",
        "search_query": "innovation creative invention design thinking for kids teens",
        "rubric": "Creative invention, design thinking, prototyping, problem solving, and real-world innovation. Prefer hands-on projects, clear demonstrations, and reputable educational channels.",
        "tags": ["Invention", "Design Thinking", "Prototype", "Problem Solving"],
        "min_score": 7,
    },
    {
        "id": "humanoid-robotics",
        "name": "Humanoid Robotics",
        "search_query": "humanoid robotics beginner robots AI for kids teens",
        "rubric": "Age-appropriate humanoid robots, robot hardware, sensors, movement, AI control, safety, and hands-on robotics projects. Prefer reputable educational channels and avoid dangerous construction instructions.",
        "tags": ["Robots", "Sensors", "Movement", "AI Control"],
        "min_score": 7,
    },
]
DEFAULT_THEME_IDS = [theme["id"] for theme in DEFAULT_THEMES]

SCHEMA = """
CREATE TABLE IF NOT EXISTS themes (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    search_query TEXT NOT NULL,
    rubric TEXT NOT NULL,
    tags_json TEXT NOT NULL DEFAULT '[]',
    min_score INTEGER NOT NULL DEFAULT 8,
    enabled INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS videos (
    video_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL DEFAULT '',
    channel_id TEXT NOT NULL DEFAULT '',
    channel_avatar_url TEXT NOT NULL DEFAULT '',
    thumbnail_url TEXT NOT NULL DEFAULT '',
    duration TEXT NOT NULL DEFAULT '',
    duration_sec INTEGER NOT NULL DEFAULT 0,
    view_count INTEGER NOT NULL DEFAULT 0,
    theme_id TEXT NOT NULL,
    tag TEXT NOT NULL DEFAULT '',
    score INTEGER NOT NULL DEFAULT 0,
    is_short INTEGER NOT NULL DEFAULT 0,
    added_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_videos_theme ON videos(theme_id);
CREATE INDEX IF NOT EXISTS idx_videos_channel ON videos(channel_id);
CREATE TABLE IF NOT EXISTS devices (
    device_id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    child_age INTEGER NOT NULL DEFAULT 8,
    target_lang TEXT NOT NULL DEFAULT 'en',
    timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    daily_shorts_limit INTEGER NOT NULL DEFAULT 5,
    daily_minutes_limit INTEGER NOT NULL DEFAULT 60,
    bedtime_start TEXT NOT NULL DEFAULT '20:30',
    bedtime_end TEXT NOT NULL DEFAULT '07:00'
);
CREATE TABLE IF NOT EXISTS blocked_channels (
    channel_id TEXT PRIMARY KEY,
    reason TEXT NOT NULL DEFAULT '',
    added_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS device_themes (
    device_id TEXT NOT NULL,
    theme_id TEXT NOT NULL,
    PRIMARY KEY (device_id, theme_id)
);
CREATE TABLE IF NOT EXISTS default_theme_migrations (
    migration_id TEXT PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS device_screen_usage (
    device_id TEXT NOT NULL,
    usage_date TEXT NOT NULL,
    elapsed_minutes INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (device_id, usage_date)
);
CREATE TABLE IF NOT EXISTS device_search_usage (
    device_id TEXT NOT NULL,
    usage_date TEXT NOT NULL,
    live_calls INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (device_id, usage_date)
);
CREATE TABLE IF NOT EXISTS device_shorts_usage (
    device_id TEXT NOT NULL,
    usage_date TEXT NOT NULL,
    watched_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (device_id, usage_date)
);
CREATE TABLE IF NOT EXISTS watch_history (
    device_id TEXT NOT NULL,
    video_id TEXT NOT NULL,
    position_sec REAL NOT NULL DEFAULT 0,
    duration_sec REAL NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (device_id, video_id)
);
CREATE TABLE IF NOT EXISTS video_translations (
    video_id TEXT NOT NULL,
    target_lang TEXT NOT NULL,
    translated_title TEXT NOT NULL,
    kid_summary TEXT NOT NULL,
    key_points_json TEXT NOT NULL DEFAULT '[]',
    try_question TEXT NOT NULL DEFAULT '',
    cues_json TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (video_id, target_lang)
);
CREATE TABLE IF NOT EXISTS video_comments_cache (
    video_id TEXT NOT NULL,
    target_lang TEXT NOT NULL,
    comments_json TEXT NOT NULL DEFAULT '[]',
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (video_id, target_lang)
);
CREATE TABLE IF NOT EXISTS device_day_bonus (
    device_id TEXT NOT NULL,
    usage_date TEXT NOT NULL,
    bonus_minutes INTEGER NOT NULL DEFAULT 0,
    bonus_shorts INTEGER NOT NULL DEFAULT 0,
    locked_now INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (device_id, usage_date)
);
CREATE TABLE IF NOT EXISTS curation_cache (
    cache_key TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cast_queue (
    device_id TEXT PRIMARY KEY,
    video_id TEXT NOT NULL,
    position_sec REAL NOT NULL DEFAULT 0,
    queued_at TEXT NOT NULL
);
"""


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

@contextmanager
def get_db() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with get_db() as db:
        db.executescript(SCHEMA)
        for theme in DEFAULT_THEMES:
            db.execute(
                "INSERT OR IGNORE INTO themes "
                "(id, name, search_query, rubric, tags_json, min_score, enabled) "
                "VALUES (?, ?, ?, ?, ?, ?, 1)",
                (
                    theme["id"],
                    theme["name"],
                    theme["search_query"],
                    theme["rubric"],
                    json.dumps(theme["tags"]),
                    theme.get("min_score", 8),
                ),
            )
        migration_id = "all-learning-themes-v1"
        if db.execute(
            "SELECT 1 FROM default_theme_migrations WHERE migration_id = ?", (migration_id,)
        ).fetchone() is None:
            for device in db.execute("SELECT device_id FROM devices"):
                for theme_id in DEFAULT_THEME_IDS:
                    db.execute(
                        "INSERT OR IGNORE INTO device_themes (device_id, theme_id) VALUES (?, ?)",
                        (device["device_id"], theme_id),
                    )
            db.execute(
                "INSERT INTO default_theme_migrations (migration_id) VALUES (?)",
                (migration_id,),
            )
        score_migration_id = "new-learning-theme-min-score-v2"
        if db.execute(
            "SELECT 1 FROM default_theme_migrations WHERE migration_id = ?", (score_migration_id,)
        ).fetchone() is None:
            for theme in DEFAULT_THEMES:
                if theme.get("min_score", 8) != 8:
                    db.execute(
                        "UPDATE themes SET min_score = ? WHERE id = ?",
                        (theme["min_score"], theme["id"]),
                    )
            db.execute(
                "INSERT INTO default_theme_migrations (migration_id) VALUES (?)",
                (score_migration_id,),
            )


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def zone(tz_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return ZoneInfo(DEFAULT_TZ)


def device_today(dev: dict) -> str:
    return datetime.now(zone(dev["timezone"])).date().isoformat()


def check_device(device: str) -> str:
    if not DEVICE_RE.match(device or ""):
        raise HTTPException(400, "Invalid device id")
    return device


def check_video_id(video_id: str) -> str:
    if not VIDEO_ID_RE.match(video_id or ""):
        raise HTTPException(400, "Invalid video id")
    return video_id


def clean_label(raw: Optional[str], fallback: str) -> str:
    """A device's display name from the app: no control characters, short, never blank."""
    text = re.sub(r"[\x00-\x1f\x7f]", " ", raw or "")
    text = " ".join(text.split())[:60]
    return text or fallback


def load_device(db: sqlite3.Connection, device_id: str, label: Optional[str] = None) -> dict:
    row = db.execute("SELECT * FROM devices WHERE device_id = ?", (device_id,)).fetchone()
    if row is None:
        # The label is only used when the device is first created. Later visits never overwrite it,
        # so a name the parent set in the panel stays.
        db.execute("INSERT INTO devices (device_id, label) VALUES (?, ?)",
                   (device_id, clean_label(label, device_id)))
        for theme_id in DEFAULT_THEME_IDS:
            db.execute(
                "INSERT OR IGNORE INTO device_themes (device_id, theme_id) VALUES (?, ?)",
                (device_id, theme_id),
            )
        row = db.execute("SELECT * FROM devices WHERE device_id = ?", (device_id,)).fetchone()
    dev = dict(row)
    dev["theme_ids"] = [
        r["theme_id"]
        for r in db.execute(
            "SELECT theme_id FROM device_themes WHERE device_id = ? ORDER BY theme_id", (device_id,)
        )
    ]
    return dev


def theme_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "search_query": row["search_query"],
        "rubric": row["rubric"],
        "tags": json.loads(row["tags_json"]),
        "min_score": row["min_score"],
        "enabled": bool(row["enabled"]),
    }


def device_themes(db: sqlite3.Connection, dev: dict) -> list[dict]:
    rows = db.execute(
        "SELECT t.* FROM themes t JOIN device_themes dt ON dt.theme_id = t.id "
        "WHERE dt.device_id = ? AND t.enabled = 1 ORDER BY t.id",
        (dev["device_id"],),
    ).fetchall()
    return [theme_dict(r) for r in rows]


def is_channel_blocked(db: sqlite3.Connection, channel_id: str) -> bool:
    if not channel_id:
        return False
    return db.execute(
        "SELECT 1 FROM blocked_channels WHERE channel_id = ?", (channel_id,)
    ).fetchone() is not None


def visible_video(db: sqlite3.Connection, dev: dict, video_id: str) -> Optional[sqlite3.Row]:
    """Return the video row if it is approved for this device and not blocked."""
    theme_ids = [t["id"] for t in device_themes(db, dev)]
    if not theme_ids:
        return None
    row = db.execute("SELECT * FROM videos WHERE video_id = ?", (video_id,)).fetchone()
    if row is None or row["theme_id"] not in theme_ids or row["duration_sec"] <= 180:
        return None
    if is_channel_blocked(db, row["channel_id"]):
        return None
    return row


def visible_rows(
    db: sqlite3.Connection,
    dev: dict,
    *,
    shorts: Optional[bool] = None,
    theme_id: Optional[str] = None,
    tag: Optional[str] = None,
    query: Optional[str] = None,
    limit: int = 200,
) -> list[sqlite3.Row]:
    theme_ids = [t["id"] for t in device_themes(db, dev)]
    if theme_id and theme_id != "All":
        theme_ids = [t for t in theme_ids if t == theme_id]
    if not theme_ids:
        return []
    placeholders = ",".join("?" for _ in theme_ids)
    sql = (
        f"SELECT v.* FROM videos v WHERE v.theme_id IN ({placeholders}) "
        "AND v.channel_id NOT IN (SELECT channel_id FROM blocked_channels)"
    )
    params: list = list(theme_ids)
    if shorts is not None:
        sql += " AND v.is_short = ?"
        params.append(1 if shorts else 0)
    if shorts is False:
        sql += " AND v.duration_sec > 180"
    if shorts is None:
        sql += " AND (v.is_short = 1 OR v.duration_sec > 180)"
    if tag and tag != "All":
        sql += " AND v.tag = ?"
        params.append(tag)
    if query:
        sql += " AND (v.title LIKE ? OR v.tag LIKE ?)"
        params += [f"%{query}%", f"%{query}%"]
    sql += " ORDER BY v.score DESC, v.added_at DESC LIMIT ?"
    params.append(limit)
    return db.execute(sql, params).fetchall()


def video_card(db: sqlite3.Connection, row: sqlite3.Row, lang: str, device_id: Optional[str] = None) -> dict:
    card = {
        "video_id": row["video_id"],
        "title": row["title"],
        "translated_title": None,
        "channel": row["channel"],
        "channel_id": row["channel_id"],
        "channel_avatar_url": row["channel_avatar_url"],
        "thumbnail_url": row["thumbnail_url"],
        "duration": row["duration"],
        "duration_sec": row["duration_sec"],
        "view_count": row["view_count"],
        "theme_id": row["theme_id"],
        "tag": row["tag"],
        "score": row["score"],
        "is_short": bool(row["is_short"]),
        "resume_position_sec": 0.0,
        "watched_duration_sec": 0.0,
    }
    tr = db.execute(
        "SELECT translated_title FROM video_translations WHERE video_id = ? AND target_lang = ?",
        (row["video_id"], lang),
    ).fetchone()
    if tr:
        card["translated_title"] = tr["translated_title"]
    if device_id:
        wh = db.execute(
            "SELECT position_sec, duration_sec FROM watch_history WHERE device_id = ? AND video_id = ?",
            (device_id, row["video_id"]),
        ).fetchone()
        if wh:
            card["resume_position_sec"] = wh["position_sec"]
            card["watched_duration_sec"] = wh["duration_sec"]
    return card


def save_video(db: sqlite3.Connection, meta: dict, info: dict) -> None:
    db.execute(
        """
        INSERT INTO videos (video_id, title, description, channel, channel_id, channel_avatar_url,
                            thumbnail_url, duration, duration_sec, view_count, theme_id, tag,
                            score, is_short, added_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(video_id) DO UPDATE SET
            title = excluded.title,
            description = excluded.description,
            channel = excluded.channel,
            channel_id = excluded.channel_id,
            channel_avatar_url = excluded.channel_avatar_url,
            thumbnail_url = excluded.thumbnail_url,
            duration = excluded.duration,
            duration_sec = excluded.duration_sec,
            view_count = excluded.view_count,
            theme_id = excluded.theme_id,
            tag = excluded.tag,
            score = excluded.score,
            is_short = excluded.is_short
        """,
        (
            meta["video_id"], meta["title"], meta["description"], meta["channel"],
            meta["channel_id"], meta["channel_avatar_url"], meta["thumbnail_url"],
            meta["duration"], meta["duration_sec"], meta["view_count"],
            info["theme_id"], info["tag"], info["score"], 1 if info["is_short"] else 0,
            utc_now_iso(),
        ),
    )


def day_bonus(db: sqlite3.Connection, dev: dict) -> dict:
    """Parent adjustments for today: extra minutes, extra Shorts, and an immediate lock."""
    row = db.execute(
        "SELECT bonus_minutes, bonus_shorts, locked_now FROM device_day_bonus WHERE device_id = ? AND usage_date = ?",
        (dev["device_id"], device_today(dev)),
    ).fetchone()
    if row is None:
        return {"bonus_minutes": 0, "bonus_shorts": 0, "locked_now": 0}
    return dict(row)


def effective_shorts_limit(db: sqlite3.Connection, dev: dict) -> int:
    return dev["daily_shorts_limit"] + day_bonus(db, dev)["bonus_shorts"]


def shorts_state(db: sqlite3.Connection, dev: dict) -> tuple[int, int]:
    row = db.execute(
        "SELECT watched_count FROM device_shorts_usage WHERE device_id = ? AND usage_date = ?",
        (dev["device_id"], device_today(dev)),
    ).fetchone()
    watched = row["watched_count"] if row else 0
    return watched, max(0, effective_shorts_limit(db, dev) - watched)


def shorts_summary(db: sqlite3.Connection, dev: dict) -> dict:
    watched, remaining = shorts_state(db, dev)
    return {"watched_today": watched, "daily_limit": effective_shorts_limit(db, dev), "remaining": remaining}


def in_bedtime(now_hhmm: str, start: str, end: str) -> bool:
    if start == end:
        return False
    if start < end:
        return start <= now_hhmm < end
    return now_hhmm >= start or now_hhmm < end


def screen_status(db: sqlite3.Connection, dev: dict) -> dict:
    now = datetime.now(zone(dev["timezone"]))
    row = db.execute(
        "SELECT elapsed_minutes FROM device_screen_usage WHERE device_id = ? AND usage_date = ?",
        (dev["device_id"], now.date().isoformat()),
    ).fetchone()
    elapsed = row["elapsed_minutes"] if row else 0
    bonus = day_bonus(db, dev)
    limit = dev["daily_minutes_limit"] + bonus["bonus_minutes"]
    bedtime = in_bedtime(now.strftime("%H:%M"), dev["bedtime_start"], dev["bedtime_end"])
    over_limit = elapsed >= limit
    parent_lock = bool(bonus["locked_now"])
    reason = "bedtime" if bedtime else ("parent_lock" if parent_lock else ("time_limit" if over_limit else ""))
    return {
        "elapsed_minutes": elapsed,
        "daily_minutes_limit": limit,
        "base_minutes_limit": dev["daily_minutes_limit"],
        "bonus_minutes": bonus["bonus_minutes"],
        "parent_lock": parent_lock,
        "timezone": dev["timezone"],
        "bedtime_start": dev["bedtime_start"],
        "bedtime_end": dev["bedtime_end"],
        "locked": bool(reason),
        "reason": reason,
    }


# ---------------------------------------------------------------------------
# Parent PIN gate: constant-time compare, lockout after repeated failures
# ---------------------------------------------------------------------------

_pin_failures: dict[str, deque] = defaultdict(deque)
_pin_lock = threading.Lock()


def require_parent(request: Request, x_parent_pin: Optional[str] = Header(default=None)) -> None:
    ip = request.client.host if request.client else "unknown"
    now = time.monotonic()
    with _pin_lock:
        fails = _pin_failures[ip]
        while fails and now - fails[0] > PIN_WINDOW_SEC:
            fails.popleft()
        if len(fails) >= PIN_MAX_FAILS:
            raise HTTPException(429, "Too many failed PIN attempts. Try again in 15 minutes.")
    provided = (x_parent_pin or "").encode("utf-8")
    expected = PARENT_PIN.encode("utf-8")
    ok = bool(expected) and hmac.compare_digest(provided, expected)
    with _pin_lock:
        if ok:
            _pin_failures.pop(ip, None)
            return
        _pin_failures[ip].append(now)
    raise HTTPException(401, "Invalid parent PIN")


ParentAuth = Depends(require_parent)


# ---------------------------------------------------------------------------
# Claude curator skill router (prompt-cached system prompt)
# ---------------------------------------------------------------------------

_anthropic_client = None


@lru_cache(maxsize=1)
def skill_text() -> str:
    return SKILL_PATH.read_text(encoding="utf-8")


def _anthropic():
    global _anthropic_client
    if _anthropic_client is None:
        from anthropic import Anthropic

        _anthropic_client = Anthropic()
    return _anthropic_client


def run_skill(mode: str, payload: dict, max_tokens: int = 1000, _retry: bool = False):
    """Run one curator mode. Returns parsed JSON, or None when the output is unusable."""
    try:
        reply = _anthropic().messages.create(
            model=CLAUDE_MODEL,
            max_tokens=max_tokens,
            thinking={"type": "disabled"},
            messages=[
                {
                    "role": "user",
                    "content": skill_text()
                    + "\n\nINPUT:\n"
                    + json.dumps({"mode": mode, **payload}, ensure_ascii=False),
                }
            ],
        )
    except Exception as exc:
        log.exception("Claude call failed for mode %s", mode)
        status = getattr(exc, "status_code", None)
        message = str(getattr(exc, "message", "") or "")
        if status == 401 or "invalid x-api-key" in message:
            raise HTTPException(
                503,
                "Claude authentication failed (401): invalid x-api-key. "
                "Replace ANTHROPIC_API_KEY with a valid key and restart uvicorn.",
            ) from exc
        if status == 404 and "model:" in message:
            raise HTTPException(
                503,
                f"Claude model unavailable (404): {message}",
            ) from exc
        raise HTTPException(503, "Claude curator unavailable") from exc
    text = "".join(getattr(block, "text", "") for block in reply.content)
    if not text:
        log.warning(
            "Claude returned empty content for mode %s; stop_reason=%s; blocks=%s",
            mode,
            getattr(reply, "stop_reason", None),
            [getattr(block, "type", type(block).__name__) for block in reply.content],
        )
    try:
        cleaned = text.strip()
        if cleaned.startswith("```"):
            lines = cleaned.splitlines()
            if lines and lines[0].strip().startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            cleaned = "\n".join(lines).strip()
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            for key in ("results", "scores", "kept", "videos"):
                if isinstance(parsed.get(key), list):
                    return parsed[key]
        return parsed
    except json.JSONDecodeError:
        complete_entries = []
        for match in re.finditer(r'\{[^{}]*"videoId"\s*:\s*"[^"]+"[^{}]*\}', cleaned):
            try:
                entry = json.loads(match.group(0))
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict):
                complete_entries.append(entry)
        if complete_entries:
            return complete_entries
        log.warning("Claude returned non-JSON for mode %s: %s", mode, text[:500])
        if not _retry:
            log.warning("Retrying Claude JSON for mode %s", mode)
            return run_skill(mode, payload, max_tokens, _retry=True)
        return None


def score_candidates(themes: list[dict], candidates: list[dict], child_age: int) -> dict[str, dict]:
    """Ask Claude to score candidates; keep only validated, passing results."""
    if not themes or not candidates:
        return {}
    theme_by_id = {t["id"]: t for t in themes}
    payload = {
        "child_age": child_age,
        "themes": [
            {
                "theme_id": t["id"],
                "name": t["name"],
                "rubric": t["rubric"],
                "tags": t["tags"],
                "min_score": t["min_score"],
            }
            for t in themes
        ],
        "candidates": [
            {
                "videoId": c["video_id"],
                "title": c["title"],
                "channel": c["channel"],
                "duration_sec": c["duration_sec"],
                "description": c["description"][:300],
            }
            for c in candidates
        ],
    }
    result = run_skill("score_videos", payload, max_tokens=4000)
    if not isinstance(result, list):
        return {}
    cand_by_id = {c["video_id"]: c for c in candidates}
    out: dict[str, dict] = {}
    for item in result:
        if not isinstance(item, dict):
            continue
        vid = item.get("videoId")
        if vid not in cand_by_id or vid in out:
            continue  # never trust an ID that was not a candidate
        try:
            score = max(1, min(10, int(round(float(item.get("score"))))))
        except (TypeError, ValueError):
            continue
        theme = theme_by_id.get(item.get("theme_id")) or themes[0]
        if score < theme["min_score"]:
            continue
        tags = theme["tags"]
        tag = item.get("tag") if item.get("tag") in tags else (tags[0] if tags else "")
        duration = cand_by_id[vid]["duration_sec"]
        out[vid] = {
            "score": score,
            "tag": str(tag)[:40],
            "theme_id": theme["id"],
            # Short-eligibility is decided by duration, never by the model.
            "is_short": 0 < duration <= SHORT_MAX_SEC,
        }
    return out


# ---------------------------------------------------------------------------
# YouTube Data API v3 helpers
# ---------------------------------------------------------------------------

_yt_client = None


def youtube_client():
    global _yt_client
    if _yt_client is None:
        if not YOUTUBE_API_KEY:
            raise HTTPException(503, "YouTube API is not configured on this server")
        from googleapiclient.discovery import build

        _yt_client = build("youtube", "v3", developerKey=YOUTUBE_API_KEY, cache_discovery=False)
    return _yt_client


def parse_iso_duration(value: str) -> int:
    m = ISO_DURATION_RE.match(value or "")
    if not m:
        return 0
    days, hours, minutes, seconds = (int(g) if g else 0 for g in m.groups())
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def format_duration(seconds: int) -> str:
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def yt_search_ids(query: str, max_results: int = 12) -> list[str]:
    resp = (
        youtube_client()
        .search()
        .list(
            q=query,
            part="id",
            type="video",
            maxResults=max_results,
            videoEmbeddable="true",
            safeSearch="strict",
        )
        .execute()
    )
    return [
        item["id"]["videoId"]
        for item in resp.get("items", [])
        if item.get("id", {}).get("videoId")
    ]


def fetch_video_meta(video_ids: list[str]) -> list[dict]:
    """Return metadata for the given IDs (1 quota unit per call, plus channels.list)."""
    if not video_ids:
        return []
    yt = youtube_client()
    items = (
        yt.videos()
        .list(part="snippet,contentDetails,statistics,status", id=",".join(video_ids[:50]))
        .execute()
        .get("items", [])
    )
    channel_ids = sorted({it["snippet"]["channelId"] for it in items if "snippet" in it})
    avatars: dict[str, str] = {}
    if channel_ids:
        chans = (
            yt.channels()
            .list(part="snippet", id=",".join(channel_ids[:50]))
            .execute()
            .get("items", [])
        )
        avatars = {
            c["id"]: c.get("snippet", {}).get("thumbnails", {}).get("default", {}).get("url", "")
            for c in chans
        }
    out = []
    for it in items:
        sn = it.get("snippet", {})
        cd = it.get("contentDetails", {})
        st = it.get("statistics", {})
        status = it.get("status", {})
        thumbs = sn.get("thumbnails", {})
        thumb = (thumbs.get("medium") or thumbs.get("high") or thumbs.get("default") or {}).get("url", "")
        seconds = parse_iso_duration(cd.get("duration", ""))
        out.append(
            {
                "video_id": it["id"],
                "title": sn.get("title", ""),
                "description": sn.get("description", ""),
                "channel": sn.get("channelTitle", ""),
                "channel_id": sn.get("channelId", ""),
                "channel_avatar_url": avatars.get(sn.get("channelId", ""), ""),
                "thumbnail_url": thumb,
                "duration": format_duration(seconds),
                "duration_sec": seconds,
                "view_count": int(st.get("viewCount", 0) or 0),
                "embeddable": bool(status.get("embeddable", False)),
            }
        )
    return out


def fetch_comments(video_id: str) -> list[dict]:
    from googleapiclient.errors import HttpError

    try:
        resp = (
            youtube_client()
            .commentThreads()
            .list(part="snippet", videoId=video_id, maxResults=20, order="relevance", textFormat="plainText")
            .execute()
        )
    except HttpError as exc:
        # Comments disabled on this upload, or not found.
        if getattr(exc.resp, "status", None) in (403, 404):
            return []
        raise
    out = []
    for item in resp.get("items", []):
        top = item.get("snippet", {}).get("topLevelComment", {}).get("snippet", {})
        out.append({"author": top.get("authorDisplayName", ""), "text": top.get("textDisplay", "")})
    return out


def fetch_transcript(video_id: str, languages: list[str]) -> list[dict]:
    """Timestamped cues for a video, or [] when no public transcript exists."""
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
    except ImportError:
        return []
    try:
        if hasattr(YouTubeTranscriptApi, "get_transcript"):
            items = YouTubeTranscriptApi.get_transcript(video_id, languages=languages)
        else:  # youtube-transcript-api >= 1.0 instance API
            fetched = YouTubeTranscriptApi().fetch(video_id, languages=languages)
            items = fetched.to_raw_data() if hasattr(fetched, "to_raw_data") else list(fetched)
    except Exception:
        log.info("No transcript for %s", video_id)
        return []
    cues = []
    for item in items:
        start = float(item["start"])
        cues.append(
            {
                "start": start,
                "end": start + float(item.get("duration", 0)),
                "text": str(item.get("text", "")).strip(),
            }
        )
    return cues


# ---------------------------------------------------------------------------
# Skill result cleaners
# ---------------------------------------------------------------------------

def clean_cues(raw) -> list[dict]:
    out = []
    if not isinstance(raw, list):
        return out
    for cue in raw:
        if not isinstance(cue, dict):
            continue
        try:
            start = float(cue["start"])
            end = float(cue.get("end", start))
        except (KeyError, TypeError, ValueError):
            continue
        text = str(cue.get("text", "")).strip()
        if text and end >= start:
            out.append({"start": start, "end": end, "text": text[:300]})
    return sorted(out, key=lambda c: c["start"])


def clean_comments(raw) -> list[dict]:
    out = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if isinstance(item, dict) and str(item.get("text", "")).strip():
            out.append({"author": str(item.get("author", ""))[:60], "text": str(item["text"])[:400]})
    return out[:8]


def translate_video(title: str, description: str, cues: list[dict], child_age: int, lang: str) -> dict:
    batches = [cues[i : i + CUE_BATCH] for i in range(0, len(cues), CUE_BATCH)] or [[]]
    summary: Optional[dict] = None
    out_cues: list[dict] = []
    for index, batch in enumerate(batches):
        result = run_skill(
            "translate_and_summarize",
            {
                "child_age": child_age,
                "target_lang": lang,
                "title": title,
                "description": description[:1000],
                "cues": batch,
                "batch_index": index,
                "batch_count": len(batches),
            },
            max_tokens=3000,
        )
        if not isinstance(result, dict):
            if summary is None and index == 0:
                raise HTTPException(503, "Translation is unavailable right now")
            continue
        if summary is None:
            summary = result
        out_cues.extend(clean_cues(result.get("cues")))
    if summary is None:
        raise HTTPException(503, "Translation is unavailable right now")
    return {
        "translated_title": str(summary.get("translated_title") or title)[:200],
        "kid_summary": str(summary.get("kid_summary", ""))[:600],
        "key_points": [str(p)[:200] for p in (summary.get("key_points") or [])][:3],
        "try_question": str(summary.get("try_question", ""))[:300],
        "cues": sorted(out_cues, key=lambda c: c["start"]),
    }


def translation_payload(row: sqlite3.Row) -> dict:
    return {
        "translated_title": row["translated_title"],
        "kid_summary": row["kid_summary"],
        "key_points": json.loads(row["key_points_json"]),
        "try_question": row["try_question"],
        "cues": json.loads(row["cues_json"]),
    }


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48] or "theme"


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------

def clean_tags(tags: list[str]) -> list[str]:
    """Trim tags, drop blanks and duplicates, and cap length so a tag can't break the UI."""
    out: list[str] = []
    for tag in tags:
        tag = tag.strip()[:40]
        if tag and tag not in out:
            out.append(tag)
    return out


class ThemeIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    search_query: str = Field(min_length=2, max_length=120)
    rubric: str = Field(min_length=5, max_length=600)
    tags: list[str] = Field(default_factory=list, max_length=12)
    min_score: int = Field(default=8, ge=1, le=10)
    enabled: bool = True

    @field_validator("tags")
    @classmethod
    def _clean_tags(cls, value: list[str]) -> list[str]:
        return clean_tags(value)


class ThemePatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=60)
    search_query: Optional[str] = Field(default=None, min_length=2, max_length=120)
    rubric: Optional[str] = Field(default=None, min_length=5, max_length=600)
    tags: Optional[list[str]] = Field(default=None, max_length=12)
    min_score: Optional[int] = Field(default=None, ge=1, le=10)
    enabled: Optional[bool] = None

    @field_validator("name", "search_query", "rubric", "min_score", "enabled", "tags")
    @classmethod
    def _not_null(cls, value, info):
        # Explicit null is not "leave unchanged": reject it instead of writing NULL.
        if value is None:
            raise ValueError(f"{info.field_name} cannot be null")
        return value

    @field_validator("tags")
    @classmethod
    def _clean_tags(cls, value):
        return clean_tags(value) if value is not None else value


class BlockIn(BaseModel):
    channel_id: str = Field(min_length=3, max_length=40)
    reason: str = Field(default="", max_length=200)


class DeviceIn(BaseModel):
    label: str = Field(default="", max_length=60)
    theme_ids: list[str] = Field(default_factory=list, max_length=20)
    child_age: int = Field(default=8, ge=3, le=17)
    target_lang: str = Field(default=DEFAULT_LANG, pattern=LANG_RE)
    timezone: str = Field(default=DEFAULT_TZ, max_length=64)
    daily_shorts_limit: int = Field(default=5, ge=0, le=50)
    daily_minutes_limit: int = Field(default=60, ge=0, le=600)
    bedtime_start: str = Field(default="20:30", pattern=HHMM_RE)
    bedtime_end: str = Field(default="07:00", pattern=HHMM_RE)

    @field_validator("timezone")
    @classmethod
    def _valid_tz(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except Exception as exc:
            raise ValueError("Unknown timezone") from exc
        return value


class ScreenIn(BaseModel):
    device: str
    delta_minutes: int = Field(default=1, ge=0, le=5)


class CastIn(BaseModel):
    device: str
    video_id: str
    position_sec: float = Field(default=0, ge=0)


class HistoryIn(BaseModel):
    device: str
    video_id: str
    position_sec: float = Field(default=0, ge=0)
    duration_sec: float = Field(default=0, ge=0)


class ShortWatchedIn(BaseModel):
    device: str
    video_id: str


class TuneIn(BaseModel):
    theme_id: Optional[str] = None
    topic: Optional[str] = Field(default=None, max_length=80)
    child_age: int = Field(default=8, ge=3, le=17)
    mode: Literal["replace", "append"] = "append"


class ThemeIdsIn(BaseModel):
    theme_ids: list[str] = Field(default_factory=list, max_length=20)


class TodayIn(BaseModel):
    """Parent adjustments for today only. Minutes and Shorts are added to the day's limits."""
    add_minutes: int = Field(default=0, ge=0, le=240)
    add_shorts: int = Field(default=0, ge=0, le=20)
    lock: Optional[bool] = None


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="GrowPlay", version="17.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", media_type="text/html")


@app.get("/tv")
def tv_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "tv.html", media_type="text/html")


@app.get("/parent")
def parent_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "parent.html", media_type="text/html")


@app.get("/manifest.json")
def manifest() -> FileResponse:
    return FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker() -> FileResponse:
    # Served from the root so the worker controls the whole site, not just /static/.
    return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript",
                        headers={"Cache-Control": "no-cache"})


# --- Devices ---------------------------------------------------------------

@app.get("/api/devices/{device_id}")
def get_device(device_id: str, label: Optional[str] = Query(default=None)) -> dict:
    check_device(device_id)
    with get_db() as db:
        dev = load_device(db, device_id, label)
    return {k: dev[k] for k in (
        "device_id", "label", "child_age", "target_lang", "timezone",
        "daily_shorts_limit", "daily_minutes_limit", "bedtime_start", "bedtime_end", "theme_ids",
    )}


@app.put("/api/devices/{device_id}/themes", dependencies=[ParentAuth])
@app.put("/api/devices/{device_id}", dependencies=[ParentAuth])
def put_device(device_id: str, body: DeviceIn) -> dict:
    check_device(device_id)
    with get_db() as db:
        known = {r["id"] for r in db.execute("SELECT id FROM themes")}
        unknown = [t for t in body.theme_ids if t not in known]
        if unknown:
            raise HTTPException(400, f"Unknown theme ids: {', '.join(unknown)}")
        db.execute(
            """
            INSERT INTO devices (device_id, label, child_age, target_lang, timezone,
                                 daily_shorts_limit, daily_minutes_limit, bedtime_start, bedtime_end)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(device_id) DO UPDATE SET
                label = excluded.label, child_age = excluded.child_age,
                target_lang = excluded.target_lang, timezone = excluded.timezone,
                daily_shorts_limit = excluded.daily_shorts_limit,
                daily_minutes_limit = excluded.daily_minutes_limit,
                bedtime_start = excluded.bedtime_start, bedtime_end = excluded.bedtime_end
            """,
            (
                device_id, body.label or device_id, body.child_age, body.target_lang, body.timezone,
                body.daily_shorts_limit, body.daily_minutes_limit, body.bedtime_start, body.bedtime_end,
            ),
        )
        db.execute("DELETE FROM device_themes WHERE device_id = ?", (device_id,))
        for theme_id in dict.fromkeys(body.theme_ids):
            db.execute("INSERT INTO device_themes (device_id, theme_id) VALUES (?, ?)", (device_id, theme_id))
        dev = load_device(db, device_id)
    return dev


# --- Themes ----------------------------------------------------------------

@app.put("/api/devices/{device_id}/interests", dependencies=[ParentAuth])
def put_interests(device_id: str, body: ThemeIdsIn) -> dict:
    check_device(device_id)
    with get_db() as db:
        known = {r["id"] for r in db.execute("SELECT id FROM themes")}
        unknown = [t for t in body.theme_ids if t not in known]
        if unknown:
            raise HTTPException(400, f"Unknown theme ids: {', '.join(unknown)}")
        db.execute("DELETE FROM device_themes WHERE device_id = ?", (device_id,))
        for theme_id in dict.fromkeys(body.theme_ids):
            db.execute(
                "INSERT INTO device_themes (device_id, theme_id) VALUES (?, ?)",
                (device_id, theme_id),
            )
        dev = load_device(db, device_id)
    return dev


@app.get("/api/themes")
def list_themes(device: Optional[str] = Query(default=None), enabled_only: bool = False) -> dict:
    with get_db() as db:
        if device:
            check_device(device)
            themes = device_themes(db, load_device(db, device))
            return {"themes": themes}
        sql = "SELECT * FROM themes"
        if enabled_only:
            sql += " WHERE enabled = 1"
        return {"themes": [theme_dict(r) for r in db.execute(sql + " ORDER BY name")]}


@app.post("/api/themes", status_code=201, dependencies=[ParentAuth])
def create_theme(body: ThemeIn) -> dict:
    with get_db() as db:
        if db.execute("SELECT 1 FROM themes WHERE LOWER(name) = LOWER(?)", (body.name,)).fetchone():
            raise HTTPException(409, "A theme with this name already exists")
        base = slugify(body.name)
        theme_id, n = base, 2
        while db.execute("SELECT 1 FROM themes WHERE id = ?", (theme_id,)).fetchone():
            theme_id = f"{base}-{n}"
            n += 1
        db.execute(
            "INSERT INTO themes (id, name, search_query, rubric, tags_json, min_score, enabled) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (theme_id, body.name, body.search_query, body.rubric,
             json.dumps(body.tags), body.min_score, 1 if body.enabled else 0),
        )
        return theme_dict(db.execute("SELECT * FROM themes WHERE id = ?", (theme_id,)).fetchone())


@app.patch("/api/themes/{theme_id}", dependencies=[ParentAuth])
def update_theme(theme_id: str, body: ThemePatch) -> dict:
    changes = body.model_dump(exclude_unset=True)
    with get_db() as db:
        row = db.execute("SELECT * FROM themes WHERE id = ?", (theme_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Theme not found")
        current = theme_dict(row)
        current.update(changes)
        db.execute(
            "UPDATE themes SET name = ?, search_query = ?, rubric = ?, tags_json = ?, min_score = ?, enabled = ? "
            "WHERE id = ?",
            (current["name"], current["search_query"], current["rubric"], json.dumps(current["tags"]),
             current["min_score"], 1 if current["enabled"] else 0, theme_id),
        )
        return theme_dict(db.execute("SELECT * FROM themes WHERE id = ?", (theme_id,)).fetchone())


@app.delete("/api/themes/{theme_id}", dependencies=[ParentAuth])
def delete_theme(theme_id: str, delete_videos: bool = True) -> dict:
    with get_db() as db:
        if db.execute("SELECT 1 FROM themes WHERE id = ?", (theme_id,)).fetchone() is None:
            raise HTTPException(404, "Theme not found")
        removed = 0
        if delete_videos:
            removed = db.execute("DELETE FROM videos WHERE theme_id = ?", (theme_id,)).rowcount
        db.execute("DELETE FROM device_themes WHERE theme_id = ?", (theme_id,))
        db.execute("DELETE FROM themes WHERE id = ?", (theme_id,))
    return {"deleted": theme_id, "videos_removed": removed}


# --- Blocklist -------------------------------------------------------------

@app.get("/api/blocklist", dependencies=[ParentAuth])
def list_blocklist() -> dict:
    with get_db() as db:
        rows = db.execute("SELECT * FROM blocked_channels ORDER BY added_at DESC").fetchall()
    return {"blocked": [dict(r) for r in rows]}


@app.post("/api/blocklist", status_code=201, dependencies=[ParentAuth])
def block_channel(body: BlockIn) -> dict:
    with get_db() as db:
        db.execute(
            "INSERT OR REPLACE INTO blocked_channels (channel_id, reason, added_at) VALUES (?, ?, ?)",
            (body.channel_id, body.reason, utc_now_iso()),
        )
        # Lessons are kept, not deleted: every read already excludes blocked channels,
        # so unblocking the channel brings its approved lessons back.
        hidden = db.execute("SELECT COUNT(*) FROM videos WHERE channel_id = ?", (body.channel_id,)).fetchone()[0]
    return {"channel_id": body.channel_id, "videos_hidden": hidden}


@app.delete("/api/blocklist/{channel_id}", dependencies=[ParentAuth])
def unblock_channel(channel_id: str) -> dict:
    with get_db() as db:
        removed = db.execute("DELETE FROM blocked_channels WHERE channel_id = ?", (channel_id,)).rowcount
    if not removed:
        raise HTTPException(404, "Channel is not blocked")
    return {"unblocked": channel_id}


# --- Videos, check, search, tune -------------------------------------------

@app.get("/api/videos")
def list_videos(
    device: str = Query(...),
    theme_id: str = Query(default="All"),
    tag: str = Query(default="All"),
) -> dict:
    check_device(device)
    with get_db() as db:
        dev = load_device(db, device)
        rows = visible_rows(db, dev, shorts=False, theme_id=theme_id, tag=tag)
        videos = [video_card(db, r, dev["target_lang"], device) for r in rows]
        tags = sorted({t for th in device_themes(db, dev) for t in th["tags"]})
    return {"videos": videos, "tags": tags}


@app.get("/api/check-video")
def check_video(device: str = Query(...), video_id: str = Query(...)) -> dict:
    """Vet a shared YouTube link before playback. Claude-gated; costs 1 quota unit when new."""
    check_device(device)
    check_video_id(video_id)
    with get_db() as db:
        dev = load_device(db, device)
        if not device_themes(db, dev):
            return {"allowed": False, "video": None, "message": CHECK_REJECT_MESSAGE}
        cached = visible_video(db, dev, video_id)
        if cached is not None:
            return {"allowed": True, "video": video_card(db, cached, dev["target_lang"], device), "message": ""}
        existing = db.execute("SELECT channel_id FROM videos WHERE video_id = ?", (video_id,)).fetchone()
        if existing and is_channel_blocked(db, existing["channel_id"]):
            return {"allowed": False, "video": None, "message": CHECK_REJECT_MESSAGE}
        themes = device_themes(db, dev)

    metas = [m for m in fetch_video_meta([video_id]) if m["embeddable"] and m["duration_sec"] > 180]
    if not metas:
        return {"allowed": False, "video": None, "message": CHECK_REJECT_MESSAGE}
    meta = metas[0]

    with get_db() as db:
        if is_channel_blocked(db, meta["channel_id"]):
            return {"allowed": False, "video": None, "message": CHECK_REJECT_MESSAGE}
        scored = score_candidates(themes, [meta], dev["child_age"])
        if video_id not in scored:
            return {"allowed": False, "video": None, "message": CHECK_REJECT_MESSAGE}
        info = scored[video_id]
        if info["is_short"] and shorts_state(db, dev)[1] <= 0:
            return {"allowed": False, "video": None, "message": SHORTS_LOCKED_MESSAGE}
        save_video(db, meta, info)
        row = db.execute("SELECT * FROM videos WHERE video_id = ?", (video_id,)).fetchone()
        return {"allowed": True, "video": video_card(db, row, dev["target_lang"], device), "message": ""}


@app.get("/api/search")
def search(device: str = Query(...), q: str = Query(...)) -> dict:
    check_device(device)
    query = q.strip()[:80]
    if not query:
        raise HTTPException(400, "Search text is required")
    with get_db() as db:
        dev = load_device(db, device)
        themes = device_themes(db, dev)
    if not themes:
        return {"allowed": False, "videos": [], "message": CHECK_REJECT_MESSAGE}

    gate = run_skill(
        "gate_search",
        {
            "query": query,
            "child_age": dev["child_age"],
            "target_lang": dev["target_lang"],
            "themes": [{"theme_id": t["id"], "name": t["name"], "tags": t["tags"]} for t in themes],
        },
        max_tokens=200,
    )
    if not isinstance(gate, dict) or not gate.get("allowed"):
        return {"allowed": False, "videos": [], "message": SEARCH_GATE_MESSAGE}

    safe_query = str(gate.get("safe_query") or query).strip()[:80] or query
    gated_theme = gate.get("theme_id")
    scoring_themes = [t for t in themes if t["id"] == gated_theme] or themes

    with get_db() as db:
        local = visible_rows(db, dev, shorts=False, query=safe_query, limit=12)
        if len(local) >= LOCAL_SEARCH_MIN:
            return {
                "allowed": True,
                "videos": [video_card(db, r, dev["target_lang"], device) for r in local],
                "message": "",
            }
        used = db.execute(
            "SELECT live_calls FROM device_search_usage WHERE device_id = ? AND usage_date = ?",
            (device, device_today(dev)),
        ).fetchone()
        if (used["live_calls"] if used else 0) >= SEARCH_DAILY_CAP:
            return {
                "allowed": True,
                "videos": [video_card(db, r, dev["target_lang"], device) for r in local],
                "message": "Today's search limit is used up. Try a theme from Home.",
            }
        db.execute(
            "INSERT INTO device_search_usage (device_id, usage_date, live_calls) VALUES (?, ?, 1) "
            "ON CONFLICT(device_id, usage_date) DO UPDATE SET live_calls = live_calls + 1",
            (device, device_today(dev)),
        )

    ids = yt_search_ids(safe_query, 12)
    metas = [m for m in fetch_video_meta(ids) if m["embeddable"] and m["duration_sec"] > 180]
    with get_db() as db:
        metas = [m for m in metas if not is_channel_blocked(db, m["channel_id"])]
    scored = score_candidates(scoring_themes, metas, dev["child_age"])

    with get_db() as db:
        for meta in metas:
            if meta["video_id"] in scored:
                save_video(db, meta, scored[meta["video_id"]])
        rows = [
            db.execute("SELECT * FROM videos WHERE video_id = ?", (vid,)).fetchone()
            for vid in scored
        ]
        videos = [video_card(db, r, dev["target_lang"], device) for r in rows if r is not None]
    return {"allowed": True, "videos": videos, "message": "" if videos else "No matching lessons yet. Try different words."}


def curation_key(theme: dict, query: str, child_age: int) -> str:
    """Cache key covering everything that changes what Claude would approve."""
    rubric_sig = hashlib.sha256(
        json.dumps([theme["rubric"], theme["tags"], theme["min_score"]], ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:16]
    return f"v2|{theme['id']}|{child_age}|{query.strip().lower()}|{rubric_sig}"


def curate_theme(theme: dict, query: str, child_age: int) -> tuple[list[dict], bool]:
    """Return (approved entries, reused). Entries are {"meta": ..., "info": ...}.

    A recent result for the same theme, age and query is reused, so a second
    tune (from any device or the daily cron) costs no search.list or Claude calls.
    """
    key = curation_key(theme, query, child_age)
    with get_db() as db:
        row = db.execute(
            "SELECT payload_json, created_at FROM curation_cache WHERE cache_key = ?", (key,)
        ).fetchone()
    if row and datetime.now(timezone.utc) - datetime.fromisoformat(row["created_at"]) < CURATION_TTL:
        entries = json.loads(row["payload_json"])
        with get_db() as db:
            return [
                e
                for e in entries
                if e["meta"]["duration_sec"] > 180
                and not is_channel_blocked(db, e["meta"]["channel_id"])
            ], True

    ids = yt_search_ids(query, 50)
    metas = [mm for mm in fetch_video_meta(ids) if mm["embeddable"] and mm["duration_sec"] > 180]
    with get_db() as db:
        metas = [mm for mm in metas if not is_channel_blocked(db, mm["channel_id"])]
    scored = score_candidates([theme], metas, child_age)
    entries = [{"meta": mm, "info": scored[mm["video_id"]]} for mm in metas if mm["video_id"] in scored]
    with get_db() as db:
        db.execute(
            "INSERT OR REPLACE INTO curation_cache (cache_key, payload_json, created_at) VALUES (?, ?, ?)",
            (key, json.dumps(entries, ensure_ascii=False), utc_now_iso()),
        )
    return entries, False


@app.post("/api/tune", dependencies=[ParentAuth])
def tune(body: TuneIn) -> dict:
    with get_db() as db:
        if body.theme_id:
            row = db.execute("SELECT * FROM themes WHERE id = ?", (body.theme_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "Theme not found")
            themes = [theme_dict(row)]
        else:
            themes = [theme_dict(r) for r in db.execute("SELECT * FROM themes WHERE enabled = 1 ORDER BY id")]

    report: dict[str, int] = {}
    reused: list[str] = []
    for theme in themes:
        entries, was_reused = curate_theme(theme, body.topic or theme["search_query"], body.child_age)
        with get_db() as db:
            if body.mode == "replace":
                db.execute("DELETE FROM videos WHERE theme_id = ?", (theme["id"],))
            for entry in entries:
                save_video(db, entry["meta"], entry["info"])
        report[theme["id"]] = len(entries)
        if was_reused:
            reused.append(theme["id"])
    return {"mode": body.mode, "added": report, "reused": reused}


@app.get("/api/videos/{video_id}/captions")
def captions(video_id: str, device: str = Query(...), lang: Optional[str] = Query(default=None)) -> dict:
    check_video_id(video_id)
    check_device(device)
    with get_db() as db:
        dev = load_device(db, device)
        target = lang or dev["target_lang"]
        if not re.match(LANG_RE, target):
            raise HTTPException(400, "Invalid language")
        cached = db.execute(
            "SELECT * FROM video_translations WHERE video_id = ? AND target_lang = ?", (video_id, target)
        ).fetchone()
        if cached:
            return translation_payload(cached)
        row = visible_video(db, dev, video_id)
        if row is None:
            raise HTTPException(404, "Video is not approved for this device")
        title, description, child_age = row["title"], row["description"], dev["child_age"]

    cues = fetch_transcript(video_id, [target, DEFAULT_LANG] if target != DEFAULT_LANG else [DEFAULT_LANG])
    result = translate_video(title, description, cues, child_age, target)
    with get_db() as db:
        db.execute(
            """
            INSERT OR REPLACE INTO video_translations
                (video_id, target_lang, translated_title, kid_summary, key_points_json, try_question, cues_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (video_id, target, result["translated_title"], result["kid_summary"],
             json.dumps(result["key_points"]), result["try_question"], json.dumps(result["cues"])),
        )
    return result


@app.get("/api/videos/{video_id}/comments")
def comments(video_id: str, device: str = Query(...), lang: Optional[str] = Query(default=None)) -> dict:
    check_video_id(video_id)
    check_device(device)
    with get_db() as db:
        dev = load_device(db, device)
        target = lang or dev["target_lang"]
        if not re.match(LANG_RE, target):
            raise HTTPException(400, "Invalid language")
        if visible_video(db, dev, video_id) is None:
            raise HTTPException(404, "Video is not approved for this device")
        cached = db.execute(
            "SELECT * FROM video_comments_cache WHERE video_id = ? AND target_lang = ?", (video_id, target)
        ).fetchone()
        if cached:
            fetched = datetime.fromisoformat(cached["fetched_at"])
            if datetime.now(timezone.utc) - fetched < COMMENT_TTL:
                return {"comments": json.loads(cached["comments_json"]), "cached": True}
        child_age = dev["child_age"]

    raw = fetch_comments(video_id)
    kept: list[dict] = []
    if raw:
        result = run_skill(
            "moderate_comments",
            {"child_age": child_age, "target_lang": target, "comments": raw[:20]},
            max_tokens=1200,
        )
        if result is None:
            return {"comments": [], "cached": False}
        kept = clean_comments(result)
    with get_db() as db:
        db.execute(
            "INSERT OR REPLACE INTO video_comments_cache (video_id, target_lang, comments_json, fetched_at) "
            "VALUES (?, ?, ?, ?)",
            (video_id, target, json.dumps(kept), utc_now_iso()),
        )
    return {"comments": kept, "cached": False}


# --- History ---------------------------------------------------------------

@app.get("/api/history")
def get_history(device: str = Query(...)) -> dict:
    check_device(device)
    with get_db() as db:
        dev = load_device(db, device)
        rows = db.execute(
            """
            SELECT v.*, w.position_sec AS w_pos, w.duration_sec AS w_dur
            FROM watch_history w JOIN videos v ON v.video_id = w.video_id
            WHERE w.device_id = ? AND v.is_short = 0
              AND v.channel_id NOT IN (SELECT channel_id FROM blocked_channels)
            ORDER BY w.updated_at DESC LIMIT 50
            """,
            (device,),
        ).fetchall()
        videos = []
        for r in rows:
            card = video_card(db, r, dev["target_lang"], device)
            videos.append(card)
    return {"videos": videos}


@app.post("/api/history")
def save_history(body: HistoryIn) -> dict:
    check_device(body.device)
    check_video_id(body.video_id)
    with get_db() as db:
        dev = load_device(db, body.device)
        if visible_video(db, dev, body.video_id) is None:
            raise HTTPException(404, "Video is not approved for this device")
        db.execute(
            """
            INSERT INTO watch_history (device_id, video_id, position_sec, duration_sec, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(device_id, video_id) DO UPDATE SET
                position_sec = excluded.position_sec,
                duration_sec = excluded.duration_sec,
                updated_at = excluded.updated_at
            """,
            (body.device, body.video_id, body.position_sec, body.duration_sec, utc_now_iso()),
        )
    return {"saved": True}


# --- Shorts ----------------------------------------------------------------

@app.get("/api/shorts")
def list_shorts(device: str = Query(...)) -> dict:
    check_device(device)
    with get_db() as db:
        dev = load_device(db, device)
        base = shorts_summary(db, dev)
        remaining = base["remaining"]
        if remaining <= 0:
            return {**base, "locked": True, "videos": [], "message": SHORTS_LOCKED_MESSAGE}
        rows = visible_rows(db, dev, shorts=True)
        videos = [video_card(db, r, dev["target_lang"], device) for r in rows]
    return {**base, "locked": False, "videos": videos, "message": ""}


@app.post("/api/shorts/watched")
def shorts_watched(body: ShortWatchedIn) -> dict:
    check_device(body.device)
    check_video_id(body.video_id)
    with get_db() as db:
        dev = load_device(db, body.device)
        row = visible_video(db, dev, body.video_id)
        if row is None or not row["is_short"]:
            raise HTTPException(404, "Short is not approved for this device")
        watched, remaining = shorts_state(db, dev)
        if remaining > 0:
            db.execute(
                "INSERT INTO device_shorts_usage (device_id, usage_date, watched_count) VALUES (?, ?, 1) "
                "ON CONFLICT(device_id, usage_date) DO UPDATE SET watched_count = watched_count + 1",
                (body.device, device_today(dev)),
            )
            watched += 1
            remaining -= 1
        return shorts_summary(db, dev)


# --- Screen time -----------------------------------------------------------

@app.get("/api/screen-time")
def get_screen_time(device: str = Query(...), label: Optional[str] = Query(default=None)) -> dict:
    check_device(device)
    with get_db() as db:
        return screen_status(db, load_device(db, device, label))


@app.post("/api/screen-time")
def post_screen_time(body: ScreenIn) -> dict:
    check_device(body.device)
    with get_db() as db:
        dev = load_device(db, body.device)
        db.execute(
            "INSERT INTO device_screen_usage (device_id, usage_date, elapsed_minutes) VALUES (?, ?, ?) "
            "ON CONFLICT(device_id, usage_date) DO UPDATE SET elapsed_minutes = elapsed_minutes + excluded.elapsed_minutes",
            (body.device, device_today(dev), body.delta_minutes),
        )
        return screen_status(db, dev)


# --- Cast / TV -------------------------------------------------------------

@app.post("/api/cast")
def cast(body: CastIn) -> dict:
    check_device(body.device)
    check_video_id(body.video_id)
    with get_db() as db:
        dev = load_device(db, body.device)
        if visible_video(db, dev, body.video_id) is None:
            raise HTTPException(404, "Video is not approved for this device")
        db.execute(
            "INSERT OR REPLACE INTO cast_queue (device_id, video_id, position_sec, queued_at) VALUES (?, ?, ?, ?)",
            (body.device, body.video_id, body.position_sec, utc_now_iso()),
        )
    return {"queued": True, "tv_url": f"/tv?device={body.device}"}


@app.get("/api/cast")
def get_cast(device: str = Query(...)) -> dict:
    check_device(device)
    with get_db() as db:
        row = db.execute("SELECT * FROM cast_queue WHERE device_id = ?", (device,)).fetchone()
    if row is None:
        return {"video_id": None, "position_sec": 0, "queued_at": None}
    return {"video_id": row["video_id"], "position_sec": row["position_sec"], "queued_at": row["queued_at"]}


# --- Parent dashboard: day controls, removals, device list, aggregate ------

@app.post("/api/devices/{device_id}/today", dependencies=[ParentAuth])
def adjust_today(device_id: str, body: TodayIn) -> dict:
    check_device(device_id)
    with get_db() as db:
        dev = load_device(db, device_id)
        db.execute(
            """
            INSERT INTO device_day_bonus (device_id, usage_date, bonus_minutes, bonus_shorts, locked_now)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(device_id, usage_date) DO UPDATE SET
                bonus_minutes = bonus_minutes + excluded.bonus_minutes,
                bonus_shorts = bonus_shorts + excluded.bonus_shorts
            """,
            (device_id, device_today(dev), body.add_minutes, body.add_shorts,
             1 if body.lock else 0),
        )
        if body.lock is not None:
            db.execute(
                "UPDATE device_day_bonus SET locked_now = ? WHERE device_id = ? AND usage_date = ?",
                (1 if body.lock else 0, device_id, device_today(dev)),
            )
        return {"screen": screen_status(db, dev), "shorts": shorts_summary(db, dev)}


@app.post("/api/devices/{device_id}/reset-today", dependencies=[ParentAuth])
def reset_today(device_id: str) -> dict:
    check_device(device_id)
    with get_db() as db:
        dev = load_device(db, device_id)
        day = device_today(dev)
        for table in ("device_screen_usage", "device_shorts_usage", "device_day_bonus"):
            db.execute(f"DELETE FROM {table} WHERE device_id = ? AND usage_date = ?", (device_id, day))
        return {"screen": screen_status(db, dev), "shorts": shorts_summary(db, dev)}


@app.delete("/api/videos/{video_id}", dependencies=[ParentAuth])
def remove_video(video_id: str) -> dict:
    check_video_id(video_id)
    with get_db() as db:
        if db.execute("SELECT 1 FROM videos WHERE video_id = ?", (video_id,)).fetchone() is None:
            raise HTTPException(404, "Lesson not found")
        db.execute("DELETE FROM cast_queue WHERE video_id = ?", (video_id,))
        db.execute("DELETE FROM videos WHERE video_id = ?", (video_id,))
    return {"removed": video_id}


@app.delete("/api/history/{device_id}", dependencies=[ParentAuth])
def clear_history(device_id: str) -> dict:
    check_device(device_id)
    with get_db() as db:
        cleared = db.execute("DELETE FROM watch_history WHERE device_id = ?", (device_id,)).rowcount
    return {"cleared": cleared}


@app.delete("/api/cast/{device_id}", dependencies=[ParentAuth])
def clear_cast(device_id: str) -> dict:
    check_device(device_id)
    with get_db() as db:
        db.execute("DELETE FROM cast_queue WHERE device_id = ?", (device_id,))
    return {"cleared": True}


@app.get("/api/devices", dependencies=[ParentAuth])
def list_devices() -> dict:
    with get_db() as db:
        rows = db.execute("SELECT device_id, label FROM devices ORDER BY label, device_id").fetchall()
    return {"devices": [dict(r) for r in rows]}


@app.get("/api/parent/dashboard", dependencies=[ParentAuth])
def parent_dashboard(device: str = Query(...)) -> dict:
    """Everything the parent panel needs for one device, in one PIN-gated call."""
    check_device(device)
    with get_db() as db:
        dev = load_device(db, device)
        themes = [theme_dict(r) for r in db.execute("SELECT * FROM themes ORDER BY name")]
        lessons = [video_card(db, r, dev["target_lang"], device)
                   for r in visible_rows(db, dev, limit=300)]
        history = [
            video_card(db, r, dev["target_lang"], device)
            for r in db.execute(
                """
                SELECT v.* FROM watch_history w JOIN videos v ON v.video_id = w.video_id
                WHERE w.device_id = ? AND v.channel_id NOT IN (SELECT channel_id FROM blocked_channels)
                ORDER BY w.updated_at DESC LIMIT 30
                """,
                (device,),
            ).fetchall()
        ]
        blocked = [dict(r) for r in db.execute(
            "SELECT channel_id, reason, added_at FROM blocked_channels ORDER BY added_at DESC")]
        cast_row = db.execute("SELECT * FROM cast_queue WHERE device_id = ?", (device,)).fetchone()
        devices = [dict(r) for r in db.execute(
            "SELECT device_id, label FROM devices ORDER BY label, device_id")]
        tags = sorted({t for th in device_themes(db, dev) for t in th["tags"]})
        bonus = day_bonus(db, dev)
        screen = screen_status(db, dev)
        shorts = shorts_summary(db, dev)
    settings = {k: dev[k] for k in (
        "device_id", "label", "child_age", "target_lang", "timezone",
        "daily_shorts_limit", "daily_minutes_limit", "bedtime_start", "bedtime_end", "theme_ids",
    )}
    return {
        "device": settings,
        "themes": themes,
        "lessons": lessons,
        "lesson_count": sum(1 for v in lessons if not v["is_short"]),
        "shorts_count": sum(1 for v in lessons if v["is_short"]),
        "history": history,
        "blocked": blocked,
        "cast": ({"video_id": cast_row["video_id"], "position_sec": cast_row["position_sec"],
                  "queued_at": cast_row["queued_at"]} if cast_row else None),
        "devices": devices,
        "tags": tags,
        "today": {"screen": screen, "shorts": shorts, "bonus": bonus},
    }


# --- APK update check ------------------------------------------------------

@app.get("/api/apk/version")
def apk_version() -> dict:
    return {"version_code": APK_VERSION_CODE, "version_name": APK_VERSION_NAME, "apk_url": APK_URL}
