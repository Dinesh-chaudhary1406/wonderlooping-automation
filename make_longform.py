"""Weekly long-form (16:9) video: several data races in one episode, with
AI-voiced chapter cards, YouTube chapters in the description and a thumbnail.
Long-form watch time counts toward the 4,000 public watch hours for YPP
(Shorts watch time does not).

Episodes are defined in longform.json (topic ids come from topics.json).

Usage:
  python make_longform.py --list
  python make_longform.py economy        # make one episode
  python make_longform.py --auto         # make the next episode, but only if no
                                         # long-form is already waiting to be published
Output: output/long_<id>/video.mp4, thumbnail.png, upload.txt
"""
import argparse
import datetime as dt
import glob
import json
import os
import re
import subprocess
import sys
import time
import wave
import zlib

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

import make_video
import music
import render

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "output")
UPLOAD_LOG = os.path.join(HERE, "uploader", "uploaded.json")
FFMPEG = render.imageio_ffmpeg.get_ffmpeg_exe()
W, H, FPS = 1920, 1080, 30
TOP_N = 15
SEGMENT_SEC = 88  # target length of each race
FONT_HEAVY = r"C:\Windows\Fonts\seguibl.ttf"
FONT_BOLD = r"C:\Windows\Fonts\segoeuib.ttf"
FONT_REG = r"C:\Windows\Fonts\segoeui.ttf"


