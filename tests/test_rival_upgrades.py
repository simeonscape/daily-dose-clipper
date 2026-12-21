"""Tests for the rival-study upgrades: frame 0, captions, jump cuts, payoff
effects, the two-cam layout and the live fast lane. Run: python -m pytest tests
(needs ffmpeg; no network, Claude or sound models: those parts are mocked)."""
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "engine"))
sys.path.insert(0, HERE)

import editor  # noqa: E402
import effects  # noqa: E402


@pytest.fixture(scope="module")
def seg(tmp_path_factory):
    """A 6 s 1080p clip whose picture starts a little after 0, like real cuts."""
    d = tmp_path_factory.mktemp("seg")
    raw = str(d / "raw.mp4")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=30:d=6",
                    "-f", "lavfi", "-i", "sine=f=220:d=6", "-c:v", "libx264", "-bf", "2", "-g", "60",
                    "-c:a", "aac", raw], check=True)
    return editor.normalize(raw)


PLAN = {"mode": "split", "size": (1920, 1080),
        "crops": {"cam": {"w": 600, "h": 400, "x": "100", "y": "100", "src_w": 600}, "game": {"whole": True}}}
WORDS = [(0.2, 0.5, " okay"), (0.6, 1.0, " Kai"), (1.1, 1.6, " won"), (2.0, 2.6, " 500"), (2.7, 3.4, " dollars!")]


def test_frame0_has_the_picture(seg, tmp_path):
    out = str(tmp_path / "out.mp4")
    editor.render(seg, out, "HOOK", "Kai Cenat", WORDS, PLAN, login="kaicenat", workdir=str(tmp_path),
                  fx={"zoom": {"t": 2.0}, "tags": [(3.0, 4.0, "SCREAMS")]})
    assert not editor.first_frame_blank(out, editor.panel_boxes("split"))


def test_blank_first_frame_is_caught(tmp_path):
    bg = str(tmp_path / "bg.png")
    editor.make_background(bg, "HOOK", "Kai Cenat", "split")
    vid = str(tmp_path / "blank.mp4")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-i", bg, "-t", "1",
                    "-pix_fmt", "yuv420p", vid], check=True)
    assert editor.first_frame_blank(vid, editor.panel_boxes("split"))
    with pytest.raises(RuntimeError):
        editor.check_first_frame(vid, editor.panel_boxes("split"), tries=2)


def test_one_word_captions_and_colours(tmp_path):
    words = [(0.0, 0.2, " I"), (0.2, 0.4, " am"), (0.5, 1.0, " absolutely"), (1.1, 1.5, " Jynxzi"),
             (1.6, 2.0, " fifty"), (2.1, 2.5, " cooked.")]
    g = editor.group_words(words, 1)
    assert g[0] == [0, 1]                         # "I AM" ride together
    assert all(len(x) == 1 for x in g[1:])
    kinds = editor.word_kinds(words, names=["Jynxzi"], key_words=["cooked"])
    assert kinds[3] == "name" and kinds[4] == "name" and kinds[5] == "key" and kinds[2] == ""
    ev = editor.caption_events(words, 1000, names=["Jynxzi"], key_words=["cooked"])
    assert len(ev) == 5 and "\\fs120" in ev[0]
    assert editor.YELLOW in ev[-1] and editor.CYAN in ev[2]
    long = editor.caption_events([(0, 1, " UNBELIEVABLEEEEEE")], 1000)[0]
    assert "\\fs120" not in long                  # long words shrink to fit


