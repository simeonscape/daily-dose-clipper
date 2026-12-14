"""Rivals: 5 real channels that post the same kind of Shorts (Twitch streamer
clips), picked to be about 10%, 20%, 50%, 100% and 500% ahead of us, scored
the same way as we are, so Claude has a leaderboard to climb.

The score (Sonny's rules), from public YouTube numbers only:
  points   = views (the channel's total views)
  stars    = comments, not counting the first comment on each video
             (on our Shorts that's our own first comment), over the newest 50 uploads
  trophies = subscribers

Run by the "Channel stats" workflow after stats.py. Once a day it reads the
rivals' numbers (about 12 quota units) and saves a snapshot in rivals.json.
It picks (or re-picks) the rivals when there are none yet, or once a week
when we've overtaken one, so there's always someone ahead to chase. Picking
searches YouTube for clip channels of our streamers: 6 searches of 100 units,
which still fits next to 5 uploads a day (5 x 1,650 = 8,250 of 10,000).

"Ahead" is measured in points (total views): the rival nearest to 1.1x,
1.2x, 1.5x, 2x and 6x our views, among channels whose name or description
says clips/highlights, whose recent uploads are Shorts, and that are still
posting (ACTIVE_MIN_UPLOADS in the last ACTIVE_DAYS days). A rival that
stops posting is replaced at the next weekly check.

    python rivals.py            # what the workflow runs
    python rivals.py --pick     # pick the rivals again now
"""
import json
import math
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import yaml

from engine.youtube import client

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "rivals.json")
TARGETS = [0.10, 0.20, 0.50, 1.00, 5.00]
ACTIVE_DAYS = 14          # a rival must have posted at least ACTIVE_MIN_UPLOADS Shorts in this many days
ACTIVE_MIN_UPLOADS = 3
PICK_RULES = 2            # bump to make every repo re-pick with new rules
CLIPPY = re.compile(r"clip|highlight|daily dose|best of|moments|funniest|shorts", re.I)


def load():
    if os.path.exists(PATH):
        with open(PATH) as f:
            return json.load(f)
    return {"picked": [], "snapshots": {}}


def save(r):
    with open(PATH, "w") as f:
        json.dump(r, f, indent=1, ensure_ascii=False)
        f.write("\n")


def _secs(d):
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", d or "")
    return (int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)) if m else 0


def channels(yt, ids):
    out = {}
    ids = list(dict.fromkeys(ids))
    for i in range(0, len(ids), 50):
        resp = yt.channels().list(part="snippet,statistics,contentDetails", id=",".join(ids[i:i + 50])).execute()
        for c in resp.get("items", []):
            st = c.get("statistics", {})
            out[c["id"]] = {
                "id": c["id"], "title": c["snippet"]["title"],
                "handle": c["snippet"].get("customUrl", ""),
                "url": f"https://www.youtube.com/channel/{c['id']}",
                "about": c["snippet"].get("description", "")[:300],
                "views": int(st.get("viewCount", 0)),
                "subs": None if st.get("hiddenSubscriberCount") else int(st.get("subscriberCount", 0)),
                "videos": int(st.get("videoCount", 0)),
                "uploads": c["contentDetails"]["relatedPlaylists"]["uploads"],
            }
    return out


def recent_videos(yt, uploads, n=50):
    """[{id, secs, views, comments, published}] of the newest `n` uploads (2 quota units)."""
    try:
        items = yt.playlistItems().list(part="contentDetails", playlistId=uploads, maxResults=n).execute()["items"]
    except Exception:
        return []
    ids = [i["contentDetails"]["videoId"] for i in items]
    if not ids:
        return []
    resp = yt.videos().list(part="statistics,contentDetails,snippet", id=",".join(ids)).execute()
    out = []
    for v in resp.get("items", []):
        s = v.get("statistics", {})
        out.append({"id": v["id"], "secs": _secs(v["contentDetails"].get("duration")),
                    "views": int(s.get("viewCount", 0)), "comments": int(s.get("commentCount", 0)),
                    "published": v["snippet"]["publishedAt"], "title": v["snippet"]["title"][:100]})
    return out


def active(vids):
    """Did the channel post at least ACTIVE_MIN_UPLOADS videos in the last ACTIVE_DAYS days?"""
    since = (datetime.now(timezone.utc) - timedelta(days=ACTIVE_DAYS)).isoformat()
    return sum(v["published"] >= since for v in vids) >= ACTIVE_MIN_UPLOADS


def score(ch, vids):
    """points / stars / trophies, Sonny's way."""
    return {"points": ch["views"], "stars": sum(max(0, v["comments"] - 1) for v in vids),
            "trophies": ch["subs"] or 0}


def our_channel():
    with open(os.path.join(HERE, "channel.json")) as f:
        return json.load(f)["channel"]


