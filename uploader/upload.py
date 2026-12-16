"""Upload ready videos from output/ to YouTube with title, description, tags,
SRT captions and a publish schedule.

One-time setup: put client_secret.json (Google Cloud OAuth "Desktop app" client)
in this folder, then run once and approve in the browser.

Usage:
  python upload.py --dry-run              # show what would be uploaded and when
  python upload.py --count 4              # upload the next 4, scheduled in the next free slots
  python upload.py --count 4 --now        # upload the next 4 as public right away
Slots default to 09:00, 13:00, 17:00, 21:00 India time (change with --times).
"""
import argparse
import datetime as dt
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "output")
CLIENT_SECRET = os.path.join(HERE, "client_secret.json")
TOKEN = os.path.join(HERE, "token.json")
LOG = os.path.join(HERE, "uploaded.json")
SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube.force-ssl"]  # force-ssl is needed for captions
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
EDUCATION = "27"
_DESK = next((d for d in (os.path.expanduser("~/OneDrive/Desktop"), os.path.expanduser("~/Desktop")) if os.path.isdir(d)),
             HERE)
LOGIN_NOTE = os.path.join(_DESK, "WONDERLOOPING - LOGIN NEEDED.txt")


def load_log():
    if os.path.exists(LOG):
        with open(LOG, encoding="utf-8") as f:
            return json.load(f)
    return []


def save_log(log):
    with open(LOG, "w", encoding="utf-8") as f:
        json.dump(log, f, indent=2)


def parse_upload_txt(path):
    text = open(path, encoding="utf-8").read()
    parts, key = {}, None
    for line in text.splitlines():
        if line.strip() in ("TITLE:", "DESCRIPTION:", "TAGS:"):
            key = line.strip()[:-1].lower()
            parts[key] = []
        elif key:
            parts[key].append(line)
    title = "\n".join(parts.get("title", [])).strip()
    desc = "\n".join(parts.get("description", [])).strip()
    tags = [t.strip() for t in " ".join(parts.get("tags", [])).split(",") if t.strip()]
    return title[:100], desc[:4900], tags


def stock_heavy(folder, min_share=0.5):
    """True if at least half the explainer's scenes use stock video (stock.json from make_explainer)."""
    try:
        s = json.load(open(os.path.join(folder, "stock.json"), encoding="utf-8"))
        return s["stock_scenes"] >= min_share * s["scenes"]
    except Exception:
        return False


def ready_queue(log):
    """Ready videos not uploaded yet, alternating data races and explainers."""
    done = {e["folder"] for e in log}
    data, expl = [], []
    for d in sorted(glob.glob(os.path.join(OUT, "*"))):
        name = os.path.basename(d)
        if not os.path.isdir(d) or name in done or name.startswith("long_"):
            continue
        if not (os.path.exists(os.path.join(d, "video.mp4")) and os.path.exists(os.path.join(d, "upload.txt"))):
            continue
        if name.startswith("explainer_") and not stock_heavy(d):
            continue  # animated-only explainers get far fewer views; wait for a stock re-render
        (expl if name.startswith("explainer_") else data).append(d)
    # data races follow the order in topics.json (most catchy first)
    try:
        order = [t["id"] for t in json.load(open(os.path.join(ROOT, "topics.json"), encoding="utf-8"))]
    except Exception:
        order = []
    rank = lambda d: order.index(d.split("_", 1)[1]) if d.split("_", 1)[-1] in order else 999  # noqa: E731
    data.sort(key=lambda d: (rank(os.path.basename(d)), d))
    # explainers in the order they were rendered (make_explainer mixes categories)
    expl.sort(key=lambda d: os.path.getmtime(os.path.join(d, "video.mp4")))
    q = []
    while data or expl:
        if data:
            q.append(data.pop(0))
        if expl:
            q.append(expl.pop(0))
    return q


