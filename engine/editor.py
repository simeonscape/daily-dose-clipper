"""Turn a raw 16:9 stream segment into a branded vertical Short.

Layout (1080x1920, orange brand):
  top     - the streamer's picture and name, then the hook in big white text
  split   - when the stream has a facecam: the camera on top, the whole
            screen below, subtitles on the line between them
  pip     - gameplay in one tall panel that follows the action, the facecam
            as a small box in its corner
  cam     - full-screen camera (Just Chatting): one tall panel following the face
  game    - no camera: one big panel following the action
  duo     - two people (a call, collab, raid or a guest in the room): the
            streamer's camera on top, the other person's below
framing.py decides which one fits each clip and how to crop.
  bottom  - small channel chip, under where YouTube shows its title
"""
import os
import re
import subprocess
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(HERE, "..", "assets")
W, H = 1080, 1920
ORANGE = (217, 119, 87)
DARK = (193, 95, 64)
INK = (150, 66, 40)
BLACK = os.path.join(ASSETS, "InterDisplay-Black.otf")
SEMI = os.path.join(ASSETS, "InterDisplay-SemiBold.otf")

PX, PW = 30, 1020              # panels: left edge and width
TOP = 350                      # first panel starts here
CAM_H = 680                    # split: camera panel height (aspect 1.5)
GAME_H = 574                   # split: whole screen, 16:9
GAP = 26
DUO_H = 640                    # duo: two cams stacked, the streamer on top, the other person below
SINGLE_H = {"cam": 1264, "game": 1020, "pip": 1264}
BUBBLE = (440, 330)            # pip: the facecam box in the corner
BORDER = 8


def panel_boxes(mode):
    """{name: (x, y, w, h)} of the video panels, drawn in this order."""
    if mode == "split":
        return {"cam": (PX, TOP, PW, CAM_H), "game": (PX, TOP + CAM_H + GAP, PW, GAME_H)}
    if mode == "duo":
        return {"cam": (PX, TOP, PW, DUO_H), "guest": (PX, TOP + DUO_H + GAP, PW, DUO_H)}
    h = SINGLE_H.get(mode, SINGLE_H["game"])
    boxes = {"main": (PX, TOP, PW, h)}
    if mode == "pip":
        bw, bh = BUBBLE
        boxes["bubble"] = (PX + 28, TOP + h - 28 - bh, bw, bh)
    return boxes


def panels(mode):
    """[(x, y, w, h)] for the framed panels, and the y where subtitles are centred."""
    if mode == "split":
        b = panel_boxes(mode)
        return [b["cam"], b["game"]], TOP + CAM_H + GAP // 2
    if mode == "duo":
        b = panel_boxes(mode)
        return [b["cam"], b["guest"]], TOP + DUO_H + GAP // 2
    h = SINGLE_H.get(mode, SINGLE_H["game"])
    if mode == "pip":
        sub_y = TOP + h - 28 - BUBBLE[1] - 100
    else:
        sub_y = TOP + h - 230 if mode == "cam" else TOP + h + 110
    return [(PX, TOP, PW, h)], sub_y


def _circle(img, size):
    img = img.convert("RGBA").resize((size * 3, size * 3), Image.LANCZOS)
    m = Image.new("L", img.size, 0)
    ImageDraw.Draw(m).ellipse((0, 0, img.size[0], img.size[1]), fill=255)
    img.putalpha(m)
    return img.resize((size, size), Image.LANCZOS)


def _fit_lines(d, text, font_path, max_w, max_lines, max_h, start, stop):
    for size in range(start, stop, -4):
        f = ImageFont.truetype(font_path, size)
        lines, cur = [], ""
        for word in text.split():
            trial = (cur + " " + word).strip()
            if d.textlength(trial, font=f) <= max_w:
                cur = trial
            else:
                lines.append(cur); cur = word
        lines.append(cur)
        if (len(lines) <= max_lines and len(lines) * size * 1.05 <= max_h
                and all(d.textlength(l, font=f) <= max_w for l in lines)):
            return f, size, lines
    return f, size, lines


