"""The live watcher: the chat-jump trigger, the daily caps and starting the
scheduled Shorts. Run: python -m pytest tests (no network)."""
import os
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "engine"))
sys.path.insert(0, HERE)

import live  # noqa: E402
import slots  # noqa: E402
import watcher  # noqa: E402

CFG = {"post_timezone": "America/New_York", "post_times": ["15:00", "16:00"],
       "streamers": [{"name": "Kai Cenat", "login": "kaicenat"}, {"name": "CaseOh", "login": "caseoh_"}]}
LCFG = dict(watcher.DEFAULTS)


def chat(quiet_per_s, burst_per_s, burst_text="LMAOOO", viewers=30000):
    """400 s of normal chat, 15 s of a burst, then normal again. Returns the moments."""
    trig, msgs, found = live.RateTrigger(), [], []
    for s in range(500):
        burst = 400 <= s < 415
        for i in range(burst_per_s if burst else quiet_per_s):
            # a little reaction chat all the time, so the normal isn't zero
            text = burst_text if burst and i % 2 else "what game is this"
            msgs.append((1000 + s + i / 100, text))
        msgs = [m for m in msgs if m[0] > 1000 + s - 320]
        hit = trig.update(msgs, 1000 + s + 0.99, viewers)
        if hit:
            found.append(hit)
    return found


def test_a_jump_above_normal_fires_on_a_big_stream():
    # 4 messages a second at 30,000 viewers is 8 a minute per 1,000: far under the old limit of 100
    hits = chat(4, 30)
    assert len(hits) == 1 and not hits[0].get("skipped")


def test_no_jump_no_signal():
    assert chat(4, 8) == []


def test_fast_chat_without_reactions_is_skipped():
    hits = chat(4, 30, burst_text="hello there")
    assert hits and hits[0].get("skipped")


def post(source, at):
    return {"streamer": "CaseOh", "video_id": "x" + at, "source": source, "at": at, "day": at[:10]}


def test_live_caps():
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    none = {"posted": []}
    two = {"posted": [post("live", now), post("live", now)]}
    assert watcher.live_blocked(LCFG, none, CFG, [], "kaicenat") is None
    assert "used up" in watcher.live_blocked(LCFG, two, CFG, [], "kaicenat")
    # one posted and one still being made is also the limit
    one = {"posted": [post("live", now)]}
    assert "used up" in watcher.live_blocked(LCFG, one, CFG, [("caseoh_", 60, False)], "kaicenat")
    assert "already started" in watcher.live_blocked(LCFG, none, CFG, [("caseoh_", 9000, True)] * 6, "kaicenat")
    assert "being made" in watcher.live_blocked(LCFG, none, CFG, [("kaicenat", 60, True)], "kaicenat")
    assert slots.live_today({"posted": [post("clip", now)]}, CFG) == 0


def test_watcher_starts_the_slot(monkeypatch):
    sent, runs = [], []

    def gh(method, path, **kw):
        if method == "POST":
            sent.append(kw["json"])
            return {}
        return {"workflow_runs": runs}

    monkeypatch.setattr(watcher, "gh", gh)
    monkeypatch.setattr(watcher, "fresh_state", lambda: {"posted": []})
    at = datetime.fromisoformat
    early, soon = at("2026-12-22T18:00:00+00:00"), at("2026-12-22T19:10:00+00:00")   # slot: 20:00 UTC
    tried = {}
    assert not watcher.start_slot(CFG, tried, early) and not sent
    runs[:] = [{"status": "in_progress"}]
    assert not watcher.start_slot(CFG, tried, soon) and not sent        # a run is already going
    runs[:] = [{"status": "completed"}]
    assert watcher.start_slot(CFG, tried, soon)
    assert sent == [{"ref": "main", "inputs": {"scheduled": "true"}}]
    assert not watcher.start_slot(CFG, tried, at("2026-12-22T19:15:00+00:00"))   # not again straight away
    assert watcher.start_slot(CFG, tried, at("2026-12-22T19:40:00+00:00"))       # still empty: once more
    assert not watcher.start_slot(CFG, tried, at("2026-12-22T19:50:00+00:00"))
    assert len(sent) == 2