def next_slots(log, n, times):
    """Next n free publish times (IST) after now and after anything already scheduled."""
    now = dt.datetime.now(IST)
    last = max([dt.datetime.fromisoformat(e["publish_at"]) for e in log
                if e.get("publish_at") and not e["folder"].startswith("long_")] + [now])
    slots, day = [], last.date()
    while len(slots) < n:
        for hhmm in times:
            h, m = map(int, hhmm.split(":"))
            t = dt.datetime(day.year, day.month, day.day, h, m, tzinfo=IST)
            if t > last + dt.timedelta(minutes=30) and t > now + dt.timedelta(minutes=20):
                slots.append(t)
                if len(slots) == n:
                    break
        day += dt.timedelta(days=1)
    return slots


def next_saturday_evening(log, hhmm="19:00"):
    """Next Saturday slot (IST) that is at least 2 h away and not already used by a long-form."""
    h, m = map(int, hhmm.split(":"))
    now = dt.datetime.now(IST)
    taken = {e["publish_at"] for e in log if e["folder"].startswith("long_") and e.get("publish_at")}
    day = now.date()
    while True:
        if day.weekday() == 5:
            t = dt.datetime(day.year, day.month, day.day, h, m, tzinfo=IST)
            if t > now + dt.timedelta(hours=2) and t.isoformat() not in taken:
                return t
        day += dt.timedelta(days=1)


def longform_queue(log):
    done = {e["folder"] for e in log}
    return [d for d in sorted(glob.glob(os.path.join(OUT, "long_*")))
            if os.path.basename(d) not in done and os.path.exists(os.path.join(d, "video.mp4"))
            and os.path.exists(os.path.join(d, "upload.txt"))]


def youtube_client():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    if not os.path.exists(CLIENT_SECRET):
        sys.exit(f"Missing {CLIENT_SECRET}. Download the OAuth client JSON from Google Cloud first.")
    creds = Credentials.from_authorized_user_file(TOKEN, SCOPES) if os.path.exists(TOKEN) else None
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except Exception:
            creds = None
    if not creds or not creds.valid:
        if os.environ.get("WONDERLOOP_UNATTENDED"):
            # the daily task has no visible window: waiting for a browser login would hang forever
            note = LOGIN_NOTE
            with open(note, "w", encoding="utf-8") as f:
                f.write("YouTube login expired, so today's uploads did not happen.\n"
                        "Fix: open PowerShell and run\n"
                        f'  cd "{HERE}"\n  python upload.py --dry-run --login\n'
                        "then approve in the browser. Delete this file afterwards.\n")
            sys.exit("LOGIN NEEDED: YouTube token expired. See the note on the Desktop.")
        flow = InstalledAppFlow.from_client_secrets_file(CLIENT_SECRET, SCOPES)
        creds = flow.run_local_server(port=0, prompt="consent")
    with open(TOKEN, "w", encoding="utf-8") as f:
        f.write(creds.to_json())
    return build("youtube", "v3", credentials=creds)


def upload_one(yt, folder, publish_at):
    from googleapiclient.http import MediaFileUpload

    title, desc, tags = parse_upload_txt(os.path.join(folder, "upload.txt"))
    status = {"selfDeclaredMadeForKids": False, "containsSyntheticMedia": False,
              "license": "youtube", "embeddable": True}
    if publish_at:
        status.update(privacyStatus="private", publishAt=publish_at.astimezone(dt.timezone.utc).isoformat())
    else:
        status["privacyStatus"] = "public"
    body = {"snippet": {"title": title, "description": desc, "tags": tags, "categoryId": EDUCATION,
                        "defaultLanguage": "en", "defaultAudioLanguage": "en"},
            "status": status}
    media = MediaFileUpload(os.path.join(folder, "video.mp4"), mimetype="video/mp4",
                            chunksize=8 * 1024 * 1024, resumable=True)
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    resp = None
    while resp is None:
        prog, resp = req.next_chunk()
        if prog:
            print(f"    {int(prog.progress() * 100)}%", end="\r", flush=True)
    vid = resp["id"]
    thumb = os.path.join(folder, "thumbnail.png")
    if os.path.exists(thumb):
        try:
            yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(thumb, mimetype="image/png")).execute()
        except Exception as e:  # custom thumbnails need a phone-verified channel
            print(f"    (thumbnail not set: {str(e)[:160]})")
    srt = os.path.join(folder, "captions.srt")
    if os.path.exists(srt):
        yt.captions().insert(part="snippet",
                             body={"snippet": {"videoId": vid, "language": "en", "name": "English", "isDraft": False}},
                             media_body=MediaFileUpload(srt, mimetype="application/octet-stream")).execute()
    return vid, resp.get("status", {})


