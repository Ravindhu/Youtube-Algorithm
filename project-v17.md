# GrowPlay (formerly MindsetTube) — Per-Device Dynamic Skill & Theme Video Portal (Rev 17 — Final)

## 1. Overview
GrowPlay is a self-hosted, mobile-first FastAPI web application and companion Android APK (`com.growplay.app`) with a familiar vertical video-feed workflow (edge-to-edge mobile thumbnail cards, channel avatars, duration badges, horizontal topic chips, sticky 16:9 player with landscape full-screen & gestures, TV/Cast handoff, synced below-frame translated caption strip, collapsible **AI Summary** card, Claude-filtered read-only comments, watch history & resume, daily-capped approved Shorts, incoming shared-link vetting, and bottom navigation bar) using **distinct original branding** (teal `#0d9488` accent palette on `#0b1120` slate-dark background and a sprout/star-play icon) rather than lookalike YouTube trademarks or trade dress. Instead of YouTube's recommendation feed or unfiltered search, a parent-managed list of **changeable and addable themes/skills** (seeded initially with `Growth Mindset` and tags `Effort`, `Mistakes`, `Curiosity`, and `Grit`) is assigned **per installed phone or browser (`device_id`)** alongside a preferred `target_lang` (such as `"en"` or `"ta"`) and `timezone` (default `"Asia/Kolkata"`), driven by a single versioned Claude skill file (`skills/growplay-curator/SKILL.md`) cached as the `system` prompt across all four curation modes.

## 2. Revision Summary (Rev 17 — Final)
- **Added constant-time PIN check & rate limiting:** Compares `X-Parent-Pin` against `PARENT_PIN` using `hmac.compare_digest` and locks out repeated invalid attempts (`5` failed tries per `15` minutes per client IP / device).
- **Defined `blocked_channels` table & parent blocklist endpoints (`GET`/`POST`/`DELETE /api/blocklist`):** Adds one-tap **Block Channel** support inside the parent-unlocked panel so noisy or unwanted `channel_id` values are skipped automatically across all phones during `POST /api/tune`, `GET /api/search`, and `GET /api/check-video`.
- **Added per-device `timezone` column (`Asia/Kolkata` default):** Stores `timezone` on `devices` so `[bedtime_start, bedtime_end)` (`20:30`–`07:00`) evaluates accurately in each phone's local timezone even when the host server runs in UTC.
- **Added SQLite backup, cache TTL & production deployment specs:** Includes nightly online SQLite backup (`sqlite3 growplay.db ".backup backups/growplay-$(date +%F).db"`), `7`-day expiry on `video_comments_cache`, `requirements.txt`, `.env.example`, `systemd` unit setup, HTTPS reverse-proxy guidance, and signing-keystore backup notes for in-place APK upgrades.
- **Carries forward Rev 2–Rev 16:** Option 2 guided official YouTube disable shortcut (`GrowPlayBridge.openYouTubeAppSettings()` behind `BiometricPrompt` / `PARENT_PIN`), Android `<intent-filter>` and `ACTION_SEND` shared-link interception (`youtube.com`, `www.youtube.com`, `m.youtube.com`, `youtu.be`), `extractVideoId()` routing (`onCreate` and `onNewIntent`) to `?device=$deviceId&open_video=$videoId`, Claude-gated `GET /api/check-video`, versioned `skills/growplay-curator/SKILL.md`, prompt-cached `run_skill()` router (`cache_control: {"type": "ephemeral"}`), strict JSON validation with score clamping and candidate `videoId` verification, `40–50` cue batching for long transcripts, web-server parity with `window.GrowPlayBridge` feature detection, `device_screen_usage` SQLite sync (`GET`/`POST /api/screen-time`), HTTPS Screen Wake Lock (`navigator.wakeLock`), `offline`/`online` retry banners, desktop Document PiP fallbacks, APK-only `startLockTask()` and `GET /api/apk/version`, native daily timer & bedtime lock, `FLAG_KEEP_SCREEN_ON`, Android `16:9` PiP, `ConnectivityManager` auto-retry, TV / Cast handoff (`POST /api/cast`, `/tv?device=<id>`, `openCastSettings()`), per-device watch history & resume (`watch_history`), landscape full-screen (`onShowCustomView` / `onHideCustomView`) and touch gestures, Claude-filtered read-only comments (`GET /api/videos/{video_id}/comments`, `video_comments_cache`), daily-capped approved Shorts (`GET /api/shorts`, `device_shorts_usage`), collapsible below-frame `#ai-summary-card`, per-device `devices.target_lang` and `video_translations` cache, cross-language discovery, `300ms` `player.getCurrentTime()` below-frame subtitle sync, Claude-gated child search (`GET /api/search`) with cache-first lookup (`>= 4` local hits) and `device_search_usage` daily cap (`10` live `search.list` calls/device/day), dynamic/addable themes and tags, distinct GrowPlay branding, YouTube ad-policy compliance, and bare-hostname allowlisting.