def load(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return json.load(f)


def font(path, size):
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.load_default()


# ------------------------------------------------------------------ visuals
def background(seed=0):
    rng = np.random.default_rng(seed)
    img = Image.new("RGB", (W, H), render.BG)
    glow = Image.new("RGB", (W, H), (0, 0, 0))
    d = ImageDraw.Draw(glow)
    for color in ((45, 212, 191), (59, 130, 246), (139, 92, 246)):
        x, y, r = int(rng.uniform(0.1, 0.9) * W), int(rng.uniform(0.1, 0.9) * H), int(rng.uniform(260, 420))
        d.ellipse([x - r, y - r, x + r, y + r], fill=tuple(int(c * 0.35) for c in color))
    glow = glow.filter(ImageFilter.GaussianBlur(160))
    img = Image.fromarray(np.clip(np.asarray(img, np.int16) + np.asarray(glow, np.int16), 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(img)
    for _ in range(70):  # faint stars
        x, y = rng.uniform(0, W), rng.uniform(0, H)
        s = rng.uniform(1, 2.6)
        a = int(rng.uniform(60, 160))
        d.ellipse([x - s, y - s, x + s, y + s], fill=(a, a, a))
    return img


def centered(d, y, text, f, fill, max_w=W - 200):
    size = f.size
    while d.textlength(text, font=f) > max_w and size > 30:
        size -= 4
        f = font(f.path, size)
    d.text(((W - d.textlength(text, font=f)) / 2, y), text, font=f, fill=fill)
    return f


def card(kicker, title, sub, seed):
    img = background(seed)
    d = ImageDraw.Draw(img)
    d.text((W / 2, 70), "WONDERLOOPING", font=font(FONT_BOLD, 30), fill=(139, 147, 167), anchor="mt")
    if kicker:
        centered(d, 330, kicker, font(FONT_BOLD, 46), render.ACCENT)
    centered(d, 410, title, font(FONT_HEAVY, 96), render.FG)
    d.rounded_rectangle([W / 2 - 110, 560, W / 2 + 110, 570], radius=5, fill=render.ACCENT)
    if sub:
        centered(d, 610, sub, font(FONT_REG, 40), (180, 186, 200))
    return img


def thumbnail(ep, leaders, path):
    """1280x720: two-line headline + a mini bar chart of the first ranking's top 5."""
    tw, th = 1280, 720
    img = background(zlib.crc32(ep["id"].encode())).resize((tw, th))
    d = ImageDraw.Draw(img)
    l1, l2 = ep["thumb"]
    f = font(FONT_HEAVY, 120)
    for size in range(120, 40, -6):
        f = font(FONT_HEAVY, size)
        if max(d.textlength(l1, font=f), d.textlength(l2, font=f)) < 700:
            break
    d.text((50, 120), l1, font=f, fill=render.FG, stroke_width=4, stroke_fill=(0, 0, 0))
    d.text((50, 120 + f.size * 1.15), l2, font=f, fill=render.ACCENT, stroke_width=4, stroke_fill=(0, 0, 0))
    d.rounded_rectangle([50, 600, 390, 660], radius=14, fill=(250, 204, 21))
    d.text((220, 630), "TOP 15 · DATA", font=font(FONT_HEAVY, 34), fill=(15, 17, 23), anchor="mm")
    vmax = leaders[0][1] if leaders else 1
    for i, (name, v) in enumerate(leaders[:5]):
        y = 150 + i * 92
        w = int(330 * v / vmax) + 40
        d.rounded_rectangle([830, y, 830 + w, y + 66], radius=10, fill=render.PALETTE[i])
        d.text((820, y + 33), name[:14], font=font(FONT_BOLD, 30), fill=render.FG, anchor="rm")
    img.save(path)


# ------------------------------------------------------------------- audio
def voice(text, path):
    sys.path.insert(0, os.path.join(HERE, "explainer"))
    import make_explainer  # heavy (torch); imported only when needed
    audio, _ = make_explainer.tts(text)
    pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(make_explainer.SR)
        wf.writeframes(pcm.tobytes())
    return len(pcm) / make_explainer.SR


def run(cmd, log):
    with open(log, "a", encoding="utf-8") as f:
        p = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT)
    if p.returncode:
        raise RuntimeError(f"ffmpeg failed: see {log}")


def card_clip(img, text, out, tmp, seed, log):
    """Still card + narration over a quiet music bed; length follows the voice."""
    png, vwav, mwav = (os.path.join(tmp, f"{os.path.basename(out)}.{x}") for x in ("png", "v.wav", "m.wav"))
    img.save(png)
    dur = voice(text, vwav) + 1.2
    music.generate(mwav, dur + 0.5, seed=seed)
    run([FFMPEG, "-y", "-loop", "1", "-framerate", str(FPS), "-i", png, "-i", vwav, "-i", mwav,
         "-filter_complex", "[1:a]aresample=44100,adelay=400:all=1,apad[v];[2:a]volume=0.12[m];"
         "[v][m]amix=inputs=2:duration=shortest:normalize=0,aformat=channel_layouts=stereo[a]",
         "-map", "0:v", "-map", "[a]", "-t", f"{dur:.2f}", "-r", str(FPS),
         "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-tune", "stillimage",
         "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2", out], log)
    return dur


# -------------------------------------------------------------------- build
def stamp(sec):
    sec = int(sec)
    return f"{sec // 60}:{sec % 60:02d}"


def build(ep):
    t0 = time.time()
    topics = {t["id"]: t for t in load("topics.json")}
    folder = os.path.join(OUT, f"long_{ep['id']}")
    tmp = os.path.join(folder, "_tmp")
    os.makedirs(tmp, exist_ok=True)
    log = os.path.join(folder, "ffmpeg.log")
    open(log, "w").close()
    seed0 = zlib.crc32(ep["id"].encode()) % 1000

    clips, chapters, credits, elapsed = [], [], [], 0.0
    leaders = []
    n = len(ep["topics"])

    print(f"[long:{ep['id']}] intro card ...", flush=True)
    c = os.path.join(tmp, "00_intro.mp4")
    d = card_clip(card("", ep["thumb"][0].title() + " " + ep["thumb"][1].title(), f"{n} rankings · Top 15 · World Bank data", seed0),
                  f"Welcome to Wonderlooping. {ep['intro']} Let's go.", c, tmp, seed0, log)
    clips.append(c)
    chapters.append((0, "Intro"))
    elapsed += d

    for i, tid in enumerate(ep["topics"], 1):
        t = topics[tid]
        df = make_video.build_data(t)
        start, end = int(df.index.min()), int(df.index.max())
        # Shorts titles say "Top 10" but long-form races show TOP_N bars
        lines = [re.sub(r"\bTop \d+\b", f"Top {TOP_N}", ln) for ln in t["title_lines"]]
        title = " ".join(lines)
        if i == 1:
            last = df.iloc[-1].sort_values(ascending=False)
            leaders = list(last.head(5).items())

        print(f"[long:{ep['id']}] chapter {i}/{n}: {tid} ({start}-{end}) ...", flush=True)
        c = os.path.join(tmp, f"{i:02d}a_card.mp4")
        d = card_clip(card(f"CHAPTER {i} OF {n}", title, f"{start}–{end}  ·  Top {TOP_N}", seed0 + i),
                      f"Chapter {i}. {title}, from {start} to {end}.", c, tmp, seed0 + i, log)
        chapters.append((elapsed, f"{title} ({start}–{end})"))
        clips.append(c)
        elapsed += d

        spy = min(4.0, max(1.0, SEGMENT_SEC / max(1, len(df.index) - 1)))
        steps = int(round(spy * FPS))
        frames = int(1.0 * FPS) + (len(df.index) - 1) * steps + 1 + int(4.0 * FPS)
        mwav = os.path.join(tmp, f"{i:02d}b_music.wav")
        music.generate(mwav, frames / FPS + 0.5, seed=seed0 + 100 + i)
        c = os.path.join(tmp, f"{i:02d}b_race.mp4")
        render.render(df, c, title_lines=lines, highlights=t.get("highlights", []),
                      subtitle=t["subtitle"].format(start=start, end=end), kind=t["kind"],
                      question="", music_path=mwav, top_n=TOP_N, sec_per_year=spy, fps=FPS,
                      hold_sec=4.0, log_path=log, unit=t.get("unit", ""), layout="landscape")
        clips.append(c)
        elapsed += frames / FPS
        credits.append(f"• {t['indicator_name']} ({t['indicator']}){t.get('data_note', '')}")

    print(f"[long:{ep['id']}] outro + joining ...", flush=True)
    c = os.path.join(tmp, "99_outro.mp4")
    card_clip(card("THANKS FOR WATCHING", "Which ranking surprised you?", "Tell us in the comments  ·  Subscribe for more", seed0 + 99),
              "Which of these rankings surprised you the most? Tell us in the comments, and subscribe to "
              "Wonderlooping for more curious stuff.", c, tmp, seed0 + 99, log)
    clips.append(c)
    chapters.append((elapsed, "Your turn"))

    lst = os.path.join(tmp, "list.txt")
    with open(lst, "w", encoding="utf-8") as f:
        f.writelines(f"file '{p.replace(os.sep, '/')}'\n" for p in clips)
    joined = os.path.join(tmp, "joined.mp4")
    run([FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", joined], log)
    video = os.path.join(folder, "video.mp4")
    run([FFMPEG, "-y", "-i", joined, "-c:v", "copy", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100",
         "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", video], log)

    thumbnail(ep, leaders, os.path.join(folder, "thumbnail.png"))
    desc = "\n".join(
        [ep["intro"], "Which ranking surprised you most? Comment below 👇", "",
         "Chapters:"] + [f"{stamp(s)} {name}" for s, name in chapters] +
        ["", "Follow Wonderlooping for curious stuff every day! 🌀", "",
         "Data: World Bank, World Development Indicators, licensed CC BY 4.0 (https://data.worldbank.org):"] +
        credits + ["Narration: AI voice. Music: original tracks made for this channel."])
    with open(os.path.join(folder, "upload.txt"), "w", encoding="utf-8") as f:
        f.write(f"TITLE:\n{ep['title']}\n\nDESCRIPTION:\n{desc}\n\nTAGS:\n{', '.join(ep['tags'])}\n")

    for p in glob.glob(os.path.join(tmp, "*")):
        os.remove(p)
    os.rmdir(tmp)
    print(f"[long:{ep['id']}] done: {stamp(elapsed)} long, in {time.time() - t0:.0f}s -> {video}", flush=True)
    return video


# --------------------------------------------------------------------- main
def waiting_longform():
    """True if a long-form is rendered but not uploaded, or uploaded and not yet public."""
    log = json.load(open(UPLOAD_LOG, encoding="utf-8")) if os.path.exists(UPLOAD_LOG) else []
    done = {e["folder"] for e in log}
    for d in glob.glob(os.path.join(OUT, "long_*")):
        if os.path.exists(os.path.join(d, "video.mp4")) and os.path.basename(d) not in done:
            return True
    now = dt.datetime.now(dt.timezone.utc)
    return any(e["folder"].startswith("long_") and e.get("publish_at")
               and dt.datetime.fromisoformat(e["publish_at"]) > now for e in log)


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    eps = load("longform.json")
    made = lambda e: os.path.exists(os.path.join(OUT, f"long_{e['id']}", "video.mp4"))  # noqa: E731
    if a.list:
        for e in eps:
            print(f"  {'[done]' if made(e) else '[    ]'} {e['id']:<14} {e['title']}")
        return
    if a.ids:
        chosen = [e for e in eps if e["id"] in a.ids]
    elif a.auto:
        if waiting_longform():
            print("A long-form video is already waiting to be published; nothing to make.")
            return
        chosen = [e for e in eps if not made(e)][:1]
        if not chosen:
            print("All long-form episodes in longform.json are made. Add new ones to keep going.")
            return
    else:
        ap.print_help()
        return
    for e in chosen:
        build(e)


if __name__ == "__main__":
    main()