def make_background(path, hook, streamer, mode, login=None, channel="DAILY DOSE OF STREAMERS"):
    """Static layer: orange, streamer badge, hook, white frames for the video panels."""
    img = Image.new("RGB", (W, H), ORANGE)
    band = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(band)
    for i in range(-4, 10):
        x = i * 260
        d.polygon([(x, 0), (x + 80, 0), (x + 80 - 700, H), (x - 700, H)], fill=26)
    img.paste(DARK, (0, 0), band.filter(ImageFilter.GaussianBlur(2)))
    d = ImageDraw.Draw(img)

    # streamer badge: their picture + name, so viewers see who it is right away
    pic_path = os.path.join(ASSETS, "streamers", f"{login}.png") if login else None
    f_name = ImageFont.truetype(BLACK, 52)
    name_w = d.textlength(streamer, font=f_name)
    pic = 120 if pic_path and os.path.exists(pic_path) else 0
    pill_h = 86
    total = (pic - 26 if pic else 0) + name_w + 64
    bx = int((W - total) / 2)
    by = 60
    px0 = bx + (pic - 26 if pic else 0)
    d.rounded_rectangle((px0, by + (pic - pill_h) // 2 if pic else by, px0 + name_w + 64,
                         (by + (pic - pill_h) // 2 if pic else by) + pill_h), radius=pill_h // 2, fill=(255, 255, 255))
    name_cy = by + pic // 2 if pic else by + pill_h // 2
    d.text((px0 + (26 if pic else 0) + 32, name_cy), streamer, font=f_name, fill=INK, anchor="lm")
    if pic:
        ring = Image.new("RGBA", (pic + 12, pic + 12), (0, 0, 0, 0))
        ImageDraw.Draw(ring).ellipse((0, 0, pic + 11, pic + 11), fill=(255, 255, 255, 255))
        img.paste(ring, (bx - 6, by - 6), ring)
        c = _circle(Image.open(pic_path), pic)
        img.paste(c, (bx, by), c)

    # hook: biggest size that fits in two lines between badge and video
    hook = (hook or "").upper().strip()
    top, bottom = by + max(pic, pill_h) + 14, TOP - 18
    f, size, lines = _fit_lines(d, hook, BLACK, W - 90, 2, bottom - top, 92, 46)
    lh = size * 1.05
    y = top + (bottom - top - lh * len(lines)) / 2
    for line in lines:
        d.text((W / 2 + 4, y + 6), line, font=f, fill=(120, 55, 35), anchor="ma")
        d.text((W / 2, y), line, font=f, fill=(255, 255, 255), anchor="ma")
        y += lh

    # white frames behind the video panels
    boxes, sub_y = panels(mode)
    for x0, y0, bw, bh in boxes:
        d.rounded_rectangle((x0 - 8, y0 - 8, x0 + bw + 8, y0 + bh + 8), radius=26, fill=(255, 255, 255))

    # small channel chip near the bottom
    last = boxes[-1][1] + boxes[-1][3]
    logo = _circle(Image.open(os.path.join(ASSETS, "logo.png")), 56)
    f_chip = ImageFont.truetype(SEMI, 26)
    tw = d.textlength(channel, font=f_chip)
    cw = 56 + 14 + tw + 26
    cx, cy = int((W - cw) / 2), max(last + 40, 1660) if mode in ("split", "duo") else last + 230
    cy = min(cy, H - 120)
    d.rounded_rectangle((cx - 6, cy - 6, cx + cw, cy + 62), radius=34, fill=(255, 255, 255))
    img.paste(logo, (cx, cy), logo)
    d.text((cx + 70, cy + 28), channel, font=f_chip, fill=INK, anchor="lm")
    img.save(path)
    return sub_y


def _ass_time(t):
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


# ASS colours are &HBBGGRR
YELLOW = "&H0000E6FF&"      # the key word
CYAN = "&H00FFE500&"        # names and numbers
WHITE = "&H00FFFFFF&"
NUMBER_WORDS = {"zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
                "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen",
                "nineteen", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety",
                "hundred", "thousand", "million", "billion", "first", "second", "third", "half", "double"}
CAP = {"size": 120, "max_w": 960, "outline": 10, "shadow": 4, "pop": True}


def _clean(w):
    """A transcript word as it's shown: capitals, no commas/full stops/brackets."""
    w = w.strip().upper().replace("{", "").replace("}", "").replace("\\", "")
    return w.strip(".,;:\"()[]") or w


def _bare(w):
    return re.sub(r"[^a-z0-9$%']", "", w.lower())


def word_kinds(words, names=(), key_words=()):
    """Per word: "key" (yellow), "name" (cyan: people and numbers) or "".

    names     - known names (the streamer, the guest, other streamers)
    key_words - the words that carry the punchline (Claude picks them in the
                edit call; without Claude the caller passes a guess)."""
    name_set = {_bare(p) for n in names for p in str(n).split() if len(_bare(p)) >= 2}
    keys = {_bare(k) for k in key_words if _bare(k)}
    out = []
    for i, (_, _, w) in enumerate(words):
        b = _bare(w)
        raw = w.strip()
        prev = words[i - 1][2].strip() if i else "."
        sentence_start = prev.endswith((".", "!", "?"))
        if b and b in keys:
            out.append("key")
        elif b and (b in name_set or re.search(r"\d", b) or b in NUMBER_WORDS
                    or (raw[:1].isupper() and not sentence_start and b not in ("i", "im", "ill", "ive", "id")
                        and len(b) >= 3)):
            out.append("name")
        else:
            out.append("")
    return out


def group_words(words, per_line=1):
    """Caption groups: `per_line` words each (1 = one word at a time), but two
    very short words ride together ("I AM", "OH MY") so it doesn't flicker.
    Returns [[index, ...], ...]."""
    groups, i = [], 0
    while i < len(words):
        g = list(range(i, min(len(words), i + max(1, per_line))))
        nxt = g[-1] + 1
        if (per_line == 1 and nxt < len(words) and len(_bare(words[i][2])) <= 3
                and len(_bare(words[nxt][2])) <= 3 and words[nxt][0] - words[i][1] < 0.25
                and not words[i][2].strip().endswith((".", "!", "?", ","))):
            g.append(nxt)
        groups.append(g)
        i = g[-1] + 1
    return groups


def _fit_size(text, size, max_w, spacing=3):
    f = ImageFont.truetype(BLACK, size)
    w = f.getlength(text) + spacing * len(text)
    return size if w <= max_w else max(48, int(size * max_w / w))


def caption_events(words, center_y, per_line=1, names=(), key_words=(), style=None):
    """Dialogue lines for the spoken words: one (or two short) words at a time,
    big, popping in, the key word yellow, names and numbers cyan."""
    st = dict(CAP, **(style or {}))
    kinds = word_kinds(words, names, key_words)
    groups = group_words(words, per_line)
    lines = []
    for gi, g in enumerate(groups):
        s = words[g[0]][0]
        e = words[g[-1]][1]
        nxt = words[groups[gi + 1][0]][0] if gi + 1 < len(groups) else None
        end = nxt if nxt is not None and nxt - e < 0.5 else e + 0.15
        end = max(end, s + 0.12)
        parts = []
        for k in g:
            txt = _clean(words[k][2])
            col = YELLOW if kinds[k] == "key" else CYAN if kinds[k] == "name" else WHITE
            parts.append(txt if col == WHITE else f"{{\\c{col}}}{txt}{{\\c{WHITE}}}")
        plain = " ".join(_clean(words[k][2]) for k in g)
        size = _fit_size(plain, int(st["size"]), int(st["max_w"]))
        pop = "\\fscx118\\fscy118\\t(0,90,\\fscx100\\fscy100)" if st.get("pop", True) else ""
        pos = f"{{\\an5\\pos({W // 2},{int(center_y)})\\fs{size}{pop}}}"
        lines.append(f"Dialogue: 1,{_ass_time(s)},{_ass_time(end)},Cap,,0,0,0,,{pos}{' '.join(parts)}")
    return lines


def _wrap(text, size, max_w, max_lines=4):
    f = ImageFont.truetype(BLACK, size)
    lines, cur = [], ""
    for w in text.split():
        trial = (cur + " " + w).strip()
        if f.getlength(trial) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur); cur = w
    lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(".,") + "…"
    return lines


def fx_events(fx, boxes, sub_y):
    """Dialogue lines for the extras over the video: sound tags ("SCREAMS"),
    the chat burst at the payoff, an enlarged chat message / donation, and the
    guest's name in the two-cam layout. `fx` comes from pipeline.make_short."""
    fx = fx or {}
    out = []
    esc = lambda t: str(t).replace("{", "(").replace("}", ")").replace("\\", "/").replace("\n", " ")
    for a, b, label in fx.get("tags") or []:
        out.append(f"Dialogue: 2,{_ass_time(a)},{_ass_time(b)},Tag,,0,0,0,,"
                   f"{{\\an5\\pos({W // 2},{int(sub_y - 150)})\\fad(60,120)}}{esc(label)}")
    # the area "over the game": the lower panel in split/duo, the lower part of a single panel
    area = boxes.get("game") or boxes.get("guest") or boxes.get("main")
    ax, ay, aw, ah = area
    if "main" in boxes:
        ay, ah = ay + ah * 0.35, ah * 0.6
    burst = fx.get("chat_burst")
    if burst:
        out += chat_events(burst, boxes, area, esc)
    msg = fx.get("message")
    if msg and msg.get("text"):
        lines = _wrap(esc(msg["text"]), 72, aw - 120)
        cy = ay + ah / 2
        a, b = msg["t"], msg["t"] + msg.get("dur", 3.0)
        txt = "\\N".join(lines)
        for layer, style in ((4, "MsgBorder"), (5, "Msg")):
            out.append(f"Dialogue: {layer},{_ass_time(a)},{_ass_time(b)},{style},,0,0,0,,"
                       f"{{\\an5\\pos({W // 2},{int(cy)})\\fscx60\\fscy60\\t(0,120,\\fscx100\\fscy100)}}{txt}")
    if fx.get("guest_name") and "guest" in boxes:
        gx, gy, _, _ = boxes["guest"]
        out.append(f"Dialogue: 2,{_ass_time(0)},{_ass_time(fx.get('duration', 600))},Label,,0,0,0,,"
                   f"{{\\an7\\pos({gx + 26},{gy + 22})}}{esc(fx['guest_name']).upper()}")
    return out


CHAT_SIZE = 58


def chat_events(burst, boxes, area, esc=str):
    """The chat burst as a real chat: each message comes in at the bottom of
    the lower panel and pushes the older ones up; at most `burst["show"]` (3)
    are on screen at once, the oldest leaving at the top. Everything is
    clipped to the panel, so nothing spills over its border."""
    ax, ay, aw, ah = boxes.get("game") or boxes.get("guest") or area
    msgs = burst["lines"]
    show = int(burst.get("show", 3))
    every = float(burst.get("every", 0.4))
    t0 = burst["t"]
    end = t0 + every * (len(msgs) - 1) + float(burst.get("hold", 1.2))
    gap = 16
    max_w = aw - 2 * 34 - 40                    # 34 px margin each side, 20 px box padding each side
    sizes = [_fit_size(m, CHAT_SIZE, max_w, spacing=0) for m in msgs]
    row = CHAT_SIZE + 2 * 14 + gap              # one message's height, box included
    x = ax + 34 + 14
    bottom = ay + ah - 34 - 14                  # baseline of the newest message
    clip = f"\\clip({ax},{ay},{ax + aw},{ay + ah})"
    out = []
    for i, m in enumerate(msgs):
        for k in range(show):                    # k = how many newer messages are below it
            a = t0 + every * (i + k)
            if a >= end:
                break
            b = min(end, t0 + every * (i + k + 1)) if i + k + 1 < len(msgs) else end
            y = bottom - row * k
            if k == 0:
                anim = f"\\move({x},{bottom + row // 2},{x},{y},0,120)\\fad(100,0)"
            else:
                anim = f"\\move({x},{y + row},{x},{y},0,120)"
            if k == show - 1 or b == end:
                anim += f"\\fad(0,{150 if b == end else 120})"
            out.append(f"Dialogue: 3,{_ass_time(a)},{_ass_time(b)},Chat,,0,0,0,,"
                       f"{{\\an1{anim}{clip}\\fs{sizes[i]}}}{esc(m)}")
            if b == end:
                break                            # no newer message: it stays where it is until the end
    return out


def make_subtitles(words, path, center_y, words_per_line=1, names=(), key_words=(), fx=None, boxes=None,
                   style=None):
    """Captions and overlays. `words` is a list of (start, end, text)."""
    st = dict(CAP, **(style or {}))
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,Inter Display Black,{int(st['size'])},&H00FFFFFF,&H00FFFFFF,&H00000000,&H78000000,0,0,0,0,100,100,3,0,1,{st['outline']},{st['shadow']},5,40,40,0,1
Style: Tag,Inter Display Black,62,&H00141414,&H00141414,&H0000E6FF,&H64000000,0,0,0,0,100,100,4,0,3,14,0,5,40,40,0,1
Style: Chat,Inter Display Black,58,&H00141414,&H00141414,&H00FFFFFF,&H50000000,0,0,0,0,100,100,0,0,3,14,4,7,40,40,0,1
Style: MsgBorder,Inter Display Black,72,&H00141414,&H00141414,&H00141414,&H00000000,0,0,0,0,100,100,0,0,3,30,0,5,40,40,0,1
Style: Msg,Inter Display Black,72,&H00141414,&H00141414,&H00FFFFFF,&H00000000,0,0,0,0,100,100,0,0,3,22,0,5,40,40,0,1
Style: Label,Inter Display Black,40,&H00284296,&H00284296,&H00FFFFFF,&H00000000,0,0,0,0,100,100,1,0,3,10,0,7,40,40,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = caption_events(words, center_y, words_per_line, names, key_words, st)
    lines += fx_events(fx, boxes or panel_boxes("split"), center_y)
    with open(path, "w", encoding="utf-8") as f:
        f.write(head + "\n".join(lines) + "\n")


def _probe(args, path):
    return subprocess.run(["ffprobe", "-v", "error", *args, "-of", "json", path],
                          capture_output=True, text=True, check=True).stdout


def normalize(segment, return_start=False):
    """Make video and sound start together at 0, with a picture on the first frame.

    Downloaded stream parts often start mid-way through a group of video
    frames: the first few seconds of video can't be decoded (no keyframe yet)
    while the sound plays from the very start. The old fix re-timed picture
    and sound separately, which moved the sound 2 to 5 seconds late. Now both
    are cut at the first real picture (or the start of the sound, whichever
    is later) with one shared clock, so they stay in sync."""
    import json
    info = json.loads(_probe(["-show_entries", "stream=codec_type,start_time:format=start_time"], segment))
    fmt0 = float((info.get("format") or {}).get("start_time") or 0)
    a0 = next((float(st["start_time"]) for st in info.get("streams", [])
               if st.get("codec_type") == "audio" and st.get("start_time") not in (None, "N/A")), fmt0)
    # the first frame that actually decodes
    frames = json.loads(_probe(["-select_streams", "v:0", "-read_intervals", "%+#1",
                                "-show_entries", "frame=pts_time,best_effort_timestamp_time"], segment))
    f0 = (frames.get("frames") or [{}])[0]
    v0 = float(f0.get("pts_time") or f0.get("best_effort_timestamp_time") or fmt0)
    start = max(0.0, max(v0, a0) - fmt0) + 0.05
    fixed = segment.replace(".mp4", "_n.mp4")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{start:.3f}", "-i", segment,
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "14", "-c:a", "aac", "-b:a", "192k",
                    "-avoid_negative_ts", "make_zero", fixed], check=True)
    return (fixed, start) if return_start else fixed