## 3. Scope & Guardrails
- **Hardened parent authentication:** Validate `X-Parent-Pin` with `hmac.compare_digest(provided.encode("utf-8"), PARENT_PIN.encode("utf-8"))` and return HTTP `429` after `5` failed attempts within `15` minutes.
- **Global channel blocklist enforcement:** Check `blocked_channels` before inserting or serving any video in `POST /api/tune`, `GET /api/search`, `GET /api/check-video`, and `GET /api/videos`. Blocking a channel also hides its existing queued rows across all devices immediately.
- **Guided disable over silent package hiding (Option 2 default):** Regular Android apps cannot silently hide `com.google.android.youtube` during APK install. GrowPlay gates `openYouTubeAppSettings()` behind parent unlock (`BiometricPrompt` with `BIOMETRIC_STRONG or DEVICE_CREDENTIAL`, or `PARENT_PIN`) and opens YouTube's system App Info page so the parent taps **Disable** once (~30 seconds, no factory reset or USB required).
- **Never bypass Claude gating on shared links:** Tapping a `youtube.com` or `youtu.be` link from WhatsApp, Messages, or another app never opens `youtube.com` inside the `WebView`. `extractVideoId()` passes only the 11-character `video_id` to `https://$serverHost/?device=$deviceId&open_video=$videoId`, where `GET /api/check-video` verifies blocklist status, embeddability, and rubric fit before playback starts.
- **Strict skill output validation:** Every `run_skill()` call requires raw JSON without markdown fences or prose. Python validates schema keys, clamps `score` to `1–10`, discards any `videoId` not present in the input `candidates`, and treats JSON errors as empty/rejected rather than showing unfiltered YouTube videos.
- **No screen-off background audio or offline video downloads:** Playback stays bound to the visible `WebView` or browser tab (or optional `16:9` PiP window when not in Lock Task mode) so supervision stays straightforward and cached video bytes never conflict with YouTube's Developer Policies.
- **Below-frame captions, AI Summary & comments only (ad-policy compliance):** Never block, restrict, modify, or replace ads inside YouTube's embedded player (prohibited by YouTube's Developer Policies Guide and risks API key revocation or broken playback). Always render `#translated-caption`, `#ai-summary-card`, and `#comments-panel` in separate containers **below** the 16:9 iframe so player controls and ad surfaces remain untouched. Steer Claude's curation rubric toward non-monetized educational, museum, library, and public-school channels (or use YouTube Premium) to minimize interruptions legally.
- **Read-only, Claude-moderated comments:** Never expose raw unmoderated YouTube comment threads or comment-posting forms to child profiles. Only cached comments vetted by Claude for kindness, curiosity, and age fit (`child_age`) render below the summary card, refreshing automatically once `fetched_at` is older than `7` days.
- **Bounded Shorts only (no infinite swipe feed):** Shorts come exclusively from approved theme pools (`duration <= 60s`) and stop automatically once `device_shorts_usage.watched_count >= devices.daily_shorts_limit` (default `5`/day, configurable per device via `X-Parent-Pin`).
- **Claude-gated search only (never unfiltered YouTube search):** Child queries pass through `run_skill("gate_search", ...)` first; off-topic requests (pranks, gaming streams, toy unboxings, drama, passive cartoons, clickbait) return `allowed: false` with zero `search.list` calls and a friendly prompt instead of falling back to unfiltered YouTube results.
- **Branding & API Terms compliance:** Never use `You` + `Tube` lookalike names, tweaked play-triangle badges, or imitated YouTube trade dress (even slight mismatches violate YouTube API Services Branding Guidelines). Keep any YouTube mark strictly unmodified and secondary (for example, footer attribution with `>= 20px` logo height or `>= 12px` icon height).
- **Replaces the feed, does not modify the official YouTube app:** Neither `youtube.com` nor Google's official Android app (`com.google.android.youtube`) can be steered directly by the Claude API. Playback runs inside GrowPlay (desktop/mobile browser, `/tv` Cast receiver, or the `com.growplay.app` APK) while the official YouTube app is disabled or PIN-locked.
- **Per-device isolation without an address bar:** Because `shouldOverrideUrlLoading` blocks external navigation and the APK hides the URL bar, a child cannot change `?device=<id>`. All writes to `device_themes`, `themes`, `blocked_channels`, `daily_shorts_limit`, `daily_minutes_limit`, bedtime schedules, and `/api/tune` require `X-Parent-Pin`.
- **No algorithmic autoplay:** Category chips and bottom navigation switch strictly among themes, tags, History, and capped Shorts assigned to the active `device_id`. When a video ends (`YT.PlayerState.ENDED`), the player immediately loads the next item in the approved queue.
- **Explicit content filtering:** Search requests set `type="video"`, `videoEmbeddable="true"`, and `safeSearch="strict"`, and `run_skill("score_videos", ...)` evaluates candidates against the active theme's custom rubric (`>= min_score`, default `8/10`), rejecting pranks, toy unboxings, passive cartoons, and clickbait.

## 4. Claude Curator Skill (`skills/growplay-curator/SKILL.md`)
### 4.1 Skill Definition
```markdown
---
name: growplay-curator
description: Strict JSON curation, cross-language search gating, translation, kid summary, and comment moderation for GrowPlay.
---

Return valid JSON only. No markdown fences, no commentary.
Adapt vocabulary and tone to `child_age` and write user-facing text in `target_lang`.
Never invent a `videoId`; only select IDs given in `candidates`.

## Mode: `gate_search`
- Allow queries about learning, curiosity, creativity, hands-on skills, resilience, or the device's `themes`.
- Reject pranks, toy unboxings, drama, passive cartoons, gaming streams, and clickbait.
- Leave language open so strong educational videos from any language can match.
- Output: `{"allowed": true|false, "safe_query": "...", "theme_id": "..."}`

## Mode: `score_videos`
- Score each candidate `1` to `10` against the active theme's `rubric` and `tags`.
- Keep only candidates scoring `>= min_score` (default `8`).
- Add `+1` preference for non-monetized educational, museum, library, and public-school channels.
- Mark `is_short: true` only when `duration_sec <= 60`.
- Output: `[{"videoId": "...", "tag": "...", "score": 9, "is_short": false}]`

## Mode: `translate_and_summarize`
- Translate `title` and timestamped `cues` naturally into `target_lang` for `child_age`.
- Write a 2-sentence `kid_summary`, 3 short `key_points`, and 1 hands-on `try_question`.
- If `cues` is empty, derive the summary from `title` and `description` and return `"cues": []`.
- Output: `{"translated_title": "...", "kid_summary": "...", "key_points": ["..."], "try_question": "...", "cues": [{"start": 0.0, "end": 4.2, "text": "..."}]}`

## Mode: `moderate_comments`
- Keep up to `8` kind, respectful, curious, on-topic comments safe for `child_age`.
- Drop profanity, bullying, sarcasm, arguments, spam, self-promotion, and external links.
- Translate kept comments into `target_lang`.
- Output: `[{"author": "...", "text": "..."}]`
```

### 4.2 Cached Router in `app.py`
```python
import json
from pathlib import Path
from anthropic import Anthropic

claude = Anthropic()
SKILL_TEXT = Path("skills/growplay-curator/SKILL.md").read_text(encoding="utf-8")

def run_skill(mode: str, payload: dict, max_tokens: int = 1000):
    reply = claude.messages.create(
        model="claude-sonnet-4-5",
        max_tokens=max_tokens,
        system=[
            {
                "type": "text",
                "text": SKILL_TEXT,
                "cache_control": {"type": "ephemeral"},
            }
        ],
        messages=[
            {
                "role": "user",
                "content": json.dumps({"mode": mode, **payload}, ensure_ascii=False),
            }
        ],
    )
    return json.loads(reply.content[0].text)
```

