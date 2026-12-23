"""Posting times: when each day's Shorts go live.

The workflow runs every hour. Each run calls `python slots.py`, which prints the
next posting time that is coming up soon and has no Short yet (or nothing).
If it prints a time, the run makes one Short, waits until that time, and posts.

Needs only pyyaml, so the hourly check stays quick.
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "state.json")

EARLY = timedelta(minutes=80)   # start this long before a posting time, at most
LATE = timedelta(minutes=45)    # if GitHub starts the run late, still post up to this long after
# GitHub often starts the hourly run only every ~2 hours, and sometimes not for
# 5 hours (Dec 20: no run 13:15-18:18 UTC, so the 10:00 ET slot was lost at
# 3 h). A missed slot is still posted (straight away) by the next run up to
# this long after its time, oldest first.
CATCHUP = timedelta(hours=8)


def quota_day(when=None):
    """YouTube's daily API quota resets at midnight Pacific time."""
    return (when or datetime.now(timezone.utc)).astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat()


def posted_today(state, when=None):
    # deleted Shorts still count: deleting a video doesn't give the quota back
    today = quota_day(when)
    return sum(1 for p in state["posted"] if p.get("video_id") and p.get("quota_day", p.get("day")) == today)


def local_day(cfg, when=None):
    tz = ZoneInfo(cfg.get("post_timezone", "America/New_York"))
    return (when or datetime.now(timezone.utc)).astimezone(tz).date().isoformat()


def done_today(state, cfg, when=None):
    """Streamers who already have a Short today (posting time zone), live or
    scheduled. Each streamer gets one Short a day; a deleted one frees them up."""
    today = local_day(cfg, when)
    out = set()
    for p in state["posted"]:
        if not p.get("video_id") or p.get("deleted"):
            continue
        try:
            day = local_day(cfg, datetime.fromisoformat(p["at"])) if p.get("at") else p.get("day")
        except ValueError:
            day = p.get("day")
        if day == today:
            out.add(p["streamer"])
    return out


def fast_today(state, cfg, when=None):
    """Extra live Shorts posted today (live.fast_lane) for streamers who
    already had one: capped by live.fast_max_per_day."""
    today = local_day(cfg, when)
    n = 0
    for p in state["posted"]:
        if p.get("video_id") and p.get("fast") and not p.get("deleted") and p.get("at"):
            try:
                n += local_day(cfg, datetime.fromisoformat(p["at"])) == today
            except ValueError:
                pass
    return n


def live_today(state, cfg, when=None):
    """Shorts posted from live moments today, capped by live.max_per_day."""
    today = local_day(cfg, when)
    n = 0
    for p in state["posted"]:
        if p.get("video_id") and p.get("source") == "live" and not p.get("deleted") and p.get("at"):
            try:
                n += local_day(cfg, datetime.fromisoformat(p["at"])) == today
            except ValueError:
                pass
    return n


UPLOAD_UNITS = 1650      # upload 1,600 + first comment 50
LIKE_UNITS = 50
DAILY_UNITS = 10000


def like_fits(state, cfg, when=None):
    """Whether liking the Short being posted now still leaves YouTube quota for
    the rest of the day's possible uploads. Uploads today already include this one.
    Possible uploads: one per streamer, plus live.fast_lane extras, capped by
    max_uploads_per_day. With 5 streamers and no fast lane every Short is liked."""
    if not (cfg.get("youtube") or {}).get("like_own_video", True):
        return False
    today = quota_day(when)
    mine = [p for p in state["posted"] if p.get("video_id") and p.get("quota_day", p.get("day")) == today]
    used = len(mine) * UPLOAD_UNITS + sum(1 for p in mine if p.get("liked")) * LIKE_UNITS
    lcfg = cfg.get("live") or {}
    most = len(enabled_streamers(cfg)) + (int(lcfg.get("fast_max_per_day", 2)) if lcfg.get("fast_lane") else 0)
    most = min(int(cfg.get("max_uploads_per_day", 6)), most)
    still = max(0, most - len(mine))
    return used + LIKE_UNITS + still * UPLOAD_UNITS <= DAILY_UNITS - SPARE_UNITS