def pick(yt, cfg, me):
    """Search for streamer-clip channels and pick the 5 rivals. ~6 searches."""
    names = [s["name"] for s in cfg.get("streamers", []) if s.get("enabled", True)]
    queries = [f"{n} clips" for n in names][:5] + ["twitch streamer clips shorts"]
    found = set()
    for q in queries:
        try:
            resp = yt.search().list(part="snippet", q=q, type="channel", maxResults=50).execute()
        except Exception as e:
            print(f"  search '{q}' failed: {e}")
            continue
        found |= {i["snippet"]["channelId"] for i in resp.get("items", [])}
    found.discard(me["id"])
    cands = channels(yt, found)
    lower = [n.lower() for n in names]
    ok = []
    for c in cands.values():
        text = f"{c['title']} {c['about']}"
        if c["videos"] < 15 or c["subs"] is None:
            continue
        if c["title"].strip().lower() in lower:          # the streamer's own channel
            continue
        if not (CLIPPY.search(text) or any(n in text.lower() for n in lower)):
            continue
        ok.append(c)
    print(f"  {len(found)} channels found, {len(ok)} look like clip channels")
    mine = max(1, me["views"])
    picked, used = [], set()
    for t in TARGETS:
        goal = mine * (1 + t)
        ranked = sorted((c for c in ok if c["id"] not in used and c["views"] > mine),
                        key=lambda c: abs(math.log(c["views"] / goal)))
        for c in ranked[:10]:                     # check the closest few actually post Shorts, lately
            vids = recent_videos(yt, c["uploads"], n=10)
            if vids and sum(v["secs"] <= 180 for v in vids) >= len(vids) * 0.7 and active(vids):
                c = dict(c, target=f"+{t * 100:.0f}%", ahead=f"+{(c['views'] / mine - 1) * 100:.0f}%")
                c.pop("about", None)
                picked.append(c)
                used.add(c["id"])
                break
    return picked


def snapshot(yt, r, me_ch):
    """Today's points/stars/trophies for us and every rival."""
    ids = [p["id"] for p in r["picked"]]
    chs = channels(yt, ids + [me_ch["id"]])
    snap = {}
    for cid, ch in chs.items():
        vids = recent_videos(yt, ch["uploads"])
        snap[cid] = score(ch, vids)
        snap[cid]["active"] = active(vids)
        # their best recent Shorts (last 2 weeks), so Claude can see what works for them
        fresh = [v for v in vids if v["published"] >= (datetime.now(timezone.utc) - timedelta(days=14)).isoformat()]
        snap[cid]["top"] = [[v["views"], v["title"]] for v in sorted(fresh, key=lambda v: -v["views"])[:5]]
    if me_ch["id"] in snap:           # our views: the per-Short sum (YouTube's total lags behind)
        snap[me_ch["id"]]["points"] = max(snap[me_ch["id"]]["points"], int(me_ch.get("views", 0)))
    return snap


def main():
    with open(os.path.join(HERE, "config.yaml")) as f:
        cfg = yaml.safe_load(f) or {}
    tz = ZoneInfo(cfg.get("post_timezone", "America/New_York"))
    today = datetime.now(timezone.utc).astimezone(tz).date().isoformat()
    r = load()
    if today in r["snapshots"] and "--pick" not in sys.argv and r.get("pick_rules") == PICK_RULES:
        return                                     # once a day is enough
    yt = client()
    me = our_channel()
    r["me"] = me["id"]
    behind = [p for p in r["picked"] if p.get("views", 0) <= me["views"]]
    last = r["snapshots"][max(r["snapshots"])] if r["snapshots"] else {}
    quiet = [p for p in r["picked"] if (last.get(p["id"]) or {}).get("active") is False]
    week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    if ("--pick" in sys.argv or not r["picked"] or r.get("pick_rules") != PICK_RULES
            or ((behind or quiet) and r.get("picked_at", "") < week_ago)):
        why = []
        if behind:
            why.append("we overtook " + ", ".join(p["title"] for p in behind))
        if quiet:
            why.append("stopped posting: " + ", ".join(p["title"] for p in quiet))
        if r.get("pick_rules") != PICK_RULES and r["picked"]:
            why.append("new rules: only channels that are still posting")
        print("Picking rivals" + (f" ({'; '.join(why)})" if why else ""))
        new = pick(yt, cfg, me)
        if new:
            r["picked"], r["picked_at"] = new, datetime.now(timezone.utc).isoformat(timespec="seconds")
            r["picked_from_views"] = me["views"]
            r["pick_rules"] = PICK_RULES
    if not r["picked"]:
        print("No rivals found yet.")
        save(r)
        return
    snap = snapshot(yt, r, me)
    r["snapshots"][today] = snap
    keep = sorted(r["snapshots"])[-60:]
    r["snapshots"] = {d: r["snapshots"][d] for d in keep}
    for p in r["picked"]:                          # keep the picked list's numbers current
        if p["id"] in snap:
            p["views"], p["subs"] = snap[p["id"]]["points"], snap[p["id"]]["trophies"]
    save(r)
    mine = snap.get(me["id"], {})
    print(f"Us: {mine.get('points', 0):,} points, {mine.get('stars', 0):,} stars, {mine.get('trophies', 0):,} trophies")
    for p in r["picked"]:
        s = snap.get(p["id"], {})
        print(f"  {p['title']} ({p['target']} target): {s.get('points', 0):,} points, "
              f"{s.get('stars', 0):,} stars, {s.get('trophies', 0):,} trophies  {p['url']}")


if __name__ == "__main__":
    main()