## 5. Database Schema (`growplay.db`)
### 5.1 Per-Device Mapping, Blocklist, Screen-Time Sync, History, Shorts Limit, Search Cap & Cache Tables (SQLite)
```sql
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
    key_points_json TEXT NOT NULL DEFAULT '[]', -- ["point 1", "point 2", "point 3"]
    try_question TEXT NOT NULL DEFAULT '',
    cues_json TEXT NOT NULL, -- [{"start": 0.0, "end": 4.2, "text": "..."}]
    PRIMARY KEY (video_id, target_lang)
);

CREATE TABLE IF NOT EXISTS video_comments_cache (
    video_id TEXT NOT NULL,
    target_lang TEXT NOT NULL,
    comments_json TEXT NOT NULL DEFAULT '[]', -- [{"author": "...", "text": "..."}]
    fetched_at TEXT NOT NULL, -- Refresh automatically after 7 days
    PRIMARY KEY (video_id, target_lang)
);
```

### 5.2 Dynamic Theme & Approved Video Schema
Store configurable themes, tags, and enriched video card metadata in SQLite so changes survive server restarts:

```json
{
  "id": "growth-mindset",
  "name": "Growth Mindset",
  "search_query": "growth mindset learning for kids",
  "rubric": "Embracing challenges, learning from mistakes, effort praise, or curiosity. Prefer non-monetized educational, museum, library, and public-school channels.",
  "tags": ["Effort", "Mistakes", "Curiosity", "Grit"],
  "min_score": 8,
  "enabled": true
}
```

Approved video records store:
- `videoId`, `title`, `channel`, `channel_id`, `channel_avatar_url` (from `channels.list`)
- `duration` (formatted from `videos.list` `contentDetails.duration`), `duration_sec` (integer seconds; `<= 60` marks Short-eligible clips), and `view_count` (from `statistics.viewCount`)
- `theme_id`, `tag`, `score`, `is_short` (`0` or `1`)

Parents can keep `Growth Mindset` as the starting preset, edit any field later, or append additional themes (such as `Math Foundations` with tags `["Counting", "Fractions", "Word Problems"]` or `Creative Drawing` with tags `["Shapes", "Animals", "Shading"]`) and map different subsets, ages, target languages, timezones, daily Shorts caps, daily screen-time limits, and bedtime windows to each phone or browser (`kid-a`, `kid-b`, etc.).

## 6. Architecture, Data Flow, Web Parity & Playback Commands
1. **Device identification, target language, timezone & limits:** Each APK passes `?device=<device_id>` in its launch URL (`https://$serverHost/?device=$deviceId`); standalone browsers read `?device=<id>` or generate a persisted UUID in `localStorage`. `devices` stores `target_lang`, `timezone` (default `Asia/Kolkata`), `daily_shorts_limit`, `daily_minutes_limit`, `bedtime_start`, and `bedtime_end` per client.
2. **Incoming shared-link vetting (`GET /api/check-video?device=<id>&video_id=<id>`):**
   - Triggered when `GET /` receives `?open_video=<11-char-id>` (from Android link interception or a pasted URL in the browser).
   - Returns immediately from `growplay.db` (`0` API calls) if `video_id` is already approved for that `device_id` and its `channel_id` is not in `blocked_channels`.
   - Otherwise calls `videos.list(part="snippet,contentDetails,statistics,status", id=video_id)` (`1` unit from the shared 10,000-unit daily bucket; zero `search.list` quota spent), checks `blocked_channels`, and verifies `status.embeddable` is `true`.
   - Scores the single candidate via `run_skill("score_videos", ...)` against the device's assigned themes, `child_age`, and `min_score` (default `8/10`), and checks `device_shorts_usage` vs. `daily_shorts_limit` when `duration_sec <= 60`.
   - On pass, enriches channel avatar (`channels.list`, `1` unit), saves to `growplay.db`, and starts playback with translated captions, AI Summary, and moderated comments. On rejection or non-embeddable status, returns `{ "allowed": false, "video": null, "message": "This link doesn't match your learning themes yet." }` alongside a parent-unlock action (`GrowPlayBridge.requestParentAuth()` / `PARENT_PIN`).
3. **Server-synced screen-time & bedtime lock (`GET /api/screen-time`, `POST /api/screen-time`):** While visible in the foreground, both the APK and browser clients increment `device_screen_usage.elapsed_minutes` once per minute (using `ZoneInfo(device.timezone)` for `usage_date` and local wall-clock time). When `elapsed_minutes >= daily_minutes_limit` or local time falls inside `[bedtime_start, bedtime_end)`, the client displays the calm `#0b1120` *"Time's up for today"* overlay until parent unlock.
4. **Theme, tag & channel blocklist management (`/api/themes`, `/api/devices/{device_id}/themes`, `/api/blocklist`):** Protected by constant-time `hmac.compare_digest` `X-Parent-Pin` verification (rate-limited to `5` failed tries per `15` minutes). Allows adding/editing themes globally, assigning distinct theme sets and device settings, and adding/removing blocked `channel_id` entries across all phones.
5. **Parent tune trigger (`POST /api/tune`):** Runs on demand (via the 5-tap parent trigger) or on a scheduled daily cron job. Requires `X-Parent-Pin`, accepts `{ "theme_id": str | null, "topic": str | null, "child_age": int, "mode": "replace" | "append" }`, drops any candidate whose `channel_id` is in `blocked_channels`, and scores remaining candidates via `run_skill("score_videos", ...)`. Shared themes at the same age level reuse cached curation results to conserve daily `search.list` quota.
6. **Cross-language Claude-gated child search (`GET /api/search?device=<id>&q=<text>`):**
   - Trims `q` to 80 characters and loads the device's assigned themes, `child_age`, and `target_lang` from `growplay.db`.
   - Calls `run_skill("gate_search", ..., max_tokens=200)` without restricting results to English (`relevanceLanguage` left unset so strong lessons from any language qualify). If `allowed` is `false`, returns `{ "allowed": false, "videos": [], "message": "Let's search for a skill, story, or how something works." }` without calling YouTube.
   - Searches cached approved rows in `growplay.db` for that `device_id` first (excluding `blocked_channels`); returns immediately if `>= 4` matches exist.
   - Checks `device_search_usage` (default limit: `10` live `search.list` calls per device per day), calls `youtube.search().list(...)` (`maxResults=12`, `type="video"`, `videoEmbeddable="true"`, `safeSearch="strict"`), strips `blocked_channels`, filters candidates with `run_skill("score_videos", ...)`, verifies returned `videoId` values exist in the candidate batch, clamps scores to `1–10`, enriches metadata, saves passing rows into `growplay.db`, and returns only approved cards.
