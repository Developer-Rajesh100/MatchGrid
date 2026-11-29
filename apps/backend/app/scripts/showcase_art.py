"""Pillow-rendered artwork for the showcase seed: team crests, jersey portraits, tournament logos/banners.

Everything is drawn at 4x and downsampled with LANCZOS, so edges are crisp at the delivered size. The output
is plain PNG (WebP for the wide banner), passes `StorageService.validate_image_bytes`, and is small enough
(a few KB per crest or portrait) to embed as a data URI when R2 is not used.

Pure functions, no I/O and no randomness: the same inputs always produce the same pixels.
"""

import hashlib
import io
import math
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

SS = 4  # supersampling factor
SLATE = (11, 15, 20)  # Deep Stadium Slate
EMERALD = (16, 185, 129)  # Pitch Emerald

_FONT_CANDIDATES = (
    "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf", "Arial Bold.ttf", "arialbd.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)


@lru_cache(maxsize=32)
def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)  # Pillow >= 10.1: scalable built-in font


def hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _luma(rgb: tuple[int, int, int]) -> float:
    r, g, b = rgb
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast_text(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    return (255, 255, 255) if _luma(rgb) < 150 else (15, 23, 42)


def initials(name: str, limit: int = 2) -> str:
    parts = [w for w in name.replace("-", " ").split() if w[0].isalpha()]
    return "".join(w[0] for w in parts[:limit]).upper() or "?"


def _text_centered(draw: ImageDraw.ImageDraw, xy: tuple[float, float], text: str, size: int, fill, stroke=None,
                   stroke_width: int = 0) -> None:
    draw.text(xy, text, font=_font(size), fill=fill, anchor="mm", stroke_width=stroke_width, stroke_fill=stroke)


def _png(img: Image.Image, colors: int | None = None) -> bytes:
    buf = io.BytesIO()
    if colors:
        # a palette keeps flat-colour artwork tiny; FASTOCTREE is the quantiser that preserves alpha
        img = img.quantize(colors=colors, method=Image.Quantize.FASTOCTREE if img.mode == "RGBA" else Image.Quantize.MEDIANCUT)
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


# ------------------------------------------------------------------------------------------- crests


def _shield_points(w: int, h: int, inset: float = 0.0) -> list[tuple[float, float]]:
    """A heater-shield outline filling a w x h box (inset shrinks it uniformly)."""
    m = (0.07 + inset) * w
    top, side_end, tip = (0.06 + inset) * h, 0.52 * h, (0.96 - inset) * h
    left, right, mid = m, w - m, w / 2
    pts = [(left, top), (right, top), (right, side_end)]
    steps = 40
    for i in range(1, steps + 1):  # right flank curving to the tip
        t = i / steps
        x = (1 - t) ** 2 * right + 2 * (1 - t) * t * (right - 0.02 * w) + t ** 2 * mid
        y = (1 - t) ** 2 * side_end + 2 * (1 - t) * t * (tip - 0.06 * h) + t ** 2 * tip
        pts.append((x, y))
    for x, y in reversed(pts[3:-1]):  # mirror for the left flank
        pts.append((w - x, y))
    pts.append((left, side_end))
    return pts


def _pattern(layer: ImageDraw.ImageDraw, template: int, w: int, h: int, color: tuple[int, int, int]) -> None:
    """Secondary-colour design laid over the primary shield. Eight distinct templates."""
    t = template % 8
    if t == 0:  # vertical half
        layer.rectangle([w / 2, 0, w, h], fill=color)
    elif t == 1:  # horizontal band
        layer.rectangle([0, 0.38 * h, w, 0.60 * h], fill=color)
    elif t == 2:  # diagonal sash
        layer.polygon([(0, 0.18 * h), (0, 0.46 * h), (w, 0.86 * h), (w, 0.58 * h)], fill=color)
    elif t == 3:  # chevron
        layer.polygon([(0, 0.30 * h), (w / 2, 0.62 * h), (w, 0.30 * h), (w, 0.50 * h), (w / 2, 0.82 * h),
                       (0, 0.50 * h)], fill=color)
    elif t == 4:  # three pales
        for i in (0, 2, 4):
            layer.rectangle([i * w / 5, 0, (i + 1) * w / 5, h], fill=color)
    elif t == 5:  # saltire-style cross
        layer.rectangle([0.42 * w, 0, 0.58 * w, h], fill=color)
        layer.rectangle([0, 0.34 * h, w, 0.50 * h], fill=color)
    elif t == 6:  # chief (top band)
        layer.rectangle([0, 0, w, 0.30 * h], fill=color)
    else:  # roundel
        layer.ellipse([0.18 * w, 0.20 * h, 0.82 * w, 0.72 * h], fill=color)


def crest_png(name: str, primary: str, secondary: str, template: int, size: int = 160) -> bytes:
    """A shield crest: primary field, secondary design, white keyline, initials, and a star."""
    w = h = size * SS
    p, s = hex_rgb(primary), hex_rgb(secondary)
    shield = Image.new("L", (w, h), 0)
    ImageDraw.Draw(shield).polygon(_shield_points(w, h), fill=255)

    body = Image.new("RGBA", (w, h), p + (255,))
    _pattern(ImageDraw.Draw(body), template, w, h, s)
    # soft shading on the right flank gives the shield some volume
    shade = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(shade).polygon([(w / 2, 0), (w, 0), (w, h), (w / 2, h)], fill=(0, 0, 0, 34))
    body = Image.alpha_composite(body, shade)

    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out.paste(body, (0, 0), shield)
    d = ImageDraw.Draw(out)
    d.line(_shield_points(w, h) + [_shield_points(w, h)[0]], fill=(255, 255, 255, 255), width=int(0.035 * w), joint="curve")
    d.line(_shield_points(w, h, 0.045) + [_shield_points(w, h, 0.045)[0]], fill=SLATE + (150,), width=int(0.012 * w), joint="curve")

    text = initials(name)
    fill = (255, 255, 255)
    _text_centered(d, (w / 2, 0.50 * h), text, int(0.30 * w), fill, stroke=SLATE, stroke_width=int(0.020 * w))
    # a small star over the lettering
    cx, cy, r = w / 2, 0.24 * h, 0.060 * w
    star = []
    for i in range(10):
        ang = -math.pi / 2 + i * math.pi / 5
        rad = r if i % 2 == 0 else r * 0.42
        star.append((cx + rad * math.cos(ang), cy + rad * math.sin(ang)))
    d.polygon(star, fill=(251, 191, 36, 255), outline=SLATE + (255,))
    return _png(out.resize((size, size), Image.LANCZOS), colors=64)


# ----------------------------------------------------------------------------------------- portraits

PORTRAIT_SIZE = 256
PSS = 3  # portraits are drawn at 768 px and downsampled: crisp edges, ~10x cheaper than 4x on 256 px output

SKIN_TONES = [(255, 224, 198), (243, 199, 160), (227, 178, 132), (203, 146, 102), (166, 112, 74), (128, 82, 54),
              (92, 58, 40)]
HAIR_COLORS = [(22, 17, 15), (40, 28, 22), (66, 44, 30), (104, 70, 42), (150, 108, 62), (196, 154, 90),
               (178, 74, 36), (112, 112, 116)]
IRIS_COLORS = [(84, 56, 34), (58, 104, 148), (72, 112, 76), (112, 124, 132), (52, 36, 28)]
HAIR_STYLES = ("crop", "buzz", "quiff", "curly", "puff", "long", "bun", "bald", "side")
BEARDS = ("none", "none", "stubble", "short", "full", "moustache", "goatee")
JERSEY_PATTERNS = ("plain", "stripes", "sash", "hoops", "chest_band", "plain")


def _shade(rgb, f):
    return tuple(max(0, min(255, int(c * f))) for c in rgb)


def _mix(a, b, t):
    return tuple(int(a[i] * (1 - t) + b[i] * t) for i in range(3))


def _alpha(mask: Image.Image, a: int) -> Image.Image:
    return mask.point(lambda v: v * a // 255)


def _shape(w: int, h: int, draw_fn) -> Image.Image:
    m = Image.new("L", (w, h), 0)
    draw_fn(ImageDraw.Draw(m))
    return m


def _fill(img: Image.Image, mask: Image.Image, color, alpha: int = 255) -> None:
    img.paste(Image.new("RGB", img.size, color), (0, 0), _alpha(mask, alpha) if alpha != 255 else mask)


def _glow(w: int, h: int, cx: float, cy: float, r: float, strength: int) -> Image.Image:
    # radial_gradient reaches only ~70% (180/255) at the box edge midpoints; re-range it so the glow is exactly 0 at radius r
    g = ImageOps.invert(Image.radial_gradient("L")).point(lambda v: max(0, v - 75) * 255 // 180)
    g = g.resize((int(2 * r), int(2 * r)), Image.BILINEAR).point(lambda v: v * strength // 255)
    m = Image.new("L", (w, h), 0)
    m.paste(g, (int(cx - r), int(cy - r)))
    return m


def _side_shade(w: int, h: int, left: int, right: int) -> Image.Image:
    """Horizontal alpha ramp (0..255): left value at x=0 to right value at x=w."""
    g = Image.linear_gradient("L").transpose(Image.Transpose.ROTATE_90)
    g = g.resize((w, h), Image.BILINEAR)
    return g.point(lambda v: left + (right - left) * v // 255)


def _portrait_traits(name: str, number: int, is_manager: bool) -> dict:
    d = hashlib.sha256(f"{name}|{number}|{is_manager}".encode()).digest()
    pick = lambda i, seq: seq[d[i] % len(seq)]  # noqa: E731
    hair = pick(2, HAIR_COLORS)
    if is_manager and d[9] % 5 < 3:
        hair = (128, 128, 132) if d[9] % 2 else (172, 172, 176)  # a touch of grey for the staff
    style = pick(1, HAIR_STYLES)
    if is_manager and style in ("bun", "puff"):
        style = "side"
    beard = pick(3, BEARDS)
    if style in ("puff", "curly") and hair in HAIR_COLORS[4:]:
        hair = HAIR_COLORS[(d[2] % 4)]
    return dict(
        skin=pick(0, SKIN_TONES), hair=hair, style=style, beard=beard, iris=pick(4, IRIS_COLORS),
        pattern=pick(5, JERSEY_PATTERNS), width=(d[6] % 3 - 1) * 0.012, brow=d[7] % 3, smile=d[8] % 3,
        collar="v" if d[10] % 2 else "round", pattern_flip=bool(d[11] % 2),
    )


@lru_cache(maxsize=4096)
def portrait_webp(name: str, number: int, primary: str, secondary: str, is_manager: bool = False,
                  size: int = PORTRAIT_SIZE) -> bytes:
    """A broadcast-style head-and-shoulders illustration of a player (or coach), as WebP.

    Appearance is derived from the player's name and number (skin tone, hair, beard, eyes, brows, expression),
    the club kit from the team colours. Pure function of its arguments, so identical every run."""
    t = _portrait_traits(name, number, is_manager)
    W = H = size * PSS
    P = lambda fx, fy: (fx * W, fy * H)  # noqa: E731
    prim, sec = hex_rgb(primary), hex_rgb(secondary)
    skin = t["skin"]
    skin_dark, skin_light = _shade(skin, 0.74), _mix(skin, (255, 255, 255), 0.22)
    hair = t["hair"]

    # -- studio backdrop: slate gradient, team-tinted halo behind the head, soft stadium bokeh
    img = Image.new("RGB", (W, H))
    bd = ImageDraw.Draw(img)
    top, bottom = _mix(SLATE, prim, 0.22), SLATE
    for y in range(H):
        bd.line([(0, y), (W, y)], fill=_mix(top, bottom, y / H))
    _fill(img, _glow(W, H, W * 0.5, H * 0.38, W * 0.62, 150), _mix(prim, (255, 255, 255), 0.25))
    for fx, fy, fr, fa in ((0.12, 0.10, 0.10, 70), (0.30, 0.05, 0.06, 55), (0.88, 0.14, 0.12, 60), (0.74, 0.06, 0.05, 50)):
        _fill(img, _glow(W, H, fx * W, fy * H, fr * W, fa), (255, 244, 214))

    # -- torso and kit
    body = _shape(W, H, lambda d: d.ellipse([-0.12 * W, 0.71 * H, 1.12 * W, 1.62 * H], fill=255))
    if is_manager:
        coat = _mix((26, 32, 44), prim, 0.15)
        _fill(img, body, coat)
        shirt = _shape(W, H, lambda d: d.polygon([P(0.40, 0.72), P(0.60, 0.72), P(0.5, 0.97)], fill=255))
        _fill(img, shirt, (236, 240, 246))
        lapel_l = _shape(W, H, lambda d: d.polygon([P(0.36, 0.72), P(0.43, 0.72), P(0.50, 0.97), P(0.45, 1.0), P(0.29, 0.86)], fill=255))
        lapel_r = _shape(W, H, lambda d: d.polygon([P(0.64, 0.72), P(0.57, 0.72), P(0.50, 0.97), P(0.55, 1.0), P(0.71, 0.86)], fill=255))
        for m in (lapel_l, lapel_r):
            _fill(img, m, _shade(coat, 0.8))
        tie = _shape(W, H, lambda d: d.polygon([P(0.485, 0.76), P(0.515, 0.76), P(0.53, 0.98), P(0.5, 1.0), P(0.47, 0.98)], fill=255))
        _fill(img, tie, prim)
    else:
        _fill(img, body, prim)
        flip = -1 if t["pattern_flip"] else 1
        pat = Image.new("L", (W, H), 0)
        pd = ImageDraw.Draw(pat)
        if t["pattern"] == "stripes":
            for i in range(-1, 9):
                x0 = (0.06 + i * 0.13) * W
                pd.rectangle([x0, 0.6 * H, x0 + 0.065 * W, H], fill=255)
        elif t["pattern"] == "sash":
            pd.polygon([P(0.5 - 0.5 * flip, 0.70), P(0.5 - 0.5 * flip + 0.17 * flip, 0.70),
                        P(0.5 + 0.5 * flip + 0.17 * flip, 1.05), P(0.5 + 0.5 * flip, 1.05)], fill=255)
        elif t["pattern"] == "hoops":
            for i in range(6):
                y0 = (0.72 + i * 0.10) * H
                pd.rectangle([0, y0, W, y0 + 0.045 * H], fill=255)
        elif t["pattern"] == "chest_band":
            pd.rectangle([0, 0.86 * H, W, 0.94 * H], fill=255)
        _fill(img, ImageChops.multiply(pat, body), sec, 235)
        # raglan shoulder seams
        for sx in (0.16, 0.84):
            seam = _shape(W, H, lambda d, sx=sx: d.line([P(sx, 0.80), P(0.5 + (sx - 0.5) * 0.45, 0.76)], fill=255, width=int(0.012 * W)))
            _fill(img, ImageChops.multiply(seam, body), _shade(prim, 0.7), 150)
        # micro crest on the left chest
        cx, cy, cs = 0.69, 0.90, 0.075
        crest = _shape(W, H, lambda d: d.polygon([(cx * W + (px - 0.5) * cs * W, cy * H + (py - 0.5) * cs * 1.15 * H)
                                                   for px, py in _shield_points(100, 100)], fill=255))
        _fill(img, crest, (255, 255, 255))
        inner = _shape(W, H, lambda d: d.polygon([(cx * W + (px - 0.5) * cs * 0.78 * W, cy * H + (py - 0.5) * cs * 1.15 * 0.78 * H)
                                                   for px, py in _shield_points(100, 100)], fill=255))
        _fill(img, inner, sec if _luma(sec) < 215 else _shade(prim, 0.6))
        star = _shape(W, H, lambda d: d.ellipse([(cx - 0.012) * W, (cy - 0.016) * H, (cx + 0.012) * W, (cy + 0.012) * H], fill=255))
        _fill(img, star, (255, 255, 255))
    # fabric shading: darker towards the arms, a hard stadium light from the upper left
    _fill(img, ImageChops.multiply(_side_shade(W, H, 0, 140), body), (0, 0, 0), 120)
    _fill(img, ImageChops.multiply(_side_shade(W, H, 120, 0).point(lambda v: v // 2), body), (255, 255, 255), 90)

    # -- collar band (round neck) goes under the neck; then the neck, then a V opening on top
    if not is_manager and t["collar"] == "round":
        ring = _shape(W, H, lambda d: d.ellipse([0.395 * W, 0.705 * H, 0.605 * W, 0.825 * H], fill=255))
        _fill(img, ring, sec if _luma(sec) < 235 else (255, 255, 255))
        hole = _shape(W, H, lambda d: d.ellipse([0.418 * W, 0.705 * H, 0.582 * W, 0.795 * H], fill=255))
        _fill(img, hole, skin_dark)
    neck = _shape(W, H, lambda d: d.polygon([P(0.435, 0.56), P(0.565, 0.56), P(0.575, 0.72), P(0.5, 0.765), P(0.425, 0.72)], fill=255))
    _fill(img, neck, skin_dark)
    _fill(img, ImageChops.multiply(neck, _side_shade(W, H, 0, 150)), (0, 0, 0), 70)
    if is_manager:
        collar = _shape(W, H, lambda d: d.polygon([P(0.405, 0.735), P(0.5, 0.80), P(0.595, 0.735), P(0.60, 0.77), P(0.5, 0.84), P(0.40, 0.77)], fill=255))
        _fill(img, collar, (246, 248, 252))
    elif t["collar"] == "v":
        v = _shape(W, H, lambda d: d.polygon([P(0.405, 0.725), P(0.595, 0.725), P(0.5, 0.85)], fill=255))
        _fill(img, v, skin_dark)
        band = _shape(W, H, lambda d: d.line([P(0.405, 0.725), P(0.5, 0.85), P(0.595, 0.725)], fill=255, width=int(0.022 * W)))
        _fill(img, band, sec if _luma(sec) < 235 else (255, 255, 255))

    # -- head: cranium + jaw, ears, chin shadow onto the neck
    fw = t["width"]
    cranium = lambda d: d.ellipse([(0.31 - fw) * W, 0.16 * H, (0.69 + fw) * W, 0.52 * H], fill=255)  # noqa: E731
    jaw = lambda d: d.ellipse([(0.345 - fw) * W, 0.34 * H, (0.655 + fw) * W, 0.675 * H], fill=255)  # noqa: E731
    head = _shape(W, H, lambda d: (cranium(d), jaw(d)))
    ears = _shape(W, H, lambda d: (d.ellipse([(0.285 - fw) * W, 0.375 * H, (0.335 - fw) * W, 0.49 * H], fill=255),
                                   d.ellipse([(0.665 + fw) * W, 0.375 * H, (0.715 + fw) * W, 0.49 * H], fill=255)))
    _fill(img, ears, skin_dark)
    chin_shadow = ImageChops.multiply(neck, _shape(W, H, lambda d: d.ellipse([0.36 * W, 0.58 * H, 0.64 * W, 0.78 * H], fill=255)))
    _fill(img, chin_shadow.filter(ImageFilter.GaussianBlur(PSS * 3)), (0, 0, 0), 110)
    _fill(img, head, skin)
    # modelling: soft shadow on the far side, highlight on the forehead/cheek, rim light on the near edge
    _fill(img, ImageChops.multiply(head, _side_shade(W, H, 0, 255).point(lambda v: v // 3)), skin_dark, 200)
    hl = ImageChops.multiply(head, _glow(W, H, 0.43 * W, 0.34 * H, 0.17 * W, 255))
    _fill(img, hl, skin_light, 140)
    rim = ImageChops.subtract(head, ImageChops.offset(head, int(0.016 * W), 0)).filter(ImageFilter.GaussianBlur(PSS))
    _fill(img, rim, _mix(sec, (255, 255, 255), 0.55), 190)
    blush = lambda cx: _glow(W, H, cx * W, 0.50 * H, 0.06 * W, 255)  # noqa: E731
    for cx in (0.40, 0.60):
        _fill(img, ImageChops.multiply(head, blush(cx)), _mix(skin, (200, 80, 70), 0.45), 55)

    # -- hair (behind/around the face): a volume mask with the face cut out, so the hairline is a clean curve
    style = t["style"]
    if style != "bald":
        vol = Image.new("L", (W, H), 0)
        vd = ImageDraw.Draw(vol)
        if style == "buzz":
            vd.ellipse([(0.315 - fw) * W, 0.17 * H, (0.685 + fw) * W, 0.45 * H], fill=255)
        elif style == "crop":
            vd.ellipse([(0.295 - fw) * W, 0.125 * H, (0.705 + fw) * W, 0.46 * H], fill=255)
        elif style == "quiff":
            vd.ellipse([(0.295 - fw) * W, 0.10 * H, (0.705 + fw) * W, 0.46 * H], fill=255)
            vd.ellipse([0.33 * W, 0.06 * H, 0.66 * W, 0.26 * H], fill=255)
        elif style == "side":
            vd.ellipse([(0.295 - fw) * W, 0.13 * H, (0.705 + fw) * W, 0.47 * H], fill=255)
        elif style == "curly":
            vd.ellipse([(0.30 - fw) * W, 0.14 * H, (0.70 + fw) * W, 0.44 * H], fill=255)
            for i in range(11):
                a = math.pi * (1.02 + i * 0.096)
                cx_, cy_ = 0.5 + 0.215 * math.cos(a), 0.30 + 0.17 * math.sin(a)
                vd.ellipse([(cx_ - 0.05) * W, (cy_ - 0.05) * H, (cx_ + 0.05) * W, (cy_ + 0.05) * H], fill=255)
        elif style == "puff":
            vd.ellipse([(0.26 - fw) * W, 0.04 * H, (0.74 + fw) * W, 0.46 * H], fill=255)
        elif style == "long":
            vd.ellipse([(0.285 - fw) * W, 0.12 * H, (0.715 + fw) * W, 0.47 * H], fill=255)
            vd.polygon([P(0.285 - fw, 0.30), P(0.335, 0.30), P(0.31, 0.66), P(0.255, 0.68)], fill=255)
            vd.polygon([P(0.715 + fw, 0.30), P(0.665, 0.30), P(0.69, 0.66), P(0.745, 0.68)], fill=255)
        elif style == "bun":
            vd.ellipse([(0.30 - fw) * W, 0.13 * H, (0.70 + fw) * W, 0.45 * H], fill=255)
            vd.ellipse([0.43 * W, 0.04 * H, 0.57 * W, 0.17 * H], fill=255)
        hairline = {"buzz": 0.255, "crop": 0.265, "quiff": 0.285, "side": 0.275, "curly": 0.30, "puff": 0.30,
                    "long": 0.285, "bun": 0.27}[style]
        vd.ellipse([(0.355 - fw) * W, hairline * H, (0.645 + fw) * W, 0.64 * H], fill=0)  # the face
        # sideburns: keep hair down the side of the face for the short styles
        if style in ("crop", "quiff", "side", "buzz"):
            for sx in (0.337 - fw, 0.663 + fw - 0.018):
                vd.rectangle([sx * W, 0.30 * H, (sx + 0.018) * W, 0.40 * H], fill=255)
        vol = vol.filter(ImageFilter.GaussianBlur(PSS * 0.6))
        vol = vol.point(lambda v: 255 if v > 127 else 0)
        # a buzz cut is a shadow on the skull, not a solid colour
        color = _mix(skin, hair, 0.72) if style == "buzz" else hair
        _fill(img, vol, color)
        _fill(img, ImageChops.multiply(vol, _side_shade(W, H, 0, 255).point(lambda v: v // 2)), (0, 0, 0), 120)
        sheen = ImageChops.multiply(vol, _glow(W, H, 0.42 * W, 0.19 * H, 0.15 * W, 255))
        _fill(img, sheen, _mix(hair, (255, 255, 255), 0.45), 110 if style != "buzz" else 40)
        if style in ("quiff", "side"):  # a parting / sweep line
            part = _shape(W, H, lambda d: d.arc([0.36 * W, 0.12 * H, 0.70 * W, 0.40 * H], 205, 285, fill=255, width=int(0.008 * W)))
            _fill(img, ImageChops.multiply(part, vol), _shade(hair, 0.55), 220)

    # -- eyes and brows
    ey = 0.395
    for sx, side in ((0.415, -1), (0.585, 1)):
        ew, eh = 0.056, 0.026
        sclera = _shape(W, H, lambda d: d.ellipse([(sx - ew / 2) * W, (ey - eh / 2) * H, (sx + ew / 2) * W, (ey + eh / 2) * H], fill=255))
        _fill(img, sclera, (246, 246, 244))
        iris = _shape(W, H, lambda d: d.ellipse([(sx - 0.0155) * W, (ey - 0.0155) * H, (sx + 0.0155) * W, (ey + 0.0155) * H], fill=255))
        _fill(img, ImageChops.multiply(iris, sclera), t["iris"])
        pupil = _shape(W, H, lambda d: d.ellipse([(sx - 0.0075) * W, (ey - 0.0075) * H, (sx + 0.0075) * W, (ey + 0.0075) * H], fill=255))
        _fill(img, pupil, (12, 12, 14))
        glint = _shape(W, H, lambda d: d.ellipse([(sx - 0.011) * W, (ey - 0.011) * H, (sx - 0.004) * W, (ey - 0.004) * H], fill=255))
        _fill(img, glint, (255, 255, 255))
        lid = _shape(W, H, lambda d: d.arc([(sx - ew / 2) * W, (ey - eh / 2 - 0.006) * H, (sx + ew / 2) * W, (ey + eh / 2 + 0.002) * H], 188, 352, fill=255, width=int(0.007 * W)))
        _fill(img, lid, _shade(skin, 0.38))
        lower = _shape(W, H, lambda d: d.arc([(sx - ew / 2) * W, (ey - eh / 2) * H, (sx + ew / 2) * W, (ey + eh / 2 + 0.004) * H], 15, 165, fill=255, width=int(0.004 * W)))
        _fill(img, lower, skin_dark, 150)
        # brow: arched / flat / lowered inner end, always thick enough to read at 64 px
        tilt = {0: 0.0, 1: 0.012, 2: -0.008}[t["brow"]]
        inner_y, outer_y = 0.343 + tilt * side * -0.0 + tilt, 0.338 - tilt
        brow = _shape(W, H, lambda d: d.polygon([
            P(sx - side * 0.030, inner_y), P(sx + side * 0.034, outer_y - 0.004),
            P(sx + side * 0.034, outer_y + 0.010), P(sx - side * 0.030, inner_y + 0.014)], fill=255))
        _fill(img, brow, _shade(hair, 0.85) if hair != HAIR_COLORS[-1] else (92, 92, 96))
    # nose: bridge shadow + tip + nostrils
    bridge = _shape(W, H, lambda d: d.polygon([P(0.515, 0.40), P(0.54, 0.47), P(0.525, 0.488), P(0.49, 0.488), P(0.505, 0.47)], fill=255))
    _fill(img, bridge, skin_dark, 120)
    tip = _shape(W, H, lambda d: d.ellipse([0.472 * W, 0.462 * H, 0.528 * W, 0.50 * H], fill=255))
    _fill(img, tip, _shade(skin, 0.9), 150)
    for nx in (0.484, 0.516):
        nos = _shape(W, H, lambda d, nx=nx: d.ellipse([(nx - 0.006) * W, 0.488 * H, (nx + 0.006) * W, 0.496 * H], fill=255))
        _fill(img, nos, _shade(skin, 0.45), 190)

    # -- beard and moustache (under the mouth)
    beard = t["beard"]
    if beard in ("stubble", "short", "full", "goatee"):
        reach = {"stubble": 0.50, "short": 0.485, "full": 0.455, "goatee": 0.535}[beard]
        pts = [P(0.337 - fw, reach), P(0.40, reach + 0.03), P(0.5, reach + 0.015), P(0.60, reach + 0.03), P(0.663 + fw, reach),
               P(0.67 + fw, 0.60), P(0.60, 0.675), P(0.5, 0.70), P(0.40, 0.675), P(0.33 - fw, 0.60)]
        if beard == "goatee":
            pts = [P(0.43, 0.545), P(0.57, 0.545), P(0.585, 0.62), P(0.55, 0.68), P(0.45, 0.68), P(0.415, 0.62)]
        bmask = ImageChops.multiply(_shape(W, H, lambda d: d.polygon(pts, fill=255)), head).filter(ImageFilter.GaussianBlur(PSS * 0.8))
        if beard == "stubble":
            _fill(img, bmask, _mix(skin, hair, 0.78), 120)
        else:
            _fill(img, bmask.point(lambda v: 255 if v > 110 else 0), _shade(hair, 0.95))
            _fill(img, ImageChops.multiply(bmask, _side_shade(W, H, 0, 255).point(lambda v: v // 2)), (0, 0, 0), 90)
    if beard in ("short", "full", "moustache", "goatee"):
        stache = _shape(W, H, lambda d: d.polygon([P(0.435, 0.512), P(0.5, 0.505), P(0.565, 0.512), P(0.585, 0.532), P(0.5, 0.526), P(0.415, 0.532)], fill=255))
        _fill(img, stache, _shade(hair, 0.95))

    # -- mouth: lips patch inside the beard, then a smile line (teeth on the broad smile)
    smile = t["smile"]
    lip = _mix(skin, (170, 70, 70), 0.55)
    if beard in ("short", "full", "goatee"):
        patch = _shape(W, H, lambda d: d.ellipse([0.455 * W, 0.527 * H, 0.545 * W, 0.572 * H], fill=255))
        _fill(img, patch, _mix(skin, (150, 70, 66), 0.35))
    mw = {0: 0.085, 1: 0.10, 2: 0.07}[smile]
    my = 0.552
    if smile == 1:
        teeth = _shape(W, H, lambda d: d.pieslice([(0.5 - mw / 2) * W, (my - 0.028) * H, (0.5 + mw / 2) * W, (my + 0.03) * H], 10, 170, fill=255))
        _fill(img, teeth, (250, 250, 248))
        outline = _shape(W, H, lambda d: d.arc([(0.5 - mw / 2) * W, (my - 0.028) * H, (0.5 + mw / 2) * W, (my + 0.03) * H], 8, 172, fill=255, width=int(0.008 * W)))
        _fill(img, outline, _mix(lip, (60, 20, 24), 0.55))
    else:
        curve = 20 if smile == 0 else 6
        line = _shape(W, H, lambda d: d.arc([(0.5 - mw / 2) * W, (my - 0.018) * H, (0.5 + mw / 2) * W, (my + 0.012 + curve * 0.0006) * H], 18, 162, fill=255, width=int(0.009 * W)))
        _fill(img, line, _mix(lip, (60, 20, 24), 0.5))
        under = _shape(W, H, lambda d: d.arc([(0.5 - mw / 2 + 0.012) * W, (my + 0.004) * H, (0.5 + mw / 2 - 0.012) * W, (my + 0.03) * H], 30, 150, fill=255, width=int(0.006 * W)))
        _fill(img, under, skin_dark, 140)

    # -- final grade: bottom vignette and a thin team-colour keyline so a 64 px crop still reads as that club
    vg = _side_shade(W, H, 0, 0)
    vert = Image.linear_gradient("L").resize((W, H), Image.BILINEAR).point(lambda v: max(0, v - 150) * 255 // 105 // 3)
    _fill(img, vert, (0, 0, 0), 150)
    edge = Image.new("L", (W, H), 0)
    ImageDraw.Draw(edge).rectangle([0, 0, W - 1, H - 1], outline=255, width=int(0.018 * W))
    _fill(img, edge, prim, 255)
    buf = io.BytesIO()
    out = img.resize((size, size), Image.LANCZOS)
    grain = Image.effect_noise((size, size), 6).convert("RGB")  # fine film grain: photographic texture, a larger file
    out = ImageChops.add(out, grain, scale=1.0, offset=-128)
    out.save(buf, format="WEBP", quality=92, method=4)
    return buf.getvalue()


# ------------------------------------------------------------------------------------ logo / banner


def logo_png(name: str, color: str, year: str = "", size: int = 192) -> bytes:
    """Round tournament badge: ring in the brand colour, laurel arcs, initials."""
    w = h = size * SS
    c = hex_rgb(color)
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(out)
    d.ellipse([0.03 * w, 0.03 * h, 0.97 * w, 0.97 * h], fill=SLATE + (255,), outline=c + (255,), width=int(0.05 * w))
    d.ellipse([0.14 * w, 0.14 * h, 0.86 * w, 0.86 * h], fill=tuple(int(x * 0.35 + 12) for x in c) + (255,))
    d.arc([0.19 * w, 0.19 * h, 0.81 * w, 0.81 * h], 110, 250, fill=(251, 191, 36, 255), width=int(0.03 * w))
    d.arc([0.19 * w, 0.19 * h, 0.81 * w, 0.81 * h], 290, 70, fill=(251, 191, 36, 255), width=int(0.03 * w))
    _text_centered(d, (w / 2, 0.52 * h), initials(name, 3 if len(name.split()) > 2 else 2), int(0.22 * w),
                   (255, 255, 255), stroke=SLATE, stroke_width=int(0.012 * w))
    _text_centered(d, (w / 2, 0.69 * h), year, int(0.10 * w), (251, 191, 36))
    return _png(out.resize((size, size), Image.LANCZOS))


def banner_webp(title: str, subtitle: str, color: str, width: int = 1200, height: int = 300) -> bytes:
    """Wide hero banner: brand-colour to slate diagonal gradient, pitch markings, tournament title."""
    w, h = width * 2, height * 2  # 2x is plenty for a gradient, and keeps text crisp
    c = hex_rgb(color)
    img = Image.new("RGB", (w, h))
    px = img.load()
    for y in range(h):
        for x in range(w):
            t = min(1.0, (x / w) * 0.75 + (y / h) * 0.45)
            px[x, y] = (int(c[0] * (1 - t) + SLATE[0] * t), int(c[1] * (1 - t) + SLATE[1] * t),
                        int(c[2] * (1 - t) + SLATE[2] * t))
    over = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(over)
    line = (255, 255, 255, 46)
    lw = max(3, w // 400)
    od.rectangle([0.05 * w, 0.14 * h, 0.95 * w, 0.86 * h], outline=line, width=lw)
    od.line([(w / 2, 0.14 * h), (w / 2, 0.86 * h)], fill=line, width=lw)
    od.ellipse([w / 2 - 0.09 * h, h / 2 - 0.09 * h, w / 2 + 0.09 * h, h / 2 + 0.09 * h], outline=line, width=lw)
    od.rectangle([0.05 * w, 0.32 * h, 0.15 * w, 0.68 * h], outline=line, width=lw)
    od.rectangle([0.85 * w, 0.32 * h, 0.95 * w, 0.68 * h], outline=line, width=lw)
    img = Image.alpha_composite(img.convert("RGBA"), over).convert("RGB")
    d = ImageDraw.Draw(img)
    d.text((0.07 * w, 0.46 * h), title, font=_font(int(0.115 * h)), fill=(255, 255, 255), anchor="lm",
           stroke_width=3, stroke_fill=SLATE)
    d.text((0.07 * w, 0.70 * h), subtitle, font=_font(int(0.062 * h)), fill=(167, 243, 208), anchor="lm")
    buf = io.BytesIO()
    img.resize((width, height), Image.LANCZOS).save(buf, format="WEBP", quality=84, method=6)
    return buf.getvalue()
