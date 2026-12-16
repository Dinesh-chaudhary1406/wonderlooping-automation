"""Explainer Shorts: script JSON -> AI voice -> captions + headline + emoji -> stock
video (Pexels) or animated background -> MP4 + upload.txt.

Usage:
  python make_explainer.py t111            # one script
  python make_explainer.py --all           # every script in scripts/ not made yet
  python make_explainer.py --all --limit 6 # only the next 6 (categories mixed)
  python make_explainer.py --all --force   # remake everything

Stock footage: put a Pixabay API key in explainer/pixabay_key.txt (or a Pexels key in
pexels_key.txt), one line.
Without it, every scene uses the animated Wonderlooping background.
"""
import argparse
import datetime as dt
import glob
import json
import math
import os
import random
import subprocess
import sys
import wave

import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import music  # noqa: E402

import imageio_ffmpeg  # noqa: E402

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
W, H, FPS = 1080, 1920, 30
SR = 24000
VOICE = "am_michael"
SPEED = 1.05
GAP = 0.22  # silence between scenes (s)
TAIL = 0.8  # extra seconds at the end

BG = (14, 17, 23)
ACCENTS = [(45, 212, 191), (236, 72, 153), (245, 158, 11), (99, 102, 241), (34, 197, 94), (6, 182, 212)]
HIGHLIGHT = (250, 204, 21)
F_HEAVY = r"C:\Windows\Fonts\seguibl.ttf"
F_BOLD = r"C:\Windows\Fonts\segoeuib.ttf"
F_EMOJI = r"C:\Windows\Fonts\seguiemj.ttf"

STOCK_DIR = os.path.join(HERE, "stock_cache")
OUT_DIR = os.path.join(ROOT, "output")
KEY_FILE = os.path.join(HERE, "pexels_key.txt")
PIXABAY_KEY_FILE = os.path.join(HERE, "pixabay_key.txt")

_font_cache = {}


def font(path, size):
    k = (path, size)
    if k not in _font_cache:
        _font_cache[k] = ImageFont.truetype(path, size)
    return _font_cache[k]


# ----------------------------------------------------------------- voice
_pipe = None


def tts(text):
    """Return (audio float32 @24k, [(word, start, end), ...])."""
    global _pipe
    if _pipe is None:
        from kokoro import KPipeline
        _pipe = KPipeline(lang_code="a", repo_id="hexgrad/Kokoro-82M")
    audio_parts, words, offset = [], [], 0.0
    for r in _pipe(text, voice=VOICE, speed=SPEED, split_pattern=None):
        a = r.audio.numpy() if hasattr(r.audio, "numpy") else np.asarray(r.audio)
        audio_parts.append(a)
        for w, s, e in _merge_tokens(r.tokens or []):
            words.append((w, None if s is None else s + offset, None if e is None else e + offset))
        offset += len(a) / SR
    audio = np.concatenate(audio_parts) if audio_parts else np.zeros(1, np.float32)
    words = _fill_missing_times(words, text, len(audio) / SR)
    return audio.astype(np.float32), words


def _merge_tokens(tokens):
    """Kokoro/misaki tokens -> spoken words (joins "is"+"n't", attaches punctuation)."""
    out, prev_ws = [], " "
    for t in tokens:
        txt = t.text
        s, e = getattr(t, "start_ts", None), getattr(t, "end_ts", None)
        is_punct = not any(ch.isalnum() for ch in txt)
        if out and (prev_ws == "" or is_punct):
            w, s0, e0 = out[-1]
            out[-1] = (w + txt, s0 if s0 is not None else s, e if (e is not None and not is_punct) else e0)
        elif not is_punct:
            out.append((txt, s, e))
        prev_ws = t.whitespace
    return out


def _fill_missing_times(words, text, total):
    if words and all(s is not None and e is not None for _, s, e in words):
        return words
    # fallback: spread words over the audio by character length
    ws = [w for w, _, _ in words] or text.split()
    lens = np.array([max(1, len(w)) for w in ws], float)
    edges = np.concatenate([[0], np.cumsum(lens) / lens.sum() * total])
    return [(w, edges[i], edges[i + 1]) for i, w in enumerate(ws)]


def clean_word(w):
    w = w.strip()
    while w and w[-1] in ",.;:":
        w = w[:-1]
    return w


