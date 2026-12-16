"""Weekly channel report from the YouTube Data API (views, likes, comments).

Run by daily_run.py every Monday (or by hand: python weekly_report.py).
Writes logs/weekly_report_<date>.md and keeps view snapshots in
uploader/stats_history.json so the next report can show weekly growth.
"""
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "uploader"))
import upload  # noqa: E402

HIST = os.path.join(HERE, "uploader", "stats_history.json")
LOGS = os.path.join(HERE, "logs")


def kind(folder):
    if folder.startswith("explainer_"):
        return "Explainer Short"
    if folder.startswith("long_"):
        return "Long-form"
    return "Data race Short"


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    yt = upload.youtube_client()
    ch = yt.channels().list(part="statistics", mine=True).execute()["items"][0]["statistics"]
    log = {e["video_id"]: e for e in upload.load_log() if e.get("video_id")}
    ids = list(log)
    vids = []
    for i in range(0, len(ids), 50):
        r = yt.videos().list(part="statistics,snippet,status", id=",".join(ids[i:i + 50])).execute()
        vids += r["items"]

    today = dt.date.today().isoformat()
    hist = json.load(open(HIST, encoding="utf-8")) if os.path.exists(HIST) else {}
    old_day = max((d for d in hist if d <= (dt.date.today() - dt.timedelta(days=6)).isoformat()), default=None)
    old = hist.get(old_day, {}).get("videos", {}) if old_day else {}
    old_subs = hist.get(old_day, {}).get("subs") if old_day else None

    rows = []
    for v in vids:
        if v["status"]["privacyStatus"] != "public":
            continue
        s = v["statistics"]
        views = int(s.get("viewCount", 0))
        rows.append(dict(id=v["id"], title=v["snippet"]["title"].replace(" #shorts", ""), kind=kind(log[v["id"]]["folder"]),
                         views=views, likes=int(s.get("likeCount", 0)), comments=int(s.get("commentCount", 0)),
                         week=views - old.get(v["id"], 0)))
    hist[today] = {"subs": int(ch.get("subscriberCount", 0)), "views": int(ch.get("viewCount", 0)),
                   "videos": {r["id"]: r["views"] for r in rows}}
    with open(HIST, "w", encoding="utf-8") as f:
        json.dump(hist, f, indent=1)

    subs = int(ch.get("subscriberCount", 0))
    lines = [f"# Wonderlooping weekly report — {today}", "",
             f"- **Subscribers:** {subs:,}" + (f" ({subs - old_subs:+,} this week)" if old_subs is not None else ""),
             f"- **Total channel views:** {int(ch.get('viewCount', 0)):,}",
             f"- **Public videos:** {len(rows)}", ""]
    if not rows:
        lines.append("No public videos yet.")
    else:
        lines += ["## By format", "", "| Format | Videos | Avg views | Avg likes | Views this week |", "|---|---|---|---|---|"]
        by = {}
        for r in rows:
            by.setdefault(r["kind"], []).append(r)
        ranked = sorted(by.items(), key=lambda kv: -sum(x["views"] for x in kv[1]) / len(kv[1]))
        for k, rs in ranked:
            lines.append(f"| {k} | {len(rs)} | {sum(x['views'] for x in rs) // len(rs):,} | "
                         f"{sum(x['likes'] for x in rs) / len(rs):.1f} | {sum(x['week'] for x in rs):,} |")
        lines += ["", "## Top 5 videos (all time)", ""]
        for r in sorted(rows, key=lambda r: -r["views"])[:5]:
            lines.append(f"- **{r['views']:,} views** · {r['title']} ({r['kind']}) — https://youtu.be/{r['id']}")
        if old:
            lines += ["", "## Fastest growing this week", ""]
            for r in sorted(rows, key=lambda r: -r["week"])[:5]:
                lines.append(f"- **+{r['week']:,}** · {r['title']}")
        lines += ["", "## What to do", ""]
        best = ranked[0][0]
        lines.append(f"- **{best}** has the highest average views. Make more of these; "
                     "copy the topics and hooks of the top 5 above.")
        if len(ranked) > 1:
            worst = ranked[-1]
            lines.append(f"- **{worst[0]}** averages {sum(x['views'] for x in worst[1]) // len(worst[1]):,} views. "
                         "Check its 'viewed vs swiped away' in Studio and try stronger hooks.")
        top_c = max(rows, key=lambda r: r["comments"])
        if top_c["comments"]:
            lines.append(f"- Most comments: *{top_c['title']}* ({top_c['comments']}). Reply to them and pin a question.")
        lines.append("- Studio → Analytics → each Short: aim for 60%+ 'viewed' (vs swiped away).")

    os.makedirs(LOGS, exist_ok=True)
    path = os.path.join(LOGS, f"weekly_report_{today}.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(f"\nSaved: {path}")


if __name__ == "__main__":
    main()
