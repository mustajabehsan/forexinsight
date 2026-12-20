"""Generate the Forex Insight icon, logo and installer artwork.

Brand mark: the Mustajab Solutions "m", taken exactly from the company logo
(Logo/Mustajab-Solutions-Logo.svg) and drawn as it is there: the third leg split
by a diagonal cut, with the piece below the cut in the logo's blue-grey. It sits
on a dark slate tile. Each leg of the m has a soft green or red candlestick
shaded into it, rising from leg to leg (the "forex shade"); it is left out at
small icon sizes where it would only be noise.

Writes Code/assets/{icon.ico, logo.png, logo-1024.png, logo.svg} and
Code/build/artwork/*.bmp (the large wizard image needs the Segoe UI fonts, so it
is only rebuilt on Windows).
"""

import os
import re

from PIL import Image, ImageChops, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
FONTS = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")

TILE_TOP, TILE_BOTTOM = (30, 41, 59), (11, 17, 29)
UP, DOWN, GOLD = (38, 194, 129), (240, 83, 80), (232, 182, 64)
INK = (238, 241, 246)                       # the m on the dark tile

# The "m" outline from the Mustajab Solutions logo, in its own SVG units.
M_PATH = (
    "M 36.441406 39.144531 L 36.441406 25.878906 L 38.515625 25.878906 L 38.527344 28.84375 L "
    "38.363281 28.84375 C 38.546875 28.125 38.832031 27.53125 39.222656 27.058594 C 39.613281 "
    "26.589844 40.074219 26.234375 40.601562 25.996094 C 41.125 25.761719 41.671875 25.640625 "
    "42.242188 25.640625 C 43.207031 25.640625 43.988281 25.9375 44.585938 26.53125 C 45.183594 "
    "27.125 45.570312 27.902344 45.742188 28.867188 L 45.457031 28.867188 C 45.617188 28.203125 "
    "45.90625 27.628906 46.324219 27.148438 C 46.742188 26.664062 47.25 26.292969 47.847656 "
    "26.03125 C 48.445312 25.773438 49.097656 25.640625 49.800781 25.640625 C 50.566406 25.640625 "
    "51.269531 25.808594 51.902344 26.140625 C 52.535156 26.472656 53.039062 26.972656 53.414062 "
    "27.648438 C 53.789062 28.320312 53.976562 29.167969 53.976562 30.199219 L 53.976562 "
    "39.144531 L 51.839844 39.144531 L 51.839844 30.257812 C 51.839844 29.300781 51.574219 "
    "28.617188 51.035156 28.203125 C 50.496094 27.792969 49.871094 27.585938 49.160156 27.585938 "
    "C 48.566406 27.585938 48.054688 27.710938 47.625 27.960938 C 47.191406 28.210938 46.859375 "
    "28.550781 46.628906 28.988281 C 46.394531 29.421875 46.277344 29.921875 46.277344 30.480469 "
    "L 46.277344 39.144531 L 44.140625 39.144531 L 44.140625 30.042969 C 44.140625 29.308594 "
    "43.894531 28.714844 43.40625 28.261719 C 42.914062 27.8125 42.292969 27.585938 41.542969 "
    "27.585938 C 41.027344 27.585938 40.542969 27.707031 40.089844 27.949219 C 39.632812 "
    "28.191406 39.269531 28.546875 38.992188 29.023438 C 38.714844 29.496094 38.578125 30.085938 "
    "38.578125 30.789062 L 38.578125 39.144531 Z M 36.441406 39.144531 "
)

# The logo's diagonal cut through the third leg (two parallel lines).
CUT_DARK = ((51.6, 34.417969), (54.214844, 32.664062))       # dark leg ends here
CUT_LIGHT = ((51.605469, 35.09375), (54.214844, 33.339844))   # grey piece starts here
LEG_X0, LEG_X1 = 51.839844, 53.976562                         # third leg
STEMS = ((36.441406, 38.578125), (44.140625, 46.277344))      # first two legs
M_X0, M_X1, M_TOP, BASE = 36.441406, 53.976562, 25.640625, 39.144531

ACCENT = (138, 160, 184)          # the logo's blue-grey piece below the cut


def _cut_y(line, x):
    (x0, y0), (x1, y1) = line
    return y0 + (y1 - y0) * (x - x0) / (x1 - x0)


def _outline(d):
    """Polygons of an SVG path made of M/L/C/Z (cubics flattened)."""
    toks = re.findall(r"[MLCZ]|-?[\d.]+", d)
    polys, cur, i, cmd = [], [], 0, None
    while i < len(toks):
        if toks[i] in "MLCZ":
            cmd = toks[i]
            i += 1
            if cmd == "Z":
                if cur:
                    polys.append(cur)
                cur = []
                continue
        if cmd == "M":
            if cur:
                polys.append(cur)
            cur = [(float(toks[i]), float(toks[i + 1]))]
            i += 2
        elif cmd == "L":
            cur.append((float(toks[i]), float(toks[i + 1])))
            i += 2
        elif cmd == "C":
            p0 = cur[-1]
            p = [float(v) for v in toks[i:i + 6]]
            i += 6
            for k in range(1, 17):
                s = k / 16
                u = 1 - s
                cur.append((u ** 3 * p0[0] + 3 * u * u * s * p[0] + 3 * u * s * s * p[2] + s ** 3 * p[4],
                            u ** 3 * p0[1] + 3 * u * u * s * p[1] + 3 * u * s * s * p[3] + s ** 3 * p[5]))
    if cur:
        polys.append(cur)
    return [p for p in polys if len(p) > 2]


