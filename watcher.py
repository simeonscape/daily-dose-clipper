"""The always-on watcher: reads the streamers' live chats and signals the
clipper the moment one explodes.

    python watcher.py              # run (on GitHub this is the "Live watcher" workflow)
    python watcher.py --dry-run    # only print the signals

It never stops: GitHub ends a run after ~6 hours, so near the end each run
starts its own replacement and keeps watching until the new one is warmed up
(handover), so there's no gap. A run every 15 minutes is only a safety net:
it quits at once when a watcher is already running.
What it does, all the time:
  - Every minute: which of the streamers are live, and how many viewers.
  - Reads every live streamer's chat as it comes in (read-only, anonymous).
  - Every second: chat speed per 1,000 viewers = messages a minute /
    (viewers / 1000), over the last 20 s. `live.jump` times that stream's own
    normal (its median over the last hour) AND chat is reacting (enough LOL / CLIP IT / OMG / DAMN-type
    messages, hellos don't count; the first `live.skip_start_min` minutes of
    a stream are skipped): a viral moment. It sends a signal to the "Clip now" workflow
    (streamer, which VOD, the second it happened), which cuts the moment
    from the stream's live VOD, edits it and posts it.
  - One Short per streamer per day: a streamer who already has one (live or
    scheduled) is checked off and gets no more signals that day, unless
    `live.fast_lane` is on: then strong moments still go out within the hour
    (Claude must rate them `live.fast_min_score`+, up to `live.fast_max_per_day`).
    At most `live.max_per_day` live Shorts are posted a day in all, and Clip now
    is started at most `live.max_signals_per_day` times.
  - It also starts the scheduled Shorts: GitHub runs the hourly "Daily clips"
    schedule only a few times a day, so when a posting time is coming up (or was
    missed) the watcher starts that workflow itself.
  - Every minute (while someone is live) it logs each stream's chat speed
    now, normal and peak per 1,000 viewers, so the threshold can be tuned
    from real numbers. These log lines are only a summary: chat is checked
    every second.
Light on purpose: no video here, only chat, so it can run around the clock.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

import requests
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "engine"))
import live, twitch  # noqa: E402
import state as st  # noqa: E402
from slots import done_today, due_slot, enabled_streamers, fast_today, live_today, local_day  # noqa: E402

DEFAULTS = {"enabled": True, "jump": 3.0, "min_chat_z": 3.0, "rate_window_s": 20,
            "min_reaction_share": 0.15, "min_reactions": 8, "min_viewers": 500, "skip_start_min": 5,
            "max_per_day": 2, "max_signals_per_day": 6,
            "run_hours": 5.75, "retry_after_min": 30}
HANDOVER_WARM_S = 150      # a new run is warmed up (knows each chat's normal) after this long
HANDOVER_MAX_S = 8 * 60    # the old run stops by then, warmed up or not
SLOT_LEAD = timedelta(minutes=55)     # start a scheduled Short this long before its time
SLOT_RETRY_S = 20 * 60                # a slot still empty after its run ended is tried again this much later
SLOT_TRIES = 2


def gh(method, path, **kw):
    """GitHub API call for this repo, or None when not on GitHub / it failed."""
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not (token and repo):
        return None
    try:
        r = requests.request(method, f"https://api.github.com/repos/{repo}/{path}", timeout=30,
                             headers={"Authorization": f"Bearer {token}",
                                      "Accept": "application/vnd.github+json"}, **kw)
    except requests.RequestException as e:
        print(f"(GitHub API: {e})")
        return None
    if r.status_code >= 300:
        print(f"(GitHub API {path}: {r.status_code} {r.text[:200]})")
        return None
    return r.json() if r.content else {}


def other_watchers():
    """Other running Live watcher runs: [(run id, seconds since it started)].
    None if it couldn't be checked."""
    data = gh("GET", "actions/workflows/watcher.yml/runs", params={"status": "in_progress", "per_page": 20})
    if data is None:
        return None
    me, now, out = str(os.environ.get("GITHUB_RUN_ID", "")), time.time(), []
    for run in data.get("workflow_runs", []):
        if str(run["id"]) == me:
            continue
        started = datetime.fromisoformat((run.get("run_started_at") or run["created_at"]).replace("Z", "+00:00"))
        out.append((run["id"], now - started.timestamp()))
    return out