# ----------------------------------------------------------------- stock video
def pexels_key():
    if os.path.exists(KEY_FILE):
        k = open(KEY_FILE, encoding="utf-8").read().strip()
        return k or None
    return os.environ.get("PEXELS_API_KEY")


def pixabay_key():
    if os.path.exists(PIXABAY_KEY_FILE):
        k = open(PIXABAY_KEY_FILE, encoding="utf-8").read().strip()
        return k or None
    return os.environ.get("PIXABAY_API_KEY")


def any_stock_key():
    return bool(pexels_key() or pixabay_key())


def _download(url, path):
    if not os.path.exists(path):
        with requests.get(url, stream=True, timeout=180) as resp:
            resp.raise_for_status()
            with open(path + ".part", "wb") as out:
                for chunk in resp.iter_content(1 << 16):
                    out.write(chunk)
        os.replace(path + ".part", path)
    return path


def stock_clip(query, min_dur, seed, used):
    if not query:
        return None
    clip = _pexels_clip(query, min_dur, seed, used) if pexels_key() else None
    if clip is None and pixabay_key():
        clip = _pixabay_clip(query, min_dur, seed, used)
    return clip


def _pixabay_clip(query, min_dur, seed, used):
    """Pixabay videos are mostly landscape; they get centre-cropped to 9:16."""
    os.makedirs(STOCK_DIR, exist_ok=True)
    try:
        r = requests.get("https://pixabay.com/api/videos/",
                         params={"key": pixabay_key(), "q": query[:100], "per_page": 20,
                                 "safesearch": "true", "order": "popular"}, timeout=30)
        r.raise_for_status()
        hits = r.json().get("hits", [])
    except Exception as e:
        print(f"    pixabay search failed for '{query}': {type(e).__name__}")
        return None
    cands = []
    for h in hits:
        if ("pb", h["id"]) in used:
            continue
        vs = h.get("videos", {})
        f = next((vs[k] for k in ("large", "medium") if vs.get(k, {}).get("url") and vs[k].get("height", 0) >= 720), None)
        if f:
            # prefer portrait clips, then longer ones
            cands.append((f["height"] > f["width"], h.get("duration", 0) >= min_dur, h, f))
    if not cands:
        return None
    cands.sort(key=lambda c: (not c[0], not c[1]))
    top = cands[:5]
    _, _, h, f = random.Random(seed).choice(top)
    used.add(("pb", h["id"]))
    return _download(f["url"], os.path.join(STOCK_DIR, f"pixabay_{h['id']}.mp4"))


def _pexels_clip(query, min_dur, seed, used):
    key = pexels_key()
    os.makedirs(STOCK_DIR, exist_ok=True)
    try:
        r = requests.get("https://api.pexels.com/videos/search",
                         params={"query": query, "orientation": "portrait", "per_page": 15},
                         headers={"Authorization": key}, timeout=30)
        r.raise_for_status()
        vids = r.json().get("videos", [])
    except Exception as e:
        print(f"    pexels search failed for '{query}': {e}")
        return None
    cands = []
    for v in vids:
        if v["id"] in used:
            continue
        files = [f for f in v.get("video_files", [])
                 if f.get("file_type") == "video/mp4" and f.get("height") and f.get("width")
                 and f["height"] > f["width"] and 1000 <= f["height"] <= 2600]
        if not files:
            continue
        f = min(files, key=lambda f: abs(f["height"] - 1920))
        cands.append((v, f))
    if not cands:
        return None
    long_enough = [c for c in cands if c[0].get("duration", 0) >= min_dur] or cands
    v, f = random.Random(seed).choice(long_enough[:6])
    used.add(v["id"])
    return _download(f["link"], os.path.join(STOCK_DIR, f"pexels_{v['id']}.mp4"))


# ----------------------------------------------------------------- graphics
def ease_out_back(p):
    c1, c3 = 1.70158, 2.70158
    return 1 + c3 * (p - 1) ** 3 + c1 * (p - 1) ** 2


def blob_background(accent, seed):
    rng = random.Random(seed)
    small = Image.new("RGB", (300, 534), BG)
    d = ImageDraw.Draw(small)
    cols = [accent, ACCENTS[(ACCENTS.index(accent) + 3) % len(ACCENTS)], (40, 30, 90)]
    for c in cols:
        x, y, r = rng.uniform(30, 270), rng.uniform(60, 470), rng.uniform(70, 130)
        d.ellipse([x - r, y - r, x + r, y + r], fill=tuple(int(v * 0.45) for v in c))
    small = small.filter(ImageFilter.GaussianBlur(45))
    return small.resize((W + 120, H + 210), Image.BICUBIC).convert("RGBA")


