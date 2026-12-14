"""From a downloaded piece of stream to a finished, branded Short.

    cut the best window -> blur explicit spots -> take out music -> subtitles -> sound tags ->
    jump cuts (pauses out) -> title/hook -> pick the layout and follow the action (two-cam for
    two-person moments) -> payoff effects (zoom, chat burst, message) -> render -> check frame 0

Used by run.py (scheduled Shorts from VODs and clips) and live moments the watcher signals (run.py --live).
"""
import json
import os
import subprocess

import editor
import effects
import framing
import judge
import layout
import metadata
import music
import safety
import virality


def cut(src, start, end, out):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{start:.2f}", "-i", src, "-t", f"{end - start:.2f}",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "14", "-c:a", "aac", "-b:a", "192k", out],
                   check=True)
    return out


def best_window(seg, m_t, cfg, chat=None, seg_start=0.0, clip_ranges=(), streamer="", workdir=".", info=None):
    """Cut `seg` down to the Short. Returns (cut video, start in `seg`, notes),
    notes = {"summary", and "meta"/"layout" when Claude wrote them}.

    `m_t` is where we think the moment is (seconds into `seg`), `chat` is
    [(seconds into the VOD, text)], `seg_start` where `seg` starts in the VOD,
    `clip_ranges` [(start, end)] of viewers' clips in the VOD.
    With `smart:` on, judge.py studies the whole download and picks the cut;
    otherwise the old fixed window around the loudest point is used."""
    sc = cfg.get("smart", {}) or {}
    if sc.get("enabled", True):
        try:
            norm, skip = editor.normalize(seg, return_start=True)
            off = seg_start + skip            # where `norm` starts in the VOD
            rel_chat = [(t - off, b) for t, b in (chat or [])]
            rel_clips = [(a - off, b - off) for a, b in clip_ranges]
            try:
                j = judge.judge(norm, m_t - skip, cfg, chat_rel=rel_chat, clip_ranges=rel_clips,
                                streamer=streamer, workdir=workdir, info=info)
            except judge.TooWeak as e:
                # cut it anyway: run.py may still post the first spike if no other does better
                j = e.result
                print(f"  {j['how']}: below the bar. Cut kept in case no other spike does better "
                      f"({j['start']:.1f}-{j['end']:.1f}s)" + (f"\n  what happened: {j['summary']}" if j["summary"] else ""))
                notes = _notes(j)
                e.cut = (cut(norm, j["start"], j["end"], seg.replace(".mp4", "_cut.mp4")), j["start"] + skip, notes)
                raise
            print(f"  {j['how']}: Short is {j['start']:.1f}-{j['end']:.1f}s of the download "
                  f"(peak {j['peak']:.1f}s, {j['end'] - j['start']:.0f}s long)"
                  + (f"\n  what happened: {j['summary']}" if j["summary"] else ""))
            notes = _notes(j)
            return cut(norm, j["start"], j["end"], seg.replace(".mp4", "_cut.mp4")), j["start"] + skip, notes
        except judge.TooWeak:
            raise
        except Exception as e:
            print(f"  (smart judge failed: {e}; using the fixed window)")
    before, after = cfg["before_s"], cfg["after_s"]
    vc = cfg.get("virality", {}) or {}
    a, b = max(0.0, m_t - before), m_t + after
    peak = m_t
    if vc.get("refine", True):
        try:
            a, b, peak = virality.refine(seg, m_t, before, after, chat=chat, seg_start=seg_start,
                                         chat_delay=cfg.get("chat_delay_s", 6),
                                         search_s=vc.get("search_s", 20))
            print(f"  best window {a:.1f}-{b:.1f}s of the download (peak at {peak:.1f}s, guess was {m_t:.1f}s)")
        except Exception as e:
            print(f"  (couldn't refine the window: {e})")
    notes = {"peak": round(peak - a, 2)} if b > peak >= a else {}
    return cut(seg, a, b, seg.replace(".mp4", "_cut.mp4")), a, notes


def _notes(j):
    """What the judge found, for make_short. Times (the peak, a chat message on
    screen) are turned into seconds from the start of the cut."""
    notes = {k: j[k] for k in ("summary", "meta", "layout", "score", "how", "factors", "key_words", "duo", "guest")
             if j.get(k) is not None and j.get(k) != ""}
    if j.get("peak") is not None:
        notes["peak"] = round(float(j["peak"]) - float(j["start"]), 2)
    if j.get("message"):
        notes["message"] = dict(j["message"], t=round(max(0.0, float(j["message"]["t"]) - float(j["start"])), 2))
    return notes