def upload_longform(log, a):
    queue = longform_queue(log)
    if not queue:
        print("No long-form video waiting.")
        return
    yt = None
    for folder in queue:
        name = os.path.basename(folder)
        when = None if a.now else next_saturday_evening(log)
        title, _, _ = parse_upload_txt(os.path.join(folder, "upload.txt"))
        print(f"- {name}: '{title}' -> {when.strftime('%a %d %b %H:%M IST') if when else 'public now'}")
        if a.dry_run:
            log = log + [{"folder": name, "publish_at": when.isoformat() if when else None}]
            continue
        yt = yt or youtube_client()
        vid, st = upload_one(yt, folder, when)
        log.append({"folder": name, "video_id": vid, "url": f"https://youtu.be/{vid}",
                    "publish_at": when.isoformat() if when else None,
                    "uploaded_at": dt.datetime.now(IST).isoformat(timespec="seconds")})
        save_log(log)
        print(f"    done: https://youtu.be/{vid}  privacy={st.get('privacyStatus')} publishAt={st.get('publishAt')}")


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # emoji in titles on Windows consoles
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=4)
    ap.add_argument("--times", default="09:00,13:00,17:00,21:00", help="daily IST slots")
    ap.add_argument("--now", action="store_true", help="publish immediately instead of scheduling")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--mark-uploaded", nargs="+", metavar="FOLDER",
                    help="output folder names you already uploaded by hand (so they are skipped)")
    ap.add_argument("--longform", action="store_true",
                    help="upload ready long-form videos (output/long_*), scheduled for Saturday 19:00 IST")
    ap.add_argument("--login", action="store_true", help="refresh the YouTube login (opens the browser if needed)")
    a = ap.parse_args()

    if a.login:
        youtube_client()
        print("YouTube login OK.")
        note = LOGIN_NOTE
        if os.path.exists(note):
            os.remove(note)
        return
    log = load_log()
    if a.longform:
        return upload_longform(log, a)
    if a.mark_uploaded:
        for name in a.mark_uploaded:
            log.append({"folder": os.path.basename(name.rstrip("/\\")), "video_id": None, "publish_at": None,
                        "uploaded_at": "manual"})
        save_log(log)
        print(f"Marked {len(a.mark_uploaded)} folder(s) as already uploaded.")
        return
    queue = ready_queue(log)[: a.count]
    if not queue:
        print("Nothing new to upload. Make more videos first.")
        return
    slots = [None] * len(queue) if a.now else next_slots(log, len(queue), a.times.split(","))
    for folder, when in zip(queue, slots):
        title, _, _ = parse_upload_txt(os.path.join(folder, "upload.txt"))
        cap = "with captions" if os.path.exists(os.path.join(folder, "captions.srt")) else "no captions (no speech)"
        print(f"- {os.path.basename(folder)}: '{title}' -> {when.strftime('%a %d %b %H:%M IST') if when else 'public now'} ({cap})")
    if a.dry_run:
        return

    yt = youtube_client()
    for folder, when in zip(queue, slots):
        name = os.path.basename(folder)
        print(f"uploading {name} ...", flush=True)
        vid, st = upload_one(yt, folder, when)
        log.append({"folder": name, "video_id": vid, "url": f"https://youtube.com/shorts/{vid}",
                    "publish_at": when.isoformat() if when else None,
                    "uploaded_at": dt.datetime.now(IST).isoformat(timespec="seconds")})
        save_log(log)
        print(f"    done: https://youtube.com/shorts/{vid}  privacy={st.get('privacyStatus')} publishAt={st.get('publishAt')}")
    print("\nIf YouTube shows these as 'Private (locked)', the Google project still needs its API audit; "
          "until then set them to Public/Scheduled in YouTube Studio.")


if __name__ == "__main__":
    main()