7. **Caption extraction, AI Summary generation & caching (`GET /api/videos/{video_id}/captions?lang=<target_lang>`):**
   - Checks `video_translations` for `(video_id, target_lang)` first and returns cached JSON immediately when present.
   - Otherwise fetches timestamped transcript lines via `youtube-transcript-api` for public captions (or `captions.list` / `captions.download` at `50` / `200` quota units for videos owned by your channel), splits transcripts exceeding ~60 cues into chunks of `40–50` lines, and calls `run_skill("translate_and_summarize", ...)` to translate title + timestamped cues and produce `kid_summary`, `key_points`, and `try_question` tailored to `child_age` and `target_lang`, then saves everything into `video_translations`.
   - When a video has no transcript track, passes `cues: []` plus title and description into `run_skill("translate_and_summarize", ...)` and stores the returned summary with `"cues": []`.
8. **Moderated read-only comments (`GET /api/videos/{video_id}/comments?device=<id>&lang=<target_lang>`):**
   - Checks `video_comments_cache` for `(video_id, target_lang)` and reuses it when `fetched_at` is within `7` days.
   - Otherwise calls `commentThreads.list(part="snippet", videoId=video_id, maxResults=20, order="relevance", textFormat="plainText")` (`1` unit from the shared 10,000-unit daily bucket). If comments are disabled on the upload, caches `[]`.
   - Calls `run_skill("moderate_comments", ...)` to keep up to `8` encouraging, respectful, on-topic comments appropriate for `child_age`, translated into `target_lang`, caches them in `video_comments_cache`, and renders them read-only beneath `#ai-summary-card`.
9. **Watch history & resume (`POST /api/history` & `GET /api/history?device=<id>`):**
   - The player posts `{ "device": deviceId, "video_id": vid, "position_sec": t, "duration_sec": d }` every `10s` while playing and on pause/visibility change.
   - Opening any video reads its saved `position_sec` and calls `player.seekTo(position_sec, true)` when `position_sec >= 5` and at least `10s` remain before the end.
10. **Daily-capped Shorts (`GET /api/shorts?device=<id>` & `POST /api/shorts/watched`):**
    - Returns approved vertical/short clips (`is_short = 1`, `duration_sec <= 60`) scoped to `device`'s assigned themes alongside `{ "watched_today", "daily_limit", "remaining" }`.
    - Once `watched_today >= daily_limit`, returns `{ "locked": true, "videos": [], "message": "Daily Shorts limit reached. Pick a full lesson from Home." }` instead of serving more clips.
11. **TV / Cast handoff (`POST /api/cast` & `GET /tv?device=<id>`):**
    - Because `youtube-nocookie.com` embeds do not include Google's native Cast button, tapping **Cast** either queues `{ "device": deviceId, "video_id": vid, "position_sec": t }` on the server for a smart TV / Chromecast web receiver open at `https://$serverHost/tv?device=$deviceId` or invokes `window.GrowPlayBridge.openCastSettings()` inside the APK.
12. **APK version check (`GET /api/apk/version`):**
    - Returns `{ "version_code": 2, "version_name": "1.1", "apk_url": "https://yourdomain.com/downloads/growplay-latest.apk" }` so `MainActivity.kt` notifies the parent behind parent unlock when a newer build signed with the same key is available (skipped on web browsers where `GrowPlayBridge` is absent).
13. **Metadata-only candidate lookup & enrichment:** `app.py` calls `youtube.search().list(...)` (1 call from the dedicated 100-call daily `search.list` bucket), then enriches approved IDs with `videos.list` (`contentDetails,statistics`, 1 unit per call) and `channels.list` (`snippet`, 1 unit per call). No video file bytes ever pass through `app.py`.
14. **In-APK & browser streaming, IFrame JS commands, gestures & subtitle sync (`GET /`):** Serves the unified responsive UI (`width=device-width, initial-scale=1, viewport-fit=cover`) and loads the YouTube IFrame Player API JavaScript library (no separate API key or billing required) against `https://www.youtube-nocookie.com` with `playerVars: { rel: 0, modestbranding: 1, playsinline: 1 }`. Audio/video chunks stream directly from `googlevideo.com` inside the same `WebView` or browser tab, controlled by:
    - `playVideo()` — starts or resumes playback (calls `GrowPlayBridge.setPlaybackActive(true)` in APK or `navigator.wakeLock.request("screen")` over HTTPS in browsers)
    - `pauseVideo()` — pauses playback (calls `GrowPlayBridge.setPlaybackActive(false)` or releases browser wake-lock)
    - `seekTo(seconds, allowSeekAhead)` — resumes saved position or executes double-tap `-10s` / `+10s` skips
    - `loadVideoById(videoId)` — swaps to the next approved video in the queue
    - `getCurrentTime()` — polled every `300ms` for `#translated-caption` sync and saved every `10s` to `watch_history`
    - `onStateChange` — detects `YT.PlayerState.ENDED` (clears wake-lock) and advances directly to the next approved video

### 6.1 APK vs. Web Browser Parity Matrix
| Feature | Android APK (`com.growplay.app`) | Web Server Page (Desktop / Mobile Browser) |
| :--- | :--- | :--- |
| Themes, Claude skill modes, translations, AI Summary, comments | Shared via `GET /` and `app.py` | Shared via `GET /` and `app.py` |
| Shared video link vetting (`GET /api/check-video`) | Intercepted via `<intent-filter>` + `ACTION_SEND` -> `?open_video=<id>` | Supported via `?open_video=<id>` query parameter |
| Official YouTube disable / re-enable shortcut | **Manage Official YouTube** button -> `GrowPlayBridge.openYouTubeAppSettings()` (Option 2 default) | N/A (handled via router/DNS or browser redirect) |
| Channel blocklist (`POST /api/blocklist`) | Parent-unlocked **Block Channel** action per card | Parent-unlocked **Block Channel** action per card |
| Watch history, resume, daily Shorts cap, `/tv` Cast queue | Shared per `device_id` | Shared per `?device=<id>` or `localStorage` UUID |
| Daily screen-time & bedtime lock (`timezone`-aware) | Native timer + `device_screen_usage` sync | JS foreground timer + `device_screen_usage` sync |
| Keep screen awake during playback | `GrowPlayBridge.setPlaybackActive(...)` (`FLAG_KEEP_SCREEN_ON`) | `navigator.wakeLock.request("screen")` (HTTPS only) |
| Picture-in-Picture (PiP) | Native `16:9` PiP when not in Lock Task mode | `documentPictureInPicture.requestWindow()` on Chromium desktop; skipped on mobile browsers |
| Offline fallback & auto-retry | `WebViewClient.onReceivedError` + `ConnectivityManager.NetworkCallback` | `window` `offline` / `online` events + `#offline-banner` (optional service worker) |
| Parent unlock | `GrowPlayBridge.requestParentAuth()` (`BiometricPrompt`) | `PARENT_PIN` prompt (optional WebAuthn passkey) |
| Lock Task / kiosk pinning & APK update check | Supported natively (`startLockTask()`, `GET /api/apk/version`) | APK-only (desktop browsers use `requestFullscreen()`) |