def vignette():
    a = np.zeros((H, W), np.float32)
    y = np.linspace(0, 1, H)[:, None]
    a += 0.30
    a += np.clip((0.35 - y) / 0.35, 0, 1) * 0.35
    a += np.clip((y - 0.45) / 0.55, 0, 1) * 0.45
    img = np.zeros((H, W, 4), np.uint8)
    img[..., 3] = (np.clip(a, 0, 0.85) * 255).astype(np.uint8)
    return Image.fromarray(img, "RGBA")


def text_image(text, path, max_w, size, min_size, fill, stroke, stroke_fill=(10, 12, 16)):
    """Auto-fit (and wrap to 2 lines if needed) bold text -> RGBA image."""
    lines = [text]
    for s in range(size, min_size - 1, -4):
        f = font(path, s)
        if f.getlength(text) <= max_w:
            break
    else:
        words = text.split()
        if len(words) > 1:
            best = min(range(1, len(words)), key=lambda i: abs(len(" ".join(words[:i])) - len(" ".join(words[i:]))))
            lines = [" ".join(words[:best]), " ".join(words[best:])]
        for s in range(size, min_size - 1, -4):
            f = font(path, s)
            if max(f.getlength(l) for l in lines) <= max_w:
                break
    f = font(path, s)
    asc, desc = f.getmetrics()
    lh = asc + desc
    wid = int(max(f.getlength(l) for l in lines)) + stroke * 2 + 8
    img = Image.new("RGBA", (wid, lh * len(lines) + stroke * 2 + 8), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for i, l in enumerate(lines):
        x = (wid - f.getlength(l)) / 2
        d.text((x, stroke + 4 + i * lh), l, font=f, fill=fill, stroke_width=stroke, stroke_fill=stroke_fill)
    return img


def emoji_image(ch, size=200):
    ch = ch.replace("\ufe0f", "")
    f = font(F_EMOJI, 109)  # colour bitmaps render best at native size, then scale
    img = Image.new("RGBA", (180, 180), (0, 0, 0, 0))
    ImageDraw.Draw(img).text((90, 90), ch, font=f, embedded_color=True, anchor="mm")
    bbox = img.getbbox()
    if not bbox:
        return None
    img = img.crop(bbox)
    s = size / max(img.size)
    return img.resize((int(img.width * s), int(img.height * s)), Image.LANCZOS)


def paste_scaled(base, img, cx, cy, scale, alpha):
    if img is None or alpha <= 0.01:
        return
    if abs(scale - 1) > 0.01:
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.BILINEAR)
    if alpha < 0.99:
        img = img.copy()
        img.putalpha(img.getchannel("A").point(lambda v: int(v * alpha)))
    base.alpha_composite(img, (int(cx - img.width / 2), int(cy - img.height / 2)))


def caption_chunks(words, max_words=3, max_chars=18):
    chunks, cur = [], []
    for w in words:
        txt = clean_word(w[0])
        if not txt:
            continue
        if cur and (len(cur) >= max_words or sum(len(c[0]) + 1 for c in cur) + len(txt) > max_chars):
            chunks.append(cur)
            cur = []
        cur.append((txt, w[1], w[2]))
        if txt[-1] in "?!" or w[0].rstrip("\"')”’")[-1:] in ".?!:;":  # never run across a sentence end
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    return chunks


def draw_caption(base, chunk, t, y):
    f = font(F_HEAVY, 76)
    d = ImageDraw.Draw(base)
    words = [c[0].upper() for c in chunk]
    space = f.getlength(" ") + 20
    widths = [f.getlength(w) for w in words]
    total = sum(widths) + space * (len(words) - 1)
    if total > W - 120:  # shrink long chunks
        f = font(F_HEAVY, int(76 * (W - 120) / total))
        space = f.getlength(" ") + 20
        widths = [f.getlength(w) for w in words]
        total = sum(widths) + space * (len(words) - 1)
    x = (W - total) / 2
    current = max([i for i, c in enumerate(chunk) if c[1] is not None and c[1] <= t], default=-1)
    asc = f.getmetrics()[0]
    for idx, ((txt, s, e), w, wd) in enumerate(zip(chunk, words, widths)):
        if idx == current:
            # karaoke pill behind the word being spoken
            pad = 14
            d.rounded_rectangle([x - pad, y - asc * 0.80 - pad * 0.6, x + wd + pad, y + pad * 0.9],
                                radius=18, fill=HIGHLIGHT + (255,))
            d.text((x, y), w, font=f, fill=(15, 15, 20), anchor="ls")
        else:
            d.text((x, y), w, font=f, fill=(255, 255, 255), stroke_width=7, stroke_fill=(0, 0, 0), anchor="ls")
        x += wd + space


