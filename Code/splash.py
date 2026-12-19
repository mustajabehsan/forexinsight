"""Startup splash: "Powered by mustajab SOLUTIONS", animated.

Timeline (ms):
    0-300     card fades in
  100-700    "Powered by" fades in, settling down onto the logo
  250-1150   logo wipes in left to right with a soft edge, rising slightly
  850-1550   accent line grows out from the centre
 1050-1850   "SOLUTIONS" letters fade/rise in one by one while their spacing settles
 1250-1850   a light sheen sweeps across the logo
 1550-2300   the tagline rises in word by word
 2300-2900   hold
 2900-3300   card fades out

Frames are drawn with Pillow, like the chart flyout. Click to skip.
"""

import ctypes
import math
import os
import time
import tkinter as tk

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageTk

import theme
from common import load_config, resource_path
from widget import system_scale

FONT_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
FRAME_MS = 15
TOTAL_MS = 3300
TAGLINE = "Intelligent solutions for businesses that think ahead."

LIGHT = {"bg": (250, 250, 251), "border": (226, 228, 232), "logo": None,
         "sub": (110, 118, 135), "faint": (150, 156, 168), "accent": (122, 150, 174),
         "sheen": (255, 255, 255)}
DARK = {"bg": (30, 31, 35), "border": (58, 60, 66), "logo": (228, 231, 238),
        "sub": (156, 164, 178), "faint": (118, 125, 138), "accent": (132, 160, 186),
        "sheen": (255, 255, 255)}


def _font(name, size):
    try:
        return ImageFont.truetype(os.path.join(FONT_DIR, name), size)
    except OSError:
        return ImageFont.load_default()


def _ease_out(t):
    t = min(max(t, 0.0), 1.0)
    return 1 - (1 - t) ** 3


def _ease_in_out(t):
    t = min(max(t, 0.0), 1.0)
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def _phase(ms, start, length):
    return (ms - start) / length


def _text_sprite(text, font, color):
    """(RGBA sprite, advance width) of one piece of text."""
    l, t, r, b = font.getbbox(text)
    sp = Image.new("RGBA", (max(1, r + 2), b + 2), color + (0,))
    ImageDraw.Draw(sp).text((0, 0), text, font=font, fill=color + (255,))
    return sp, font.getlength(text)


def _with_alpha(img, a):
    """Copy of an RGBA sprite with its alpha multiplied by a (0-1)."""
    if a >= 1:
        return img
    out = img.copy()
    out.putalpha(img.getchannel("A").point(lambda v: round(v * a)))
    return out


