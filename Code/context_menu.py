"""Windows 11 style right-click menu for the chip.

Replaces Tk's native menu (flat black-and-white on Windows) with a rounded,
themed flyout drawn with Pillow: header with the current pair, Fluent icons,
hover pills, an on/off switch, fade-in, and keyboard support.
It closes on an outside click (focus loss), Esc, or after choosing an item.
"""

import ctypes
import ctypes.wintypes as wt
import os
import tkinter as tk

from PIL import Image, ImageDraw, ImageFont, ImageTk

from chart_popup import DARK, LIGHT

FONT_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
ICON_FONT = "SegoeIcons.ttf" if os.path.exists(os.path.join(FONT_DIR, "SegoeIcons.ttf")) \
    else "segmdl2.ttf"


def _font(name, size):
    try:
        return ImageFont.truetype(os.path.join(FONT_DIR, name), size)
    except OSError:
        return ImageFont.load_default()


def _hex(c):
    return "#%02x%02x%02x" % c[:3]


class Item:
    def __init__(self, label, action, icon="", toggle=None, danger=False,
                 choices=None, choice=None):
        self.label = label
        self.action = action
        self.icon = icon            # Segoe Fluent / MDL2 glyph
        self.toggle = toggle        # callable -> bool for an on/off switch, or None
        self.danger = danger
        # A segmented choice instead of a switch: choices = ((key, label), ...),
        # choice() -> the selected key, action(key) when another one is picked.
        self.choices = choices
        self.choice = choice


SEPARATOR = None