## 7. Shared UI Layout, Branding, Gestures & Hidden Parent Trigger
- **Distinct visual identity:** Uses `#0b1120` background, `#1e293b` chips/surfaces, `#0d9488` teal active accent (`#2dd4bf` summary heading), and a custom sprout/star icon mark—distinct from YouTube's color combination and logo while keeping intuitive video-app ergonomics.
- **Mobile (`< 700px`):** Sticky `48px` header with compact Claude-gated search bar and **Cast** button, `#offline-banner` shown automatically when connectivity drops, sticky 16:9 player with `#translated-caption`, collapsible `<details id="ai-summary-card">` (`AI Summary` heading, `#ai-summary-text`, `#ai-summary-points`, `#ai-summary-question`), and collapsible read-only `<details id="comments-panel">` directly underneath; horizontal scrollable topic chips (`scrollbar-width: none`); single-column full-width `16:9` thumbnails with bottom-right duration pill (`rgba(0, 0, 0, 0.82)`) and resume progress bar; `36px` circular channel avatar beside a 2-line clamped title (translated into `target_lang`) and metadata subtitle; and a fixed `52px` bottom navigation bar (`Home`, `Shorts`, `History`).
- **Player gestures:** Double-tap left/right margin strips (`-10s` / `+10s` via `seekTo`) and vertical swipe up/down on the player header bar to request or exit landscape full-screen (`requestFullscreen()` / `document.exitFullscreen()`), handled by `WebChromeClient.onShowCustomView` and `onHideCustomView` in `MainActivity.kt`.
- **Desktop (`>= 700px`):** Switches `.feed` to `repeat(auto-fill, minmax(310px, 1fr))` with `12px` rounded thumbnail corners.
- **5-tap parent trigger, Block Channel & Manage Official YouTube shortcut:** Tapping `.brand` 5 times within `2000ms` invokes `GrowPlayBridge.requestParentAuth()` inside the APK (or falls back to the `PARENT_PIN` prompt in browsers). Inside parent mode, every card exposes a **Block Channel** action (`POST /api/blocklist`), and on Android (`window.GrowPlayBridge` present) a **Manage Official YouTube** button calls `GrowPlayBridge.openYouTubeAppSettings()` so disabling or re-enabling YouTube takes two taps under the same phone credentials.
- **Side-by-side preview:** Open `http://localhost:8000/?device=kid-a` on desktop and toggle Chrome DevTools device toolbar (`390x844`) to verify exact parity with the Android APK `WebView`.

## 8. API Endpoints
| Method & Path | Auth | Parameters / Body | Behavior |
| :--- | :--- | :--- | :--- |
| `GET /` | None | Optional query `device`, `open_video` | Serves the shared responsive HTML/CSS/JS player UI (with `GrowPlayBridge` feature detection, web fallbacks, search bar, Cast button, `#translated-caption`, `#ai-summary-card`, read-only `#comments-panel`, Shorts, History, and shared-link check) scoped to `device` |
| `GET /api/check-video` | None (Claude-gated) | Query `device`, `video_id` (11 chars) | Checks `blocked_channels` and `growplay.db` first (`0` API calls when approved), otherwise fetches `videos.list` (`1` unit, checks `status.embeddable`), scores via `run_skill("score_videos", ...)`, enforces `daily_shorts_limit` if `<= 60s`, and returns `{ "allowed", "video", "message" }` |
| `GET /tv` | None | Optional query `device` | Serves the companion TV / Cast receiver view that plays the video queued via `POST /api/cast` inside the approved queue |
| `POST /api/cast` | None | JSON `{ "device", "video_id", "position_sec" }` | Queues an approved video and resume timestamp for `/tv?device=<id>` |
| `GET /api/apk/version` | None | None | Returns `{ "version_code", "version_name", "apk_url" }` for parent-gated APK update checks |
| `GET /manifest.json` | None | None | Returns the PWA web app manifest (`name: "GrowPlay"`, `display: "standalone"`, theme `#0b1120`, custom icons) |
| `GET /api/themes` | None | Optional `device`, `enabled_only=true` | Lists themes, rubrics, and tags (filtered to themes assigned to `device` when passed) |
| `POST /api/themes` | `X-Parent-Pin` header | JSON `{ "name", "search_query", "rubric", "tags", "min_score", "enabled" }` | Adds a new theme and its tag set |
| `PATCH /api/themes/{theme_id}` | `X-Parent-Pin` header | Partial JSON of theme fields (including adding/removing `tags`) | Updates an existing theme's name, query, rubric, tags, threshold, or active state |
| `DELETE /api/themes/{theme_id}` | `X-Parent-Pin` header | Path `theme_id` | Deletes a theme (and optionally its queued videos) |
| `GET /api/blocklist` | `X-Parent-Pin` header | None | Lists globally blocked `channel_id` records |
| `POST /api/blocklist` | `X-Parent-Pin` header | JSON `{ "channel_id", "reason" }` | Adds a channel to `blocked_channels` and hides its videos across all devices |
| `DELETE /api/blocklist/{channel_id}` | `X-Parent-Pin` header | Path `channel_id` | Removes a channel from `blocked_channels` |
| `PUT /api/devices/{device_id}/themes` | `X-Parent-Pin` header | JSON `{ "theme_ids": [...], "child_age": 7, "target_lang": "ta", "timezone": "Asia/Kolkata", "daily_shorts_limit": 5, "daily_minutes_limit": 60, "bedtime_start": "20:30", "bedtime_end": "07:00", "label": "Phone 1" }` | Assigns or swaps the active theme list, age, target language, timezone, daily Shorts cap, daily screen-time cap, and bedtime schedule for a specific device |
| `GET /api/screen-time` | None | Query `device` | Returns today's `elapsed_minutes`, `daily_minutes_limit`, `timezone`, `bedtime_start`, `bedtime_end`, and `locked` status for APK or browser sync |
| `POST /api/screen-time` | None | JSON `{ "device", "delta_minutes": 1 }` | Increments `device_screen_usage.elapsed_minutes` for today (in `device.timezone`) and returns updated lock state |
| `GET /api/videos` | None | Query `device`, `theme_id` (default `"All"`), `tag` (default `"All"`) | Returns approved non-blocked videos (with translated titles when cached for `target_lang`, saved `position_sec`, avatar, duration, and view count) scoped to `device` |
| `GET /api/videos/{video_id}/captions` | None | Query `lang` (defaults to device `target_lang` or `"en"`) | Returns cached or freshly generated `{ "translated_title", "kid_summary", "key_points", "try_question", "cues": [{"start", "end", "text"}] }` via `run_skill("translate_and_summarize", ...)` |
| `GET /api/videos/{video_id}/comments` | None | Query `device`, `lang` (defaults to device `target_lang` or `"en"`) | Returns cached (`<= 7` days old), translated read-only comments (`[{"author", "text"}]`) vetted via `run_skill("moderate_comments", ...)` |
| `GET /api/history` | None | Query `device` | Lists previously watched approved videos for `device` ordered by `updated_at DESC` with saved `position_sec` |
| `POST /api/history` | None | JSON `{ "device", "video_id", "position_sec", "duration_sec" }` | Upserts resume timestamp and watch history for `(device, video_id)` |
| `GET /api/shorts` | None | Query `device` | Returns approved `<= 60s` Shorts for `device` plus `{ "watched_today", "daily_limit", "remaining", "locked" }` |
| `POST /api/shorts/watched` | None | JSON `{ "device", "video_id" }` | Increments `device_shorts_usage.watched_count` for today and returns updated remaining quota |
| `GET /api/search` | None (Claude-gated + daily cap) | Query `device`, `q` (max 80 chars) | Runs `run_skill("gate_search", ...)` across languages, checks cached rows first (`>= 4`), enforces per-device daily live-search cap (`10`/day), filters YouTube candidates via `run_skill("score_videos", ...)`, excludes `blocked_channels`, saves, and returns `{ "allowed", "videos", "message" }` |
| `POST /api/tune` | `X-Parent-Pin` header | JSON `{ "theme_id", "topic", "child_age", "mode" }` | Fetches YouTube candidates, drops `blocked_channels`, filters via `run_skill("score_videos", ...)`, enriches card metadata, and replaces or appends approved videos |