class Splash:
    def __init__(self):
        self.s = s = system_scale()
        self.c = LIGHT if theme.is_light(load_config()) else DARK
        self.W, self.H = round(520 * s), round(320 * s)

        logo = Image.open(resource_path("brand.png")).convert("RGBA")
        lw = round(300 * s)
        logo = logo.resize((lw, round(logo.height * lw / logo.width)), Image.LANCZOS)
        if self.c["logo"]:                   # dark card: light letters, keep the blue accent
            r, g, b, a = logo.split()
            accent = ImageChops.subtract(b, r).point(lambda v: 255 if v > 35 else 0)
            light = Image.new("RGBA", logo.size, self.c["logo"] + (0,))
            light.putalpha(a)
            logo = Image.composite(logo, light, accent)
        self.logo = logo
        self.logo_alpha = logo.getchannel("A")
        self.logo_x = (self.W - lw) // 2

        # text sprites
        self.powered = _text_sprite("Powered by", _font("segoeui.ttf", round(11 * s)),
                                    self.c["faint"])
        f_sub = _font("seguisb.ttf", round(12 * s))
        self.letters = [_text_sprite(ch, f_sub, self.c["sub"]) for ch in "SOLUTIONS"]
        f_tag = _font("segoeui.ttf", round(11.5 * s))
        self.space = f_tag.getlength(" ")
        self.words = [_text_sprite(w, f_tag, self.c["faint"]) for w in TAGLINE.split()]

        # vertical layout, centred as one block
        gaps = (round(12 * s), round(20 * s), round(14 * s), round(26 * s))
        heights = (self.powered[0].height, logo.height, 0,
                   self.letters[0][0].height, self.words[0][0].height)
        y = (self.H - sum(heights) - sum(gaps)) // 2
        self.powered_y = y
        self.logo_y = y = y + heights[0] + gaps[0]
        self.line_y = y = y + heights[1] + gaps[1]
        self.sub_y = y = y + gaps[2]
        self.tag_y = y + heights[3] + gaps[3]

        # wipe mask: opaque on the left, soft ramp, transparent on the right
        self.feather = f = round(70 * s)
        ramp = Image.linear_gradient("L").rotate(90, expand=True).resize((f, 1))
        wipe = Image.new("L", (lw * 2 + f, 1), 255)
        wipe.paste(ramp, (lw, 0))
        wipe.paste(0, (lw + f, 0, wipe.width, 1))
        self.wipe = wipe.resize((wipe.width, logo.height))

        # sheen: a soft slanted band
        bw = round(46 * s)
        band = Image.linear_gradient("L").resize((bw, 1)).point(
            lambda v: round(255 * math.sin(math.pi * v / 255) ** 2))
        band = band.resize((bw, logo.height * 2)).rotate(-18, expand=True,
                                                         resample=Image.BICUBIC)
        self.band = band

    # rendering ----------------------------------------------------------------
    def render(self, ms):
        c, s = self.c, self.s
        img = Image.new("RGBA", (self.W, self.H), c["bg"] + (255,))

        # "Powered by" settles down onto the logo
        p = _ease_out(_phase(ms, 100, 600))
        if p > 0:
            sp, w = self.powered
            img.alpha_composite(_with_alpha(sp, p), (round((self.W - w) / 2),
                                                     self.powered_y - round((1 - p) * 8 * s)))

        # logo: soft left-to-right wipe + rise
        p = _ease_out(_phase(ms, 250, 900))
        if p > 0:
            lw = self.logo.width
            off = round((1 - p) * (lw + self.feather))
            mask = self.wipe.crop((off, 0, off + lw, self.logo.height))
            alpha = ImageChops.multiply(self.logo_alpha, mask)
            alpha = alpha.point(lambda v: round(v * min(1.0, p * 1.6)))
            sprite = self.logo.copy()
            sprite.putalpha(alpha)
            img.alpha_composite(sprite, (self.logo_x, self.logo_y + round((1 - p) * 12 * s)))

            # sheen sweeping across the letters
            q = _ease_in_out(_phase(ms, 1250, 600))
            if 0 < q < 1:
                bx = round(-self.band.width + q * (lw + self.band.width))
                layer = Image.new("L", self.logo.size, 0)
                layer.paste(self.band, (bx, -self.logo.height // 2))
                shine = ImageChops.multiply(layer, alpha).point(lambda v: round(v * 0.5))
                glint = Image.new("RGBA", self.logo.size, c["sheen"] + (0,))
                glint.putalpha(shine)
                img.alpha_composite(glint, (self.logo_x, self.logo_y))

        d = ImageDraw.Draw(img)

        # accent line growing from the centre, fading at its ends
        p = _ease_out(_phase(ms, 850, 700))
        if p > 0:
            half = round(p * 90 * s)
            cx = self.W // 2
            for x in range(cx - half, cx + half + 1):
                k = 1 - abs(x - cx) / max(half, 1)
                col = tuple(round(c["bg"][i] + (c["accent"][i] - c["bg"][i]) * min(1, k * 1.8))
                            for i in range(3))
                d.line((x, self.line_y, x, self.line_y + max(1, round(1.5 * s)) - 1), fill=col)

        # SOLUTIONS: staggered letters, tracking settles from wide to final
        p = _ease_out(_phase(ms, 1050, 800))
        if p > 0:
            track = (7 + (1 - p) * 10) * s
            total = sum(w for _, w in self.letters) + track * (len(self.letters) - 1)
            x = (self.W - total) / 2
            for i, (sp, w) in enumerate(self.letters):
                q = _ease_out(_phase(ms, 1050 + i * 45, 450))
                if q > 0:
                    img.alpha_composite(_with_alpha(sp, q),
                                        (round(x), self.sub_y + round((1 - q) * 8 * s)))
                x += w + track

        # tagline: words rise in one after another
        if ms > 1550:
            total = sum(w for _, w in self.words) + self.space * (len(self.words) - 1)
            x = (self.W - total) / 2
            for i, (sp, w) in enumerate(self.words):
                q = _ease_out(_phase(ms, 1550 + i * 70, 500))
                if q > 0:
                    img.alpha_composite(_with_alpha(sp, q),
                                        (round(x), self.tag_y + round((1 - q) * 10 * s)))
                x += w + self.space
        return img

    # window -------------------------------------------------------------------
    def run(self):
        root = self.root = tk.Tk()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.attributes("-alpha", 0.0)
        root.configure(bg="#%02x%02x%02x" % self.c["bg"])
        self.label = tk.Label(root, bd=0, highlightthickness=0, bg=root["bg"])
        self.label.pack()
        self.label.bind("<Button-1>", lambda e: self._close())
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry(f"{self.W}x{self.H}+{(sw - self.W) // 2}+{(sh - self.H) // 2 - round(30 * self.s)}")
        root.update_idletasks()
        self._style_window()
        self.t0 = time.perf_counter()
        self._frame()
        root.mainloop()

    def _style_window(self):
        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        try:                                  # Windows 11 rounded corners + border
            dwm = ctypes.windll.dwmapi
            pref = ctypes.c_int(2)
            dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), 4)
            r, g, b = self.c["border"]
            color = ctypes.c_uint(r | (g << 8) | (b << 16))
            dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(color), 4)
        except Exception:
            pass

    def _frame(self):
        ms = (time.perf_counter() - self.t0) * 1000
        if ms >= TOTAL_MS:
            self._close()
            return
        fade = round(min(_ease_out(ms / 300), 1 - _ease_in_out(_phase(ms, 2900, 400))), 3)
        if fade != getattr(self, "_fade", None):
            self._fade = fade
            self.root.attributes("-alpha", max(0.0, min(1.0, fade)))
        self.photo = ImageTk.PhotoImage(self.render(ms).convert("RGB"))
        self.label.config(image=self.photo)
        # Tk timers round up to the ~15.6 ms Windows tick, so ask for the time
        # left in this frame rather than a fixed delay.
        spent = (time.perf_counter() - self.t0) * 1000 - ms
        self.job = self.root.after(max(1, round(FRAME_MS - spent) - 8), self._frame)

    def _close(self):
        try:
            self.root.after_cancel(self.job)
        except Exception:
            pass
        self.root.destroy()


def show():
    """Play the splash; returns when it has finished (never raises)."""
    try:
        Splash().run()
    except Exception:
        pass


if __name__ == "__main__":
    from common import set_dpi_aware
    set_dpi_aware()
    show()
