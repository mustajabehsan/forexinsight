"""'Change pair' window: search every symbol the broker offers and pick one.

Search box on top, category filter pills, then a virtualised list (only the
rows on screen are drawn) so it stays fast with thousands of broker symbols.
Keyboard: type to search, Up/Down/PageUp/PageDown to move, Enter to pick,
Esc to close.
"""

import ctypes
import ctypes.wintypes as wt
import os
import tkinter as tk
import tkinter.font as tkfont

from PIL import Image, ImageDraw, ImageFont, ImageTk

import symbols
from chart_popup import DARK, LIGHT
from common import resource_path

FONT_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
MAX_RECENT = 6


def _hex(c):
    return "#%02x%02x%02x" % c[:3]


def _font(name, size):
    try:
        return ImageFont.truetype(os.path.join(FONT_DIR, name), size)
    except OSError:
        return ImageFont.load_default()


def badge_image(text, fill, fg, size):
    """Round icon (transparent corners): gold coin for metals (fill None), disc otherwise."""
    SS = 4
    n = size * SS
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if fill is None:
        d.ellipse((0, 0, n - 1, n - 1), fill=(196, 146, 32))
        r = n * 0.08
        d.ellipse((r, r * 0.7, n - r, n - r * 1.3), fill=(255, 222, 128))
        fg = (110, 76, 6)
    else:
        d.ellipse((0, 0, n - 1, n - 1), fill=fill)
    fsize = {1: 0.5, 2: 0.42, 3: 0.33}.get(len(text), 0.27)
    f = _font("segoeuib.ttf", round(n * fsize))
    d.text((n / 2, n / 2), text, font=f, fill=fg, anchor="mm")
    return img.resize((size, size), Image.LANCZOS)


def pill_image(w, h, fill, bg, radius):
    SS = 4
    img = Image.new("RGB", (w * SS, h * SS), bg)
    ImageDraw.Draw(img).rounded_rectangle((0, 0, w * SS - 1, h * SS - 1), radius * SS,
                                          fill=fill)
    return img.resize((w, h), Image.LANCZOS)