SPARE_UNITS = 50           # kept free for small calls (stats, rivals)


def scheduled_left(state, cfg, when=None):
    """Scheduled slots of this quota day that still have to post: not filled
    yet and not long past (a slot more than CATCHUP old won't run any more),
    capped by the streamers who don't have a Short yet today."""
    now = when or datetime.now(timezone.utc)
    today = quota_day(now)
    filled = {p["slot"] for p in state["posted"] if p.get("slot") and p.get("video_id")}
    open_slots = [t for t in slot_times(cfg, now)
                  if quota_day(t) == today and t >= now - CATCHUP and t.isoformat() not in filled]
    waiting = len(enabled_streamers(cfg)) - len(done_today(state, cfg, now))
    return min(len(open_slots), max(0, waiting))


def fast_fits(state, cfg, when=None):
    """Quota reserve for live.fast_lane: the scheduled Shorts always come first.
    A fast-lane Short may upload only if, after it, YouTube's quota still has
    room for every scheduled slot left today (upload + first comment, 1,650
    each), on top of what the day has already used (uploads and likes).
    The fast Short itself costs 1,650; its like is decided afterwards by like_fits."""
    today = quota_day(when)
    mine = [p for p in state["posted"] if p.get("video_id") and p.get("quota_day", p.get("day")) == today]
    used = len(mine) * UPLOAD_UNITS + sum(1 for p in mine if p.get("liked")) * LIKE_UNITS
    need = used + UPLOAD_UNITS + scheduled_left(state, cfg, when) * UPLOAD_UNITS
    return need <= DAILY_UNITS - SPARE_UNITS


def enabled_streamers(cfg):
    return [s for s in cfg["streamers"] if s.get("platform", "twitch") == "twitch" and s.get("enabled", True)]


def times_for(cfg, day):
    """The posting times (local "HH:MM") for a date: post_times_weekend on
    Saturday and Sunday when it's set, post_times otherwise."""
    if day.weekday() >= 5 and cfg.get("post_times_weekend"):
        return cfg["post_times_weekend"]
    return cfg.get("post_times", [])


def slot_times(cfg, now):
    """Posting times for yesterday, today and tomorrow, in UTC.
    They're local times in post_timezone, so daylight saving is handled here:
    the hourly UTC cron never needs changing."""
    tz = ZoneInfo(cfg.get("post_timezone", "America/New_York"))
    local = now.astimezone(tz).date()
    out = []
    for d in (local - timedelta(days=1), local, local + timedelta(days=1)):
        for hm in times_for(cfg, d):
            h, m = (int(x) for x in str(hm).split(":"))
            out.append(datetime(d.year, d.month, d.day, h, m, tzinfo=tz).astimezone(timezone.utc))
    return sorted(out)


def due_slot(cfg, state, now=None, skip=()):
    """The posting time this run should fill, or None: the oldest unfilled slot
    from the last CATCHUP hours (a missed one is posted straight away) or the
    next one within EARLY. `skip` holds slots this run already tried."""
    now = now or datetime.now(timezone.utc)
    filled = {p["slot"] for p in state["posted"] if p.get("slot") and p.get("video_id")}
    filled |= set(skip)
    for t in slot_times(cfg, now):
        if now - CATCHUP <= t <= now + EARLY and t.isoformat() not in filled:
            names = {s["name"] for s in enabled_streamers(cfg)}
            if names and names <= done_today(state, cfg, t):
                return None      # every streamer already has a Short that day (e.g. from live)
            if posted_today(state, t) >= cfg.get("max_uploads_per_day", 6):
                return None      # that day's YouTube quota is used up
            return t
    return None


def load():
    with open(os.path.join(HERE, "config.yaml")) as f:
        cfg = yaml.safe_load(f)
    state = {"posted": []}
    if os.path.exists(STATE):
        with open(STATE) as f:
            state = json.load(f)
    return cfg, state


if __name__ == "__main__":
    cfg, state = load()
    skip = [x for x in os.environ.get("SKIP_SLOTS", "").split(",") if x]
    t = due_slot(cfg, state, skip=skip)
    if t:
        print(t.isoformat())
    else:
        print("No posting time coming up.", file=sys.stderr)