def transcribe(video, model_size="small"):
    """Word timestamps with faster-whisper. Returns (words, full_text)."""
    import numpy as np
    from faster_whisper import WhisperModel
    # Decode the audio with ffmpeg ourselves (16 kHz mono), so faster-whisper
    # doesn't depend on whichever PyAV version pip happened to install.
    pcm = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", video,
                          "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    audio = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768.0
    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    segs, _ = model.transcribe(audio, word_timestamps=True, vad_filter=True)
    words, text = [], []
    for seg in segs:
        text.append(seg.text.strip())
        for w in seg.words or []:
            words.append((w.start, w.end, w.word))
    return words, " ".join(text)


def _upscale(src_w, w, h):
    """Scale a crop to its panel. A small webcam gets blown up a lot, so clean up
    compression noise first and sharpen after, which keeps faces crisp."""
    f = w / max(1, src_w)
    if f <= 1.15:
        return f"scale={w}:{h}:flags=lanczos,setsar=1"
    amount = min(1.4, 0.5 + 0.35 * f)
    return (f"hqdn3d=1.5:1.5:4:4,scale={w}:{h}:flags=lanczos,"
            f"unsharp=5:5:{amount:.2f}:5:5:0,setsar=1")


def _crop_chain(c, bw, bh):
    """ffmpeg filters for one panel from a framing.plan() crop."""
    if c.get("whole"):
        return f"crop='min(iw,ih*16/9)':'min(ih,iw*9/16)',scale={bw}:{bh}:flags=lanczos,setsar=1"
    lift = ",eq=gamma=1.7:saturation=1.1" if c.get("lift") else ""
    return f"crop={c['w']}:{c['h']}:x='{c['x']}':y='{c['y']}',{_upscale(c['src_w'], bw, bh)}{lift}"