class SymbolPicker:
    def __init__(self, root, scale, light, current, recent, on_pick):
        self.root = root
        self.s = scale
        self.c = dict(LIGHT if light else DARK)
        self.light = light
        self.current = current
        self.recent = [r for r in recent if r != current][:MAX_RECENT - 1]
        self.on_pick = on_pick
        self.entries = []
        self.by_name = {}
        self.dup_cores = set()
        self.rows = []              # list of ("header", text) | ("entry", Entry)
        self.cat = "All"
        self.sel = 0                # index into self.rows (entries only)
        self.hover = None
        self.offset = 0.0           # scroll position in px
        self.target = 0.0
        self.anim = None
        self.thumb_drag = None
        self._imgs = {}

        s = scale
        self.row_h = round(46 * s)
        self.head_h = round(30 * s)
        self.W, self.H = round(520 * s), round(600 * s)
        self.pad = round(18 * s)

        c = self.c
        self.win = tk.Toplevel(root)
        self.win.title("Change pair")
        self.win.configure(bg=_hex(c["bg"]))
        self.win.attributes("-topmost", True)
        self.win.minsize(round(420 * s), round(420 * s))
        try:
            self.win.iconbitmap(resource_path("icon.ico"))
        except tk.TclError:
            pass
        sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
        self.win.geometry(f"{self.W}x{self.H}+{(sw - self.W) // 2}+{(sh - self.H) // 3}")
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.update_idletasks()
        self._dark_title_bar()
        self._build()
        self.win.bind("<Escape>", lambda e: self.close())
        self.win.after(50, self._focus)

    # window chrome -----------------------------------------------------------
    def _dark_title_bar(self):
        if self.light:
            return
        try:
            user32 = ctypes.windll.user32
            user32.GetParent.restype = wt.HWND
            hwnd = user32.GetParent(self.win.winfo_id())
            val = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(wt.HWND(hwnd), 20, ctypes.byref(val), 4)
        except Exception:
            pass

    def _focus(self):
        self.win.lift()
        self.win.focus_force()
        self.entry.focus_set()

    def _build(self):
        c, s, p = self.c, self.s, self.pad
        bg = _hex(c["bg"])
        top = tk.Frame(self.win, bg=bg)
        top.pack(fill="x", padx=p, pady=(round(16 * s), 0))
        tk.Label(top, text="Change pair", font=("Segoe UI Semibold", 15), bg=bg,
                 fg=_hex(c["fg"])).pack(anchor="w")
        tk.Label(top, text="Search any symbol your MetaTrader 5 broker offers",
                 font=("Segoe UI", 9), bg=bg, fg=_hex(c["dim"])).pack(anchor="w")

        # search box
        box_bg = _hex(c["track"])
        self.box = tk.Frame(self.win, bg=box_bg, highlightthickness=round(1.5 * s),
                            highlightbackground=_hex(c["border"]),
                            highlightcolor=_hex(c["tab_on"]))
        self.box.pack(fill="x", padx=p, pady=(round(14 * s), round(10 * s)))
        tk.Label(self.box, text="\uE721", font=("Segoe MDL2 Assets", 11), bg=box_bg,
                 fg=_hex(c["dim"])).pack(side="left", padx=(round(10 * s), round(4 * s)))
        self.query = tk.StringVar()
        self.entry = tk.Entry(self.box, textvariable=self.query, relief="flat", bd=0,
                              font=("Segoe UI", 11), bg=box_bg, fg=_hex(c["fg"]),
                              insertbackground=_hex(c["fg"]),
                              selectbackground=_hex(c["tab_on"]),
                              selectforeground=_hex(c["tab_on_fg"]))
        self.entry.pack(side="left", fill="x", expand=True, ipady=round(7 * s))
        self.clear_btn = tk.Label(self.box, text="\uE711", font=("Segoe MDL2 Assets", 9),
                                  bg=box_bg, fg=_hex(c["dim"]), cursor="hand2")
        self.clear_btn.bind("<Button-1>", lambda e: (self.query.set(""), self.entry.focus_set()))
        self.placeholder = tk.Label(self.box, text="Search: gold, oil, EURUSD, bitcoin, US30…",
                                    font=("Segoe UI", 11), bg=box_bg, fg=_hex(c["faint"]))
        self.placeholder.place(x=round(36 * s), rely=0.5, anchor="w")
        self.placeholder.bind("<Button-1>", lambda e: self.entry.focus_set())
        self.query.trace_add("write", lambda *a: self._on_query())
        for key, fn in (("<Down>", lambda e: self._move(1)), ("<Up>", lambda e: self._move(-1)),
                        ("<Next>", lambda e: self._move(self._page())),
                        ("<Prior>", lambda e: self._move(-self._page())),
                        ("<Return>", lambda e: self._pick_selected())):
            self.entry.bind(key, lambda e, fn=fn: (fn(e), "break")[1])

        # category pills
        self.cat_font = tkfont.Font(family="Segoe UI Semibold", size=9)
        self.cats = tk.Canvas(self.win, height=round(30 * s), bg=bg, highlightthickness=0)
        self.cats.pack(fill="x", padx=p)
        self.cats.bind("<Configure>", lambda e: self.entries and self._draw_cats())
        self.cats.bind("<Button-1>", self._on_cat_click)
        self.cats.bind("<Motion>", self._on_cat_motion)
        self.cat_hover = None

        # list
        self.list = tk.Canvas(self.win, bg=bg, highlightthickness=0)
        self.list.pack(fill="both", expand=True, padx=(p - round(6 * s), round(6 * s)),
                       pady=(round(10 * s), 0))
        self.list.bind("<Configure>", lambda e: self._draw_list())
        self.list.bind("<Motion>", self._on_list_motion)
        self.list.bind("<Leave>", lambda e: self._set_hover(None))
        self.list.bind("<ButtonPress-1>", self._on_list_press)
        self.list.bind("<B1-Motion>", self._on_list_drag)
        self.list.bind("<ButtonRelease-1>", lambda e: setattr(self, "thumb_drag", None))
        self.win.bind("<MouseWheel>", self._on_wheel)

        # footer
        foot = tk.Frame(self.win, bg=bg)
        foot.pack(fill="x", padx=p, pady=(round(6 * s), round(12 * s)))
        tk.Frame(self.win, bg=_hex(c["grid"]), height=1).pack(fill="x", padx=p, before=foot)
        self.count_lbl = tk.Label(foot, text="", font=("Segoe UI", 9), bg=bg,
                                  fg=_hex(c["dim"]))
        self.count_lbl.pack(side="left", pady=(round(6 * s), 0))
        tk.Label(foot, text="↑↓ move   Enter select   Esc close", font=("Segoe UI", 9),
                 bg=bg, fg=_hex(c["faint"])).pack(side="right", pady=(round(6 * s), 0))

    # data --------------------------------------------------------------------
    def load(self, entries):
        self.entries = entries
        self.by_name = {e.name: e for e in entries}
        seen, self.dup_cores = set(), set()
        for e in entries:
            (self.dup_cores if e.core in seen else seen).add(e.core)
        self._draw_cats()
        self._on_query()

    def _on_query(self):
        q = self.query.get()
        if q:
            self.placeholder.place_forget()
            self.clear_btn.pack(side="right", padx=round(10 * self.s))
        else:
            self.placeholder.place(x=round(36 * self.s), rely=0.5, anchor="w")
            self.clear_btn.pack_forget()
        found = symbols.search(self.entries, q, self.cat)
        rows = []
        if not q and self.cat == "All":
            pinned = [self.by_name[n] for n in [self.current] + self.recent if n in self.by_name]
            if pinned:
                rows.append(("header", "CURRENT & RECENT"))
                rows += [("entry", e) for e in pinned]
                rows.append(("header", "ALL SYMBOLS"))
        rows += [("entry", e) for e in found]
        self.rows = rows
        self.sel = self._next_entry(0, 1)
        self.offset = self.target = 0.0
        n = len(found)
        self.count_lbl.config(text=f"{n} symbol{'s' if n != 1 else ''}"
                              + (f" in {self.cat}" if self.cat != "All" else ""))
        self._draw_list()

    # category pills -----------------------------------------------------------
    def _draw_cats(self):
        cv, c, s = self.cats, self.c, self.s
        cv.delete("all")
        present = [k for k in symbols.CATEGORIES if any(e.cat == k for e in self.entries)]
        names = ["All"] + present
        self.cat_rects = []
        x = 0
        h = round(28 * s)
        gap = round(6 * s)
        widths = [self.cat_font.measure(n) for n in names]
        # Share the row: padding shrinks so every category fits on one line.
        avail = max(1, cv.winfo_width() if cv.winfo_width() > 10 else self.W - 2 * self.pad)
        pad = max(round(8 * s), min(round(16 * s),
                                    (avail - sum(widths) - gap * (len(names) - 1)) // (2 * len(names))))
        for name, text_w in zip(names, widths):
            tw = text_w + 2 * pad
            on = name == self.cat
            fill = c["tab_on"] if on else (c["tab_hover"] if name == self.cat_hover else c["track"])
            key = ("pill", tw, h, fill)
            if key not in self._imgs:
                self._imgs[key] = ImageTk.PhotoImage(pill_image(tw, h, fill, c["bg"], round(14 * s)))
            cv.create_image(x, 0, image=self._imgs[key], anchor="nw")
            cv.create_text(x + tw / 2, h / 2, text=name, font=self.cat_font,
                           fill=_hex(c["tab_on_fg"] if on else c["fg"]))
            self.cat_rects.append((name, x, x + tw))
            x += tw + gap

    def _cat_at(self, x):
        return next((n for n, x0, x1 in self.cat_rects if x0 <= x <= x1), None)

    def _on_cat_click(self, e):
        name = self._cat_at(e.x)
        if name and name != self.cat:
            self.cat = name
            self._draw_cats()
            self._on_query()
        self.entry.focus_set()

    def _on_cat_motion(self, e):
        name = self._cat_at(e.x)
        self.cats.config(cursor="hand2" if name else "")
        if name != self.cat_hover:
            self.cat_hover = name
            self._draw_cats()

    # list drawing ----------------------------------------------------------------
    def _row_top(self, i):
        y = 0
        for kind, _ in self.rows[:i]:
            y += self.head_h if kind == "header" else self.row_h
        return y

    def _content_h(self):
        return sum(self.head_h if k == "header" else self.row_h for k, _ in self.rows)

    def _row_at(self, y):
        pos = y + self.offset
        top = 0
        for i, (kind, _) in enumerate(self.rows):
            h = self.head_h if kind == "header" else self.row_h
            if top <= pos < top + h:
                return i if kind == "entry" else None
            top += h
        return None

    def _badge(self, e, size):
        key = ("badge", e.name, size, self.light)
        if key not in self._imgs:
            text, fill, fg = symbols.badge(e, e.cat)
            self._imgs[key] = ImageTk.PhotoImage(badge_image(text, fill, fg, size))
        return self._imgs[key]

    def _row_bg(self, w, h, fill):
        key = ("rowbg", w, h, fill)
        if key not in self._imgs:
            self._imgs[key] = ImageTk.PhotoImage(pill_image(w, h, fill, self.c["bg"], round(8 * self.s)))
        return self._imgs[key]

    def _draw_list(self):
        cv, c, s = self.list, self.c, self.s
        cv.delete("all")
        W, H = cv.winfo_width(), cv.winfo_height()
        if W < 10:
            return
        if not self.entries:
            cv.create_text(W / 2, H / 3, text="MetaTrader 5 is not connected",
                           font=("Segoe UI", 10), fill=_hex(c["dim"]))
            return
        if not any(k == "entry" for k, _ in self.rows):
            cv.create_text(W / 2, H / 4, text="No symbols match your search",
                           font=("Segoe UI Semibold", 10), fill=_hex(c["fg"]))
            cv.create_text(W / 2, H / 4 + round(22 * s),
                           text="Try a shorter name, like “oil” or “EUR”",
                           font=("Segoe UI", 9), fill=_hex(c["dim"]))
            return
        sb_w = round(10 * s)
        row_w = W - sb_w - round(6 * s)
        badge = round(30 * s)
        y = -self.offset
        for i, (kind, item) in enumerate(self.rows):
            h = self.head_h if kind == "header" else self.row_h
            if y + h < 0:
                y += h
                continue
            if y > H:
                break
            if kind == "header":
                cv.create_text(round(8 * s), y + h - round(8 * s), text=item, anchor="sw",
                               font=("Segoe UI Semibold", 8), fill=_hex(c["faint"]))
            else:
                e = item
                if i == self.sel or i == self.hover:
                    fill = c["tab_hover"] if i == self.sel else c["band"]
                    cv.create_image(0, y + round(2 * s), anchor="nw",
                                    image=self._row_bg(row_w, h - round(4 * s), fill))
                cy = y + h / 2
                x = round(10 * s)
                cv.create_image(x, cy, image=self._badge(e, badge), anchor="w")
                x += badge + round(12 * s)
                # Two broker symbols for one instrument (US30m, US30_x10m): show the real name.
                title = e.name if e.core in self.dup_cores else e.core
                cv.create_text(x, cy - round(1 * s), text=title, anchor="sw",
                               font=("Segoe UI Semibold", 10), fill=_hex(c["fg"]))
                desc = e.desc if len(e.desc) <= 44 else e.desc[:42] + "…"
                cv.create_text(x, cy + round(1 * s), text=desc, anchor="nw",
                               font=("Segoe UI", 9), fill=_hex(c["dim"]))
                right = row_w - round(12 * s)
                if e.name == self.current:
                    cv.create_text(right, cy, text="\uE73E", anchor="e",
                                   font=("Segoe MDL2 Assets", 11), fill=_hex(c["tab_on"]))
                    right -= round(24 * s)
                cv.create_text(right, cy, text=e.cat, anchor="e", font=("Segoe UI", 8),
                               fill=_hex(c["faint"]))
            y += h

        # scrollbar thumb
        total = self._content_h()
        if total > H:
            th = max(round(30 * s), H * H / total)
            ty = (H - th) * self.offset / (total - H)
            x0 = W - sb_w + round(3 * s)
            key = ("thumb", sb_w - round(4 * s), round(th), c["tab_hover"])
            if key not in self._imgs or len(self._imgs) > 600:
                self._imgs[key] = ImageTk.PhotoImage(
                    pill_image(sb_w - round(4 * s), max(1, round(th)), c["tab_hover"], c["bg"],
                               round(3 * s)))
            cv.create_image(x0, ty, image=self._imgs[key], anchor="nw")
            self.thumb = (x0, ty, W, ty + th, total, H)
        else:
            self.thumb = None

    # scrolling ---------------------------------------------------------------------
    def _max_offset(self):
        return max(0.0, self._content_h() - self.list.winfo_height())

    def _scroll_to(self, target, animate=True):
        self.target = min(max(0.0, target), self._max_offset())
        if not animate:
            self.offset = self.target
            self._draw_list()
        elif self.anim is None:
            self.anim = self.win.after(0, self._animate)

    def _animate(self):
        self.anim = None
        d = self.target - self.offset
        if abs(d) < 0.5:
            self.offset = self.target
        else:
            self.offset += d * 0.3
            self.anim = self.win.after(12, self._animate)
        self._draw_list()

    def _on_wheel(self, e):
        self._scroll_to(self.target - e.delta / 120 * self.row_h * 2)

    def _on_list_press(self, e):
        if self.thumb and e.x >= self.thumb[0] - round(4 * self.s):
            x0, ty, _, ty1, total, H = self.thumb
            if not (ty <= e.y <= ty1):        # click on the track jumps there
                self._scroll_to((e.y / H) * total - H / 2, animate=False)
            self.thumb_drag = (e.y, self.offset)
            return
        i = self._row_at(e.y)
        if i is not None:
            self._pick(self.rows[i][1])

    def _on_list_drag(self, e):
        if not self.thumb_drag or not self.thumb:
            return
        y0, off0 = self.thumb_drag
        _, ty, _, ty1, total, H = self.thumb
        th = ty1 - ty
        self._scroll_to(off0 + (e.y - y0) * (total - H) / max(1, H - th), animate=False)

    def _on_list_motion(self, e):
        on_bar = self.thumb and e.x >= self.thumb[0] - round(4 * self.s)
        i = None if on_bar else self._row_at(e.y)
        self.list.config(cursor="hand2" if i is not None else "")
        self._set_hover(i)

    def _set_hover(self, i):
        if i != self.hover:
            self.hover = i
            self._draw_list()

    # keyboard ------------------------------------------------------------------------
    def _next_entry(self, start, step):
        i = start
        while 0 <= i < len(self.rows):
            if self.rows[i][0] == "entry":
                return i
            i += step
        return None

    def _page(self):
        return max(1, int(self.list.winfo_height() / self.row_h) - 1)

    def _move(self, delta):
        if self.sel is None:
            return
        step = 1 if delta > 0 else -1
        i = self.sel
        for _ in range(abs(delta)):
            j = self._next_entry(i + step, step)
            if j is None:
                break
            i = j
        self.sel = i
        top = self._row_top(i)
        H = self.list.winfo_height()
        if top < self.target:
            self._scroll_to(top - (self.head_h if i > 0 and self.rows[i - 1][0] == "header" else 0))
        elif top + self.row_h > self.target + H:
            self._scroll_to(top + self.row_h - H)
        self._draw_list()

    def _pick_selected(self):
        if self.sel is not None:
            self._pick(self.rows[self.sel][1])

    def _pick(self, entry):
        self.close()
        self.on_pick(entry.name)

    def close(self):
        if self.anim:
            self.win.after_cancel(self.anim)
        self.win.destroy()

    @property
    def alive(self):
        try:
            return bool(self.win.winfo_exists())
        except tk.TclError:
            return False
