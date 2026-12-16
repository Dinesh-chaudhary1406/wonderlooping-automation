"""Render a vertical (1080x1920) bar-chart-race video for YouTube Shorts / Reels.

Frames are drawn with matplotlib and piped straight into ffmpeg (bundled via
imageio-ffmpeg), so no editing software is needed.
"""
import os
import subprocess

import matplotlib
import numpy as np

matplotlib.use("Agg")
import imageio_ffmpeg  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.ticker import FuncFormatter, MaxNLocator  # noqa: E402

W, H, DPI = 1080, 1920, 100
BG = "#0e1117"
FG = "#f5f7fa"
MUTED = "#8b93a7"
GRID = "#252a35"
ACCENT = "#2dd4bf"
PALETTE = [
    "#3b82f6", "#ef4444", "#f59e0b", "#10b981", "#8b5cf6", "#ec4899",
    "#06b6d4", "#f97316", "#84cc16", "#6366f1", "#14b8a6", "#e11d48",
    "#eab308", "#a855f7", "#0ea5e9", "#22c55e", "#d946ef", "#fb7185",
]

_names = {f.name for f in font_manager.fontManager.ttflist}
FONT = "Segoe UI" if "Segoe UI" in _names else "DejaVu Sans"
FONT_HEAVY = "Segoe UI Black" if "Segoe UI Black" in _names else FONT


def _count(v, short):
    if v >= 1e9:
        return f"{v / 1e9:.1f}B" if short else f"{v / 1e9:.2f}B"
    if v >= 1e6:
        return f"{v / 1e6:.0f}M" if (v >= 1e8 or short) else f"{v / 1e6:.1f}M"
    if v >= 1e3:
        return f"{v / 1e3:.0f}K" if (v >= 1e5 or short) else f"{v / 1e3:.1f}K"
    return f"{v:,.0f}"


def fmt_value(v, kind, short=False, unit=""):
    if kind == "count":
        s = _count(v, short)
        return f"{s} {unit}" if unit and not short else s
    if kind == "usd":
        if v >= 1e12:
            return f"${v / 1e12:g}T" if short else f"${v / 1e12:.1f}T"
        if v >= 1e9:
            return f"${v / 1e9:.0f}B" if (v >= 1e11 or short) else f"${v / 1e9:.1f}B"
        if v >= 1e6:
            return f"${v / 1e6:.0f}M"
        return f"${v / 1e3:.0f}K" if short and v >= 1e3 else f"${v:,.0f}"
    if kind == "people":
        if v >= 1e9:
            return f"{v / 1e9:.2f}B" if not short else f"{v / 1e9:.1f}B"
        if v >= 1e6:
            return f"{v / 1e6:.0f}M"
        return f"{v / 1e3:.0f}K"
    if kind == "decimal":  # small rates such as 4.5 children per woman or 15.2 t CO2 per person
        s = f"{v:.0f}" if short else f"{v:.1f}"
        return f"{s} {unit}" if unit and not short else s
    if kind == "years":
        return f"{v:.0f}" if short else f"{v:.1f} yrs"
    if kind == "percent":
        return f"{v:.0f}%" if short else f"{v:.1f}%"
    return f"{v:,.0f}"


def _interpolate(df, top_n, steps_per_year, fps=30, swap_sec=0.9):
    """Smoothly interpolate values and ranks between yearly data points."""
    ranks = df.rank(axis=1, ascending=False, method="first")
    keep = ranks.columns[(ranks <= top_n + 1).any()]
    df = df[keep]
    ranks = df.rank(axis=1, ascending=False, method="first")

    n = len(df.index)
    idx = np.arange(n)
    fine = np.linspace(0, n - 1, (n - 1) * steps_per_year + 1)
    vals = np.column_stack([np.interp(fine, idx, df[c].values) for c in df.columns])
    # eased rank moves: bars swap places quickly, then settle (less label overlap).
    # The swap takes at most swap_sec of real time, however slow the race is.
    i0 = np.minimum(np.floor(fine).astype(int), n - 2)
    f = fine - i0
    width = min(0.55, swap_sec * fps / max(1, steps_per_year))
    f = np.clip((f - 0.15) / width, 0, 1)
    f = f * f * (3 - 2 * f)
    rv = ranks.values
    rks = rv[i0] + (rv[i0 + 1] - rv[i0]) * f[:, None]
    years = np.interp(fine, idx, df.index.values.astype(float))

    # stable colours: best-ever ranked countries get the first palette slots
    best = ranks.min().sort_values().index
    colors = {c: PALETTE[i % len(PALETTE)] for i, c in enumerate(best)}
    return list(df.columns), vals, rks, years, colors