def test_quiet_gaps_keep_loud_pauses_and_payoff():
    step = 0.1
    db = np.full(200, -40.0)                      # 20 s, quiet
    words = [(0.0, 1.0, "a"), (2.0, 3.0, "b"), (5.0, 6.0, "c"), (8.0, 9.0, "d"), (12.0, 13.0, "e")]
    for a, b, _ in words:
        db[int(a / step):int(b / step)] = -15
    db[60:80] = -10                               # a laugh in the 6-8 s pause: keep it
    cuts = editor.quiet_gaps(words, db, step, 20.0, protect=[(8.5, 11.0)])
    assert (1.15, 1.85) in cuts and (3.15, 4.85) in cuts
    assert not any(a < 8 and b > 6 for a, b in cuts)          # loud pause kept
    assert not any(a < 11 and b > 9 for a, b in cuts)         # payoff kept
    keep = editor.keep_ranges(cuts, 20.0)
    f = editor.retimer(keep)
    assert f(0.5) == 0.5 and abs(f(2.0) - (2.0 - 0.7)) < 1e-6 and f(1.5) == f(1.85)


def test_jump_cut_keeps_sync(seg, tmp_path):
    out = editor.jump_cut(seg, [(0, 1.5), (3.0, 5.0)], str(tmp_path / "jc.mp4"))
    durs = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=duration", "-of", "csv=p=0", out],
                          capture_output=True, text=True).stdout.split()
    v, a = (float(x) for x in durs[:2])
    assert abs(v - 3.5) < 0.15 and abs(a - 3.5) < 0.15


def test_chat_burst():
    p, _ = effects.defaults({})
    calm = [(t * 2.0, "hello") for t in range(10)]
    burst = calm + [(9.5 + i * 0.25, b) for i, b in enumerate(
        ["LMAOOOO", "NO WAY", "KEKW", "https://spam.link", "!discord", "CLIP IT", "bro is done", "W", "OMEGALUL"])]
    got = effects.chat_burst(burst, 9.4, 24, p)
    assert got and 4 <= len(got["lines"]) <= 6 and got["show"] == 3
    assert not any("http" in x or x.startswith("!") for x in got["lines"])
    assert effects.chat_burst(calm, 9.4, 24, p) is None


def test_sound_tags():
    step = 0.5
    scores = {"Laughter": np.array([0, .5, .6, .7, 0, 0, 0, 0]), "Screaming": np.zeros(8)}
    assert effects.tags_from_scores(scores, step) == [(0.5, 2.0, "LAUGHING")]
    db = np.full(20, -30.0)
    db[8:12] = -5.0
    words = [(1.0, 3.0, "x"), (4.0, 6.0, "y")]
    db[2:6] = -20
    assert effects.tags_from_loudness(db, step, words) == [(4.0, 6.0, "SCREAMS")]
    assert effects.tidy_tags([(1, 5, "A"), (2, 3, "B"), (8, 8.2, "C")], 20) == [(1, 3.0, "A"), (8, 9.0, "C")]


def test_claude_edit_answer_parsed(monkeypatch, tmp_path):
    import judge
    ans = {"start": 10, "end": 30, "peak": 20, "factors": {k: 7 for k in judge.FACTORS}, "title": "t", "hook": "h",
           "key_words": ["WAY", 5], "message": {"text": "Donated $5: hi", "t": 15}, "duo": True, "guest": "Jynxzi"}
    seen = {}

    def ask(task, prompt, cfg, check=None, images=()):
        seen["prompt"] = prompt
        check(ans)
        return ans
    monkeypatch.setattr(judge.ai, "available", lambda cfg, task=None: True)
    monkeypatch.setattr(judge.ai, "ask", ask)
    monkeypatch.setattr(judge.virality, "loudness", lambda v, s=1.0: np.zeros(60))
    monkeypatch.setattr(judge, "timeline", lambda v, c, step=3.0: "")
    monkeypatch.setattr(judge.frames, "contact_sheets", lambda *a, **k: [])
    monkeypatch.setattr(judge, "layout_options", lambda *a: None)
    out = judge.ask_claude("v.mp4", [], [], [], 20, 20, 60, {}, {"streamer": "Kai", "live": True})
    assert "START ON THE ACTION" in seen["prompt"] and "LIVE minutes ago" in seen["prompt"]
    assert out["key_words"] == ["WAY"] and out["duo"] and out["guest"] == "Jynxzi"
    import pipeline
    notes = pipeline._notes(out)
    assert notes["peak"] == 10 and notes["message"]["t"] == 5


