"""Find music in a clip and take it out, keeping the voices.

Streamers often play songs on stream, and a copyrighted song in a Short gets
it claimed, muted or blocked by YouTube's Content ID. Any track can be
claimed (pop songs, game soundtracks), so every song is treated as a risk.

How it works (all free, on the CPU, no API key):
  1. PANNs (a sound-recognition model trained on Google's AudioSet) listens to
     the clip and says, about every half second, how sure it is that music is
     playing, and whether someone is singing or talking.
  2. Only where there is music, Demucs (Meta's music separator) splits the
     sound into the voices and everything else, and the clip keeps just the
     voices there: the streamer keeps talking and screaming, the song is gone.
     The rest of the clip keeps its original sound.
  3. Where a song's singer is the only voice (singing, nobody talking), the
     sound is muted, because the separated voice would still be the song.

The models download on the first run (about 400 MB) and are cached.
Settings in config.yaml under `music:`.
"""
import os
import subprocess
import sys
import tempfile

import numpy as np

SR_DETECT = 32000        # PANNs listens at 32 kHz
SR_OUT = 44100           # Demucs works at 44.1 kHz stereo
_sed = None


def _decode(video, sr, channels):
    pcm = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", video, "-vn",
                          "-ac", str(channels), "-ar", str(sr), "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    a = np.frombuffer(pcm, np.float32)
    return a.reshape(-1, channels) if channels > 1 else a


def _model():
    global _sed
    if _sed is None:
        from panns_inference import SoundEventDetection
        _sed = SoundEventDetection(checkpoint_path=None, device="cpu")
    return _sed


