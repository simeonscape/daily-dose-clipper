"""The extras that make a Short feel edited, the way the big clip channels do it.

  - sound tags   - "SCREAMS", "LAUGHING", "GASPS" on screen when it happens
                   (PANNs, the same free sound model the music check uses; if
                   it can't run, very loud shouting from the loudness)
  - chat burst   - when chat explodes at the payoff, 4 to 6 real chat lines
                   scroll up from the bottom of the lower panel like a real
                   chat, 3 on screen at a time
  - key words    - the word that carries the punchline turns yellow (Claude
                   names it in the edit call; otherwise a guess near the peak)
  - payoff zoom  - the camera punches in at the peak (drawn by editor.render)
  - message      - when the moment IS a chat message or donation, it's shown
                   big with an outline (Claude finds it in the edit call)

Everything here works on times in seconds from the start of the Short.
Settings: `captions:` and `payoff:` in config.yaml.
"""
import re

import numpy as np

# PANNs (AudioSet) labels -> what's shown on screen
SOUND_TAGS = {
    "Laughter": "LAUGHING", "Giggle": "LAUGHING", "Belly laugh": "LAUGHING", "Chuckle, chortle": "LAUGHING",
    "Screaming": "SCREAMS", "Shout": "SCREAMS", "Yell": "SCREAMS", "Battle cry": "SCREAMS",
    "Gasp": "GASPS", "Crying, sobbing": "CRYING",
    "Cheering": "CHEERING", "Applause": "CHEERING",
}
# words whisper sometimes writes for sounds: "[laughs]", "(screaming)"
TRANSCRIPT_TAGS = [(re.compile(r"laugh", re.I), "LAUGHING"), (re.compile(r"scream|yell|shout", re.I), "SCREAMS"),
                   (re.compile(r"gasp", re.I), "GASPS"), (re.compile(r"cheer|applause", re.I), "CHEERING")]

# chat lines never put on screen
BLOCK = re.compile(r"https?://|www\.|\.com\b|\bn[i1]gg|\bf[a@]gg|\bretard|\bkys\b|\brap(e|ist)\b|\bnazi", re.I)


def defaults(cfg):
    p = {"zoom": 1.3, "zoom_in_s": 0.3, "zoom_hold_s": 2.0, "chat_burst": True, "chat_lines": 6,
         "chat_show": 3, "chat_every_s": 0.4, "chat_hold_s": 1.2, "chat_ratio": 2.0, "chat_min": 8, "message": True, "message_s": 3.0}
    p.update((cfg or {}).get("payoff") or {})
    c = {"words_per_line": 1, "size": 120, "outline": 10, "shadow": 4, "sound_tags": True}
    c.update((cfg or {}).get("captions") or {})
    return p, c


# ---- sound tags ----------------------------------------------------------------

def _spans(on, step, min_s):
    out, i, n = [], 0, len(on)
    while i < n:
        if on[i]:
            j = i
            while j < n and on[j]:
                j += 1
            if (j - i) * step >= min_s:
                out.append((i * step, j * step))
            i = j
        else:
            i += 1
    return out


def tags_from_scores(scores, step, threshold=0.35, min_s=0.5):
    """`scores` = {label: per-step probabilities}. Returns [(start, end, TAG)]."""
    found = []
    by_tag = {}
    for label, arr in scores.items():
        tag = SOUND_TAGS.get(label)
        if tag is None:
            continue
        arr = np.asarray(arr, float)
        by_tag[tag] = np.maximum(by_tag.get(tag, np.zeros(len(arr))), arr) if tag in by_tag else arr
    for tag, arr in by_tag.items():
        for a, b in _spans(arr >= threshold, step, min_s):
            found.append((a, b, tag))
    return found


def tags_from_loudness(db, step, words, above_db=6.0, min_s=0.5):
    """No sound model: talking much louder than this streamer's normal talking
    (`above_db` louder than the median while words are said) = SCREAMS."""
    db = np.asarray(db, float)
    if len(db) < 4 or not words:
        return []
    talk = [db[int(s / step):max(int(s / step) + 1, int(e / step))] for s, e, _ in words]
    talk = np.concatenate([x for x in talk if len(x)]) if any(len(x) for x in talk) else db
    level = float(np.median(talk)) + above_db
    out = []
    for a, b in _spans(db >= level, step, min_s):
        if any(s < b and e > a for s, e, _ in words):
            out.append((a, b, "SCREAMS"))
    return out


def tags_from_transcript(words):
    out = []
    for s, e, w in words:
        if re.match(r"^\s*[\[(*].*[\])*]\s*$", w):
            for rx, tag in TRANSCRIPT_TAGS:
                if rx.search(w):
                    out.append((s, max(e, s + 1.0), tag))
                    break
    return out


def sound_scores(video, step=0.5):
    """PANNs probabilities for the sound-tag labels, every `step` seconds."""
    import music
    from panns_inference import labels
    audio = music._decode(video, music.SR_DETECT, 1)
    fw = music._model().inference(audio[None, :].astype(np.float32))[0]
    per = int(step * 100)
    n = int(np.ceil(len(fw) / per))
    pooled = np.array([fw[j * per:(j + 1) * per].mean(axis=0) for j in range(n)])
    return {k: pooled[:, labels.index(k)] for k in SOUND_TAGS if k in labels}