def _names(cfg, s, guest=""):
    """Names that get the cyan caption colour: every streamer on the channel, and the guest."""
    out = [x.get("name", "") for x in cfg.get("streamers", [])] + [s.get("name", ""), s.get("login", "")]
    return [n for n in out + [guest] if n]


def tighten(seg, words, notes, cfg, tags):
    """Jump cuts: take out pauses longer than `cut.max_silence_s` (0.6 s) where
    nothing loud happens, like the big clip channels do. The payoff (around
    the peak) is never cut. Returns (video, words, notes, tags) on the new clock."""
    c = dict({"jump_cuts": True, "max_silence_s": 0.6, "pad_s": 0.15}, **(cfg.get("cut") or {}))
    if not c["jump_cuts"] or not words:
        return seg, words, notes, tags
    step = 0.1
    db = virality.loudness(seg, step)
    dur = len(db) * step
    peak = notes.get("peak")
    protect = [(peak - 1.0, peak + 2.5)] if peak is not None else []
    protect += [(a - 0.2, b + 0.2) for a, b, _ in tags]
    cuts = editor.quiet_gaps(words, db, step, dur, min_gap=float(c["max_silence_s"]), pad=float(c["pad_s"]),
                             protect=protect)
    if not cuts:
        print("  jump cuts: no pauses to take out")
        return seg, words, notes, tags
    keep = editor.keep_ranges(cuts, dur)
    f = editor.retimer(keep)
    out = editor.jump_cut(seg, keep, seg.replace(".mp4", "_jc.mp4"))
    removed = sum(b - a for a, b in cuts)
    print(f"  jump cuts: took out {len(cuts)} pause(s), {removed:.1f}s ({dur:.1f}s -> {dur - removed:.1f}s)")
    words = [(f(a), f(b), w) for a, b, w in words]
    moved = effects.retime_all({"peak": peak, "chat": notes.get("chat"), "message": notes.get("message"),
                                "tags": tags}, f)
    notes = dict(notes)
    for k in ("peak", "chat", "message"):
        if moved.get(k) is not None:
            notes[k] = moved[k]
    return out, words, notes, moved.get("tags") or []


def payoff_fx(seg, words, notes, cfg, s, tags):
    """The extras editor.render draws: punch-in at the peak, chat burst, the
    enlarged chat message / donation, coloured words, sound tags."""
    p, c = effects.defaults(cfg)
    step = 0.5
    db = virality.loudness(seg, step)
    dur = len(db) * step
    peak = notes.get("peak")
    if peak is None or not 0 <= peak < dur:
        peak = effects.loudest_point(db, step, lo=min(3.0, dur / 3))
    fx = {"names": _names(cfg, s, notes.get("guest", "")), "tags": tags, "duration": dur,
          "key_words": notes.get("key_words") or effects.guess_key_words(words, peak)}
    if peak is not None and float(p.get("zoom", 1.3)) > 1.0 and peak < dur - 0.5:
        fx["zoom"] = {"t": peak, "z": float(p["zoom"]), "ramp": float(p["zoom_in_s"]), "hold": float(p["zoom_hold_s"])}
    burst = effects.chat_burst(notes.get("chat"), peak, dur, p)
    if burst:
        fx["chat_burst"] = burst
    msg = notes.get("message")
    if p.get("message", True) and msg and msg.get("text") and 0 <= msg["t"] < dur - 0.5:
        fx["message"] = dict(msg, dur=float(p.get("message_s", 3.0)))
        if burst and abs(burst["t"] - msg["t"]) < float(p.get("message_s", 3.0)):
            fx.pop("chat_burst")         # one big overlay at a time: the message wins
    if notes.get("duo") and notes.get("guest"):
        fx["guest_name"] = notes["guest"]
    said = ", ".join(x for x in (
        f"zoom at {peak:.1f}s" if fx.get("zoom") else "",
        f"{len(fx['chat_burst']['lines'])} chat lines" if fx.get("chat_burst") else "",
        f"message \"{ai_short(fx['message']['text'])}\"" if fx.get("message") else "",
        "key word " + "/".join(fx["key_words"]) if fx["key_words"] else "") if x)
    print("  payoff: " + (said or "none"))
    return fx


def ai_short(t, n=40):
    t = " ".join(str(t).split())
    return t if len(t) <= n else t[: n - 1] + "…"