def _start_times(path):
    """(video start, audio start) in seconds: often not 0 after a cut."""
    import json
    info = json.loads(_probe(["-show_entries", "stream=codec_type,start_time"], path))
    v = a = 0.0
    for st in info.get("streams", []):
        t = st.get("start_time")
        t = float(t) if t not in (None, "N/A") else 0.0
        if st.get("codec_type") == "video":
            v = t
        elif st.get("codec_type") == "audio":
            a = t
    return v, a


def zoom_expr(peak, zoom=1.3, ramp=0.3, hold=2.0, back=0.25):
    """zoompan's zoom over time (`it` = seconds): 1.0, punching in to `zoom`
    over `ramp` seconds at `peak`, held, then easing back."""
    z = zoom - 1.0
    p, r, h, b = peak, ramp, hold, back
    up = f"(1+{z:.3f}*(1-cos(PI*(it-{p:.3f})/{r:.3f}))/2)"
    down = f"(1+{z:.3f}*(1+cos(PI*(it-{p + r + h:.3f})/{b:.3f}))/2)"
    return (f"if(lt(it,{p:.3f}),1,if(lt(it,{p + r:.3f}),{up},if(lt(it,{p + r + h:.3f}),{1 + z:.3f},"
            f"if(lt(it,{p + r + h + b:.3f}),{down},1))))")


