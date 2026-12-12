"""What "viral" means on THIS channel, learned from our own Shorts' views.

history.json (saved by stats.py every 30 minutes) has every Short's views;
state.json has what each Short was (streamer, title, hook, layout, Claude's
summary of the moment). Joined, they show what our viewers actually watch.

Two things come out of it, both read by every edit call (engine/judge.py):

  evidence() - a short, plain-numbers summary: average views by streamer,
               layout, length and posting hour, plus our best and worst
               Shorts with what they were. Always there, no Claude needed.
  rubric()   - Claude's own written rubric, made from that evidence once a
               week (`ai.rubric_every_days`), saved in ai_state.json under
               "rubric". Until Claude has written one, RUBRIC below is used.

Views are compared fairly: each Short is measured at about 3 days old
(the first daily snapshot at least 3 days after it went up), so a Short
posted yesterday isn't "worse" just because it had less time. And since the
whole channel grows (week 1 Shorts got ~10 views, week 3 ~1,000), each Short
is also compared with the Shorts posted within 3 days of it ("x typical"),
so old Shorts don't look bad only because the channel was new then.
"""
import json
import os
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import ai

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# The starting rubric, written from what's known to work for streamer-clip
# Shorts and from this channel's first 3 weeks (Kai Cenat's "said WHAT",
# Jynxzi's worst moment, a kid at the hotel door: real reactions, no
# context needed). Claude replaces it weekly with one learned from our views.
RUBRIC = """What gets views on Daily Dose of Streamers (a Shorts feed of strangers swiping fast):
- Second 1 already has something happening: a scream, a wild line, a shocked face. No warm-up, no greetings.
- A stranger gets it with zero context. Inside jokes, chat drama, game-knowledge moments and skin/case talk score low.
- One clear payoff, and the streamer's face reacting to it (the reaction is half the clip).
- Real-life surprises beat gameplay: someone at the door, a call, a fan, a fail, a big announcement.
- Quotable lines ("he said WHAT") and big emotions (rage, shock, crying laughing) travel.
- Tight: setup 3-15 s, payoff, out 2-3 s after the reaction peaks. 20-40 s usually beats 60 s.
- Loud chat alone is not enough: if nothing visible or audible happens, it's a 4.
- Sexual, hateful or copyrighted-music moments can't be posted, rate them low."""

MIN_AGE_DAYS = 3