def start_replacement():
    """Start the next watcher run (it takes over when it's warmed up)."""
    ok = gh("POST", "actions/workflows/watcher.yml/dispatches",
            json={"ref": "main", "inputs": {"handover": "true"}}) is not None
    print("Started the next watcher run; handing over once it's warmed up" if ok
          else "Couldn't start the next watcher run; the 15-minute safety net will")
    return ok


def clip_runs(cfg):
    """Today's "Clip now" runs as [(login, seconds ago, finished)]. Empty when
    it can't be checked. Counted on GitHub, so restarts don't reset the caps."""
    data = gh("GET", "actions/workflows/clip-now.yml/runs", params={"per_page": 30}) or {}
    today, out = local_day(cfg), []
    for run in data.get("workflow_runs", []):
        made = datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
        if local_day(cfg, made) != today:
            continue
        words = (run.get("display_title") or "").split()
        login = words[2].lower() if len(words) > 2 else ""          # "Clip now: <login> (...)"
        out.append((login, time.time() - made.timestamp(), run.get("status") == "completed"))
    return out


def live_blocked(lcfg, state, cfg, runs, login):
    """Why a live moment of `login` shouldn't be signaled now, or None."""
    making = sum(1 for _, _, finished in runs if not finished)
    if live_today(state, cfg) + making >= int(lcfg["max_per_day"]):
        return "today's live Shorts (live.max_per_day) are used up or being made"
    if len(runs) >= int(lcfg["max_signals_per_day"]):
        return "Clip now was already started live.max_signals_per_day times today"
    if any(who == login.lower() and ago < 60 * lcfg["retry_after_min"] for who, ago, _ in runs):
        return "a Short is already being made"
    return None


def start_slot(cfg, tried, now=None, dry_run=False):
    """Start "Daily clips" when a posting time is coming up or was missed and no
    run of it is going. `tried` remembers {slot: [times started]}."""
    now = now or datetime.now(timezone.utc)
    skip = [k for k, v in tried.items() if len(v) >= SLOT_TRIES]
    t = due_slot(cfg, fresh_state(), now, skip=skip)
    if not t or t - now > SLOT_LEAD:
        return False
    before = tried.get(t.isoformat(), [])
    if before and now.timestamp() - before[-1] < SLOT_RETRY_S:
        return False
    data = gh("GET", "actions/workflows/daily.yml/runs", params={"per_page": 10})
    if data is None or any(r.get("status") != "completed" for r in data.get("workflow_runs", [])):
        return False             # a run is going: it fills this slot, or we look again after it
    print(f">>> Posting time {t:%H:%M} UTC: starting Daily clips")
    if dry_run:
        return False
    ok = gh("POST", "actions/workflows/daily.yml/dispatches",
            json={"ref": "main", "inputs": {"scheduled": "true"}}) is not None
    tried.setdefault(t.isoformat(), []).append(now.timestamp())
    return ok


def load_cfg():
    with open(os.path.join(HERE, "config.yaml")) as f:
        cfg = yaml.safe_load(f)
    return cfg, dict(DEFAULTS, **(cfg.get("live") or {}))


def fresh_state():
    """state.json as it is on GitHub now (the clipper runs save there)."""
    if os.environ.get("GITHUB_ACTIONS") == "true":
        try:
            subprocess.run(["git", "fetch", "-q", "origin", "main"], cwd=HERE, check=True, capture_output=True)
            out = subprocess.run(["git", "show", "origin/main:state.json"], cwd=HERE, check=True,
                                 capture_output=True, text=True).stdout
            s = json.loads(out)
            s.setdefault("posted", [])
            return s
        except Exception as e:
            print(f"(couldn't read state from GitHub: {e})")
    return st.load()


def fast_ok(lcfg, state, cfg):
    """live.fast_lane: keep signaling streamers who already have a Short today
    (Clip now posts the moment only if Claude rates it live.fast_min_score+),
    until today's live.fast_max_per_day extra Shorts are used."""
    return bool(lcfg.get("fast_lane")) and fast_today(state, cfg) < int(lcfg.get("fast_max_per_day", 2))