def tidy_tags(tags, dur, min_show=1.0, max_show=2.0, gap=3.0):
    """One tag at a time, shown 1 to 2 seconds, at least `gap` seconds apart."""
    out = []
    for a, b, tag in sorted(tags):
        if out and a < out[-1][1] + gap:
            continue
        b = min(dur, max(a + min_show, min(b, a + max_show)))
        if b > a:
            out.append((round(a, 2), round(b, 2), tag))
    return out


def sound_tags(video, words, db, step, cfg=None):
    """[(start, end, TAG)] for the Short. Tries the sound model, then loudness."""
    found = tags_from_transcript(words)
    try:
        found += tags_from_scores(sound_scores(video, step), step)
        how = "sound model"
    except Exception as e:
        print(f"  (sound tags: the sound model didn't run ({str(e)[:80]}); using loudness)")
        found += tags_from_loudness(db, step, words)
        how = "loudness"
    tags = tidy_tags(found, len(db) * step)
    if tags:
        print(f"  sound tags ({how}): " + ", ".join(f"{t} at {a:.1f}s" for a, _, t in tags))
    return tags


# ---- chat burst ----------------------------------------------------------------

def _readable(body):
    b = " ".join(str(body).split())
    if not b or b.startswith("!") or BLOCK.search(b):
        return None
    b = re.sub(r"@\w+\s*", "", b).strip()
    if not (2 <= len(b) <= 32) or not re.search(r"[A-Za-z0-9]", b):
        return None
    return b


def chat_burst(chat, peak, dur, p):
    """When chat exploded right after the peak (`chat_ratio` times its speed
    before the peak, at least `chat_min` messages), 4 to `chat_lines` real
    lines to show at the peak. `chat` = [(seconds into the Short, text)].
    Returns {"t", "dur", "lines"} or None."""
    if not p.get("chat_burst", True) or not chat or peak is None:
        return None
    window = [(t, b) for t, b in chat if peak - 1 <= t <= peak + 10]
    # the busiest 4 seconds after the peak (a burst is short; a long window would dilute it)
    ts = sorted(t for t, _ in window)
    rate_after = max(sum(1 for u in ts if t <= u < t + 4.0) for t in ts) / 4.0 if ts else 0.0
    # normal = chat speed before the moment (or outside its window, when the peak comes early)
    if peak > 5:
        normal = len([1 for t, _ in chat if 0 <= t < peak - 1]) / (peak - 1)
    else:
        rest = [1 for t, _ in chat if 0 <= t <= dur and not peak - 1 <= t <= peak + 10]
        normal = len(rest) / max(1.0, dur - 11)
    if len(window) < int(p.get("chat_min", 8)) or rate_after < float(p.get("chat_ratio", 2.0)) * normal * 0.999:
        return None
    from spikes import kind
    seen, picked = set(), []
    # reactions first (LOL, CLIP IT, OMG...), then everything else, in the order typed
    for want in (lambda b: kind(b) != "chat", lambda b: True):
        for t, body in window:
            b = _readable(body)
            if not b or b.lower() in seen or not want(body):
                continue
            seen.add(b.lower())
            picked.append(b)
            if len(picked) >= int(p.get("chat_lines", 6)):
                break
        if len(picked) >= int(p.get("chat_lines", 6)):
            break
    if len(picked) < 4:
        return None
    every = float(p.get("chat_every_s", 0.4))
    hold = float(p.get("chat_hold_s", 1.2))
    return {"t": round(max(0.0, peak + 0.2), 2), "lines": picked, "show": int(p.get("chat_show", 3)),
            "every": every, "hold": hold, "dur": round(every * (len(picked) - 1) + hold, 2)}


# ---- the rest ------------------------------------------------------------------

def loudest_point(db, step, lo=0.0, hi=None):
    """Fallback peak when no judge named one: the loudest moment (smoothed)."""
    db = np.asarray(db, float)
    if not len(db):
        return None
    k = max(1, int(1.5 / step))
    sm = np.convolve(db, np.ones(k) / k, mode="same")
    i0, i1 = int(lo / step), int((hi if hi is not None else len(db) * step) / step)
    seg = sm[i0:max(i0 + 1, i1)]
    return round((i0 + int(np.argmax(seg))) * step, 2)


def guess_key_words(words, peak, n=1):
    """No Claude: the longest word said around the peak counts as the key word."""
    if peak is None:
        return []
    near = [w for s, e, w in words if peak - 2.0 <= s <= peak + 1.5 and len(re.sub(r"\W", "", w)) >= 4]
    return sorted(near, key=lambda w: -len(re.sub(r"\W", "", w)))[:n]


def retime_all(fx_times, f):
    """Shift every time in the fx parts through `f` (after jump cuts)."""
    out = dict(fx_times)
    if out.get("peak") is not None:
        out["peak"] = f(out["peak"])
    if out.get("chat"):
        out["chat"] = [(f(t), b) for t, b in out["chat"]]
    if out.get("tags"):
        out["tags"] = [(f(a), f(b), tag) for a, b, tag in out["tags"] if f(b) - f(a) > 0.3]
    if out.get("message"):
        out["message"] = dict(out["message"], t=f(out["message"]["t"]))
    return out
