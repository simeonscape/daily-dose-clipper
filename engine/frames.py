"""Contact sheets: let Claude SEE the ~2 minutes around a moment.

A frame every `smart.frames.every_s` seconds (default 4 s, so about 30
frames for 2 minutes), each stamped with its time, tiled 3 across and 4 down
into a few JPEG sheets. Small enough to be cheap (each sheet is roughly
1,500 tokens), big enough to read faces, the game and on-screen text.
"""
import os
import subprocess

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONT = os.path.join(HERE, "assets", "InterDisplay-SemiBold.otf")


def settings(cfg):
    f = {"enabled": True, "every_s": 4, "max_sheets": 3, "cols": 3, "rows": 4, "width": 400}
    f.update(((cfg or {}).get("smart") or {}).get("frames") or {})
    return f


def _duration(video):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=nw=1:nk=1", video], capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def contact_sheets(video, cfg, outdir, tag="frames"):
    """[(sheet path)] covering the whole video, or [] if frames are off / fail."""
    f = settings(cfg)
    if not f["enabled"]:
        return []
    dur = _duration(video)
    if dur <= 0:
        return []
    per = int(f["cols"]) * int(f["rows"])
    step = max(float(f["every_s"]), dur / (per * int(f["max_sheets"])))   # never more than max_sheets
    w = int(f["width"]) // 2 * 2
    h = int(w * 9 / 16) // 2 * 2
    os.makedirs(outdir, exist_ok=True)
    frames, t = [], step / 2
    while t < dur:
        p = os.path.join(outdir, f"{tag}_{len(frames):03d}.jpg")
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", video, "-frames:v", "1",
                            "-vf", f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                                   f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2",
                            "-q:v", "4", p], capture_output=True)
        if r.returncode == 0 and os.path.exists(p):
            frames.append((t, p))
        t += step
    if not frames:
        return []
    try:
        font = ImageFont.truetype(FONT, 22)
    except OSError:
        font = ImageFont.load_default()
    sheets = []
    for i in range(0, len(frames), per):
        chunk = frames[i:i + per]
        cols, rows = int(f["cols"]), -(-len(chunk) // int(f["cols"]))
        sheet = Image.new("RGB", (cols * w + (cols + 1) * 4, rows * h + (rows + 1) * 4), "black")
        d = ImageDraw.Draw(sheet)
        for j, (ft, p) in enumerate(chunk):
            x, y = 4 + (j % cols) * (w + 4), 4 + (j // cols) * (h + 4)
            with Image.open(p) as im:
                sheet.paste(im.convert("RGB"), (x, y))
            label = f"{ft:.0f}s"
            bx = d.textbbox((0, 0), label, font=font)
            d.rectangle((x, y, x + bx[2] + 12, y + bx[3] + 8), fill="black")
            d.text((x + 6, y + 3), label, fill="yellow", font=font)
        out = os.path.join(outdir, f"{tag}_sheet{len(sheets) + 1}.jpg")
        sheet.save(out, quality=80)
        sheets.append(out)
    for _, p in frames:
        try:
            os.remove(p)
        except OSError:
            pass
    return sheets
