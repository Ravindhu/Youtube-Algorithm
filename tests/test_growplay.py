"""Tests for the GrowPlay server.

YouTube, Claude and transcript calls are replaced with fakes, so these tests
run offline and never spend quota or tokens.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import app as m

PIN = "1234"
DEV = "kid-a"


class FakeWorld:
    def __init__(self) -> None:
        self.videos: dict[str, dict] = {}
        self.search_results: list[str] = []
        self.gate: dict = {"allowed": True, "safe_query": "Title", "theme_id": "growth-mindset"}
        self.search_calls = 0
        self.skill_calls: list[str] = []
        self.comment_calls = 0

    def meta(self, ids):
        return [dict(self.videos[i]) for i in ids if i in self.videos]

    def search(self, query, max_results=12):
        self.search_calls += 1
        return list(self.search_results)

    def run_skill(self, mode, payload, max_tokens=1000):
        self.skill_calls.append(mode)
        if mode == "gate_search":
            return self.gate
        if mode == "score_videos":
            theme = payload["themes"][0]
            return [
                {"videoId": c["videoId"], "theme_id": theme["theme_id"], "tag": "Effort", "score": 9}
                for c in payload["candidates"]
            ]
        if mode == "translate_and_summarize":
            cues = [{"start": 0, "end": 2, "text": "hello"}] if payload["cues"] else []
            return {
                "translated_title": "Translated title",
                "kid_summary": "A short summary.",
                "key_points": ["one", "two", "three"],
                "try_question": "Try it?",
                "cues": cues,
            }
        if mode == "moderate_comments":
            self.comment_calls += 1
            return [{"author": "Kid", "text": "Great video!"}]
        return None

    def transcript(self, video_id, languages):
        return []

    def comments(self, video_id):
        return [{"author": "Kid", "text": "Great video!"}]


def make_video(vid, duration_sec=300, embeddable=True, channel="UCchan1"):
    return {
        "video_id": vid,
        "title": f"Title {vid}",
        "description": "A lesson.",
        "channel": "Museum Channel",
        "channel_id": channel,
        "channel_avatar_url": "https://example.com/a.jpg",
        "thumbnail_url": "https://example.com/t.jpg",
        "duration": m.format_duration(duration_sec),
        "duration_sec": duration_sec,
        "view_count": 1234,
        "embeddable": embeddable,
    }


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(m, "PARENT_PIN", PIN)
    monkeypatch.setattr(m, "YOUTUBE_API_KEY", "test-key")
    m._pin_failures.clear()
    fake = FakeWorld()
    monkeypatch.setattr(m, "run_skill", fake.run_skill)
    monkeypatch.setattr(m, "yt_search_ids", fake.search)
    monkeypatch.setattr(m, "fetch_video_meta", fake.meta)
    monkeypatch.setattr(m, "fetch_transcript", fake.transcript)
    monkeypatch.setattr(m, "fetch_comments", fake.comments)
    return fake


@pytest.fixture
def client(world):
    with TestClient(m.app) as c:
        yield c


def pin_headers(pin=PIN):
    return {"X-Parent-Pin": pin}


def approve(client, world, vid, **kwargs):
    world.videos[vid] = make_video(vid, **kwargs)
    resp = client.get("/api/check-video", params={"device": DEV, "video_id": vid})
    assert resp.status_code == 200
    return resp.json()


# --- helpers -----------------------------------------------------------------

def test_iso_duration_and_format():
    assert m.parse_iso_duration("PT1H2M3S") == 3723
    assert m.parse_iso_duration("PT45S") == 45
    assert m.parse_iso_duration("P1DT1M") == 86460
    assert m.parse_iso_duration("") == 0
    assert m.format_duration(3723) == "1:02:03"
    assert m.format_duration(75) == "1:15"


def test_bedtime_window_crosses_midnight():
    assert m.in_bedtime("21:00", "20:30", "07:00") is True
    assert m.in_bedtime("06:59", "20:30", "07:00") is True
    assert m.in_bedtime("12:00", "20:30", "07:00") is False
    assert m.in_bedtime("12:00", "09:00", "10:00") is False
    assert m.in_bedtime("09:30", "09:00", "10:00") is True
    assert m.in_bedtime("09:30", "00:00", "00:00") is False


def test_score_candidates_validates_model_output(monkeypatch):
    theme = {"id": "t", "name": "T", "rubric": "r", "tags": ["A", "B"], "min_score": 8}
    candidates = [
        {"video_id": "aaaaaaaaaaa", "title": "x", "channel": "c", "duration_sec": 40, "description": ""},
        {"video_id": "bbbbbbbbbbb", "title": "y", "channel": "c", "duration_sec": 600, "description": ""},
        {"video_id": "ccccccccccc", "title": "z", "channel": "c", "duration_sec": 600, "description": ""},
    ]
    reply = [
        {"videoId": "aaaaaaaaaaa", "tag": "A", "score": 15},          # clamped to 10, short
        {"videoId": "zzzzzzzzzzz", "tag": "A", "score": 10},          # not a candidate
        {"videoId": "bbbbbbbbbbb", "tag": "B", "score": "abc"},       # unparseable
        {"videoId": "ccccccccccc", "tag": "B", "score": 3},           # below min_score
        {"videoId": "aaaaaaaaaaa", "tag": "B", "score": 9},           # duplicate
    ]
    monkeypatch.setattr(m, "run_skill", lambda mode, payload, max_tokens=1000: reply)
    scored = m.score_candidates([theme], candidates, 8)
    assert set(scored) == {"aaaaaaaaaaa"}
    assert scored["aaaaaaaaaaa"]["score"] == 10
    assert scored["aaaaaaaaaaa"]["is_short"] is True
    assert scored["aaaaaaaaaaa"]["tag"] == "A"


def test_score_candidates_handles_bad_model_output(monkeypatch):
    theme = {"id": "t", "name": "T", "rubric": "r", "tags": [], "min_score": 8}
    cand = [{"video_id": "aaaaaaaaaaa", "title": "x", "channel": "c", "duration_sec": 600, "description": ""}]
    monkeypatch.setattr(m, "run_skill", lambda mode, payload, max_tokens=1000: {"not": "a list"})
    assert m.score_candidates([theme], cand, 8) == {}


# --- parent PIN ----------------------------------------------------------------

def test_parent_pin_rejects_then_locks_out(client):
    body = {"name": "Maths", "search_query": "maths for kids", "rubric": "Clear maths lessons."}
    for _ in range(m.PIN_MAX_FAILS):
        assert client.post("/api/themes", json=body, headers=pin_headers("0000")).status_code == 401
    # Even the right PIN is refused during the lockout window.
    assert client.post("/api/themes", json=body, headers=pin_headers(PIN)).status_code == 429


def test_parent_routes_require_pin(client):
    assert client.get("/api/blocklist").status_code == 401
    assert client.get("/api/blocklist", headers=pin_headers()).status_code == 200


def test_pin_disabled_when_server_has_no_pin(client, monkeypatch):
    monkeypatch.setattr(m, "PARENT_PIN", "")
    assert client.get("/api/blocklist", headers=pin_headers("")).status_code == 401


# --- themes and devices ------------------------------------------------------

def test_theme_crud_and_device_assignment(client):
    created = client.post(
        "/api/themes",
        json={"name": "Math Foundations", "search_query": "maths for kids", "rubric": "Clear maths.",
              "tags": ["Counting", "Fractions"], "min_score": 7},
        headers=pin_headers(),
    )
    assert created.status_code == 201
    theme_id = created.json()["id"]
    assert theme_id == "math-foundations"

    patched = client.patch(f"/api/themes/{theme_id}", json={"tags": ["Counting"]}, headers=pin_headers())
    assert patched.json()["tags"] == ["Counting"]
    assert patched.json()["min_score"] == 7

    put = client.put(
        f"/api/devices/{DEV}",
        json={"label": "Phone A", "theme_ids": ["growth-mindset", theme_id], "child_age": 7,
              "target_lang": "ta", "daily_shorts_limit": 4, "daily_minutes_limit": 45,
              "bedtime_start": "00:00", "bedtime_end": "00:00"},
        headers=pin_headers(),
    )
    assert put.status_code == 200
    assert put.json()["target_lang"] == "ta"

    themes = client.get("/api/themes", params={"device": DEV}).json()["themes"]
    assert {t["id"] for t in themes} == {"growth-mindset", theme_id}

    assert client.delete(f"/api/themes/{theme_id}", headers=pin_headers()).status_code == 200
    assert client.delete(f"/api/themes/{theme_id}", headers=pin_headers()).status_code == 404


def test_device_rejects_unknown_theme_and_timezone(client):
    bad_theme = client.put(f"/api/devices/{DEV}", json={"theme_ids": ["nope"]}, headers=pin_headers())
    assert bad_theme.status_code == 400
    bad_tz = client.put(f"/api/devices/{DEV}", json={"timezone": "Mars/Olympus"}, headers=pin_headers())
    assert bad_tz.status_code == 422


# --- check-video, blocklist, feed ---------------------------------------------

def test_check_video_approves_then_serves_from_cache(client, world):
    result = approve(client, world, "abcdefghijk")
    assert result["allowed"] is True
    assert result["video"]["video_id"] == "abcdefghijk"

    # Second check must not call YouTube again (video removed from the fake to prove it).
    del world.videos["abcdefghijk"]
    again = client.get("/api/check-video", params={"device": DEV, "video_id": "abcdefghijk"}).json()
    assert again["allowed"] is True


def test_check_video_rejects_non_embeddable(client, world):
    result = approve(client, world, "bbbbbbbbbbb", embeddable=False)
    assert result["allowed"] is False
    assert "doesn't match your learning themes" in result["message"]


def test_blocked_channel_hides_videos_everywhere(client, world):
    approve(client, world, "ccccccccccc", channel="UCbad")
    assert len(client.get("/api/videos", params={"device": DEV}).json()["videos"]) == 1

    resp = client.post("/api/blocklist", json={"channel_id": "UCbad", "reason": "noisy"}, headers=pin_headers())
    assert resp.status_code == 201
    assert resp.json()["videos_hidden"] == 1
    assert client.get("/api/videos", params={"device": DEV}).json()["videos"] == []

    rejected = client.get("/api/check-video", params={"device": DEV, "video_id": "ccccccccccc"}).json()
    assert rejected["allowed"] is False


def test_theme_filter_on_feed(client, world):
    approve(client, world, "ddddddddddd")
    all_videos = client.get("/api/videos", params={"device": DEV, "theme_id": "All"}).json()["videos"]
    assert len(all_videos) == 1
    none = client.get("/api/videos", params={"device": DEV, "theme_id": "missing-theme"}).json()["videos"]
    assert none == []


# --- search -------------------------------------------------------------------

def test_search_gate_rejects_off_topic_without_youtube_call(client, world):
    world.gate = {"allowed": False}
    resp = client.get("/api/search", params={"device": DEV, "q": "prank videos"}).json()
    assert resp["allowed"] is False
    assert resp["message"].startswith("Let's search")
    assert world.search_calls == 0


def test_search_serves_local_cache_before_live_search(client, world):
    for vid in ["aaaaaaaaaa1", "aaaaaaaaaa2", "aaaaaaaaaa3", "aaaaaaaaaa4"]:
        approve(client, world, vid)
    resp = client.get("/api/search", params={"device": DEV, "q": "title"}).json()
    assert resp["allowed"] is True
    assert len(resp["videos"]) == 4
    assert world.search_calls == 0


def test_search_live_path_scores_and_saves(client, world):
    world.gate = {"allowed": True, "safe_query": "Robots", "theme_id": "growth-mindset"}
    world.search_results = ["eeeeeeeeeee"]
    world.videos["eeeeeeeeeee"] = make_video("eeeeeeeeeee")
    resp = client.get("/api/search", params={"device": DEV, "q": "robots"}).json()
    assert resp["allowed"] is True
    assert [v["video_id"] for v in resp["videos"]] == ["eeeeeeeeeee"]
    assert world.search_calls == 1


# --- shorts, screen time -------------------------------------------------------

def test_shorts_daily_cap(client, world):
    client.put(f"/api/devices/{DEV}", json={"theme_ids": ["growth-mindset"], "daily_shorts_limit": 1,
                                            "bedtime_start": "00:00", "bedtime_end": "00:00"},
               headers=pin_headers())
    approve(client, world, "sssssssssss", duration_sec=40)

    shorts = client.get("/api/shorts", params={"device": DEV}).json()
    assert shorts["locked"] is False
    assert shorts["remaining"] == 1
    assert [v["video_id"] for v in shorts["videos"]] == ["sssssssssss"]

    watched = client.post("/api/shorts/watched", json={"device": DEV, "video_id": "sssssssssss"}).json()
    assert watched["remaining"] == 0

    locked = client.get("/api/shorts", params={"device": DEV}).json()
    assert locked["locked"] is True
    assert locked["videos"] == []


def test_full_lessons_are_not_listed_as_shorts(client, world):
    approve(client, world, "lllllllllll", duration_sec=600)
    shorts = client.get("/api/shorts", params={"device": DEV}).json()
    assert shorts["videos"] == []


def test_screen_time_limit_locks_device(client):
    client.put(f"/api/devices/{DEV}", json={"theme_ids": ["growth-mindset"], "daily_minutes_limit": 2,
                                            "bedtime_start": "00:00", "bedtime_end": "00:00"},
               headers=pin_headers())
    first = client.post("/api/screen-time", json={"device": DEV, "delta_minutes": 1}).json()
    assert first["locked"] is False
    second = client.post("/api/screen-time", json={"device": DEV, "delta_minutes": 1}).json()
    assert second["locked"] is True
    assert second["reason"] == "time_limit"


# --- captions, comments, history, cast ----------------------------------------

def test_captions_generated_once_then_cached(client, world):
    approve(client, world, "ggggggggggg")
    first = client.get("/api/videos/ggggggggggg/captions", params={"device": DEV}).json()
    assert first["translated_title"] == "Translated title"
    assert first["cues"] == []
    calls_after_first = world.skill_calls.count("translate_and_summarize")

    second = client.get("/api/videos/ggggggggggg/captions", params={"device": DEV}).json()
    assert second == first
    assert world.skill_calls.count("translate_and_summarize") == calls_after_first


def test_captions_refuse_unapproved_video(client):
    resp = client.get("/api/videos/hhhhhhhhhhh/captions", params={"device": DEV})
    assert resp.status_code == 404


def test_comments_are_moderated_and_cached(client, world):
    approve(client, world, "iiiiiiiiiii")
    first = client.get("/api/videos/iiiiiiiiiii/comments", params={"device": DEV}).json()
    assert first["comments"] == [{"author": "Kid", "text": "Great video!"}]
    second = client.get("/api/videos/iiiiiiiiiii/comments", params={"device": DEV}).json()
    assert second["cached"] is True
    assert world.comment_calls == 1


def test_history_resume_and_cast(client, world):
    approve(client, world, "jjjjjjjjjjj")
    saved = client.post("/api/history", json={"device": DEV, "video_id": "jjjjjjjjjjj",
                                              "position_sec": 42.5, "duration_sec": 300}).json()
    assert saved["saved"] is True
    history = client.get("/api/history", params={"device": DEV}).json()["videos"]
    assert history[0]["resume_position_sec"] == 42.5

    assert client.get("/api/cast", params={"device": DEV}).json()["video_id"] is None
    cast = client.post("/api/cast", json={"device": DEV, "video_id": "jjjjjjjjjjj", "position_sec": 42})
    assert cast.status_code == 200
    assert client.get("/api/cast", params={"device": DEV}).json()["video_id"] == "jjjjjjjjjjj"


def test_history_refuses_unapproved_video(client):
    resp = client.post("/api/history", json={"device": DEV, "video_id": "kkkkkkkkkkk",
                                             "position_sec": 1, "duration_sec": 10})
    assert resp.status_code == 404


def test_invalid_device_and_video_ids_are_rejected(client):
    assert client.get("/api/videos", params={"device": "../etc"}).status_code == 400
    assert client.get("/api/check-video", params={"device": DEV, "video_id": "short"}).status_code == 400


# --- tune and pages -----------------------------------------------------------

def test_tune_appends_scored_videos(client, world):
    world.search_results = ["mmmmmmmmmmm"]
    world.videos["mmmmmmmmmmm"] = make_video("mmmmmmmmmmm")
    resp = client.post("/api/tune", json={"child_age": 8, "mode": "append"}, headers=pin_headers())
    assert resp.status_code == 200
    assert resp.json()["added"] == {"growth-mindset": 1}
    assert len(client.get("/api/videos", params={"device": DEV}).json()["videos"]) == 1


def test_static_pages_and_apk_version(client):
    assert client.get("/").status_code == 200
    assert "GrowPlay" in client.get("/tv").text
    assert client.get("/manifest.json").json()["name"] == "GrowPlay"
    assert client.get("/api/apk/version").json()["version_code"] == m.APK_VERSION_CODE


# --- cross-device curation cache reuse ---------------------------------------

def test_tune_reuses_recent_curation_without_api_calls(client, world):
    world.search_results = ["nnnnnnnnnnn"]
    world.videos["nnnnnnnnnnn"] = make_video("nnnnnnnnnnn")

    first = client.post("/api/tune", json={"child_age": 8, "mode": "append"}, headers=pin_headers()).json()
    assert first["reused"] == []
    assert world.search_calls == 1
    scores_after_first = world.skill_calls.count("score_videos")

    # A second tune with the same theme, age and query (e.g. the daily cron or another phone).
    second = client.post("/api/tune", json={"child_age": 8, "mode": "append"}, headers=pin_headers()).json()
    assert second["reused"] == ["growth-mindset"]
    assert second["added"] == {"growth-mindset": 1}
    assert world.search_calls == 1                                  # no search.list spent
    assert world.skill_calls.count("score_videos") == scores_after_first  # no Claude spent

    # Different child age is a different curation: it must not reuse.
    other_age = client.post("/api/tune", json={"child_age": 11, "mode": "append"}, headers=pin_headers()).json()
    assert other_age["reused"] == []
    assert world.search_calls == 2


def test_tune_cache_invalidates_when_rubric_changes(client, world):
    world.search_results = ["ooooooooooo"]
    world.videos["ooooooooooo"] = make_video("ooooooooooo")
    client.post("/api/tune", json={"child_age": 8}, headers=pin_headers())
    client.patch("/api/themes/growth-mindset", json={"rubric": "A new, stricter rubric."}, headers=pin_headers())
    again = client.post("/api/tune", json={"child_age": 8}, headers=pin_headers()).json()
    assert again["reused"] == []
    assert world.search_calls == 2


def test_tune_cache_drops_channels_blocked_since_caching(client, world):
    world.search_results = ["ppppppppppp"]
    world.videos["ppppppppppp"] = make_video("ppppppppppp", channel="UClater")
    client.post("/api/tune", json={"child_age": 8}, headers=pin_headers())
    assert client.post("/api/blocklist", json={"channel_id": "UClater"}, headers=pin_headers()).status_code == 201
    again = client.post("/api/tune", json={"child_age": 8}, headers=pin_headers()).json()
    assert again["added"] == {"growth-mindset": 0}


def test_unblocking_restores_lessons(client, world):
    approve(client, world, "qqqqqqqqqqq", channel="UCback")
    client.post("/api/blocklist", json={"channel_id": "UCback"}, headers=pin_headers())
    assert client.get("/api/videos", params={"device": DEV}).json()["videos"] == []
    client.delete("/api/blocklist/UCback", headers=pin_headers())
    assert len(client.get("/api/videos", params={"device": DEV}).json()["videos"]) == 1


# --- Parent dashboard: day controls, removals, aggregate -------------------

def test_bonus_minutes_extend_limit_and_lock_overrides(client):
    client.put(f"/api/devices/{DEV}", json={"theme_ids": ["growth-mindset"], "daily_minutes_limit": 2,
                                            "bedtime_start": "00:00", "bedtime_end": "00:00"},
               headers=pin_headers())
    client.post(f"/api/screen-time", json={"device": DEV, "delta_minutes": 2})
    assert client.get("/api/screen-time", params={"device": DEV}).json()["reason"] == "time_limit"

    r = client.post(f"/api/devices/{DEV}/today", json={"add_minutes": 15}, headers=pin_headers()).json()
    assert r["screen"]["daily_minutes_limit"] == 17
    assert r["screen"]["base_minutes_limit"] == 2
    assert r["screen"]["bonus_minutes"] == 15
    assert r["screen"]["locked"] is False

    locked = client.post(f"/api/devices/{DEV}/today", json={"lock": True}, headers=pin_headers()).json()
    assert locked["screen"]["parent_lock"] is True
    assert locked["screen"]["reason"] == "parent_lock"

    client.post(f"/api/devices/{DEV}/today", json={"lock": False}, headers=pin_headers())
    assert client.get("/api/screen-time", params={"device": DEV}).json()["locked"] is False


def test_today_adjustments_require_pin(client):
    assert client.post(f"/api/devices/{DEV}/today", json={"add_minutes": 5}).status_code == 401
    assert client.post(f"/api/devices/{DEV}/reset-today").status_code == 401


def test_bonus_shorts_raise_the_cap(client, world):
    client.put(f"/api/devices/{DEV}", json={"theme_ids": ["growth-mindset"], "daily_shorts_limit": 0,
                                            "bedtime_start": "00:00", "bedtime_end": "00:00"},
               headers=pin_headers())
    assert client.get("/api/shorts", params={"device": DEV}).json()["locked"] is True
    r = client.post(f"/api/devices/{DEV}/today", json={"add_shorts": 2}, headers=pin_headers()).json()
    assert r["shorts"]["daily_limit"] == 2
    assert r["shorts"]["remaining"] == 2


def test_reset_today_clears_usage_and_adjustments(client):
    client.put(f"/api/devices/{DEV}", json={"theme_ids": ["growth-mindset"], "daily_minutes_limit": 1,
                                            "bedtime_start": "00:00", "bedtime_end": "00:00"},
               headers=pin_headers())
    client.post("/api/screen-time", json={"device": DEV, "delta_minutes": 5})
    client.post(f"/api/devices/{DEV}/today", json={"add_minutes": 10, "lock": True}, headers=pin_headers())

    r = client.post(f"/api/devices/{DEV}/reset-today", headers=pin_headers()).json()
    assert r["screen"]["elapsed_minutes"] == 0
    assert r["screen"]["bonus_minutes"] == 0
    assert r["screen"]["parent_lock"] is False
    assert r["screen"]["locked"] is False


def test_remove_lesson_then_404(client, world):
    approve(client, world, "rrrrrrrrrrr", duration_sec=600)
    assert client.delete("/api/videos/rrrrrrrrrrr").status_code == 401
    assert client.delete("/api/videos/rrrrrrrrrrr", headers=pin_headers()).status_code == 200
    assert client.get("/api/videos", params={"device": DEV}).json()["videos"] == []
    assert client.delete("/api/videos/rrrrrrrrrrr", headers=pin_headers()).status_code == 404


def test_clear_history_and_cast(client, world):
    approve(client, world, "hhhhhhhhhhh", duration_sec=600)
    client.post("/api/history", json={"device": DEV, "video_id": "hhhhhhhhhhh", "position_sec": 30, "duration_sec": 600})
    client.post("/api/cast", json={"device": DEV, "video_id": "hhhhhhhhhhh"})
    assert len(client.get("/api/history", params={"device": DEV}).json()["videos"]) == 1

    assert client.delete(f"/api/history/{DEV}").status_code == 401
    assert client.delete(f"/api/history/{DEV}", headers=pin_headers()).status_code == 200
    assert client.get("/api/history", params={"device": DEV}).json()["videos"] == []

    assert client.delete(f"/api/cast/{DEV}", headers=pin_headers()).status_code == 200
    assert client.get("/api/cast", params={"device": DEV}).json()["video_id"] is None


def test_device_list_requires_pin_and_lists_devices(client):
    assert client.get("/api/devices").status_code == 401
    client.get("/api/devices/kid-listed")  # auto-creates a device
    ids = [d["device_id"] for d in client.get("/api/devices", headers=pin_headers()).json()["devices"]]
    assert "kid-listed" in ids


def test_parent_dashboard_requires_pin_and_aggregates(client, world):
    approve(client, world, "dddddddddd1", duration_sec=600)
    assert client.get("/api/parent/dashboard", params={"device": DEV}).status_code == 401
    d = client.get("/api/parent/dashboard", params={"device": DEV}, headers=pin_headers()).json()
    for key in ("device", "themes", "lessons", "history", "blocked", "cast", "devices", "tags", "today"):
        assert key in d
    assert d["device"]["device_id"] == DEV
    assert any(v["video_id"] == "dddddddddd1" for v in d["lessons"])
    assert {"screen", "shorts", "bonus"} <= set(d["today"])


# --- Audit regressions -------------------------------------------------------

@pytest.mark.parametrize("body", [{"name": None}, {"min_score": None}, {"tags": None}, {"enabled": None}])
def test_theme_patch_rejects_null_fields(client, body):
    r = client.patch("/api/themes/growth-mindset", json=body, headers=pin_headers())
    assert r.status_code == 422
    # The theme and the feed are still intact afterwards.
    assert client.get("/api/themes").status_code == 200
    assert client.get("/api/videos", params={"device": DEV}).status_code == 200


def test_theme_tags_are_trimmed_and_deduplicated(client):
    r = client.post("/api/themes", json={"name": "Tagged", "search_query": "tagged words",
                                         "rubric": "rubric text", "tags": [" Effort ", "", " ", "Effort", "Grit"]},
                    headers=pin_headers())
    assert r.status_code == 201
    assert r.json()["tags"] == ["Effort", "Grit"]
    r = client.patch(f"/api/themes/{r.json()['id']}", json={"tags": ["  ", "Kind "]}, headers=pin_headers())
    assert r.json()["tags"] == ["Kind"]


def test_duplicate_theme_name_is_rejected(client):
    body = {"name": "Dup Test", "search_query": "dup words", "rubric": "rubric text here"}
    assert client.post("/api/themes", json=body, headers=pin_headers()).status_code == 201
    r = client.post("/api/themes", json={**body, "name": "dup test"}, headers=pin_headers())
    assert r.status_code == 409


# --- Phone label on first launch ----------------------------------------------

def test_new_device_takes_phone_label_on_first_visit(client):
    r = client.get("/api/devices/phone-new-1", params={"label": "Pixel 7a"})
    assert r.status_code == 200
    assert r.json()["label"] == "Pixel 7a"


def test_phone_label_is_url_decoded(client):
    # The Android app sends URL-encoded text; "+" is a space in a query string.
    r = client.get("/api/devices/phone-new-2?label=Google+Pixel+7a")
    assert r.json()["label"] == "Google Pixel 7a"


def test_later_visits_do_not_overwrite_the_label(client):
    client.get("/api/devices/phone-new-3", params={"label": "Pixel 7a"})
    assert client.get("/api/devices/phone-new-3", params={"label": "Galaxy S24"}).json()["label"] == "Pixel 7a"
    assert client.get("/api/devices/phone-new-3").json()["label"] == "Pixel 7a"


def test_parent_rename_survives_later_launches(client):
    client.get("/api/devices/phone-new-4", params={"label": "Pixel 7a"})
    client.put("/api/devices/phone-new-4", json={"label": "Asha's phone", "theme_ids": ["growth-mindset"]},
               headers=pin_headers())
    assert client.get("/api/devices/phone-new-4", params={"label": "Pixel 7a"}).json()["label"] == "Asha's phone"
    assert client.get("/api/screen-time", params={"device": "phone-new-4", "label": "Pixel 7a"}).status_code == 200
    assert client.get("/api/devices/phone-new-4").json()["label"] == "Asha's phone"


def test_screen_time_first_call_can_create_the_labelled_device(client):
    # The Android app's startup screen-time call may run before the page creates the device.
    client.get("/api/screen-time", params={"device": "phone-new-5", "label": "Pixel 6"})
    assert client.get("/api/devices/phone-new-5").json()["label"] == "Pixel 6"


def test_missing_or_blank_label_falls_back_to_device_id(client):
    assert client.get("/api/devices/phone-new-6").json()["label"] == "phone-new-6"
    assert client.get("/api/devices/phone-new-7", params={"label": "   "}).json()["label"] == "phone-new-7"


def test_label_is_cleaned_and_shortened(client):
    raw = "Pixel\t7a\n" + "x" * 200
    label = client.get("/api/devices/phone-new-8", params={"label": raw}).json()["label"]
    assert "\n" not in label and "\t" not in label
    assert label.startswith("Pixel 7a x")
    assert len(label) <= 60
