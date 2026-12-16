"""Check explainer scripts before rendering.

Usage:
  python validate_scripts.py            # check every script in scripts/
  python validate_scripts.py t001 t002  # check some
Exit code 1 if any script has an error.
"""
import csv
import glob
import json
import os
import sys

from fontTools.ttLib import TTFont

HERE = os.path.dirname(os.path.abspath(__file__))
EMOJI_FONT = r"C:\Windows\Fonts\seguiemj.ttf"
FOLLOW = "Follow Wonderlooping for curious stuff every day! 🌀"
MIN_WORDS, MAX_WORDS = 90, 130
MAX_HEADLINE = 24

_cmap = TTFont(EMOJI_FONT, fontNumber=0).getBestCmap()
_subjects = {r["id"]: r["subject"] for r in csv.DictReader(open(os.path.join(HERE, "topics.csv"), encoding="utf-8"))}


def check(path):
    errs = []
    try:
        d = json.load(open(path, encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        return [f"not valid JSON: {e}"], 0
    sid = os.path.splitext(os.path.basename(path))[0]
    for k in ("id", "subject", "yt_title", "scenes", "description", "tags"):
        if k not in d:
            errs.append(f"missing key '{k}'")
    if errs:
        return errs, 0
    if d["id"] != sid:
        errs.append(f"id '{d['id']}' does not match file name")
    if sid in _subjects and d["subject"] != _subjects[sid]:
        errs.append(f"subject should be '{_subjects[sid]}'")
    t = d["yt_title"]
    if not t.endswith(" #shorts"):
        errs.append("yt_title must end with ' #shorts'")
    if len(t) > 80:
        errs.append(f"yt_title too long ({len(t)} > 80)")
    sc = d["scenes"]
    if not 6 <= len(sc) <= 8:
        errs.append(f"{len(sc)} scenes (want 6-8)")
    words = 0
    for i, s in enumerate(sc, 1):
        for k in ("text", "headline", "emoji", "stock"):
            if not isinstance(s.get(k), str) or not s.get(k).strip():
                errs.append(f"scene {i}: missing '{k}'")
        if errs:
            continue
        words += len(s["text"].split())
        if len(s["headline"]) > MAX_HEADLINE:
            errs.append(f"scene {i}: headline '{s['headline']}' too long ({len(s['headline'])} > {MAX_HEADLINE})")
        if s["headline"] != s["headline"].upper() and "vs" not in s["headline"]:
            errs.append(f"scene {i}: headline should be UPPERCASE")
        cps = [c for c in s["emoji"] if ord(c) != 0xFE0F]
        if len(cps) != 1:
            errs.append(f"scene {i}: emoji '{s['emoji']}' must be ONE emoji (no ZWJ, flags, skin tones)")
        elif ord(cps[0]) not in _cmap:
            errs.append(f"scene {i}: emoji '{s['emoji']}' (U+{ord(cps[0]):04X}) not in Windows emoji font")
    if not errs:
        if not MIN_WORDS <= words <= MAX_WORDS:
            errs.append(f"{words} spoken words (want {MIN_WORDS}-{MAX_WORDS}, about 40-50 s)")
        if "Wonderlooping" not in sc[-1]["text"]:
            errs.append("last scene should be the 'Follow Wonderlooping...' call to action")
        if not d["description"].rstrip().endswith(FOLLOW):
            errs.append("description must end with the Follow Wonderlooping line")
        if not isinstance(d["tags"], list) or not 4 <= len(d["tags"]) <= 10:
            errs.append("tags: 4-10 strings")
    return errs, words


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    ids = sys.argv[1:]
    paths = [os.path.join(HERE, "scripts", f"{i}.json") for i in ids] if ids else \
        sorted(glob.glob(os.path.join(HERE, "scripts", "*.json")))
    bad = 0
    for p in paths:
        if not os.path.exists(p):
            print(f"{os.path.basename(p)}: MISSING")
            bad += 1
            continue
        errs, words = check(p)
        if errs:
            bad += 1
            print(f"{os.path.basename(p)}: " + "; ".join(errs))
    print(f"\n{len(paths) - bad}/{len(paths)} scripts OK")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