class ContextMenu:
    def __init__(self, root, scale, light):
        self.root = root
        self.s = scale
        self.win = None
        self.seg_rects = {}
        self._palette(light)
        s = scale
        self.W = round(252 * s)
        self.pad = round(5 * s)
        self.item_h = round(34 * s)
        self.sep_h = round(9 * s)
        self.f_item = _font("segoeui.ttf", round(10 * s))
        self.f_head = _font("seguisb.ttf", round(10 * s))
        self.f_sub = _font("segoeui.ttf", round(8.5 * s))
        self.f_icon = _font(ICON_FONT, round(11 * s))
        self.f_seg = _font("seguisb.ttf", round(8.5 * s))

    def _palette(self, light):
        self.light = light
        c = dict(LIGHT if light else DARK)
        c.update({
            "menu_bg": (249, 249, 249) if light else (44, 44, 44),
            "hover": (234, 234, 234) if light else (61, 61, 61),
            "sep": (226, 226, 226) if light else (62, 62, 62),
            "danger": (196, 43, 28) if light else (255, 120, 110),
            "switch_off": (138, 138, 138) if light else (160, 160, 160),
            "seg_track": (226, 226, 226) if light else (72, 72, 72),
        })
        self.c = c

    # public ------------------------------------------------------------------
    @property
    def is_open(self):
        return self.win is not None

    def set_theme(self, light):
        """Switch Day/Night live, also while the menu is open (its own
        Theme choice re-themes the menu under the pointer)."""
        if light == self.light:
            return
        self._palette(light)
        if self.win is not None:
            bg = _hex(self.c["menu_bg"])
            self.win.configure(bg=bg)
            self.label.config(bg=bg)
            self._style_window()
            self._redraw()

    def open(self, x, y, items, header=None, badge=None):
        """items: list of Item or SEPARATOR. header: (title, subtitle)."""
        self.close()
        self.items = items
        self.header = header
        self.badge = badge          # PIL RGBA image shown left of the header
        self.hover = None
        self._layout()

        self.win = tk.Toplevel(self.root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", 0.0)
        self.win.configure(bg=_hex(self.c["menu_bg"]))
        self.label = tk.Label(self.win, bd=0, highlightthickness=0,
                              bg=_hex(self.c["menu_bg"]))
        self.label.pack()

        # open upward from the pointer (the chip lives on the taskbar)
        sw = self.root.winfo_screenwidth()
        px = min(max(0, x - round(12 * self.s)), sw - self.W - 4)
        py = max(0, y - self.H - round(6 * self.s))
        self.win.geometry(f"{self.W}x{self.H}+{px}+{py}")

        lb = self.label.bind
        lb("<Motion>", self._on_motion)
        lb("<Leave>", lambda e: self._set_hover(None))
        lb("<ButtonRelease-1>", self._on_click)
        self.win.bind("<FocusOut>", self._on_focus_out)
        self.win.bind("<Escape>", lambda e: self.close())
        self.win.bind("<Up>", lambda e: self._move(-1))
        self.win.bind("<Down>", lambda e: self._move(1))
        self.win.bind("<Left>", lambda e: self._step_choice(-1))
        self.win.bind("<Right>", lambda e: self._step_choice(1))
        self.win.bind("<Return>", lambda e: self._activate(self.hover))
        self.win.bind("<space>", lambda e: self._activate(self.hover))

        self._redraw()
        self.win.update_idletasks()
        self._style_window()
        # Take focus so a click anywhere else closes us (FocusOut). Windows may
        # refuse focus, so also watch the mouse for a click outside the menu.
        self.win.focus_force()
        ctypes.windll.user32.SetForegroundWindow(self.hwnd)
        self._buttons_were_down = True        # ignore the right-click that opened us
        self.win.after(30, self._watch_outside_click)
        self._fade(0.0)

    def _watch_outside_click(self):
        if self.win is None:
            return
        user32 = ctypes.windll.user32
        down = any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in (0x01, 0x02, 0x04))
        if down and not self._buttons_were_down:
            pt = wt.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            x0, y0 = self.win.winfo_rootx(), self.win.winfo_rooty()
            if not (x0 <= pt.x < x0 + self.W and y0 <= pt.y < y0 + self.H):
                self.close()
                return
        self._buttons_were_down = down
        self.win.after(30, self._watch_outside_click)

    def close(self):
        if self.win is not None:
            self.win.destroy()
            self.win = None

    # window ------------------------------------------------------------------
    def _style_window(self):
        user32 = ctypes.windll.user32
        user32.GetParent.restype = wt.HWND
        user32.GetParent.argtypes = (wt.HWND,)
        hwnd = user32.GetParent(self.win.winfo_id()) or self.win.winfo_id()
        self.hwnd = wt.HWND(hwnd)
        user32.GetWindowLongW.argtypes = (wt.HWND, ctypes.c_int)
        user32.SetWindowLongW.argtypes = (wt.HWND, ctypes.c_int, ctypes.c_long)
        ex = user32.GetWindowLongW(self.hwnd, -20)
        user32.SetWindowLongW(self.hwnd, -20, (ex | 0x80) & ~0x40000)   # tool window
        user32.SetForegroundWindow.argtypes = (wt.HWND,)
        try:
            dwm = ctypes.windll.dwmapi
            pref = ctypes.c_int(2)                     # rounded corners (Win 11)
            dwm.DwmSetWindowAttribute(self.hwnd, 33, ctypes.byref(pref), 4)
            r, g, b = self.c["sep"]
            color = ctypes.c_uint(r | (g << 8) | (b << 16))
            dwm.DwmSetWindowAttribute(self.hwnd, 34, ctypes.byref(color), 4)
        except Exception:
            pass

    def _fade(self, a):
        if self.win is None:
            return
        a = min(1.0, a + 0.25)
        self.win.attributes("-alpha", a)
        if a < 1.0:
            self.win.after(16, self._fade, a)

    def _on_focus_out(self, _e):
        # Focus can bounce inside our own window; check once things settle.
        self.root.after(1, self._close_if_unfocused)

    def _close_if_unfocused(self):
        if self.win is None:
            return
        try:
            focused = self.win.focus_get()
        except (KeyError, tk.TclError):
            focused = None
        if focused is None or not str(focused).startswith(str(self.win)):
            self.close()

    # layout ------------------------------------------------------------------
    def _layout(self):
        s, p = self.s, self.pad
        y = p
        self.head_rect = None
        if self.header:
            hh = round(48 * s)
            self.head_rect = (0, y, self.W, y + hh)
            y += hh + self.sep_h
        self.rects = []
        for it in self.items:
            if it is SEPARATOR:
                self.rects.append(None)
                y += self.sep_h
            else:
                self.rects.append((p, y, self.W - p, y + self.item_h))
                y += self.item_h
        self.H = y + p

    def _index_at(self, x, y):
        for i, r in enumerate(self.rects):
            if r and r[0] <= x <= r[2] and r[1] <= y <= r[3]:
                return i
        return None

    # interaction ---------------------------------------------------------------
    def _on_motion(self, e):
        i = self._index_at(e.x, e.y)
        self.label.config(cursor="hand2" if i is not None else "")
        self._set_hover(i)

    def _set_hover(self, i):
        if i != self.hover:
            self.hover = i
            self._redraw()

    def _move(self, step):
        idx = [i for i, it in enumerate(self.items) if it is not SEPARATOR]
        if not idx:
            return
        if self.hover not in idx:
            self._set_hover(idx[0] if step > 0 else idx[-1])
        else:
            self._set_hover(idx[(idx.index(self.hover) + step) % len(idx)])

    def _on_click(self, e):
        self._activate(self._index_at(e.x, e.y), e.x)

    def _step_choice(self, step):
        """Left/Right on a segmented choice row."""
        i = self.hover
        if i is None or self.items[i] is SEPARATOR or not self.items[i].choices:
            return
        it = self.items[i]
        keys = [k for k, _ in it.choices]
        cur = it.choice()
        j = keys.index(cur) + step if cur in keys else 0
        if 0 <= j < len(keys):
            it.action(keys[j])
            self._redraw()

    def _activate(self, i, x=None):
        if i is None or self.items[i] is SEPARATOR:
            return
        it = self.items[i]
        if it.choices:
            # a click picks the segment under the pointer, elsewhere on the row
            # (or Enter) the next one; the menu stays open, like the switches
            keys = [k for k, _ in it.choices]
            pick = None
            if x is not None:
                pick = next((k for k, r in self.seg_rects.get(i, ()) if r[0] <= x <= r[2]), None)
            if pick is None:
                cur = it.choice()
                pick = keys[(keys.index(cur) + 1) % len(keys)] if cur in keys else keys[0]
            if pick != it.choice():
                it.action(pick)
            self._redraw()
            return
        if it.toggle is not None:
            it.action()                       # switches stay open, like Windows settings
            self._redraw()
        else:
            self.close()
            self.root.after(10, it.action)

    # rendering -------------------------------------------------------------------
    def _pill(self, size, fill, radius, bg):
        SS = 4
        w, h = size
        big = Image.new("RGB", (w * SS, h * SS), bg)
        ImageDraw.Draw(big).rounded_rectangle((0, 0, w * SS - 1, h * SS - 1), radius * SS,
                                              fill=fill)
        return big.resize((w, h), Image.LANCZOS)

    def _switch(self, img, x, y, on):
        """Fluent toggle switch with its right edge at x, centred on y."""
        s, c = self.s, self.c
        w, h = round(34 * s), round(18 * s)
        SS = 4
        big = Image.new("RGBA", (w * SS, h * SS), (0, 0, 0, 0))
        d = ImageDraw.Draw(big)
        r = h * SS / 2
        if on:
            d.rounded_rectangle((0, 0, w * SS - 1, h * SS - 1), r, fill=c["tab_on"])
            knob = (w * SS - r, r)
            kc = c["tab_on_fg"]
        else:
            d.rounded_rectangle((0, 0, w * SS - 1, h * SS - 1), r,
                                outline=c["switch_off"], width=round(1.2 * s * SS))
            knob = (r, r)
            kc = c["switch_off"]
        kr = r * 0.5
        d.ellipse((knob[0] - kr, knob[1] - kr, knob[0] + kr, knob[1] + kr), fill=kc)
        sprite = big.resize((w, h), Image.LANCZOS)
        img.paste(sprite, (round(x - w), round(y - h / 2)), sprite)

    def _segmented(self, img, right, cy, it, row_bg):
        """Compact segmented control, right edge at `right`; returns the
        segments' (key, rect) for hit-testing."""
        c, s = self.c, self.s
        h, pad = round(22 * s), round(2 * s)
        widths = [round(self.f_seg.getlength(lbl) + 16 * s) for _, lbl in it.choices]
        x0 = round(right - sum(widths) - 2 * pad)
        y0 = round(cy - h / 2)
        track = self._pill((sum(widths) + 2 * pad, h), c["seg_track"], round(6 * s), row_bg)
        img.paste(track, (x0, y0))
        d = ImageDraw.Draw(img)
        cur = it.choice()
        rects, x = [], x0 + pad
        for (key, lbl), w in zip(it.choices, widths):
            r = (x, y0 + pad, x + w, y0 + h - pad)
            if key == cur:
                pill = self._pill((w, h - 2 * pad), c["tab_on"], round(5 * s), c["seg_track"])
                img.paste(pill, (r[0], r[1]))
            d.text(((r[0] + r[2]) / 2, cy), lbl, font=self.f_seg, anchor="mm",
                   fill=c["tab_on_fg"] if key == cur else c["fg"])
            rects.append((key, r))
            x += w
        return rects

    def _redraw(self):
        if self.win is None:
            return
        c, s, p = self.c, self.s, self.pad
        img = Image.new("RGB", (self.W, self.H), c["menu_bg"])
        d = ImageDraw.Draw(img)

        if self.head_rect:
            _, y0, _, y1 = self.head_rect
            cy = (y0 + y1) / 2
            x = p + round(10 * s)
            if self.badge is not None:
                bsz = round(28 * s)
                b = self.badge.resize((bsz, bsz), Image.LANCZOS)
                img.paste(b, (x, round(cy - bsz / 2)), b)
                x += bsz + round(10 * s)
            title, sub = self.header
            d.text((x, cy - round(1 * s)), title, font=self.f_head, fill=c["fg"], anchor="ls")
            if sub:
                max_w = self.W - x - p - round(8 * s)
                while sub and self.f_sub.getlength(sub) > max_w:
                    sub = sub[:-2] + "…"
                d.text((x, cy + round(2 * s)), sub, font=self.f_sub, fill=c["dim"], anchor="lt")
            sy = y1 + self.sep_h // 2
            d.line((0, sy, self.W, sy), fill=c["sep"])

        for i, (it, r) in enumerate(zip(self.items, self.rects)):
            if it is SEPARATOR:
                prev = self.rects[i - 1]
                sy = prev[3] + self.sep_h // 2
                d.line((p + round(8 * s), sy, self.W - p - round(8 * s), sy), fill=c["sep"])
                continue
            x0, y0, x1, y1 = r
            if i == self.hover:
                pill = self._pill((x1 - x0, y1 - y0), c["hover"], round(5 * s), c["menu_bg"])
                img.paste(pill, (x0, y0))
                # Windows 11 accent bar on the hovered item
                bar = self._pill((max(2, round(3 * s)), round(16 * s)), c["tab_on"],
                                 round(1.5 * s), c["hover"])
                img.paste(bar, (x0, round((y0 + y1) / 2 - 8 * s)))
            cy = (y0 + y1) / 2
            col = c["danger"] if it.danger and i == self.hover else c["fg"]
            if it.icon:
                d.text((x0 + round(20 * s), cy), it.icon, font=self.f_icon,
                       fill=col if i == self.hover else c["dim"], anchor="mm")
            d.text((x0 + round(40 * s), cy), it.label, font=self.f_item, fill=col, anchor="lm")
            if it.toggle is not None:
                self._switch(img, x1 - round(10 * s), cy, it.toggle())
            elif it.choices:
                self.seg_rects[i] = self._segmented(img, x1 - round(8 * s), cy, it,
                                                    c["hover"] if i == self.hover else c["menu_bg"])

        self.photo = ImageTk.PhotoImage(img)
        self.label.config(image=self.photo)