def _load(name):
    try:
        with open(os.path.join(HERE, name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _secs(iso_dur):
    m = re.match(r"PT(?:(\d+)M)?(?:(\d+)S)?", iso_dur or "")
    return int(m.group(1) or 0) * 60 + int(m.group(2) or 0) if m else None


def _ts(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None


def shorts(history=None, state=None, tz="America/New_York"):
    """Every Short we have numbers for:
    [{id, views, mature, streamer, title, hook, clip_title, layout, secs, hour, writer, summary, viral_score}]"""
    history = history if history is not None else _load("history.json")
    state = state if state is not None else _load("state.json")
    days = history.get("days") or {}
    vids = history.get("videos") or {}
    snaps = sorted(((_ts(d.get("at")), d.get("per_video") or {}) for d in days.values() if _ts(d.get("at"))),
                   key=lambda x: x[0])
    if not snaps:
        return []
    posted = {p["video_id"]: p for p in state.get("posted", []) if p.get("video_id")}
    zone = ZoneInfo(tz)
    out = []
    for vid, v in vids.items():
        pub = _ts(v.get("published"))
        if not pub:
            continue
        views, mature, comments = None, False, 0
        for at, per in snaps:
            if vid in per:
                views = per[vid][0]
                comments = per[vid][2] if len(per[vid]) > 2 else 0
                if at >= pub + timedelta(days=MIN_AGE_DAYS):
                    mature = True
                    break
        if views is None:
            continue
        p = posted.get(vid, {})
        out.append({"id": vid, "views": int(views), "mature": mature,
                    "stars": max(0, int(comments) - 1),
                    "streamer": p.get("streamer") or v.get("streamer") or "?",
                    "title": p.get("title") or v.get("title", ""), "hook": p.get("hook", ""),
                    "clip_title": p.get("clip_title", ""), "layout": p.get("layout") or "?",
                    "secs": _secs(v.get("duration")), "hour": pub.astimezone(zone).hour,
                    "writer": p.get("written_by") or "?", "summary": p.get("summary", ""),
                    "viral_score": p.get("viral_score"), "factors": p.get("factors") or {},
                    "fallback": bool(p.get("fallback")), "day": v.get("day", "")})
    return out


def _avg(xs):
    return round(sum(xs) / len(xs)) if xs else 0


def _median(xs):
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else 0


def add_relative(rows, window=3):
    """r["rel"] = views / the median Short posted within `window` days of it."""
    for r in rows:
        d = date.fromisoformat(r["day"]) if r["day"] else None
        near = [x["views"] for x in rows if d and x["day"]
                and abs((date.fromisoformat(x["day"]) - d).days) <= window]
        r["rel"] = round(r["views"] / max(50, _median(near)), 2)
    return rows


def _table(rows, key, label, min_n=3):
    g = defaultdict(list)
    for r in rows:
        k = key(r)
        if k is not None and k != "?":
            g[k].append(r)
    items = sorted(((k, v) for k, v in g.items() if len(v) >= min_n),
                   key=lambda kv: -sum(r["rel"] for r in kv[1]) / len(kv[1]))
    if not items:
        return ""
    return f"{label}: " + "; ".join(
        f"{k} {sum(r['rel'] for r in v) / len(v):.1f}x typical, avg {_avg([r['views'] for r in v]):,} views ({len(v)})"
        for k, v in items)


def _length_bucket(s):
    if not s:
        return None
    return "under 30s" if s < 30 else "30-45s" if s < 45 else "45-60s"


def evidence(days=28, top=8, bottom=5):
    """Plain-text summary of what our viewers watched, for Claude's prompts.
    Only the last `days` days, only Shorts at least 3 days old."""
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    rows = [r for r in shorts() if r["mature"] and r["day"] >= cutoff]
    if len(rows) < 8:
        return ""
    add_relative(rows)
    vs = sorted(r["views"] for r in rows)
    week = [r["views"] for r in rows if r["day"] >= (date.today() - timedelta(days=10)).isoformat()]
    lines = [f"Our last {len(rows)} Shorts (views at 3 days old): average {_avg(vs):,}, median {_median(vs):,}, "
             f"best {vs[-1]:,}; the newest week averages {_avg(week):,}. Goal: 22,000 average. "
             "\"x typical\" = views compared with the Shorts posted within 3 days of it (the channel is growing)."]
    for t in (_table(rows, lambda r: r["streamer"], "By streamer"),
              _table(rows, lambda r: r["layout"], "By layout"),
              _table(rows, lambda r: _length_bucket(r["secs"]), "By length"),
              _table(rows, lambda r: r["writer"], "By who wrote the title")):
        if t:
            lines.append(t)

    def show(r):
        bits = [f"{r['views']:,} views ({r['rel']:.1f}x typical)"
                + (f", {r['stars']} stars" if r.get("stars") else ""), r["streamer"], f"\"{ai.short(r['title'], 80)}\""]
        if r["hook"]:
            bits.append(f"hook \"{ai.short(r['hook'], 40)}\"")
        if r["clip_title"] and r["clip_title"] not in r["title"]:
            bits.append(f"viewer clip title \"{ai.short(r['clip_title'], 60)}\"")
        if r["secs"]:
            bits.append(f"{r['secs']}s")
        bits.append(r["layout"])
        if r["summary"]:
            bits.append(f"moment: {ai.short(r['summary'], 120)}")
        return "- " + ", ".join(bits)

    # best/worst by plain views among the last 2 weeks (a steady channel size),
    # or all of them when there aren't enough yet
    recent = [r for r in rows if r["day"] >= (date.today() - timedelta(days=14)).isoformat()]
    pool = sorted(recent if len(recent) >= top + bottom else rows, key=lambda r: -r["views"])
    lines.append("Best (last 2 weeks):")
    lines += [show(r) for r in pool[:top]]
    lines.append("Worst (last 2 weeks):")
    lines += [show(r) for r in pool[-bottom:]]
    return "\n".join(lines)


# ---- the scoreboard: points, stars, trophies -----------------------------------
# Sonny's game: every view is +1 point, every comment after the first on a video
# is +1 star, every subscriber is +1 trophy. rivals.py scores 5 real channels
# that post the same kind of Shorts the same way, about 10% to 500% ahead of us.

def _rival_file():
    return _load("rivals.json")


def scoreboard():
    """Plain text: our points/stars/trophies, this week's gains, and the rivals
    to overtake. "" when there are no rival numbers yet."""
    r = _rival_file()
    snaps = r.get("snapshots") or {}
    wk = week_points()
    week_line = ""
    if wk:
        this, last = wk
        week_line = (f"Points this week: +{this:,}" + (f" (last week +{last:,}: " + (
            "you're ahead, keep it up" if this >= last else f"{last - this:,} to go to beat it") + ")" if last else ""))
    if not snaps or not r.get("me"):
        return week_line
    days = sorted(snaps)
    now, then = snaps[days[-1]], snaps[days[max(0, len(days) - 8)]]
    me = r["me"]

    def line(cid, name):
        a, b = now.get(cid) or {}, then.get(cid) or {}
        gain = lambda k: (a.get(k, 0) - b.get(k, 0)) if b and days[-1] != days[max(0, len(days) - 8)] else None
        g = [gain(k) for k in ("points", "stars", "trophies")]
        week = f" (this week +{g[0]:,} / +{g[1]:,} / +{g[2]:,})" if g[0] is not None else ""
        return f"{name}: {a.get('points', 0):,} points, {a.get('stars', 0):,} stars, {a.get('trophies', 0):,} trophies{week}"

    lines = ["Scoreboard (points = views, stars = comments after the first on a video, trophies = subscribers):",
             "- " + line(me, "US (Daily Dose of Streamers)")] + ([week_line] if week_line else [])
    mine = (now.get(me) or {}).get("points", 0)
    nxt = None
    for p in sorted(r.get("picked", []), key=lambda p: (now.get(p["id"]) or {}).get("points", 0)):
        lines.append("- " + line(p["id"], f"{p['title']} (rival, picked {p.get('target', '')} ahead)"))
        pts = (now.get(p["id"]) or {}).get("points", 0)
        if nxt is None and pts > mine:
            nxt = (p["title"], pts - mine)
    if nxt:
        lines.append(f"Next to overtake: {nxt[0]}, {nxt[1]:,} points ahead. Every cut you choose should help close that gap.")
    tops = []
    for p in r.get("picked", []):
        for v, t in ((now.get(p["id"]) or {}).get("top") or [])[:3]:
            tops.append((v, f"{p['title']}: \"{ai.short(t, 80)}\" {v:,} views"))
    if tops:
        lines.append("Rivals' best Shorts of the last 2 weeks:")
        lines += ["- " + t for _, t in sorted(tops, reverse=True)[:8]]
    return "\n".join(lines)


# ---- motivation: points change what the engine and Claude decide -------------
# 1. Reward: each Short earns points (views) + STAR_VALUE per star (comments
#    after the first). Measured at 3 days old.
# 2. The engine's viral score weights Claude's 5 factors by how well each one
#    has predicted points on our Shorts (factor_weights), so the factor that
#    earns points counts most when deciding post / next spike.
# 3. Claude sees its own report card: how its past ratings compared with the
#    points those Shorts earned (calibration), and this week's points against
#    last week's (scoreboard), so it learns where it over- and under-rates.

STAR_VALUE = 10      # one star (a real comment) is worth 10 views


def reward(r):
    return r["views"] + STAR_VALUE * r.get("stars", 0)


def _rank(xs):
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    ranks = [0.0] * len(xs)
    for pos, i in enumerate(order):
        ranks[i] = float(pos)
    return ranks


def _corr(a, b):
    """Spearman rank correlation, 0 when it can't be computed."""
    if len(a) < 3:
        return 0.0
    ra, rb = _rank(a), _rank(b)
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = sum((x - ma) ** 2 for x in ra) ** 0.5
    vb = sum((y - mb) ** 2 for y in rb) ** 0.5
    return cov / (va * vb) if va and vb else 0.0


def _judged(min_n=0):
    rows = [r for r in shorts() if r["mature"] and r.get("factors")]
    if rows:
        add_relative(rows)
    return rows if len(rows) >= min_n else []


FACTORS = ("hook", "reaction", "clarity", "emotion", "share")
_weights = None


def factor_weights(min_n=8):
    """{factor: weight}, mean 1. A factor whose ratings went with more points
    (relative to the week) weighs more, one that didn't weighs less, between
    0.5 and 2. Equal weights until `min_n` Claude-judged Shorts are 3 days old."""
    global _weights
    if _weights is not None:
        return _weights
    rows = _judged(min_n)
    w = {k: 1.0 for k in FACTORS}
    if rows:
        target = [r["rel"] * (1 + STAR_VALUE * r.get("stars", 0) / max(1, r["views"])) for r in rows]
        for k in FACTORS:
            xs = [float(r["factors"].get(k, 5)) for r in rows]
            w[k] = min(2.0, max(0.5, 1.0 + 1.5 * _corr(xs, target)))
        m = sum(w.values()) / len(w)
        w = {k: round(v / m, 2) for k, v in w.items()}
    _weights = w
    return w


def calibration(n=3):
    """Claude's report card: its past ratings next to the points they earned."""
    rows = _judged()
    if len(rows) < 4:
        return ""
    for r in rows:
        r["reward"] = reward(r)
    # where its rating and the result disagree most (both as ranks)
    sr, rr = _rank([float(r.get("viral_score") or 0) for r in rows]), _rank([r["rel"] for r in rows])
    for r, a, b in zip(rows, sr, rr):
        r["miss"] = (a - b) / max(1, len(rows) - 1)
    over = sorted(rows, key=lambda r: -r["miss"])[:n]
    under = sorted(rows, key=lambda r: r["miss"])[:n]

    def show(r):
        return (f"- you rated {r.get('viral_score')}/10 ({', '.join(f'{k} {v}' for k, v in r['factors'].items())}) "
                f"-> it earned {r['reward']:,} points ({r['rel']:.1f}x typical): "
                f"\"{ai.short(r['title'], 70)}\"" + (f", {ai.short(r['summary'], 90)}" if r.get("summary") else ""))

    w = factor_weights()
    lines = [f"Your report card ({len(rows)} Shorts you judged; points = views + {STAR_VALUE} per star):",
             "Rated too high (earned less than you expected):"] + [show(r) for r in over if r["miss"] > 0.15]
    lines += ["Rated too low (earned more than you expected):"] + [show(r) for r in under if r["miss"] < -0.15]
    if any(v != 1.0 for v in w.values()):
        lines.append("What has earned points so far (the engine now weighs your factors like this): "
                     + ", ".join(f"{k} x{v}" for k, v in sorted(w.items(), key=lambda kv: -kv[1])))
    return "\n".join(lines)


def week_points():
    """(points this week, points last week) from the channel's daily totals."""
    days = (_load("history.json").get("days") or {})
    if len(days) < 2:
        return None
    ks = sorted(days)
    tot = lambda d: sum(v[0] for v in (days[d].get("per_video") or {}).values())
    this = tot(ks[-1]) - tot(ks[max(0, len(ks) - 8)])
    last = tot(ks[max(0, len(ks) - 8)]) - tot(ks[max(0, len(ks) - 15)]) if len(ks) >= 9 else None
    return this, last


# ---- the rubric -------------------------------------------------------------

RUBRIC_PROMPT = """You coach a YouTube Shorts channel, "{channel}", that posts clips of Twitch streamers
(the channel picks moments from chat spikes and viewers' Twitch clips). Its goal is an average of
22,000 views per Short. Here is how its own Shorts did:
<evidence>
{evidence}
</evidence>
{scoreboard}
The current rubric the clip judge uses:
<rubric>
{rubric}
</rubric>

Rewrite the rubric so the judge picks and cuts moments that earn more points (views), stars (comments)
and trophies (subscribers) ON THIS CHANNEL and overtake the rivals. Use the evidence (what the best Shorts
have in common, what the worst lack), what the rivals' best Shorts show, and what you know works on Shorts.
Concrete, checkable points about the MOMENT and the CUT (not posting times or thumbnails), max 10
bullets, max 170 words. Keep points the evidence supports; drop or fix ones it contradicts.

Reply: {{"rubric": "- point\\n- point ...", "learned": "one sentence: the biggest lesson from the numbers"}}"""


def rubric(cfg=None):
    """The rubric the edit call uses: Claude's latest, or the built-in one."""
    r = (ai.load().get("rubric") or {}).get("text")
    return r or RUBRIC


def refresh_rubric(cfg, channel=""):
    """At most once every `ai.rubric_every_days`: one call to rewrite the
    rubric from the latest evidence. Returns True if it changed."""
    a = ai.settings(cfg)
    if not a.get("rubric", True):
        return False
    st = ai.load()
    made = (st.get("rubric") or {}).get("made", "")
    if made and made > (date.today() - timedelta(days=int(a.get("rubric_every_days", 7)))).isoformat():
        return False
    ev = evidence()
    if not ev or not ai.available(cfg, "rubric"):
        return False
    sb = "\n".join(x for x in (scoreboard(), calibration()) if x)
    prompt = RUBRIC_PROMPT.format(channel=channel or cfg.get("channel_name", ""), evidence=ev, rubric=rubric(cfg),
                                  scoreboard=("<scoreboard>\n" + sb + "\n</scoreboard>\n") if sb else "")

    def check(ans):
        if not isinstance(ans.get("rubric"), str) or len(ans["rubric"]) < 80:
            raise ValueError("rubric missing or too short")

    ans = ai.ask("rubric", prompt, cfg, check=check)
    if not ans:
        return False
    st = ai.load()
    st["rubric"] = {"made": date.today().isoformat(), "text": ans["rubric"].strip()[:1400],
                    "learned": ai.short(ans.get("learned", ""), 200)}
    ai.save(st)
    print("New viral rubric from our own views:\n" + st["rubric"]["text"]
          + (f"\nBiggest lesson: {st['rubric']['learned']}" if st["rubric"]["learned"] else ""))
    return True


if __name__ == "__main__":
    print(evidence() or "(not enough Shorts with 3-day numbers yet)")
    print("\n" + (scoreboard() or "(no rival numbers yet: rivals.py fills rivals.json)"))
    print("\n" + (calibration() or "(no report card yet: needs 4 Shorts Claude rated, 3 days old)"))
    print("\nFactor weights: " + str(factor_weights()))
    print("\nRubric in use:\n" + rubric())