def listen(video, step=0.5):
    """How sure the model is, every `step` seconds, that there is
    music / singing / speech. Returns three arrays of 0-1."""
    from panns_inference import labels
    idx = {k: labels.index(k) for k in ("Music", "Singing", "Speech")}
    audio = _decode(video, SR_DETECT, 1)
    fps = 100                                   # PANNs gives 100 values a second
    chunk = 30 * SR_DETECT
    frames = []
    for i in range(0, max(len(audio), 1), chunk):
        part = audio[i:i + chunk]
        if len(part) < SR_DETECT // 2:          # too short for the model; pad it
            part = np.pad(part, (0, SR_DETECT // 2 - len(part)))
        out = _model().inference(part[None, :].astype(np.float32))[0]
        frames.append(out[: int(np.ceil(len(audio[i:i + chunk]) / SR_DETECT * fps))])
    fw = np.concatenate(frames) if frames else np.zeros((0, 527))
    per = int(step * fps)
    n = int(np.ceil(len(fw) / per))
    pooled = np.array([fw[j * per:(j + 1) * per].mean(axis=0) for j in range(n)]) if n else np.zeros((0, 527))
    return tuple(pooled[:, idx[k]] if len(pooled) else np.zeros(0) for k in ("Music", "Singing", "Speech"))


def sections(score, step, threshold, min_s=2.0, pad=0.5, gap=1.5):
    """[(start, end)] seconds where `score` stays over `threshold`: short
    blips are ignored, close sections are joined, each is padded a little."""
    on = np.asarray(score) >= threshold
    out, i, n = [], 0, len(on)
    while i < n:
        if on[i]:
            j = i
            while j < n and on[j]:
                j += 1
            out.append([i * step, j * step])
            i = j
        else:
            i += 1
    merged = []
    for a, b in out:
        if merged and a - merged[-1][1] <= gap:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    dur = n * step
    return [(max(0.0, a - pad), min(dur, b + pad)) for a, b in merged if b - a >= min_s]


def mask(n, ranges, sr, fade=0.25):
    """0-1 per sample: 1 inside `ranges`, with soft edges."""
    m = np.zeros(n, np.float32)
    f = max(1, int(fade * sr))
    for a, b in ranges:
        i, j = int(a * sr), min(n, int(b * sr))
        if j <= i:
            continue
        m[i:j] = 1.0
        up = np.linspace(0, 1, f, dtype=np.float32)
        lo = max(0, i - f)
        m[lo:i] = np.maximum(m[lo:i], up[f - (i - lo):])
        hi = min(n, j + f)
        m[j:hi] = np.maximum(m[j:hi], up[::-1][: hi - j])
    return m


def vocals(video, workdir):
    """The clip's voices alone (Demucs), as a (samples, 2) array at 44.1 kHz."""
    wav = os.path.join(workdir, "music_in.wav")
    subprocess.run(["ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-i", video, "-vn",
                    "-ac", "2", "-ar", str(SR_OUT), wav], check=True)
    subprocess.run([sys.executable, "-m", "demucs", "--two-stems=vocals", "-n", "htdemucs", "-d", "cpu",
                    "-o", workdir, wav], check=True, capture_output=True)
    out = os.path.join(workdir, "htdemucs", "music_in", "vocals.wav")
    return _decode(out, SR_OUT, 2)


def remix(orig, voice, music_ranges, mute_ranges, sr=SR_OUT):
    """Original sound, but only the voices inside `music_ranges` and
    silence inside `mute_ranges`."""
    n = len(orig)
    if len(voice) < n:
        voice = np.pad(voice, ((0, n - len(voice)), (0, 0)))
    voice = voice[:n]
    m = mask(n, music_ranges, sr)[:, None]
    z = mask(n, mute_ranges, sr)[:, None]
    return ((orig * (1 - m) + voice * m) * (1 - z)).astype(np.float32)


def strip(video, cfg):
    """Check `video` for music and take it out. Returns (video, report).
    The video comes back unchanged when there's no music."""
    if not cfg.get("enabled", True):
        return video, {"checked": False}
    step = 0.5
    try:
        music, singing, speech = listen(video, step)
    except Exception as e:
        print(f"  (couldn't check for music: {e}; keeping the sound as it is)")
        return video, {"checked": False, "error": str(e)[:200]}
    thr = float(cfg.get("threshold", 0.35))
    found = sections(music, step, thr, min_s=float(cfg.get("min_s", 2)))
    report = {"checked": True, "music_s": round(sum(b - a for a, b in found), 1),
              "sections": [[round(a, 1), round(b, 1)] for a, b in found]}
    if not found:
        print("  music: none found")
        return video, report
    # a song's own singer, with nobody talking over it: mute
    sing_only = np.where((singing >= float(cfg.get("singing_threshold", 0.4))) & (speech < 0.3),
                         1.0, 0.0)
    mute = [(a, b) for a, b in sections(sing_only, step, 0.5, min_s=1.0, pad=0.3, gap=1.0)
            if any(a < fb and b > fa for fa, fb in found)]
    report["muted"] = [[round(a, 1), round(b, 1)] for a, b in mute]
    print(f"  music: {report['music_s']:.0f}s found at "
          + ", ".join(f"{a:.0f}-{b:.0f}s" for a, b in found) + "; removing it, keeping the voices")
    with tempfile.TemporaryDirectory() as tmp:
        try:
            voice = vocals(video, tmp)
        except Exception as e:
            print(f"  (couldn't separate the music: {e}; muting those parts instead)")
            voice = None
        orig = _decode(video, SR_OUT, 2)
        if voice is None:
            voice = np.zeros_like(orig)
            report["muted"] = report["sections"]
        mixed = remix(orig, voice, found, mute)
        wav = os.path.join(tmp, "clean.wav")
        with open(wav + ".raw", "wb") as f:
            f.write(mixed.tobytes())
        subprocess.run(["ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-f", "f32le", "-ar", str(SR_OUT),
                        "-ac", "2", "-i", wav + ".raw", wav], check=True)
        out = video.replace(".mp4", "_nomusic.mp4")
        subprocess.run(["ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-i", video, "-i", wav,
                        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                        "-shortest", out], check=True)
    report["removed"] = True
    return out, report