_M = _outline(M_PATH)
# The logo's blue-grey piece below the cut.
_PIECE = [(LEG_X0, _cut_y(CUT_LIGHT, LEG_X0)), (LEG_X1, _cut_y(CUT_LIGHT, LEG_X1)),
          (LEG_X1, BASE), (LEG_X0, BASE)]


SHADE_ALPHA = 105                 # 0-255: the green/red candles shaded into the m, about 40%
SHADE_MIN_SIZE = 32               # below this the shade is just noise, so leave it out


def _m_chart():
    """One candle shaded inside each leg of the m, rising leg to leg, in logo units:
    (cx, wick top, body top, body bottom, wick bottom, bullish)."""
    legs = [(x0 + x1) / 2 for x0, x1 in STEMS] + [(LEG_X0 + LEG_X1) / 2]
    return [
        (legs[0], 31.9, 33.4, 37.4, 38.3, True),
        (legs[1], 29.6, 31.0, 35.0, 36.4, False),
        (legs[2], 28.4, 29.4, 32.1, 32.9, True),
    ]


M_CHART = _m_chart()


def _fill_for(size):
    """How much of the tile width the mark spans: bigger at small sizes so it stays legible."""
    return {16: 0.74, 20: 0.71, 24: 0.68, 32: 0.65}.get(size, 0.60)


def mark(size, tile=True, ink=INK, accent=ACCENT, shade=SHADE_ALPHA):
    """The brand mark at `size` px (RGBA)."""
    S = 8
    n = size * S
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    if tile:
        grad = Image.new("RGBA", (n, n))
        gd = ImageDraw.Draw(grad)
        for y in range(n):
            t = y / n
            gd.line((0, y, n, y), fill=tuple(round(a + (b - a) * t)
                                             for a, b in zip(TILE_TOP, TILE_BOTTOM)) + (255,))
        mask = Image.new("L", (n, n), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, n - 1, n - 1), round(n * 0.225), fill=255)
        img.paste(grad, (0, 0), mask)
        # faint top edge so the tile separates from a dark taskbar
        edge = Image.new("L", (n, n), 0)
        ImageDraw.Draw(edge).rounded_rectangle((0, 0, n - 1, n - 1), round(n * 0.225),
                                               outline=40, width=max(S, round(n / 128)))
        fade = Image.linear_gradient("L").resize((n, n)).point(lambda v: 255 - v)
        edge = Image.composite(edge, Image.new("L", (n, n), 0), fade)
        img.paste(Image.new("RGBA", (n, n), (255, 255, 255, 255)), (0, 0), edge)

    fill = _fill_for(size) if tile else 0.92
    sc = n * fill / (M_X1 - M_X0)
    ox = (n - (M_X1 - M_X0) * sc) / 2 - M_X0 * sc
    oy = (n - (BASE - M_TOP) * sc) / 2 - M_TOP * sc
    T = lambda x, y: (x * sc + ox, y * sc + oy)

    m = Image.new("L", (n, n), 0)
    md = ImageDraw.Draw(m)
    for poly in _M:
        md.polygon([T(*p) for p in poly], fill=255)
    for x0, x1 in STEMS:          # close the font's hairline notches where legs meet arches
        md.rectangle((*T(x0, 28.0), *T(x1, BASE)), fill=255)
    md.polygon([T(51.6, _cut_y(CUT_DARK, 51.6)), T(54.3, _cut_y(CUT_DARK, 54.3)),
                T(54.3, BASE + 1), T(51.6, BASE + 1)], fill=0)
    img.paste(Image.new("RGBA", (n, n), ink + (255,)), (0, 0), m)

    c = Image.new("L", (n, n), 0)
    ImageDraw.Draw(c).polygon([T(*q) for q in _PIECE], fill=255)
    img.paste(Image.new("RGBA", (n, n), accent + (255,)), (0, 0), c)
    if shade and size >= SHADE_MIN_SIZE:
        # the green/red candles shaded into the m's own shape
        chart = Image.new("RGBA", (n, n), (0, 0, 0, 0))
        chd = ImageDraw.Draw(chart)
        for cx, wt, bt, bb, wb, up in M_CHART:
            col = (UP if up else DOWN) + (shade,)
            ww = max(0.22, S / sc)                   # wick at least 1 px
            chd.rectangle((*T(cx - ww / 2, wt), *T(cx + ww / 2, wb)), fill=col)
            chd.rectangle((*T(cx - 0.62, bt), *T(cx + 0.62, bb)), fill=col)
        inside = Image.composite(chart.getchannel("A"), Image.new("L", (n, n), 0),
                                 ImageChops.lighter(m, c))
        chart.putalpha(inside)
        img.alpha_composite(chart)
    return img.resize((size, size), Image.LANCZOS)


