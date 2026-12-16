"""One command: topic -> data -> music -> video -> upload text.

Usage:
  python make_video.py --list              # show topics and which are done
  python make_video.py --topic gdp         # make one specific video
  python make_video.py --auto              # make the next topic not made yet
  python make_video.py --auto --count 3    # make the next 3

Output: output/<date>_<topic>/video.mp4 + upload.txt (title, description, tags)
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
import zlib

import fetch_data
import music
import render

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "output")
HISTORY = os.path.join(OUT, "history.json")


def load_topics():
    with open(os.path.join(HERE, "topics.json"), encoding="utf-8") as f:
        return json.load(f)


def load_history():
    if os.path.exists(HISTORY):
        with open(HISTORY, encoding="utf-8") as f:
            return json.load(f)
    return []


def save_history(h):
    os.makedirs(OUT, exist_ok=True)
    with open(HISTORY, "w", encoding="utf-8") as f:
        json.dump(h, f, indent=2)


def build_data(t):
    """Topic -> wide DataFrame (year x country).

    Optional topic fields:
      min_coverage    share of countries a year needs to be kept (default 0.85)
      min_population  drop countries with fewer people (latest year)
      per_population  multiply by population x this factor, e.g. 0.01 turns
                      "% of people" into a head count, 0.001 turns "per 1,000" into a count
      scale           multiply all values (e.g. 1e6 for million tonnes -> tonnes)
    """
    df = fetch_data.indicator(t["indicator"], t["start"], t["end"])
    df = fetch_data.prepare(df, min_coverage=t.get("min_coverage", 0.85))
    if t.get("min_population") or t.get("per_population"):
        pop = fetch_data.prepare(fetch_data.indicator("SP.POP.TOTL", t["start"], 2025))
        if t.get("per_population"):
            cols = [c for c in df.columns if c in pop.columns]
            df = df[cols].mul(pop.reindex(df.index).ffill()[cols]) * t["per_population"]
        if t.get("min_population"):
            latest = pop.iloc[-1]
            df = df[[c for c in df.columns if latest.get(c, 0) >= t["min_population"]]]
    if t.get("scale"):
        df = df * t["scale"]
    return df


def upload_text(t, start, end):
    fill = lambda s: s.format(start=start, end=end)  # noqa: E731
    title = fill(t["yt_title"])
    desc = "\n".join([
        fill(t["hook"]),
        f"{t['question']} Comment below 👇",
        "",
        "Follow Wonderlooping for curious stuff every day! 🌀",
        "",
        f"Data: World Bank, World Development Indicators — {t['indicator_name']} "
        f"({t['indicator']}){t.get('data_note', '')}, licensed CC BY 4.0. https://data.worldbank.org",
        "Music: original track made for this channel.",
        "",
        " ".join(t["hashtags"]),
    ])
    tags = [h.lstrip("#") for h in t["hashtags"]] + ["data visualization", "bar chart race", "world ranking"]
    return title, desc, tags


def make(t):
    t0 = time.time()
    print(f"[{t['id']}] fetching data ...", flush=True)
    df = build_data(t)
    start, end = int(df.index.min()), int(df.index.max())

    folder = os.path.join(OUT, f"{dt.date.today().isoformat()}_{t['id']}")
    os.makedirs(folder, exist_ok=True)
    video = os.path.join(folder, "video.mp4")
    wav = os.path.join(folder, "music.wav")

    fps = 30
    sec_per_year = t.get("sec_per_year", 1.4)
    steps = int(round(sec_per_year * fps))
    frames = int(1.0 * fps) + (len(df.index) - 1) * steps + 1 + int(3.0 * fps)
    duration = frames / fps

    print(f"[{t['id']}] {start}-{end}, {duration:.1f}s video; making music ...", flush=True)
    music.generate(wav, duration + 0.5, seed=zlib.crc32(t["id"].encode()) % 1000)

    print(f"[{t['id']}] rendering {frames} frames ...", flush=True)
    render.render(
        df, video,
        title_lines=t["title_lines"],
        highlights=t.get("highlights", []),
        subtitle=t["subtitle"].format(start=start, end=end),
        kind=t["kind"],
        question=t["question"],
        music_path=wav,
        top_n=t.get("top_n", 10),
        sec_per_year=sec_per_year,
        fps=fps,
        log_path=os.path.join(folder, "ffmpeg.log"),
        unit=t.get("unit", ""),
    )
    os.remove(wav)

    title, desc, tags = upload_text(t, start, end)
    with open(os.path.join(folder, "upload.txt"), "w", encoding="utf-8") as f:
        f.write(f"TITLE:\n{title}\n\nDESCRIPTION:\n{desc}\n\nTAGS:\n{', '.join(tags)}\n")

    h = load_history()
    h.append({"topic": t["id"], "date": dt.datetime.now().isoformat(timespec="seconds"),
              "folder": os.path.relpath(folder, HERE), "years": f"{start}-{end}"})
    save_history(h)
    print(f"[{t['id']}] done in {time.time() - t0:.0f}s -> {video}", flush=True)
    return video


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--topic")
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--count", type=int, default=1)
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()

    topics = load_topics()
    done = {x["topic"] for x in load_history()}
    if a.list:
        for t in topics:
            print(f"  {'[done]' if t['id'] in done else '[    ]'} {t['id']:<18} {t['title_lines'][0]} {t['title_lines'][1]}")
        return
    if a.topic:
        chosen = [t for t in topics if t["id"] == a.topic]
        if not chosen:
            sys.exit(f"Unknown topic '{a.topic}'. Use --list.")
    elif a.auto:
        chosen = [t for t in topics if t["id"] not in done][: a.count]
        if not chosen:
            sys.exit("All topics in topics.json are done. Add new ones to keep going.")
    else:
        ap.print_help()
        return
    for t in chosen:
        make(t)


if __name__ == "__main__":
    main()