def test_duo_layout_plan(seg):
    import framing
    lay = {"mode": "split", "size": (1920, 1080), "cam": (50, 550, 540, 410), "face": (200, 600, 150, 150),
           "guest": (1400, 150, 120, 120)}
    p = framing.plan(seg, lay, {}, override="duo")
    assert p["mode"] == "duo" and set(p["crops"]) == {"cam", "guest"}
    g = p["crops"]["guest"]
    assert abs(g["w"] / g["h"] - 1020 / 640) < 0.02


def _state(*entries):
    return {"posted": list(entries)}


def test_fast_lane_counts_and_watcher_gate():
    import slots
    import watcher
    cfg = {"post_timezone": "America/New_York"}
    now = datetime.now(timezone.utc).isoformat()
    st = _state({"video_id": "a", "at": now, "streamer": "Kai", "fast": True},
                {"video_id": "b", "at": now, "streamer": "Kai"})
    assert slots.fast_today(st, cfg) == 1
    assert watcher.fast_ok({"fast_lane": True, "fast_max_per_day": 2}, st, cfg)
    assert not watcher.fast_ok({"fast_lane": True, "fast_max_per_day": 1}, st, cfg)
    assert not watcher.fast_ok({"fast_lane": False}, st, cfg)


def test_clip_live_fast_lane(monkeypatch):
    import run
    calls = []
    cfg = {"post_timezone": "America/New_York", "max_uploads_per_day": 6, "smart": {}, "before_s": 30, "after_s": 30,
           "streamers": [{"name": "Kai", "login": "kaicenat"}],
           "live": {"post": "claude", "fast_lane": True, "fast_min_score": 7.5}}
    now = datetime.now(timezone.utc).isoformat()
    state = _state({"video_id": "x", "at": now, "streamer": "Kai", "quota_day": "old"})
    monkeypatch.setattr(run.ai, "available", lambda c, t=None: True)
    monkeypatch.setattr(run.twitch, "latest_vods", lambda login, n=3: [{"id": "9", "duration": 99999}])
    monkeypatch.setattr(run, "run_one", lambda *a, **k: calls.append(k))
    monkeypatch.setattr(run.st, "save", lambda s: None)
    args = type("A", (), {"live": "kaicenat", "vod": "9", "t": "100", "rate": "150", "dry_run": False})()
    run.clip_live(args, cfg, state)
    assert calls and calls[0]["min_score"] == 7.5 and calls[0]["fast"] is True
    calls.clear()
    cfg["live"]["fast_lane"] = False
    run.clip_live(args, cfg, state)
    assert not calls                              # old rule: one Short per streamer per day


def test_weekday_slots_inside_3_to_8_pm():
    import yaml
    cfg = yaml.safe_load(open(os.path.join(HERE, "config.yaml")))
    for hm in cfg["post_times"]:
        h, m = (int(x) for x in hm.split(":"))
        assert 15 <= h <= 20 and m == 0
    assert cfg["live"]["fast_lane"] is True


def test_chat_scrolls_three_at_a_time():
    boxes = editor.panel_boxes("split")
    burst = {"t": 5.0, "lines": ["LMAOOOO", "NO WAY HE ACTUALLY DID THAT BRO", "KEKW", "CLIP IT", "W", "OMEGALUL"],
             "show": 3, "every": 0.4, "hold": 1.2}
    ev = editor.chat_events(burst, boxes, boxes["game"])
    gx, gy, gw, gh = boxes["game"]

    def t(s):
        h, m, sec = s.split(":")
        return int(h) * 3600 + int(m) * 60 + float(sec)
    spans = [(t(e.split(",")[1]), t(e.split(",")[2])) for e in ev]
    for probe in np.arange(5.0, 8.0, 0.05):
        assert sum(1 for a, b in spans if a <= probe < b) <= 3
    assert all(f"\\clip({gx},{gy},{gx + gw},{gy + gh})" in e for e in ev)
    ys = [int(e.split("\\move(")[1].split(",")[3]) for e in ev]
    assert max(ys) <= gy + gh - 40 and min(ys) > gy + 100       # newest at the bottom, inside the panel