def make_short(s, seg, msgs, cfg, tag, outdir, workdir, clip_title="", notes=None, recent=(), recent_hooks=()):
    """Render the Short for streamer `s` from `seg` (already cut to length).
    `notes` comes from best_window (Claude's title/layout, the peak, key words,
    a chat message to show; run.py adds the timed chat), `recent` are recently
    posted titles, so none is reused. Returns (video path, metadata dict)."""
    notes = notes or {}
    seg = editor.normalize(seg)
    os.makedirs(outdir, exist_ok=True)
    out = os.path.join(outdir, f"{tag}.mp4")
    p, capcfg = effects.defaults(cfg)

    seg, safety_report = safety.censor(seg, cfg.get("safety", {}) or {},
                                       debug_path=out.replace(".mp4", "_blurred.jpg"))
    seg, music_report = music.strip(seg, cfg.get("music", {}) or {})

    words, text = editor.transcribe(seg, cfg.get("whisper_model", "small"))
    tags = []
    if capcfg.get("sound_tags", True):
        try:
            tags = effects.sound_tags(seg, words, virality.loudness(seg, 0.5), 0.5, cfg)
        except Exception as e:
            print(f"  (no sound tags: {e})")
    try:
        seg, words, notes, tags = tighten(seg, words, notes, cfg, tags)
    except Exception as e:
        print(f"  (jump cuts failed: {e}; keeping the pauses)")
    stream_url = f"https://twitch.tv/{s['login']}"
    meta = metadata.write_metadata(s["name"], "Twitch", stream_url, text, msgs,
                                   channel=cfg["channel_name"], seed=tag, clip_title=clip_title,
                                   summary=notes.get("summary"), ai_meta=notes.get("meta"),
                                   recent=recent, recent_hooks=recent_hooks, cfg=cfg)

    lay = layout.find_layout(seg, override=s.get("cam"), debug_path=out.replace(".mp4", "_camera.jpg"))
    lcfg = dict(cfg.get("layout", {}) or {})
    for k in ("follow", "game_zoom", "min_cam_width"):
        if k in s:
            lcfg[k] = s[k]
    override = s.get("layout") or lcfg.get("force")
    if not override and notes.get("duo") and lcfg.get("duo", True):
        # two people: find the other person on screen for the stacked two-cam layout
        try:
            guest = layout.find_guest(seg, lay)
        except Exception as e:
            guest = None
            print(f"  (couldn't look for the other person: {e})")
        if guest:
            lay = dict(lay, guest=guest)
            override = "duo"
            print(f"  two-person moment{' with ' + notes['guest'] if notes.get('guest') else ''}: stacked two-cam layout")
        else:
            print("  two-person moment, but the other person isn't on screen: usual layout")
    if not override and notes.get("layout"):
        # Claude's choice, if this clip's camera check agrees there's a camera to show
        small = lay.get("cam") and lay["cam"][2] * 1920 / lay["size"][0] < lcfg.get("min_cam_width", 300)
        if notes["layout"] == "split" and small:
            print("  (Claude chose split, but the facecam is too small for it; built-in choice)")
        elif lay.get("cam") or (notes["layout"] == "cam" and lay["mode"] == "cam"):
            override = notes["layout"]
            print(f"  Claude chose the {override} layout")
    if override == "game" and lay["mode"] == "split":
        override = "pip"            # old setting: keep the game big, still show the cam
    if override == "cam" and lay["mode"] == "split":
        lay = dict(lay, mode="cam")
    plan = framing.plan(seg, lay, lcfg, override=override)
    print(f"  layout: {plan['mode']} ({plan['why']})")
    fx = payoff_fx(seg, words, notes, cfg, s, tags)
    editor.render(seg, out, meta["hook"], s["name"], words, plan, login=s["login"], workdir=workdir,
                  fx=fx, captions=capcfg)
    meta["layout"] = plan["mode"]
    meta["safety"] = safety_report
    meta["music"] = music_report
    meta["edit"] = {"peak": fx.get("zoom", {}).get("t"), "chat_burst": (fx.get("chat_burst") or {}).get("lines"),
                    "message": (fx.get("message") or {}).get("text"), "tags": [t for _, _, t in fx.get("tags", [])],
                    "key_words": fx.get("key_words")}
    with open(out.replace(".mp4", ".json"), "w") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)
    print(f"  rendered {os.path.basename(out)}\n  title: {meta['title']}\n  hook:  {meta['hook']}")
    return out, meta