def _title(fig, lines, highlights, y0, size, gap):
    """Centered multi-line title with keyword words in the accent colour."""
    renderer = fig.canvas.get_renderer()
    hl = {h.lower() for h in highlights}
    fig_w = fig.get_figwidth() * fig.dpi

    def width(s):
        t = fig.text(0, 0, s, fontsize=size, family=FONT_HEAVY)
        w = t.get_window_extent(renderer).width / fig_w
        t.remove()
        return w

    space = width("x x") - width("xx")
    for li, line in enumerate(lines):
        y = y0 - li * gap
        words = line.split()
        ws = [width(w) for w in words]
        total = sum(ws) + space * (len(words) - 1)
        x = 0.5 - total / 2
        for w, wd in zip(words, ws):
            color = ACCENT if w.strip(".,!?:").lower() in hl else FG
            fig.text(x, y, w, fontsize=size, family=FONT_HEAVY, color=color, va="center")
            x += wd + space


LAYOUTS = {
    # vertical Shorts / Reels
    "vertical": dict(size=(1080, 1920), title=(0.915, 44, 0.042), subtitle=(0.836, 19),
                     axes=[0.30, 0.37, 0.57, 0.43], year=(0.87, 0.322, 84), label=21, value=19, tick=14,
                     question=True),
    # 16:9 long-form (no end question; chapter cards are added by make_longform.py)
    "landscape": dict(size=(1920, 1080), title=(0.915, 38, 0.075), subtitle=(0.835, 18),
                      axes=[0.19, 0.06, 0.62, 0.70], year=(0.955, 0.10, 96), label=17, value=15, tick=13,
                      question=False),
}


def render(df, out_path, title_lines, highlights, subtitle, kind, question,
           music_path=None, top_n=10, sec_per_year=1.4, fps=30,
           intro_sec=1.0, hold_sec=3.0, log_path=None, unit="", layout="vertical"):
    L = LAYOUTS[layout]
    w, h = L["size"]
    steps = max(1, int(round(sec_per_year * fps)))
    names, vals, rks, years, colors = _interpolate(df, top_n, steps, fps)
    n_frames = len(years)
    order = [0] * int(intro_sec * fps) + list(range(n_frames)) + [n_frames - 1] * int(hold_sec * fps)
    duration = len(order) / fps

    fig = plt.figure(figsize=(w / DPI, h / DPI), dpi=DPI, facecolor=BG)
    if layout == "landscape" and len(title_lines) > 1:
        title_lines = [" ".join(title_lines)]
    _title(fig, title_lines, highlights, y0=L["title"][0], size=L["title"][1], gap=L["title"][2])
    fig.text(0.5, L["subtitle"][0], subtitle, ha="center", va="center", fontsize=L["subtitle"][1],
             color=MUTED, family=FONT)
    ax = fig.add_axes(L["axes"])
    year_txt = fig.text(L["year"][0], L["year"][1], "", ha="right", va="center", fontsize=L["year"][2],
                        color="#4a505c", family=FONT_HEAVY)
    if L["question"]:
        q1 = fig.text(0.5, 0.255, "", ha="center", va="center", fontsize=34, color=ACCENT, family=FONT_HEAVY)
        q2 = fig.text(0.5, 0.222, "", ha="center", va="center", fontsize=22, color=FG, family=FONT)
        follow = fig.text(0.5, 0.248, "Follow for a new data race every day", ha="center",
                          va="center", fontsize=20, color=MUTED, family=FONT)
    xlo, xhi = _axis_limits(vals, rks, top_n, kind, fps)

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    cmd = [ffmpeg, "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}",
           "-r", str(fps), "-i", "-"]
    if music_path:
        cmd += ["-i", music_path, "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "160k",
                "-ar", "44100", "-ac", "2", "-shortest"]
    cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", out_path]
    log = open(log_path or os.devnull, "w")
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=log, stderr=log)

    tick_fmt = FuncFormatter(lambda v, _: fmt_value(v, kind, short=True) if v > 0 else "")
    style = dict(label=L["label"], value=L["value"], tick=L["tick"], unit=unit)
    last_drawn = None
    try:
        for fi, k in enumerate(order):
            if k != last_drawn:
                _draw(ax, names, vals[k], rks[k], colors, top_n, kind, tick_fmt, xlo[k], xhi[k], style)
                year_txt.set_text(str(int(np.floor(years[k] + 1e-6))))
                last_drawn = k
            if L["question"] and fi == len(order) - int(hold_sec * fps):
                follow.set_text("")
                q1.set_text(question)
                q2.set_text("Comment below")
            fig.canvas.draw()
            proc.stdin.write(bytes(fig.canvas.buffer_rgba()))
    finally:
        proc.stdin.close()
        proc.wait()
        log.close()
        plt.close(fig)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed (exit {proc.returncode}); see {log_path}")
    return duration