def test_like_fits_the_quota():
    import slots
    cfg = {"max_uploads_per_day": 6, "streamers": [{"name": str(i), "login": str(i)} for i in range(5)],
           "live": {"fast_lane": False}}
    day = slots.quota_day()
    posted = lambda n, liked: {"posted": [{"video_id": str(i), "quota_day": day, "liked": liked} for i in range(n)]}
    # 5 Shorts a day: every one can be liked (5 x 1,700 = 8,500)
    assert all(slots.like_fits(posted(n, True), cfg) for n in range(1, 6))
    # fast lane, up to 6 uploads: likes stop before they'd cost an upload
    cfg["live"] = {"fast_lane": True, "fast_max_per_day": 2}
    assert slots.like_fits(posted(1, False), cfg) and not slots.like_fits(posted(3, True), cfg)
    cfg["youtube"] = {"like_own_video": False}
    assert not slots.like_fits(posted(1, False), cfg)


def test_upload_likes_the_video(monkeypatch, tmp_path):
    import youtube
    calls = []

    class Req:
        def __init__(self, name, **kw):
            self.name, self.kw = name, kw

        def execute(self):
            calls.append((self.name, self.kw))
            return {}

        def next_chunk(self):
            return None, {"id": "vid1"}

    class YT:
        def videos(self):
            return type("V", (), {"insert": lambda s, **k: Req("insert", **k), "rate": lambda s, **k: Req("rate", **k)})()

        def commentThreads(self):
            return type("C", (), {"insert": lambda s, **k: Req("comment", **k)})()
    monkeypatch.setattr(youtube, "client", lambda: YT())
    monkeypatch.setattr(youtube, "MediaFileUpload", lambda *a, **k: None)
    meta = {"title": "t", "description": "d", "hashtags": ["#a"], "first_comment": "who wins?"}
    assert youtube.upload("x.mp4", meta, like_it=True) == "vid1"
    assert ("rate", {"id": "vid1", "rating": "like"}) in calls and meta["liked"]
    calls.clear()
    youtube.upload("x.mp4", meta, like_it=False)
    assert not any(c[0] == "rate" for c in calls) and not meta["liked"]


def test_fast_lane_keeps_quota_for_scheduled_slots():
    import slots
    cfg = {"post_timezone": "America/New_York", "post_times": ["15:00", "16:00", "17:00", "18:00", "19:00"],
           "post_times_weekend": ["15:00", "16:00", "17:00", "18:00", "19:00"], "max_uploads_per_day": 6,
           "streamers": [{"name": str(i), "login": str(i)} for i in range(5)],
           "live": {"fast_lane": True, "fast_max_per_day": 2}}
    noon = datetime(2026, 12, 15, 17, 0, tzinfo=timezone.utc)          # 12:00 ET / 09:00 PT, before every slot
    day = slots.quota_day(noon)
    slot_at = lambda h: (datetime(2026, 12, 15, tzinfo=timezone.utc) + timedelta(hours=h + 5)).isoformat()   # ET -> UTC in winter
    post = lambda i, h, liked=False: {"video_id": str(i), "streamer": str(i), "quota_day": day, "liked": liked,
                                      "slot": slot_at(h), "at": noon.isoformat()}
    assert slots.scheduled_left({"posted": []}, cfg, noon) == 5
    # nothing posted yet: 1,650 (fast) + 5 x 1,650 = 9,900 fits the 9,950 budget... but the fast Short's
    # streamer must be one who is done, so the reserve only counts streamers still waiting
    fast = {"video_id": "f", "streamer": "0", "quota_day": day, "liked": False, "at": noon.isoformat(), "fast": True}
    assert slots.fast_fits({"posted": []}, cfg, noon)
    # one scheduled posted and liked (1,700): 1,700 + 1,650 + 4 x 1,650 = 9,950 -> fits exactly
    one = {"posted": [post(0, 15, True)]}
    assert slots.fast_fits(one, cfg, noon) and slots.scheduled_left(one, cfg, noon) == 4
    # every scheduled Short so far liked and one fast Short already up: a 2nd fast would eat a scheduled slot
    two = {"posted": [post(0, 15, True), post(1, 16, True), fast]}
    assert slots.scheduled_left(two, cfg, noon) == 3
    assert not slots.fast_fits(two, cfg, noon)       # 1,700 x 2 + 1,650 + 1,650 + 3 x 1,650 = 12,000
    # a missed slot is still caught up for CATCHUP hours, so it keeps its quota
    late = datetime(2026, 12, 15, 22, 30, tzinfo=timezone.utc)         # 17:30 ET: 15:00 and 16:00 missed but still caught up
    assert slots.scheduled_left({"posted": []}, cfg, late) == 5
    # only once a slot is more than CATCHUP old does it stop holding quota back
    later = datetime(2026, 12, 16, 4, 30, tzinfo=timezone.utc)         # 23:30 ET: 15:00 is over 8 h old
    assert slots.scheduled_left({"posted": []}, cfg, later) == 4
    # all 5 scheduled already posted: the 6th (fast) fits only if no like ate its room
    full = {"posted": [post(i, 15 + i, False) for i in range(5)]}
    assert slots.fast_fits(full, cfg, late) is True        # 5 x 1,650 + 1,650 = 9,900
    full = {"posted": [post(i, 15 + i, True) for i in range(5)]}
    assert slots.fast_fits(full, cfg, late) is False       # 5 x 1,700 + 1,650 = 10,150


