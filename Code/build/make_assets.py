"""Generate the Forex Insight icon, logo and installer artwork.

Brand mark: a dark rounded tile with three candlesticks (up, down, gold).
Writes Code/assets/{icon.ico, logo.png} and Code/build/artwork/*.bmp.
"""

import os

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
FONTS = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")

TILE_TOP, TILE_BOTTOM = (30, 41, 59), (11, 17, 29)
UP, DOWN, GOLD = (38, 194, 129), (240, 83, 80), (232, 182, 64)


def mark(size, tile=True):
    """The brand mark at `size` px (RGBA)."""
    S = 4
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
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, n - 1, n - 1), round(n * 0.22), fill=255)
        img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)
    # three candles: (centre x, wick top, body top, body bottom, wick bottom, colour)
    candles = [(0.28, 0.40, 0.48, 0.70, 0.78, DOWN),
               (0.50, 0.26, 0.34, 0.60, 0.70, UP),
               (0.72, 0.16, 0.22, 0.46, 0.56, GOLD)]
    bw, ww = n * 0.13, max(S, n * 0.035)
    for cx, wt, bt, bb, wb, col in candles:
        x = cx * n
        d.rounded_rectangle((x - ww / 2, wt * n, x + ww / 2, wb * n), ww / 2, fill=col)
        d.rounded_rectangle((x - bw / 2, bt * n, x + bw / 2, bb * n), n * 0.025, fill=col)
    return img.resize((size, size), Image.LANCZOS)


def font(name, size):
    try:
        return ImageFont.truetype(os.path.join(FONTS, name), size)
    except OSError:
        return ImageFont.load_default()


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

    for scale, suffix in ((1, ""), (2, "@2x")):
        # small image: top-right corner of every installer page
        small = Image.new("RGB", (55 * scale, 58 * scale), (255, 255, 255))
        m = mark(48 * scale)
        small.paste(m, ((small.width - m.width) // 2, (small.height - m.height) // 2), m)
        small.save(os.path.join(art, f"wizard-small{suffix}.bmp"))

        # large image: left panel of the Welcome / Finish pages
        w, h = 164 * scale, 314 * scale
        large = Image.new("RGB", (w, h), TILE_BOTTOM)
        ld = ImageDraw.Draw(large)
        for y in range(h):
            t = y / h
            ld.line((0, y, w, y), fill=tuple(round(a + (b - a) * t)
                                             for a, b in zip(TILE_TOP, TILE_BOTTOM)))
        m = mark(96 * scale, tile=False)
        large.paste(m, ((w - m.width) // 2, 70 * scale), m)
        ld.text((w / 2, 190 * scale), "Forex", font=font("seguisb.ttf", 20 * scale),
                fill=(243, 243, 243), anchor="mm")
        ld.text((w / 2, 214 * scale), "Insight", font=font("seguisb.ttf", 20 * scale),
                fill=GOLD, anchor="mm")
        ld.text((w / 2, 246 * scale), "Live prices on your taskbar",
                font=font("segoeui.ttf", 9 * scale), fill=(160, 170, 185), anchor="mm")
        large.save(os.path.join(art, f"wizard-large{suffix}.bmp"))
    print("assets written")


if __name__ == "__main__":
    main()