def _zoom_chain(bw, bh, zoom):
    """Punch-in on one panel: `zoom` = {"t": seconds, "z": 1.3, "ramp": 0.3, "hold": 2.0}."""
    e = zoom_expr(zoom["t"], zoom.get("z", 1.3), zoom.get("ramp", 0.3), zoom.get("hold", 2.0))
    return (f",fps=30,zoompan=z='{e}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=1:s={bw}x{bh}:fps=30,setsar=1")


def first_frame_blank(path, boxes, white=245, share=0.97):
    """True when frame 0 shows an empty (white) panel: the video hadn't started yet.
    Each panel is checked; a real picture is never 97% pure white."""
    import numpy as np
    raw = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", path, "-frames:v", "1",
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
    img = np.frombuffer(raw, np.uint8)
    if img.size < W * H * 3:
        return True
    img = img[: W * H * 3].reshape(H, W, 3)
    for x, y, w, h in boxes.values():
        p = img[y + 10:y + h - 10, x + 10:x + w - 10]
        if p.size and float((p.min(axis=2) >= white).mean()) >= share:
            return True
    return False


def check_first_frame(out, boxes, tries=30):
    """Make sure the Short's very first frame shows the video, not empty panels.
    If it doesn't, drop the leading frames up to the first good one. Raises if
    no good frame comes within `tries` frames, so a broken render is never uploaded."""
    if not first_frame_blank(out, boxes):
        return out
    print("  frame 0 shows empty panels: trimming the start")
    for n in range(1, tries + 1):
        t = n / 30.0
        fixed = out.replace(".mp4", "_f0.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t:.3f}", "-i", out,
                        "-c:v", "libx264", "-preset", "medium", "-crf", "16", "-c:a", "aac", "-b:a", "192k",
                        "-movflags", "+faststart", fixed], check=True)
        if not first_frame_blank(fixed, boxes):
            os.replace(fixed, out)
            return out
    raise RuntimeError("the first frame of the Short is empty (white panels); not uploading it")