def test_missed_slot_is_caught_up():
    """GitHub sometimes starts the hourly run only every ~2 hours (Dec 15:
    runs at 20:26, 22:22, 00:20 UTC skipped the 16:00 and 18:00 ET slots).
    A missed slot must still be posted by the next run, oldest first."""
    import slots
    cfg = {"post_timezone": "America/New_York", "post_times": ["15:00", "16:00", "17:00", "18:00", "19:00"],
           "max_uploads_per_day": 6, "streamers": [{"name": str(i), "login": str(i)} for i in range(5)]}
    at = lambda s: datetime.fromisoformat(s)
    state = {"posted": [{"slot": "2026-12-15T20:00:00+00:00", "video_id": "a", "streamer": "0",
                         "at": "2026-12-15T20:34:00+00:00"}]}
    assert slots.due_slot(cfg, state, at("2026-12-15T22:22:00+00:00")).isoformat() == "2026-12-15T21:00:00+00:00"
    state["posted"].append({"slot": "2026-12-15T21:00:00+00:00", "video_id": "b", "streamer": "1",
                            "at": "2026-12-15T22:30:00+00:00"})
    now = at("2026-12-15T22:31:00+00:00")
    assert slots.due_slot(cfg, state, now).isoformat() == "2026-12-15T22:00:00+00:00"
    # a slot this run already tried (and couldn't fill) is skipped, so the run moves on
    assert slots.due_slot(cfg, state, now, skip=["2026-12-15T22:00:00+00:00"]).isoformat() == "2026-12-15T23:00:00+00:00"
    # nothing due in the morning, and a slot over 8 hours old is given up
    assert slots.due_slot(cfg, {"posted": []}, at("2026-12-15T12:00:00+00:00")) is None
    assert slots.due_slot(cfg, {"posted": []}, at("2026-12-16T05:30:00+00:00")).isoformat() == "2026-12-15T22:00:00+00:00"
    # Dec 20 (Sunday): GitHub ran nothing from 13:15 to 18:18 UTC. The 10:00 ET
    # slot (15:00 UTC) is 3 h 18 min old by then and must still be posted first.
    cfg["post_times_weekend"] = ["10:00", "13:00", "16:00", "18:00", "21:00"]
    assert slots.due_slot(cfg, {"posted": []}, at("2026-12-20T18:18:00+00:00")).isoformat() == "2026-12-20T15:00:00+00:00"