def glow_sprite(r, color):
    """Soft glowing dot (RGBA) of radius r."""
    s = int(r * 6) | 1
    yy, xx = np.mgrid[0:s, 0:s] - s // 2
    dist = np.sqrt(xx ** 2 + yy ** 2)
    a = np.clip(1 - dist / (r * 3), 0, 1) ** 2.2
    a = np.maximum(a, (dist <= r) * 1.0)
    img = np.zeros((s, s, 4), np.uint8)
    img[..., :3] = color
    img[..., 3] = (a * 255).astype(np.uint8)
    return Image.fromarray(img, "RGBA")


def ring_sprite(r, width, color, alpha):
    img = Image.new("RGBA", (2 * r + 4, 2 * r + 4), (0, 0, 0, 0))
    ImageDraw.Draw(img).ellipse([2, 2, 2 * r + 2, 2 * r + 2], outline=color + (alpha,), width=width)
    return img


class Particles:
    """Slowly rising glowing dots + a few large faint rings drifting in the background."""

    def __init__(self, seed, n=42):
        rng = random.Random(seed)
        self.sprites = {}
        self.p = []
        for _ in range(n):
            r = rng.choice([2, 3, 3, 4, 5, 6])
            col = rng.choice([(255, 255, 255), (255, 255, 255), ACCENTS[rng.randrange(len(ACCENTS))]])
            key = (r, col)
            if key not in self.sprites:
                self.sprites[key] = glow_sprite(r, col)
            self.p.append(dict(x=rng.uniform(0, W), y=rng.uniform(0, H), v=rng.uniform(18, 60),
                               amp=rng.uniform(10, 40), fq=rng.uniform(0.2, 0.6), ph=rng.uniform(0, 6.28),
                               tw=rng.uniform(0.5, 1.5), key=key))
        self.rings = []
        for i in range(3):
            r = rng.randint(180, 420)
            self.rings.append(dict(img=ring_sprite(r, rng.randint(3, 6), ACCENTS[rng.randrange(len(ACCENTS))],
                                                   rng.randint(28, 50)),
                                   x=rng.uniform(0, W), y=rng.uniform(300, H - 300),
                                   ax=rng.uniform(40, 120), ay=rng.uniform(60, 160), fq=rng.uniform(0.05, 0.12),
                                   ph=rng.uniform(0, 6.28)))

    def draw(self, frame, t, strength=1.0):
        for g in self.rings:
            x = g["x"] + g["ax"] * math.sin(t * g["fq"] * 6.28 + g["ph"])
            y = g["y"] + g["ay"] * math.cos(t * g["fq"] * 5.0 + g["ph"])
            im = g["img"]
            if strength > 0.5:
                _safe_composite(frame, im, int(x - im.width / 2), int(y - im.height / 2))
        for q in self.p:
            y = (q["y"] - q["v"] * t) % (H + 60) - 30
            x = q["x"] + q["amp"] * math.sin(t * q["fq"] * 6.28 + q["ph"])
            spr = self.sprites[q["key"]]
            tw = 0.55 + 0.45 * math.sin(t * q["tw"] * 6.28 + q["ph"])
            if tw * strength < 0.15:
                continue
            xi, yi = int(x - spr.width / 2), int(y - spr.height / 2)
            if -spr.width < xi < W and -spr.height < yi < H:
                if tw * strength < 0.95:
                    spr = spr.copy()
                    spr.putalpha(spr.getchannel("A").point(lambda v, k=tw * strength: int(v * k)))
                _safe_composite(frame, spr, xi, yi)


def _safe_composite(base, img, x, y):
    """alpha_composite that tolerates sprites hanging off the frame edge."""
    l, t_ = max(0, -x), max(0, -y)
    r, b = min(img.width, W - x), min(img.height, H - y)
    if r <= l or b <= t_:
        return
    if (l, t_, r, b) != (0, 0, img.width, img.height):
        img = img.crop((l, t_, r, b))
    base.alpha_composite(img, (x + l, y + t_))