## 9. Android Client (`com.growplay.app`)
### 9.1 Incoming Link Filter (`AndroidManifest.xml`)
Use bare hostnames inside `android:host` (no `https://` prefix), plus an `ACTION_SEND` filter for plain-text links shared via the Android Share sheet:

```xml
<intent-filter>
    <action android:name="android.intent.action.VIEW" />
    <category android:name="android.intent.category.DEFAULT" />
    <category android:name="android.intent.category.BROWSABLE" />
    <data android:scheme="https" android:host="www.youtube.com" android:pathPrefix="/watch" />
    <data android:scheme="https" android:host="youtube.com" android:pathPrefix="/watch" />
    <data android:scheme="https" android:host="m.youtube.com" android:pathPrefix="/watch" />
    <data android:scheme="https" android:host="m.youtube.com" android:pathPrefix="/shorts/" />
    <data android:scheme="https" android:host="www.youtube.com" android:pathPrefix="/shorts/" />
    <data android:scheme="https" android:host="youtu.be" />
</intent-filter>

<intent-filter>
    <action android:name="android.intent.action.SEND" />
    <category android:name="android.intent.category.DEFAULT" />
    <data android:mimeType="text/plain" />
</intent-filter>
```

### 9.2 Native Controls, Guided YouTube Disable (Option 2 Default), Shared-Link Routing & Locked Mobile `WebView` (`MainActivity.kt`)
- **Device identity:** Set `private val deviceId = "kid-a"` per build, or generate and persist a UUID in `SharedPreferences("growplay", MODE_PRIVATE)` on first launch so one APK file can be installed on multiple phones and configured remotely.
- **Launch & shared-link URL:** Parse `intent` in both `onCreate` and `onNewIntent` using `extractVideoId(uri)` (validating `[A-Za-z0-9_-]{11}` from `v=`, `youtu.be/<ID>`, or `/shorts/<ID>`, plus URL extraction from `Intent.EXTRA_TEXT` on `ACTION_SEND`). Load `https://$serverHost/?device=$deviceId` normally, or `https://$serverHost/?device=$deviceId&open_video=$videoId` when a shared video link arrives.
- **Guided official YouTube disable / re-enable shortcut (Option 2 default):** Expose `@JavascriptInterface fun openYouTubeAppSettings()` on `GrowPlayBridge` (invoked on first-time setup or from the **Manage Official YouTube** button inside the parent-unlocked panel after `BiometricPrompt` / `PARENT_PIN` succeeds). It launches Android's App Info screen directly for `com.google.android.youtube` so the parent taps **Disable** or **Enable** in two taps without wiping the phone or using `adb`. Locking Settings / Play Store under the same phone screen-lock PIN keeps one credential across GrowPlay and YouTube visibility. *(Optional spare-phone note: only if setting up a factory-reset spare phone with no accounts added yet, `DevicePolicyManager.setApplicationHidden(...)` via a `DeviceAdminReceiver` provisioned over `adb` can toggle hiding in code.)*
- **Daily screen-time timer & bedtime lock:** Track foreground elapsed minutes in `SharedPreferences("growplay", MODE_PRIVATE)` keyed by today's date (`YYYY-MM-DD`) and sync with `POST /api/screen-time`. When elapsed minutes reach `daily_minutes_limit` or local wall-clock time falls inside `[bedtime_start, bedtime_end)` (default `20:30`–`07:00`), show a native `#0b1120` *"Time's up for today"* lock overlay until unlocked via `BiometricPrompt` or `PARENT_PIN`.
- **Lock Task / kiosk helper:** Expose `setKioskMode(enabled: Boolean)` on `GrowPlayBridge` calling `startLockTask()` / `stopLockTask()` (paired with Android App Pinning to block recents and notification-shade pulls).
- **Keep-screen-on during playback:** Expose `setPlaybackActive(active: Boolean)` on `GrowPlayBridge` toggling `window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)` vs. `window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)`.
- **Picture-in-Picture (PiP, Android 8.0+):** Declare `android:supportsPictureInPicture="true"` on `MainActivity` in `AndroidManifest.xml`, and in `onUserLeaveHint()` call `enterPictureInPictureMode(PictureInPictureParams.Builder().setAspectRatio(Rational(16, 9)).build())` only when `isPlaybackActive && !isKioskLocked`.
- **Offline fallback & auto-retry:** Override `WebViewClient.onReceivedError` (for main-frame requests) to display a dark slate offline card with a **Retry** button rather than `net::ERR_NAME_NOT_RESOLVED`, and register a `ConnectivityManager.NetworkCallback` (`onAvailable`) to reload `webView` automatically when internet returns.
- **Biometric / credential parent unlock:** Use AndroidX `BiometricPrompt` (`BIOMETRIC_STRONG or DEVICE_CREDENTIAL`) via `GrowPlayBridge.requestParentAuth()` to open the parent settings drawer (including **Manage Official YouTube** and **Block Channel**) without entering `PARENT_PIN` in plain sight.
- **In-app APK version check:** On launch, compare `BuildConfig.VERSION_CODE` with `GET /api/apk/version` and surface an update prompt only inside the parent-unlocked panel; back up your `.jks` signing keystore so future APK builds install in place without wiping `SharedPreferences`.
- **True landscape full-screen (`WebChromeClient`):** Override `onShowCustomView(view, callback)` to attach `view` to a full-screen `FrameLayout` on the window, hide system bars, and set `requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE`; override `onHideCustomView()` to remove `view`, restore portrait/user orientation, and invoke `customViewCallback?.onCustomViewHidden()`.
- **System Cast settings bridge:** Expose `@JavascriptInterface fun openCastSettings()` via `GrowPlayBridge` launching `Intent(Settings.ACTION_CAST_SETTINGS)` alongside `/tv?device=<id>`.
- **Original launcher icon & dark launch window:** Place custom GrowPlay icon assets under `app/src/main/res/mipmap-xxxhdpi/ic_launcher.png` (matching `/manifest.json`) and set a `#0b1120` window background in `AndroidManifest.xml` to eliminate white startup flashes.
- **Viewport & zoom lock:** `useWideViewPort = true`, `loadWithOverviewMode = false`, `setSupportZoom(false)`, `builtInZoomControls = false`, `displayZoomControls = false`, and `textZoom = 100` keep cards, chips, caption strip, AI Summary card, read-only comments, and bottom navigation at native phone scale.
- **Inline & full-screen video:** `javaScriptEnabled = true`, `domStorageEnabled = true`, `mediaPlaybackRequiresUserGesture = false`, and `userAgentString = userAgentString.replace("; wv", "")`.
- **Bare-hostname domain allowlist:** `shouldOverrideUrlLoading` filters top-level navigations only—permitting `https` requests when `uri.host` matches `serverHost`, `www.youtube-nocookie.com`, or `youtube-nocookie.com` and silently dropping taps to `youtube.com`, `youtu.be`, and `intent://`, while sub-resource media streams (`googlevideo.com`), thumbnails (`ytimg.com`), and the IFrame Player API script load inside the same `WebView` screen.