def render(segment, out, hook, streamer, words, plan, login=None, workdir=None, fx=None, captions=None):
    """`plan` comes from framing.plan(): the layout and how to crop each panel.
    `fx` (optional, from pipeline.make_short): {"zoom": {...}, "chat_burst": {...},
    "message": {...}, "tags": [...], "names": [...], "key_words": [...], "guest_name": ...}.
    `captions`: the `captions:` settings (size, words_per_line, outline)."""
    workdir = workdir or os.path.dirname(os.path.abspath(out))
    fx = fx or {}
    cap = dict(captions or {})
    bg = os.path.join(workdir, "bg.png")
    ass = os.path.join(workdir, "subs.ass")
    mode = plan["mode"]
    sub_y = make_background(bg, hook, streamer, mode, login=login)
    boxes = panel_boxes(mode)
    make_subtitles(words, ass, sub_y, words_per_line=int(cap.get("words_per_line", 1)),
                   names=fx.get("names", ()), key_words=fx.get("key_words", ()), fx=fx, boxes=boxes,
                   style={k: cap[k] for k in ("size", "outline", "shadow", "pop") if k in cap})
    names = [n for n in boxes if n in plan["crops"]]
    # Frame 0 fix: a cut's video often starts a few hundredths of a second after
    # 0 (and after the sound). The background is there from 0, so the first
    # frames showed empty white panels. Start the video's clock at 0 and repeat
    # its first frame for that gap (tpad clone), so it stays in sync with the sound.
    v0, a0 = _start_times(segment)
    lead = max(0.0, v0 - min(v0, a0))
    head = "[0:v]setpts=PTS-STARTPTS" + (f",tpad=start_mode=clone:start_duration={lead:.3f}" if lead > 0.001 else "")
    parts = [head + (f",split={len(names)}" + "".join(f"[s{i}]" for i in range(len(names))) if len(names) > 1
                     else "[s0]")]
    zoom = fx.get("zoom")
    zoom_panel = "cam" if "cam" in names and mode in ("split", "duo") else "main" if "main" in names else None
    for i, n in enumerate(names):
        bw, bh = boxes[n][2], boxes[n][3]
        z = _zoom_chain(bw, bh, zoom) if zoom and n == zoom_panel else ""
        parts.append(f"[s{i}]{_crop_chain(plan['crops'][n], bw, bh)}{z}[p{i}]")
    cur = "[1:v]"
    for i, n in enumerate(names):
        x0, y0, bw, bh = boxes[n]
        nxt = f"[o{i}]"
        parts.append(f"{cur}[p{i}]overlay={x0}:{y0}:shortest=1:eof_action=endall{nxt}")
        cur = nxt
    post = []
    if "bubble" in names:
        x0, y0, bw, bh = boxes["bubble"]
        post.append(f"drawbox=x={x0 - BORDER}:y={y0 - BORDER}:w={bw + 2 * BORDER}:h={bh + 2 * BORDER}"
                    f":color=white:t={BORDER}")
    post.append(f"subtitles='{ass}':fontsdir='{ASSETS}',format=yuv420p[out]")
    parts.append(f"{cur}{','.join(post)}")
    vf = ";".join(parts)
    af = "asetpts=PTS-STARTPTS" + (f",adelay={int((a0 - min(v0, a0)) * 1000)}:all=1" if a0 > v0 + 0.001 else "")
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", segment, "-loop", "1", "-i", bg,
        "-filter_complex", vf, "-map", "[out]", "-map", "0:a?",
        "-af", af + ",loudnorm=I=-14:TP=-1.5:LRA=11",
        "-c:v", "libx264", "-preset", "slow", "-crf", "16", "-r", "30",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest", out,
    ]
    subprocess.run(cmd, check=True)
    check_first_frame(out, boxes)
    return out