TRANSITIONS = ["swipe", "zoom", "flash"]
TR_IN = 0.22  # seconds the swipe band runs before the cut


def swipe_band(frame, prog, color):
    """Slanted accent band sweeping left->right; prog 0..1 (0.5 = covering the cut)."""
    d = ImageDraw.Draw(frame)
    cx = -700 + prog * (W + 1400)
    for off, wdt, col in ((0, 560, color), (-330, 70, (255, 255, 255))):
        x0 = cx + off
        d.polygon([(x0 - wdt / 2 + 260, 0), (x0 + wdt / 2 + 260, 0),
                   (x0 + wdt / 2 - 260, H), (x0 - wdt / 2 - 260, H)], fill=col + (255,))


def write_srt(scenes, path, max_words=8, max_chars=42):
    def ts(x):
        ms = int(round(x * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    cues = []
    for s in scenes:
        cur = []
        for w, st, en in s["words"]:
            if cur and (len(cur) >= max_words or len(" ".join(c[0] for c in cur)) + len(w) + 1 > max_chars):
                cues.append(cur)
                cur = []
            cur.append((w, st, en))
            if w[-1:] in ".?!":
                cues.append(cur)
                cur = []
        if cur:
            cues.append(cur)
    with open(path, "w", encoding="utf-8") as f:
        for i, c in enumerate(cues, 1):
            end = c[-1][2] + 0.15
            if i < len(cues):
                end = min(end, cues[i][0][1] - 0.01)
            f.write(f"{i}\n{ts(c[0][1])} --> {ts(end)}\n{' '.join(w for w, _, _ in c)}\n\n")


# ----------------------------------------------------------------- main build
def build(script_path, force=False):
    sc = json.load(open(script_path, encoding="utf-8"))
    vid = sc["id"]
    folder = os.path.join(OUT_DIR, f"explainer_{vid}")
    video_path = os.path.join(folder, "video.mp4")
    if os.path.exists(video_path) and not force:
        print(f"[{vid}] already made, skipping (use --force)")
        return video_path
    os.makedirs(folder, exist_ok=True)
    tmp = os.path.join(folder, "_tmp")
    os.makedirs(tmp, exist_ok=True)

    # 1) voice
    print(f"[{vid}] voice ...", flush=True)
    audio_parts, scenes, t = [], [], 0.0
    for i, s in enumerate(sc["scenes"]):
        a, words = tts(s["text"])
        dur = len(a) / SR
        scenes.append({**s, "start": t, "voice_end": t + dur,
                       "words": [(w, st + t, en + t) for w, st, en in words]})
        audio_parts += [a, np.zeros(int(GAP * SR), np.float32)]
        t += dur + GAP
    total = t - GAP + TAIL
    for i, s in enumerate(scenes):
        s["end"] = scenes[i + 1]["start"] if i + 1 < len(scenes) else total
    voice = np.concatenate(audio_parts)
    voice = np.concatenate([voice, np.zeros(int(total * SR) - len(voice) + SR // 10, np.float32)])
    voice = voice / max(1e-6, np.abs(voice).max()) * 0.95
    voice_wav = os.path.join(tmp, "voice.wav")
    with wave.open(voice_wav, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes((voice * 32767).astype(np.int16).tobytes())
    music_wav = os.path.join(tmp, "music.wav")
    music.generate(music_wav, total + 0.5, seed=int(vid.strip("t")) * 7)
    write_srt(scenes, os.path.join(folder, "captions.srt"))

    # 2) backgrounds (stock clip per scene when available)
    print(f"[{vid}] backgrounds ({'stock + animated' if any_stock_key() else 'animated only'}) ...", flush=True)
    used, seg_paths, n_stock = set(), [], 0
    for i, s in enumerate(scenes):
        dur = s["end"] - s["start"]
        clip = stock_clip(s.get("stock"), dur, seed=f"{vid}-{i}", used=used)
        s["has_stock"] = clip is not None
        n_stock += clip is not None
        seg = os.path.join(tmp, f"seg{i:02d}.mp4")
        if clip:
            cmd = [FFMPEG, "-y", "-loglevel", "error", "-stream_loop", "-1", "-i", clip, "-t", f"{dur:.3f}",
                   "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS},setsar=1",
                   "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", seg]
        else:
            cmd = [FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                   f"color=c=0x0e1117:s={W}x{H}:r={FPS}", "-t", f"{dur:.3f}",
                   "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", seg]
        subprocess.run(cmd, check=True)
        seg_paths.append(seg)
    lst = os.path.join(tmp, "list.txt")
    with open(lst, "w", encoding="utf-8") as f:
        for p in seg_paths:
            f.write(f"file '{p.replace(os.sep, '/')}'\n")
    bg_path = os.path.join(tmp, "bg.mp4")
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst,
                    "-c", "copy", bg_path], check=True)

    # 3) overlay frames piped into the final encode
    print(f"[{vid}] rendering {int(total * FPS)} frames ...", flush=True)
    vig = vignette()
    for i, s in enumerate(scenes):
        acc = ACCENTS[(i + int(vid.strip('t'))) % len(ACCENTS)]
        s["accent"] = acc
        s["blob"] = None if s["has_stock"] else blob_background(acc, seed=f"{vid}{i}")
        s["head_img"] = text_image(s["headline"], F_HEAVY, max_w=W - 140, size=118, min_size=64,
                                   fill=(255, 255, 255), stroke=9)
        s["emoji_img"] = emoji_image(s.get("emoji", ""), size=230 if not s["has_stock"] else 170)
        s["chunks"] = caption_chunks(s["words"])
    brand = text_image("WONDERLOOPING", F_BOLD, max_w=600, size=30, min_size=20,
                       fill=(255, 255, 255, 200), stroke=0)

    log = open(os.path.join(folder, "ffmpeg.log"), "w")
    cmd = [FFMPEG, "-y", "-i", bg_path,
           "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", voice_wav, "-i", music_wav,
           "-filter_complex",
           "[0:v][1:v]overlay=0:0:format=auto,format=yuv420p[v];"
           "[3:a]volume=0.11[m];[2:a][m]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
           "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100[a]",
           "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "medium", "-crf", "20",
           "-c:a", "aac", "-b:a", "160k", "-t", f"{total:.3f}", "-movflags", "+faststart", video_path]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=log, stderr=log)
    n_frames = int(total * FPS)
    parts = Particles(seed=vid)
    for i, s in enumerate(scenes):
        s["transition"] = TRANSITIONS[(i + int(vid.strip("t"))) % len(TRANSITIONS)] if i else None
    si = 0
    try:
        for fi in range(n_frames):
            t = fi / FPS
            while si + 1 < len(scenes) and t >= scenes[si + 1]["start"]:
                si += 1
            s = scenes[si]
            lt = t - s["start"]
            nxt = scenes[si + 1] if si + 1 < len(scenes) else None
            if s["blob"] is not None:
                ox = 60 + 50 * math.sin(t * 0.35 + si)
                oy = 105 + 90 * math.sin(t * 0.27 + si * 2)
                frame = s["blob"].crop((int(ox), int(oy), int(ox) + W, int(oy) + H))
                parts.draw(frame, t, 1.0)
            else:
                frame = vig.copy()
                parts.draw(frame, t, 0.6)
            # emoji (with gentle wobble) + headline pop-in
            p = min(1.0, lt / 0.28)
            sc_ = 0.75 + 0.25 * ease_out_back(p)
            bob = 10 * math.sin(t * 3.0)
            head_y = 640 if s["blob"] is not None else 560
            emo = s["emoji_img"]
            if emo is not None:
                emo = emo.rotate(6 * math.sin(t * 2.2), resample=Image.BICUBIC, expand=True)
            paste_scaled(frame, emo, W / 2, head_y - 230 + bob, sc_, p)
            paste_scaled(frame, s["head_img"], W / 2, head_y, sc_, p)
            # accent bar under headline
            if p > 0.3:
                bw = int(160 * min(1, (p - 0.3) / 0.5))
                hh = s["head_img"].height * sc_ / 2
                ImageDraw.Draw(frame).rounded_rectangle(
                    [W / 2 - bw, head_y + hh + 14, W / 2 + bw, head_y + hh + 26], radius=6, fill=s["accent"] + (255,))
            # caption chunk for current time
            chunk = None
            for c in s["chunks"]:
                if c[0][1] is not None and c[0][1] - 0.05 <= t:
                    chunk = c
            if chunk and t <= s["voice_end"] + 0.15:
                draw_caption(frame, chunk, t, y=1180)
            # scene transitions
            tr = s.get("transition")
            if tr == "zoom" and lt < 0.30:
                z = 1 + 0.14 * (1 - min(1, lt / 0.30)) ** 2
                cw, ch = int(W / z), int(H / z)
                frame = frame.crop(((W - cw) // 2, (H - ch) // 2, (W - cw) // 2 + cw, (H - ch) // 2 + ch)).resize((W, H), Image.BILINEAR)
            elif tr == "flash" and lt < 0.25:
                a = int(200 * (1 - lt / 0.25))
                frame.alpha_composite(Image.new("RGBA", (W, H), s["accent"] + (a,)))
            if tr == "swipe" and lt < TR_IN:
                swipe_band(frame, 0.5 + 0.5 * lt / TR_IN, s["accent"])
            if nxt is not None and nxt.get("transition") == "swipe" and nxt["start"] - t < TR_IN:
                swipe_band(frame, 0.5 - 0.5 * (nxt["start"] - t) / TR_IN, nxt["accent"])
            # top: brand + progress bar
            frame.alpha_composite(brand, (int(W / 2 - brand.width / 2), 92))
            d = ImageDraw.Draw(frame)
            d.rounded_rectangle([60, 70, W - 60, 78], radius=4, fill=(255, 255, 255, 50))
            d.rounded_rectangle([60, 70, 60 + int((W - 120) * t / total), 78], radius=4, fill=s["accent"] + (255,))
            proc.stdin.write(frame.tobytes())
    finally:
        proc.stdin.close()
        proc.wait()
        log.close()
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed; see {folder}/ffmpeg.log")

    # 4) upload text
    desc = sc["description"]
    if n_stock:
        desc += "\n\nStock footage: Pixabay / Pexels. Voice: AI narration. Music: original."
    else:
        desc += "\n\nVoice: AI narration. Music: original."
    desc += "\n\n" + " ".join("#" + t.replace(" ", "") for t in sc["tags"])
    with open(os.path.join(folder, "upload.txt"), "w", encoding="utf-8") as f:
        f.write(f"TITLE:\n{sc['yt_title']}\n\nDESCRIPTION:\n{desc}\n\nTAGS:\n{', '.join(sc['tags'])}\n")
    with open(os.path.join(folder, "stock.json"), "w", encoding="utf-8") as f:  # upload.py only takes stock-heavy ones
        json.dump({"stock_scenes": n_stock, "scenes": len(scenes)}, f)
    for p in glob.glob(os.path.join(tmp, "*")):
        os.remove(p)
    os.rmdir(tmp)
    print(f"[{vid}] done: {total:.1f}s, {n_stock}/{len(scenes)} stock scenes -> {video_path}", flush=True)
    return video_path


def mixed_order(paths):
    """Round-robin across categories (from topics.csv) so the feed never shows
    ten videos of the same category in a row."""
    import csv
    try:
        cat = {r["id"]: r["category"] for r in csv.DictReader(open(os.path.join(HERE, "topics.csv"), encoding="utf-8"))}
    except OSError:
        return paths
    groups = {}
    for p in sorted(paths):
        groups.setdefault(cat.get(os.path.splitext(os.path.basename(p))[0], "other"), []).append(p)
    lists = list(groups.values())
    out = []
    while any(lists):
        for lst in lists:
            if lst:
                out.append(lst.pop(0))
    return out


def is_made(path):
    vid = os.path.splitext(os.path.basename(path))[0]
    return os.path.exists(os.path.join(OUT_DIR, f"explainer_{vid}", "video.mp4"))


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--limit", type=int, default=0, help="with --all: make at most N new videos")
    a = ap.parse_args()
    if a.ids:
        paths = [os.path.join(HERE, "scripts", f"{i}.json") for i in a.ids]
    elif a.all:
        paths = mixed_order(glob.glob(os.path.join(HERE, "scripts", "*.json")))
        if not a.force:
            paths = [p for p in paths if not is_made(p)]
        if a.limit:
            paths = paths[: a.limit]
        print(f"{len(paths)} video(s) to make", flush=True)
    else:
        ap.print_help()
        return
    failed = []
    for p in paths:
        try:
            build(p, force=a.force)
        except Exception as e:  # noqa: BLE001  keep going with the next script
            print(f"[{os.path.basename(p)}] FAILED: {e}", flush=True)
            failed.append(p)
    if failed:
        sys.exit(f"{len(failed)} failed: " + ", ".join(os.path.basename(p) for p in failed))


if __name__ == "__main__":
    main()