```kotlin
private val serverHost = "yourdomain.com"
private val deviceId = "kid-a" // Change per phone, e.g., "kid-a", "kid-b", or load UUID from SharedPreferences
private val allowedHosts = setOf(
    serverHost,
    "www.youtube-nocookie.com",
    "youtube-nocookie.com"
)

@JavascriptInterface
fun openYouTubeAppSettings() {
    runOnUiThread {
        val intent = Intent(
            Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
            Uri.parse("package:com.google.android.youtube")
        )
        startActivity(intent)
    }
}

private fun extractVideoId(raw: Uri?): String? {
    val uri = raw ?: return null
    uri.getQueryParameter("v")?.takeIf { it.matches(Regex("[A-Za-z0-9_-]{11}")) }?.let { return it }
    val segs = uri.pathSegments
    if (uri.host == "youtu.be" && segs.isNotEmpty()) {
        return segs[0].takeIf { it.matches(Regex("[A-Za-z0-9_-]{11}")) }
    }
    if (segs.size >= 2 && segs[0] == "shorts") {
        return segs[1].takeIf { it.matches(Regex("[A-Za-z0-9_-]{11}")) }
    }
    return null
}
```

### 9.3 Optional Hybrid Native Feed Alternative
- Render the feed, search box (`GET /api/search?device=<id>&q=<text>`), below-frame caption bar, collapsible AI Summary card, read-only moderated comments, daily-capped Shorts, History tab, and dynamic theme/tag chips natively in Kotlin (`LazyColumn` / `LazyRow` in Jetpack Compose or `RecyclerView`) using the endpoints in Section 8 and thumbnail URLs `https://i.ytimg.com/vi/<VIDEO_ID>/hqdefault.jpg`.
- Send theme additions, blocklist updates, device assignments (including `target_lang`, `timezone`, `daily_shorts_limit`, `daily_minutes_limit`, and bedtime window), and tune triggers from a native PIN / biometric dialog (`POST /api/themes`, `POST /api/blocklist`, `PUT /api/devices/{device_id}/themes`, `POST /api/tune` with `X-Parent-Pin`).
- Keep playback inside an embedded `youtube-nocookie.com` 16:9 frame (such as `android-youtube-player`) rather than extracting direct `googlevideo.com` stream URLs or blocking ads, staying compliant with YouTube's Terms of Service and Developer Policies.