def signal(s, stream, vod, t, rate, z, viewers, dry_run):
    """Start the "Clip now" workflow for this moment."""
    inputs = {"streamer": s["login"], "vod": vod["id"] if vod else "", "t": f"{t:.0f}",
              "rate": f"{rate:.0f}", "viewers": str(viewers), "chat_z": f"{z:.1f}"}
    print(f">>> SIGNAL {s['name']}: {rate:.0f} chats/min per 1,000 viewers ({viewers:,} watching, z {z:.1f}) "
          f"at {t:.0f}s into the stream" + (f", VOD {vod['id']}" if vod else ", no VOD"))
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if dry_run or not (token and repo):
        print("    (not sent: dry run or not on GitHub)")
        return True
    r = requests.post(f"https://api.github.com/repos/{repo}/actions/workflows/clip-now.yml/dispatches",
                      headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                      json={"ref": "main", "inputs": inputs}, timeout=30)
    if r.status_code >= 300:
        print(f"    couldn't start Clip now: {r.status_code} {r.text[:200]}")
        return False
    print("    Clip now started")
    return True


class Watch:
    def __init__(self, s, stream, lcfg):
        self.s, self.stream = s, stream
        self.viewers = stream.get("viewer_count", 0)
        self.started = datetime.fromisoformat(stream["started_at"].replace("Z", "+00:00")).timestamp()
        self.chat = live.ChatListener(s["login"], keep_s=400)
        self.trig = live.RateTrigger(jump=float(lcfg["jump"]), window_s=float(lcfg["rate_window_s"]),
                                     min_z=float(lcfg["min_chat_z"]),
                                     min_reaction_share=float(lcfg["min_reaction_share"]),
                                     min_reactions=int(lcfg["min_reactions"]))
        self.vod = None
        self.chat.start()

    def find_vod(self):
        if self.vod is None:
            try:
                self.vod = twitch.live_vod(self.s["login"], self.stream) or False
            except Exception:
                self.vod = None
        return self.vod or None

    def stop(self):
        self.chat.stop.set()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="print signals, don't start the clipper")
    ap.add_argument("--hours", type=float, help=argparse.SUPPRESS)
    ap.add_argument("--handover", action="store_true",
                    help="started by the previous run: watch, but stay quiet until it has stopped")
    args = ap.parse_args()
    cfg, lcfg = load_cfg()
    if not lcfg["enabled"]:
        print("The live watcher is off (live.enabled in config.yaml).")
        return
    on_github = os.environ.get("GITHUB_ACTIONS") == "true"
    if on_github and not args.handover:
        others = other_watchers()
        if others:
            print(f"A watcher is already running (run {others[0][0]}), so this one isn't needed.")
            return
    streamers = enabled_streamers(cfg)
    delay = cfg.get("chat_delay_s", 6)
    print(f"Watching {', '.join(s['name'] for s in streamers)} for chat jumping to {lcfg['jump']}x its normal "
          f"with chat reacting (LOL, CLIP IT, OMG...), checked every second.")

    started_at = time.time()
    watches = {}
    signaled = {}                     # streamer -> (day, time of last signal)
    state, next_state = None, 0.0
    slot_tries = {}
    next_check = next_log = 0.0
    end = time.time() + 3600 * (args.hours or lcfg["run_hours"])
    hard_end = end + HANDOVER_MAX_S
    # handover: the new run watches (to learn each chat's normal) but only
    # sends signals once the previous run has stopped, so nothing is sent twice
    sending, quiet_until = not (args.handover and on_github), time.time() + HANDOVER_MAX_S + 120
    replacement = False            # next run started (old run)
    next_peer = 0.0
    if not sending:
        print("Taking over from the previous run: warming up, it keeps watching meanwhile.")
    try:
        while time.time() < hard_end:
            now = time.time()
            if now >= next_peer and (not sending or (on_github and now >= end)):
                next_peer = now + 10
                if not sending:
                    others = other_watchers()
                    older = [o for o in (others or []) if o[1] > now - started_at]
                    if (others is not None and not older) or now >= quiet_until:
                        sending = True
                        print("Previous run has stopped: this run is now the one sending signals.")
                else:
                    if not replacement:
                        # a newer watcher that is already warmed up takes over (two chains become one)
                        if any(HANDOVER_WARM_S <= age < now - started_at for _, age in other_watchers() or []):
                            replacement = True
                            continue
                        replacement = start_replacement()
                        if not replacement:
                            end = hard_end      # keep going to the limit; the cron safety net follows
                    else:
                        others = other_watchers() or []
                        newer = [o for o in others if o[1] < now - started_at]
                        calm = not any(w.trig.open for w in watches.values())
                        if any(age >= HANDOVER_WARM_S for _, age in newer) and calm:
                            print("The next run is warmed up; handing over.")
                            break
            elif not on_github and now >= end:
                break
            if now >= next_state:
                state, next_state = fresh_state(), now + 300
            day = local_day(cfg)
            done = done_today(state, cfg)
            if now >= next_check:
                next_check = now + 60
                if on_github and sending:
                    start_slot(cfg, slot_tries, dry_run=args.dry_run)
                try:
                    streams = twitch.live_streams([s["login"] for s in streamers])
                except Exception as e:
                    print(f"(couldn't check who's live: {e})")
                    streams = None
                if streams is not None:
                    for login, w in list(watches.items()):
                        if login not in streams or w.stream["id"] != streams[login]["id"]:
                            print(f"{w.s['name']} went offline")
                            w.stop()
                            del watches[login]
                        else:
                            w.viewers = streams[login].get("viewer_count", w.viewers)
                    for s in streamers:
                        login = s["login"].lower()
                        if login in streams and login not in watches:
                            watches[login] = Watch(s, streams[login], lcfg)
                            print(f"{s['name']} is live: \"{streams[login].get('title', '')[:60]}\" "
                                  f"({watches[login].viewers:,} viewers)"
                                  + (" (already has a Short today)" if s["name"] in done else ""))
            if now >= next_log:
                next_log = now + (60 if watches else 600)
                stamp = f"{datetime.now(timezone.utc):%H:%M} UTC"
                if not watches:
                    print(f"{stamp}: nobody live. Done today: {', '.join(sorted(done)) or 'nobody'}")
                for w in watches.values():
                    now_rate = w.trig.rates[-1] if w.trig.rates else 0.0
                    print(f"{stamp} {w.s['name']}: {w.viewers:,} viewers, chat {now_rate:.0f}/min per 1,000 now, "
                          f"{w.trig.typical():.0f} normally, peak {w.trig.peak_rate:.0f}"
                          + (", done today" if w.s["name"] in done else "")
                          + ("" if w.chat.connected else " (chat reconnecting)"))
            for w in watches.values():
                if w.viewers < lcfg["min_viewers"]:    # tiny or just-started streams: chat per 1,000 means nothing
                    continue
                hit = w.trig.update(w.chat.window(now - 320, now), now, w.viewers)
                if not hit:
                    continue
                name = w.s["name"]
                react = f"{hit['reactions']} reactions ({hit['reaction_share']:.0%} of chat)"
                if hit.get("skipped"):
                    print(f"[{name}] chat at {hit['rate']:.0f}/min per 1,000, but only {react}: not a moment")
                    continue
                if hit["t"] - w.started < 60 * float(lcfg["skip_start_min"]):
                    print(f"[{name}] chat at {hit['rate']:.0f}/min per 1,000 with {react}, "
                          f"but the stream only just started: not a moment")
                    continue
                if not sending:
                    print(f"[{name}] chat at {hit['rate']:.0f}/min per 1,000 (the previous run handles it)")
                    continue
                login = w.s["login"]
                last = signaled.get(name)
                if name in done and not fast_ok(lcfg, state, cfg):
                    print(f"[{name}] chat at {hit['rate']:.0f}/min per 1,000, but {name} already has a Short today")
                    continue
                if last and last[0] == day and now - last[1] < 60 * lcfg["retry_after_min"]:
                    print(f"[{name}] chat at {hit['rate']:.0f}/min per 1,000, a Short is already being made")
                    continue
                blocked = live_blocked(lcfg, state, cfg, clip_runs(cfg), login)
                if blocked:
                    print(f"[{name}] chat at {hit['rate']:.0f}/min per 1,000, but {blocked}")
                    continue
                t = hit["t"] - delay - w.started
                if signal(w.s, w.stream, w.find_vod(), t, hit["rate"], hit["z"], w.viewers, args.dry_run):
                    signaled[name] = (day, now)
            time.sleep(1)
    finally:
        for w in watches.values():
            w.stop()
    print("Watcher run finished; the next run takes over.")


if __name__ == "__main__":
    main()
