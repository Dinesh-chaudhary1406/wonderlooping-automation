"""Wonderlooping channel art: profile picture (800x800) + YouTube banner (2048x1152)
+ Facebook cover (1640x624). Drawn at 3x and downsampled for smooth edges."""
import math
import os

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

NAME = "Wonderlooping"
HERE = os.path.dirname(os.path.abspath(__file__))
SS = 3  # supersampling
BG = (14, 17, 23)
STOPS = [(45, 212, 191), (99, 102, 241), (236, 72, 153), (245, 158, 11)]  # teal, indigo, pink, amber
FONT_HEAVY = r"C:\Windows\Fonts\seguibl.ttf"
FONT_REG = r"C:\Windows\Fonts\segoeui.ttf"


def grad(t):
    """Colour along the loop, t in [0,1], cycling through STOPS and back."""
    t = t % 1.0
    seg = t * len(STOPS)
    i = int(seg)
    f = seg - i
    a, b = STOPS[i % len(STOPS)], STOPS[(i + 1) % len(STOPS)]
    return tuple(int(a[k] + (b[k] - a[k]) * f) for k in range(3))


def glow_blobs(img, blobs):
    layer = Image.new("RGB", img.size, BG)
    d = ImageDraw.Draw(layer)
    for (cx, cy, r, col) in blobs:
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=col)
    layer = layer.filter(ImageFilter.GaussianBlur(img.size[0] // 9))
    return Image.blend(img, layer, 0.55)


def draw_loop(img, cx, cy, a, width, sparkle=True):
    """Infinity loop (lemniscate) with a colour gradient along the stroke."""
    d = ImageDraw.Draw(img)
    n = 2400
    pts = []
    for k in range(n + 1):
        t = 2 * math.pi * k / n
        s = math.sin(t)
        den = 1 + s * s
        pts.append((cx + a * math.cos(t) / den, cy + a * s * math.cos(t) / den))
    # soft glow underneath
    glow = Image.new("RGB", img.size, (0, 0, 0))
    gd = ImageDraw.Draw(glow)
    r = width * 1.6
    for k in range(0, n, 3):
        x, y = pts[k]
        gd.ellipse([x - r, y - r, x + r, y + r], fill=grad(k / n))
    glow = glow.filter(ImageFilter.GaussianBlur(width * 1.4)).point(lambda v: int(v * 0.55))
    img.paste(ImageChops.screen(img, glow))
    d = ImageDraw.Draw(img)
    r = width / 2
    for k in range(n + 1):
        x, y = pts[k]
        d.ellipse([x - r, y - r, x + r, y + r], fill=grad(k / n))
    if sparkle:
        star(d, cx + a * 0.98, cy - a * 0.42, a * 0.13, (255, 255, 255))
        star(d, cx + a * 1.16, cy - a * 0.18, a * 0.06, (255, 255, 255))


def star(d, x, y, s, col):
    """4-point sparkle."""
    w = s * 0.22
    d.polygon([(x, y - s), (x + w, y - w), (x + s, y), (x + w, y + w),
               (x, y + s), (x - w, y + w), (x - s, y), (x - w, y - w)], fill=col)


def gradient_text(img, xy, text, font, anchor="lm"):
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).text(xy, text, font=font, fill=255, anchor=anchor)
    bbox = mask.getbbox()
    fill = Image.new("RGB", img.size, BG)
    fd = ImageDraw.Draw(fill)
    x0, x1 = bbox[0], bbox[2]
    for x in range(x0, x1 + 1):
        fd.line([(x, bbox[1]), (x, bbox[3])], fill=grad(0.0 + 0.55 * (x - x0) / max(1, x1 - x0)))
    img.paste(fill, (0, 0), mask)


def profile():
    S = 800 * SS
    img = Image.new("RGB", (S, S), BG)
    img = glow_blobs(img, [(S * 0.25, S * 0.3, S * 0.25, (20, 60, 70)),
                           (S * 0.78, S * 0.72, S * 0.28, (60, 25, 60))])
    draw_loop(img, S / 2, S / 2, a=S * 0.34, width=S * 0.085)
    img = img.resize((800, 800), Image.LANCZOS)
    img.save(os.path.join(HERE, "profile_800.png"))


def wordmark_banner(W, H, safe_w, safe_h, name):
    img = Image.new("RGB", (W * SS, H * SS), BG)
    w, h = W * SS, H * SS
    img = glow_blobs(img, [(w * 0.18, h * 0.35, h * 0.35, (18, 70, 75)),
                           (w * 0.82, h * 0.65, h * 0.40, (70, 25, 70)),
                           (w * 0.5, h * 0.5, h * 0.25, (30, 30, 75))])
    # content block centred inside the safe area
    sw, sh = safe_w * SS, safe_h * SS
    # shrink the whole block until it fits in 90% of the safe width (mobile crop)
    for _ in range(40):
        loop_a = sh * 0.36
        font = ImageFont.truetype(FONT_HEAVY, int(sh * 0.40))
        tag_font = ImageFont.truetype(FONT_REG, int(sh * 0.12))
        title_w = ImageDraw.Draw(img).textlength(NAME, font=font)
        loop_w = loop_a * 2.3
        gap = sh * 0.12
        total = loop_w + gap + title_w
        if total <= 0.90 * sw:
            break
        sh *= 0.97
    x0 = w / 2 - total / 2
    draw_loop(img, x0 + loop_w / 2, h / 2, a=loop_a, width=sh * 0.075, sparkle=True)
    tx = x0 + loop_w + gap
    gradient_text(img, (tx, h / 2 - sh * 0.07), NAME, font, anchor="lm")
    ImageDraw.Draw(img).text((tx + sh * 0.02, h / 2 + sh * 0.24), "Curious stuff. Every day.",
                             font=tag_font, fill=(200, 205, 215), anchor="lm")
    img = img.resize((W, H), Image.LANCZOS)
    img.save(os.path.join(HERE, name))


if __name__ == "__main__":
    profile()
    wordmark_banner(2048, 1152, 1235, 338, "youtube_banner_2048x1152.png")
    wordmark_banner(1640, 624, 1100, 300, "facebook_cover_1640x624.png")
    print("saved to", HERE)