## 10. Project Structure
```text
growplay/
├── app.py                      # FastAPI server, hmac PIN rate-limiter, prompt-cached run_skill() router, /api/check-video, /api/blocklist, device/theme CRUD, timezone-aware screen-time sync, search, captions, AI summary, comments, Shorts cap, history, /tv receiver, /api/apk/version, and shared UI
├── requirements.txt            # Python package pins
├── .env.example                # Template for ANTHROPIC_API_KEY, YOUTUBE_API_KEY, and PARENT_PIN
├── .env                        # Local environment variables (do not commit to git)
├── skills/
│   └── growplay-curator/
│       └── SKILL.md            # Versioned Claude skill rules for gate_search, score_videos, translate_and_summarize, and moderate_comments
├── growplay.db                 # SQLite database storing devices, blocked_channels, device_themes, device_screen_usage, device_search_usage, device_shorts_usage, watch_history, video_translations, video_comments_cache, themes, and videos
├── backups/                    # Nightly online SQLite backups
├── project-v17.md              # Final architecture & operations specification (Rev 17)
└── growplay-android/
    ├── settings.gradle
    ├── build.gradle
    ├── gradle.properties
    └── app/
        ├── build.gradle
        └── src/main/
            ├── AndroidManifest.xml
            ├── res/mipmap-xxxhdpi/ic_launcher.png
            └── java/com/growplay/app/MainActivity.kt
```

## 11. Environment Variables, Production Service & Backup Setup
Create a `.env` file from `.env.example`:

```env
ANTHROPIC_API_KEY=your_anthropic_api_key
YOUTUBE_API_KEY=your_youtube_data_api_v3_key
PARENT_PIN=change_this_pin
```

Install dependencies (`requirements.txt`: `fastapi`, `uvicorn`, `anthropic`, `google-api-python-client`, `youtube-transcript-api`, `pydantic`, `tzdata`) and launch the server behind an HTTPS reverse proxy (Caddy, Nginx + Let's Encrypt, or Cloudflare Tunnel) forwarding to `127.0.0.1:8000`:

```bash
pip install fastapi uvicorn anthropic google-api-python-client youtube-transcript-api pydantic tzdata
uvicorn app:app --host 127.0.0.1 --port 8000
```

Example `systemd` unit (`/etc/systemd/system/growplay.service`):

```ini
[Unit]
Description=GrowPlay FastAPI Server
After=network.target

[Service]
WorkingDirectory=/opt/growplay
EnvironmentFile=/opt/growplay/.env
ExecStart=/opt/growplay/.venv/bin/uvicorn app:app --host 127.0.0.1 --port 8000
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Nightly SQLite backup and daily feed refresh cron entries (`crontab -e`):

```cron
30 2 * * * mkdir -p /opt/growplay/backups && sqlite3 /opt/growplay/growplay.db ".backup /opt/growplay/backups/growplay-$(date +\%F).db"
0 6 * * * curl -sf -X POST http://127.0.0.1:8000/api/tune -H "Content-Type: application/json" -H "X-Parent-Pin: change_this_pin" -d '{"mode":"append","child_age":8}' > /dev/null
```

Assign different themes, ages, target languages, timezones, daily Shorts limits, and screen-time/bedtime windows to two installed phones:

```bash
curl -X PUT https://yourdomain.com/api/devices/kid-a/themes \
  -H "Content-Type: application/json" \
  -H "X-Parent-Pin: change_this_pin" \
  -d '{"label": "Phone A", "theme_ids": ["fractions", "origami"], "child_age": 7, "target_lang": "ta", "timezone": "Asia/Kolkata", "daily_shorts_limit": 4, "daily_minutes_limit": 45, "bedtime_start": "20:30", "bedtime_end": "07:00"}'

curl -X PUT https://yourdomain.com/api/devices/kid-b/themes \
  -H "Content-Type: application/json" \
  -H "X-Parent-Pin: change_this_pin" \
  -d '{"label": "Phone B", "theme_ids": ["growth-mindset", "hands-on-science"], "child_age": 10, "target_lang": "en", "timezone": "Asia/Kolkata", "daily_shorts_limit": 6, "daily_minutes_limit": 60, "bedtime_start": "21:00", "bedtime_end": "07:00"}'
```

## 12. YouTube Data API v3 Quota Reference
Default free daily buckets reset at midnight Pacific Time:
- `search.list`: 1 call per request (dedicated 100-call daily bucket; guarded by cache-first lookup and `10` live calls/device/day cap).
- `videos.list` / `channels.list` / `commentThreads.list`: 1 unit per call (shared 10,000-unit daily bucket; single shared links vetted via `/api/check-video` use `videos.list` only and moderated comments are cached in `video_comments_cache` for `7` days).
- `videos.update` / `thumbnails.set` / `playlistItems.insert` / `captions.list`: 50 units per call (shared 10,000-unit daily bucket).
- `captions.download`: 200 units per call (shared 10,000-unit daily bucket; for captions on videos you own).
- `captions.insert`: 400 units per call (shared 10,000-unit daily bucket).

## 13. Mobile, Desktop & Network Lockdown Checklist
### Android Device Setup (Option 2 Default — ~30 Seconds, No Reset)
1. Serve `app.py` over HTTPS (`usesCleartextTraffic="false"` in production), back up your `.jks` signing keystore, and build/install `com.growplay.app` using the same signing key for in-place updates.
2. Unlock GrowPlay's parent panel (5 taps on `.brand` -> phone fingerprint/screen-lock PIN via `BiometricPrompt`), tap **Manage Official YouTube** (`openYouTubeAppSettings()`), tap **Disable**, and turn off **Open supported links** for the YouTube app. Lock Settings / Play Store under the same phone PIN via Digital Wellbeing or Family Link.
3. On Android 12+, open **Settings -> Apps -> GrowPlay -> Open by default -> Add link** and enable `youtube.com`, `www.youtube.com`, `m.youtube.com`, and `youtu.be` so shared links route into `com.growplay.app`.
4. Place the **GrowPlay** icon in the exact home-screen dock slot previously occupied by YouTube, then enable **App pinning** (or **Pin windows** on Samsung) with **Ask for PIN before unpinning** (or toggle `startLockTask()` from the parent panel) before handing over the phone.

### Desktop Website Setup
- Bookmark your GrowPlay server URL (optionally with `?device=<id>`) or use a browser redirect rule sending `youtube.com` to your server URL.

### Network Setup (Router / Pi-hole / DNS Filter)
- **Block direct YouTube app domains** on the child's device profile: `youtube.com`, `m.youtube.com`, `youtu.be`, `youtubei.googleapis.com`, and `youtube.googleapis.com`.
- **Keep embed and media delivery domains open** so GrowPlay continues streaming: `youtube-nocookie.com`, `googlevideo.com`, and `ytimg.com`.
- **Do not block** shared Google infrastructure (`google.com`, `googleapis.com`, `gstatic.com`).