def mark_svg(size=512):
    """The tiled mark as a standalone SVG (for the website, docs and print)."""
    sc = size * 0.60 / (M_X1 - M_X0)
    ox = (size - (M_X1 - M_X0) * sc) / 2 - M_X0 * sc
    oy = (size - (BASE - M_TOP) * sc) / 2 - M_TOP * sc
    hexc = lambda c: "#%02x%02x%02x" % c
    pts = " ".join(f"{x:.4f},{y:.4f}" for x, y in _PIECE)
    shade = "".join(
        f'<g fill="{hexc(UP if up else DOWN)}">'
        f'<rect x="{cx - 0.11:.4f}" y="{wt}" width="0.22" height="{wb - wt:.4f}"/>'
        f'<rect x="{cx - 0.62:.4f}" y="{bt}" width="1.24" height="{bb - bt:.4f}"/></g>'
        for cx, wt, bt, bb, wb, up in M_CHART)
    rect = lambda r: (f'<rect x="{r[0]:.4f}" y="{r[1]:.4f}" width="{r[2] - r[0]:.4f}" '
                      f'height="{r[3] - r[1]:.4f}"/>')
    stems = "".join(rect((x0, 28.0, x1, BASE)) for x0, x1 in STEMS)
    cut = (f"M 30 20 L 60 20 L 60 {_cut_y(CUT_DARK, 60):.4f} L 30 {_cut_y(CUT_DARK, 30):.4f} Z "
           f"M 30 20 L 51.6 20 L 51.6 45 L 30 45 Z")
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" width="{size}" height="{size}">
  <defs>
    <linearGradient id="tile" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="{hexc(TILE_TOP)}"/><stop offset="1" stop-color="{hexc(TILE_BOTTOM)}"/>
    </linearGradient>
    <clipPath id="cut"><path d="{cut}"/></clipPath>
    <clipPath id="mshape"><path d="{M_PATH.strip()}"/>{stems}</clipPath>
  </defs>
  <rect width="{size}" height="{size}" rx="{size * 0.225:.1f}" fill="url(#tile)"/>
  <g transform="translate({ox:.4f} {oy:.4f}) scale({sc:.6f})">
    <g fill="{hexc(INK)}" clip-path="url(#cut)"><path d="{M_PATH.strip()}"/>{stems}</g>
    <polygon fill="{hexc(ACCENT)}" points="{pts}"/>
    <g opacity="{SHADE_ALPHA / 255:.3f}" clip-path="url(#mshape)">{shade}</g>
  </g>
</svg>
"""


def font(name, size):
    try:
        return ImageFont.truetype(os.path.join(FONTS, name), size)
    except OSError:
        return None


def main():
    assets = os.path.join(ROOT, "assets")
    art = os.path.join(HERE, "artwork")
    os.makedirs(assets, exist_ok=True)
    os.makedirs(art, exist_ok=True)

    # Each icon size rendered on its own so small sizes stay crisp.
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    big = mark(256)
    big.save(os.path.join(assets, "icon.ico"), sizes=[(s, s) for s in sizes],
             append_images=[mark(s) for s in sizes])
    big.save(os.path.join(assets, "logo.png"))
    mark(1024).save(os.path.join(assets, "logo-1024.png"))
    with open(os.path.join(assets, "logo.svg"), "w", encoding="utf-8") as fh:
        fh.write(mark_svg())

    for scale, suffix in ((1, ""), (2, "@2x")):
        # small image: top-right corner of every installer page
        small = Image.new("RGB", (55 * scale, 58 * scale), (255, 255, 255))
        m = mark(48 * scale)
        small.paste(m, ((small.width - m.width) // 2, (small.height - m.height) // 2), m)
        small.save(os.path.join(art, f"wizard-small{suffix}.bmp"))

        # large image: left panel of the Welcome / Finish pages
        title, body = font("seguisb.ttf", 20 * scale), font("segoeui.ttf", 9 * scale)
        if title is None or body is None:
            print("Segoe UI not found: wizard-large kept as is")
            continue
        w, h = 164 * scale, 314 * scale
        large = Image.new("RGB", (w, h), TILE_BOTTOM)
        ld = ImageDraw.Draw(large)
        for y in range(h):
            t = y / h
            ld.line((0, y, w, y), fill=tuple(round(a + (b - a) * t)
                                             for a, b in zip(TILE_TOP, TILE_BOTTOM)))
        m = mark(96 * scale, tile=False)
        large.paste(m, ((w - m.width) // 2, 70 * scale), m)
        ld.text((w / 2, 190 * scale), "Forex", font=title, fill=(243, 243, 243), anchor="mm")
        ld.text((w / 2, 214 * scale), "Insight", font=title, fill=GOLD, anchor="mm")
        ld.text((w / 2, 246 * scale), "Live prices on your taskbar", font=body,
                fill=(160, 170, 185), anchor="mm")
        large.save(os.path.join(art, f"wizard-large{suffix}.bmp"))
    print("assets written")


if __name__ == "__main__":
    main()