def _axis_limits(vals, rks, top_n, kind, fps):
    """Per-frame x-axis range, smoothed so the axis never jumps.

    Money/people start at 0. For kinds where all values sit close together
    (life expectancy, percentages) the axis starts just below the smallest bar
    so differences are visible.
    """
    lo = np.zeros(len(vals))
    hi = np.zeros(len(vals))
    for k in range(len(vals)):
        shown = vals[k][rks[k] <= top_n]
        vmax = shown.max() if shown.size else 1.0
        vmin = shown.min() if shown.size else 0.0
        if kind in ("years", "percent"):
            lo[k] = max(0.0, vmin - (vmax - vmin) * 1.2 - 0.5)
        hi[k] = vmax
    win = max(1, fps // 2)
    kernel = np.ones(win) / win
    pad = lambda a: np.concatenate([np.full(win, a[0]), a, np.full(win, a[-1])])  # noqa: E731
    lo = np.convolve(pad(lo), kernel, mode="same")[win:-win]
    hi = np.convolve(pad(hi), kernel, mode="same")[win:-win]
    hi = lo + (hi - lo) * 1.30
    return lo, hi


def _draw(ax, names, v, r, colors, top_n, kind, tick_fmt, xlo, xhi, style=None):
    style = style or dict(label=21, value=19, tick=14, unit="")
    ax.clear()
    ax.set_facecolor(BG)
    mask = r <= top_n + 1
    shown = [i for i in range(len(names)) if mask[i]]
    span = xhi - xlo
    for i in shown:
        y = top_n + 1 - r[i]
        alpha = 1.0 if y >= 1 else max(0.0, (y - 0.45) / 0.55)
        ax.barh(y, v[i] - xlo, left=xlo, height=0.78, color=colors[names[i]], alpha=max(alpha, 0.0))
        if alpha <= 0.02:
            continue
        ax.text(xlo - span * 0.025, y, names[i], ha="right", va="center", fontsize=style["label"],
                color=FG, family=FONT, fontweight="bold", alpha=alpha, clip_on=False)
        ax.text(v[i] + span * 0.015, y, fmt_value(v[i], kind, unit=style["unit"]), ha="left", va="center",
                fontsize=style["value"], color=FG, family=FONT, alpha=alpha)
    ax.set_xlim(xlo, xhi)
    ax.set_ylim(0.45, top_n + 0.55)
    ax.xaxis.set_major_locator(MaxNLocator(4))
    ax.xaxis.set_major_formatter(tick_fmt)
    ax.xaxis.set_ticks_position("top")
    ax.tick_params(axis="x", colors=MUTED, labelsize=style["tick"], length=0, pad=6)
    ax.set_yticks([])
    ax.grid(axis="x", color=GRID, linewidth=1.2)
    ax.set_axisbelow(True)
    for s in ax.spines.values():
        s.set_visible(False)
