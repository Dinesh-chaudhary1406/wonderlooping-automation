"""Daily job run by Windows Task Scheduler (task name: Wonderlooping Daily Upload).

1. Uploads the next 4 ready Shorts, scheduled into the next free
   09:00 / 13:00 / 17:00 / 21:00 IST slots (with captions). The queue alternates
   data races and explainers, so each day gets 2 + 2.
2. Uploads a finished long-form video (if any), scheduled for Saturday 19:00 IST.
3. Mondays: writes the weekly report (logs/weekly_report_<date>.md).
4. Renders 2 new data races and 2 new explainers for the coming days.
5. Renders next week's long-form episode if none is waiting (slowest step, so last).

Log of every run: logs/daily_<date>.log
"""
import datetime as dt
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LOGS = os.path.join(HERE, "logs")
PER_DAY = 4
DATA_PER_DAY = 2
EXPLAINERS_PER_DAY = 2
MAKE_LONGFORM = False  # paused on 2026-11-29 at the user's request; set True to resume weekly episodes


def run(cmd, cwd, log):
    log.write(f"\n$ {' '.join(cmd)}   (in {os.path.relpath(cwd, HERE)})\n")
    log.flush()
    # unbuffered so the log shows progress live; UNATTENDED makes upload.py exit instead of waiting for a login
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1", WONDERLOOP_UNATTENDED="1")
    # hidden console: closing a visible window used to kill the run (exit 0xC000013A)
    p = subprocess.run(cmd, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, env=env,
                       stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    log.write(f"-> exit code {p.returncode}\n")
    log.flush()
    return p.returncode


def main():
    os.makedirs(LOGS, exist_ok=True)
    py = sys.executable  # the task starts pythonw.exe (no window); children need python.exe
    if os.path.basename(py).lower() == "pythonw.exe":
        py = os.path.join(os.path.dirname(py), "python.exe")
    up = os.path.join(HERE, "uploader")
    path = os.path.join(LOGS, f"daily_{dt.date.today().isoformat()}.log")
    with open(path, "a", encoding="utf-8") as log:
        log.write(f"===== {dt.datetime.now().isoformat(timespec='seconds')} =====\n")
        code = run([py, "upload.py", "--count", str(PER_DAY)], up, log)
        run([py, "upload.py", "--longform"], up, log)
        if dt.date.today().weekday() == 0:
            run([py, "weekly_report.py"], HERE, log)
        run([py, "make_video.py", "--auto", "--count", str(DATA_PER_DAY)], HERE, log)
        run([py, "make_explainer.py", "--all", "--limit", str(EXPLAINERS_PER_DAY)],
            os.path.join(HERE, "explainer"), log)
        if MAKE_LONGFORM:
            run([py, "make_longform.py", "--auto"], HERE, log)
    sys.exit(code)


if __name__ == "__main__":
    main()