# ---- jump cuts: take the dead air out ---------------------------------------

def quiet_gaps(words, db, step, dur, min_gap=0.6, pad=0.15, protect=(), quiet_db=None):
    """Spans to cut: pauses between words longer than `min_gap` where the sound
    is also quiet (so a laugh, scream or explosion without words is kept),
    plus a quiet lead-in before the first word. Never inside `protect` spans
    (the payoff). Returns [(start, end)] seconds, each already trimmed by `pad`."""
    import numpy as np
    if not words:
        return []
    db = np.asarray(db, float)
    if quiet_db is None:
        quiet_db = float(np.median(db)) + 1.0 if len(db) else -20.0
    cand = [(0.0, words[0][0])] + [(words[i][1], words[i + 1][0]) for i in range(len(words) - 1)]
    out = []
    for a, b in cand:
        if b - a <= min_gap:
            continue
        a2, b2 = (a if a == 0.0 else a + pad), b - pad
        if b2 - a2 <= 0.2:
            continue
        if any(a2 < pb and b2 > pa for pa, pb in protect):
            continue
        i, j = int(a2 / step), max(int(a2 / step) + 1, int(np.ceil(b2 / step)))
        seg = db[i:j]
        if len(seg) and float(np.percentile(seg, 90)) > quiet_db:
            continue          # something loud is happening in the pause: keep it
        out.append((round(a2, 2), round(min(b2, dur), 2)))
    return out


def keep_ranges(cuts, dur):
    """The parts of a `dur`-second clip left after removing `cuts`."""
    keep, t = [], 0.0
    for a, b in sorted(cuts):
        if a > t:
            keep.append((t, a))
        t = max(t, b)
    if t < dur:
        keep.append((t, dur))
    return [(round(a, 3), round(b, 3)) for a, b in keep if b - a > 0.04]


def retimer(keep):
    """A function: time in the original clip -> time in the jump-cut clip.
    A time inside a removed pause maps to where the next kept part starts."""
    def f(t):
        acc = 0.0
        for a, b in keep:
            if t < a:
                return acc
            if t <= b:
                return acc + (t - a)
            acc += b - a
        return acc
    return f


def jump_cut(video, keep, out):
    """Keep only the `keep` spans of `video` (picture and sound together)."""
    sel = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in keep)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", video,
                    "-vf", f"select='{sel}',setpts=N/FRAME_RATE/TB",
                    "-af", f"aselect='{sel}',asetpts=N/SR/TB",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "14", "-c:a", "aac", "-b:a", "192k", out],
                   check=True)
    return out
