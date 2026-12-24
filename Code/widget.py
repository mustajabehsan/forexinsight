"""The taskbar chip: shows a live price (gold by default) from MetaTrader 5."""

import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import time
import tkinter as tk
import winreg
import winsound

import MetaTrader5 as mt5
from PIL import Image, ImageDraw, ImageFont, ImageTk

import symbols
import theme as T
from chart_popup import DARK, LIGHT, ChartPopup, clock, server_offset, server_time
from news import WARN_S as NEWS_WARN_S, NewsFeed, install_service, relevant_currencies
from notify import Toasts, show_card
from sessions import feed_closed
from setups import BY_KEY, SELL, SetupWatcher
from spikes import LIVE_S, WARN_S, SpikeClock, countdown
from context_menu import SEPARATOR, ContextMenu, Item
from symbol_picker import SymbolPicker, badge_image
from updater import Updater
from common import (APP_ID, APP_VERSION, load_config, release_instance, save_config,
                    self_command, set_startup, startup_enabled)

# Win32 ---------------------------------------------------------------------
user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32")
user32.FindWindowW.restype = wt.HWND
user32.FindWindowW.argtypes = (wt.LPCWSTR, wt.LPCWSTR)
user32.FindWindowExW.restype = wt.HWND
user32.FindWindowExW.argtypes = (wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR)
user32.GetWindowRect.argtypes = (wt.HWND, ctypes.POINTER(wt.RECT))
user32.GetParent.restype = wt.HWND
user32.GetParent.argtypes = (wt.HWND,)
user32.GetWindowLongW.argtypes = (wt.HWND, ctypes.c_int)
user32.SetWindowLongW.argtypes = (wt.HWND, ctypes.c_int, ctypes.c_long)
# HWND_TOPMOST is (HWND)-1: without these argtypes it is passed as a 32-bit
# int on x64 and the call silently fails, letting the taskbar cover us.
user32.SetWindowPos.argtypes = (wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, ctypes.c_uint)
user32.GetWindow.restype = wt.HWND
user32.GetWindow.argtypes = (wt.HWND, ctypes.c_uint)
user32.GetForegroundWindow.restype = wt.HWND
user32.SetForegroundWindow.argtypes = (wt.HWND,)
user32.PostMessageW.argtypes = (wt.HWND, ctypes.c_uint, wt.WPARAM, wt.LPARAM)
user32.GetClassNameW.argtypes = (wt.HWND, wt.LPWSTR, ctypes.c_int)
user32.GetDC.restype = wt.HDC
user32.GetDC.argtypes = (wt.HWND,)
user32.ReleaseDC.argtypes = (wt.HWND, wt.HDC)
gdi32.GetPixel.argtypes = (wt.HDC, ctypes.c_int, ctypes.c_int)
gdi32.GetPixel.restype = wt.DWORD

HWND_TOPMOST = wt.HWND(-1)
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW, WS_EX_APPWINDOW, WS_EX_NOACTIVATE = 0x80, 0x40000, 0x08000000
GW_HWNDPREV = 3


def rect_of(hwnd):
    r = wt.RECT()
    if hwnd and user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return r.left, r.top, r.right, r.bottom
    return None


def taskbar_hwnd():
    return user32.FindWindowW("Shell_TrayWnd", None)


def taskbar_rect():
    r = rect_of(taskbar_hwnd())
    if r:
        return r
    w, h = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    return 0, h - 48, w, h


def tray_left():
    tray = user32.FindWindowExW(taskbar_hwnd(), None, "TrayNotifyWnd", None)
    r = rect_of(tray)
    return r[0] if r else None


def screen_pixel(x, y):
    hdc = user32.GetDC(None)
    try:
        c = gdi32.GetPixel(hdc, x, y)
    finally:
        user32.ReleaseDC(None, hdc)
    if c == 0xFFFFFFFF:
        return None
    return c & 0xFF, (c >> 8) & 0xFF, (c >> 16) & 0xFF


def is_above(hwnd, other):
    """True if hwnd is higher in z-order than other."""
    h = user32.GetWindow(other, GW_HWNDPREV)
    for _ in range(1000):
        if not h:
            return False
        if h == hwnd:
            return True
        h = user32.GetWindow(h, GW_HWNDPREV)
    return False


def fullscreen_app_active():
    fg = user32.GetForegroundWindow()
    if not fg:
        return False
    buf = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(fg, buf, 64)
    if buf.value in ("Progman", "WorkerW", "Shell_TrayWnd"):
        return False
    r = rect_of(fg)
    w, h = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    return bool(r) and r[0] <= 0 and r[1] <= 0 and r[2] >= w and r[3] >= h


def system_scale():
    try:
        return user32.GetDpiForSystem() / 96
    except Exception:
        return 1.0


def light_taskbar():
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        return winreg.QueryValueEx(key, "SystemUsesLightTheme")[0] == 1
    except OSError:
        return False


SETUP_SHOW_S = 180              # how long the chip announces a new trade setup


# MT5 feed ------------------------------------------------------------------
class Mt5Feed:
    def __init__(self, cfg):
        self.cfg = cfg
        self.connected = False
        self.session = 0          # counts connections: candles may be missing after a gap
        self.symbol = None
        self.info = None
        self.digits = 2
        self.day_open = None
        self.day_open_date = None
        self.last_error = ""

    @property
    def description(self):
        return self.info.description if self.info else ""

    def connect(self):
        kwargs = {"path": self.cfg["terminal_path"]} if self.cfg["terminal_path"] else {}
        if not mt5.initialize(**kwargs):
            self.last_error = f"MT5 init failed: {mt5.last_error()}"
            self.connected = False
            return False
        name = self._resolve_symbol(self.cfg["symbol"])
        if not name:
            self.last_error = f"Symbol {self.cfg['symbol']} not found"
            mt5.shutdown()
            self.connected = False
            return False
        self.connected = True
        self.session += 1
        return self.set_symbol(name)

    def set_symbol(self, name):
        """Switch the live feed to another broker symbol."""
        if not self.connected:
            return False
        info = mt5.symbol_info(name)
        if info is None or not mt5.symbol_select(name, True):
            self.last_error = f"Symbol {name} is not available"
            return False
        self.symbol, self.info = name, info
        self.digits = info.digits
        self.day_open = self.day_open_date = None
        return True

    def _resolve_symbol(self, wanted):
        # Exact match first, then the same instrument under another account
        # suffix (XAUUSD -> XAUUSDm / XAUUSD.r), shortest name first.
        core = symbols.core_name(wanted)
        patterns = [f"{wanted}*", f"{core}*"]
        if core.upper().startswith(("XAU", "GOLD")):
            patterns += ["*XAUUSD*", "*XAU*USD*", "GOLD*"]
        candidates = [wanted]
        for pattern in patterns:
            syms = mt5.symbols_get(pattern) or ()
            candidates += sorted((s.name for s in syms), key=len)
        for name in candidates:
            if mt5.symbol_info(name) is not None and mt5.symbol_select(name, True):
                return name
        return None

    def _refresh_day_open(self, server_ts):
        # Key the cache on the broker's trading day (tick times are server
        # time), not the PC's date: the broker's day can roll over hours
        # before or after local midnight.
        day = int(server_ts) // 86400
        if self.day_open is not None and self.day_open_date == day:
            return
        rates = mt5.copy_rates_from_pos(self.symbol, mt5.TIMEFRAME_D1, 0, 1)
        if rates is not None and len(rates):
            self.day_open = float(rates[0]["open"])
            # Right at the rollover the new daily candle may not exist yet:
            # use yesterday's open for now, but look again on the next tick.
            if int(rates[0]["time"]) // 86400 >= day:
                self.day_open_date = day

    def read(self):
        """Return dict with bid/ask/change, or None if the feed is down."""
        if not self.connected:
            return None
        tick = mt5.symbol_info_tick(self.symbol)
        if tick is None:
            self.last_error = f"No tick: {mt5.last_error()}"
            self.connected = False
            mt5.shutdown()
            return None
        self._refresh_day_open(tick.time)
        info = mt5.symbol_info(self.symbol)
        change = pct = None
        if self.day_open:
            change = tick.bid - self.day_open
            pct = change / self.day_open * 100
        return {
            "bid": tick.bid,
            "ask": tick.ask,
            "time": tick.time,
            "change": change,
            "pct": pct,
            "high": info.bidhigh if info else None,
            "low": info.bidlow if info else None,
        }


# Chip renderer -------------------------------------------------------------
FONT_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")


def font(name, size):
    try:
        return ImageFont.truetype(os.path.join(FONT_DIR, name), size)
    except OSError:
        return ImageFont.load_default()


class Theme:
    """Chip colours. These follow the taskbar under the chip, not the app's
    Day/Night setting: dark text on a dark taskbar would be unreadable."""

    def __init__(self, light):
        self.light = light
        if light:
            self.chip = (0, 0, 0, 10)
            self.chip_hover = (0, 0, 0, 22)
            self.border = (0, 0, 0, 22)
            self.fg = (26, 26, 26)
            self.dim = (96, 96, 96)
            self.up = (15, 123, 61)
            self.down = (196, 43, 28)
            self.flat = (110, 110, 110)
        else:
            self.chip = (255, 255, 255, 14)
            self.chip_hover = (255, 255, 255, 28)
            self.border = (255, 255, 255, 20)
            self.fg = (245, 245, 245)
            self.dim = (160, 160, 160)
            self.up = (52, 211, 120)
            self.down = (255, 99, 99)
            self.flat = (150, 150, 150)
        self.spike = (176, 112, 0) if light else (255, 183, 3)
        self.news = (200, 40, 40) if light else (255, 92, 92)
        self.on_fill = (255, 255, 255) if light else (24, 24, 24)   # text on up / down
        self.gold_hi = (255, 222, 128)
        self.gold_lo = (196, 146, 32)


class ChipRenderer:
    """Draws the whole widget as one anti-aliased image.

    Layout (fixed column widths so nothing shifts as the price ticks):

        ( Au )  XAU/USD            ▲ 0.47%
                4,044.85           +18.86
    """

    SS = 4  # supersampling for shapes

    def __init__(self, scale, height, decimals, label, badge=("Au", None, None), int_digits=4):
        s = scale
        self.s = s
        self.h = height
        self.label = label
        self.badge = badge            # (text, fill, text colour); fill None = gold coin
        self.int_digits = int_digits
        self.f_label = font("segoeui.ttf", round(11 * s))
        self.f_price = font("seguisb.ttf", round(15 * s))
        self.f_chg = font("seguisb.ttf", round(11 * s))
        self.f_chg2 = font("segoeui.ttf", round(11 * s))
        size = {1: 11, 2: 9, 3: 7.5}.get(len(badge[0]), 6.5)
        self.f_coin = font("segoeuib.ttf", round(size * s))
        self.pad = round(8 * s)
        self.gap = round(8 * s)
        self.coin = round(22 * s)
        # Widest price/change this symbol can show, so the chip never jumps.
        frac = "." + "8" * decimals if decimals else ""
        sample_price = f"{int('8' * int_digits):,}" + frac
        sample_chg = "-" + f"{int('8' * max(1, int_digits - 1)):,}" + frac
        self.w_main = max(self._tw(self.f_price, sample_price),
                          self._tw(self.f_label, label))
        self.w_chg = max(self._tw(self.f_chg, "▲ -8.88%"),
                         self._tw(self.f_chg2, sample_chg))
        self.w = (self.pad + self.coin + self.gap + self.w_main
                  + round(14 * s) + self.w_chg + self.pad)

    @staticmethod
    def _tw(f, text):
        l, _, r, _ = f.getbbox(text)
        return r - l

    def _shapes(self, bg, theme, hover):
        S = self.SS
        img = Image.new("RGB", (self.w * S, self.h * S), bg)
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        inset = round(4 * self.s) * S
        radius = round(6 * self.s) * S
        d.rounded_rectangle((0, inset, self.w * S - 1, self.h * S - 1 - inset), radius,
                            fill=theme.chip_hover if hover else theme.chip,
                            outline=theme.border, width=max(1, round(self.s)) * S)
        # badge: gold coin for metals, coloured disc for everything else
        cx = (self.pad + self.coin / 2) * S
        cy = self.h * S / 2
        r = self.coin * S / 2
        if self.badge[1] is None:
            d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=theme.gold_lo + (255,))
            r2 = r * 0.84
            d.ellipse((cx - r2, cy - r2 - r * 0.06, cx + r2, cy + r2 - r * 0.06),
                      fill=theme.gold_hi + (255,))
        else:
            d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=tuple(self.badge[1]) + (255,))
        img.paste(layer, (0, 0), layer)
        return img.resize((self.w, self.h), Image.LANCZOS)

    def render(self, bg, theme, hover, lines):
        img = self._shapes(bg, theme, hover)
        d = ImageDraw.Draw(img)
        mid = self.h / 2
        line_gap = round(1 * self.s)

        # coin text
        cx = self.pad + self.coin / 2
        text, fill, fg = self.badge
        d.text((cx, mid), text, font=self.f_coin,
               fill=(110, 76, 6) if fill is None else tuple(fg), anchor="mm")

        # left column: label over price
        x = self.pad + self.coin + self.gap
        d.text((x, mid - line_gap), self.label, font=self.f_label, fill=theme.dim, anchor="ls")
        d.text((x, mid + line_gap), lines["price"], font=self.f_price,
               fill=lines["price_color"], anchor="lt")

        # right column, right-aligned: percent over absolute change
        xr = self.w - self.pad
        pct_color = lines.get("pct_color") or lines["chg_color"]
        if lines.get("alert") == "setup":
            self._setup_pill(img, lines["pct"], pct_color, theme.on_fill, xr, mid - line_gap)
        else:
            d.text((xr, mid - line_gap), lines["pct"], font=self.f_chg, fill=pct_color, anchor="rs")
        if lines.get("alert") == "news":
            # pulsing-red dot left of the news countdown
            l, t, r, b = d.textbbox((xr, mid - line_gap), lines["pct"], font=self.f_chg,
                                    anchor="rs")
            rr = (b - t) * 0.32
            cx, cy = l - round(4 * self.s) - rr, (t + b) / 2
            d.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), fill=pct_color)
        elif lines.get("alert") == "spike":
            # lightning bolt left of the spike countdown
            l, t, r, b = d.textbbox((xr, mid - line_gap), lines["pct"], font=self.f_chg,
                                    anchor="rs")
            bh = b - t
            bw = bh * 0.7
            x0 = l - round(4 * self.s) - bw
            pts = ((0.62, 0), (0.08, 0.56), (0.42, 0.56), (0.28, 1), (0.86, 0.40),
                   (0.50, 0.40), (0.70, 0))
            d.polygon([(x0 + px * bw, t + py * bh) for px, py in pts], fill=pct_color)
        d.text((xr, mid + line_gap + round(2 * self.s)), lines["chg"], font=self.f_chg2,
               fill=lines["chg_color"], anchor="rt")
        return img

    def _setup_pill(self, img, text, fill, fg, xr, base):
        """A trade setup's "SELL" / "BUY" on a filled pill above the change."""
        s, S = self.s, self.SS
        w, h = round(self._tw(self.f_chg, text) + 12 * s), round(14 * s)
        mask = Image.new("L", (w * S, h * S), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, w * S - 1, h * S - 1), 4 * s * S, fill=255)
        x, y = xr - w, round(base + 1 * s) - h
        img.paste(fill, (x, y), mask.resize((w, h), Image.LANCZOS))
        ImageDraw.Draw(img).text((x + w / 2, y + h / 2), text, font=self.f_chg, fill=fg, anchor="mm")


# Widget --------------------------------------------------------------------
class TaskbarWidget:
    def __init__(self):
        self.cfg = load_config()
        self.feed = Mt5Feed(self.cfg)
        self.last_bid = None
        self.last_data = None
        self.flash_until = 0.0
        self.flash_color = None
        self.next_retry = 0.0
        self.drag = None
        self.hover = False
        self.bg = None
        self.bg_checked = 0.0
        self.hidden = False
        self.last_key = None

        self.theme = Theme(light_taskbar())       # the chip: matches the taskbar
        self.light = T.is_light(self.cfg)         # everything else: Day / Night
        self._theme_poll = 0
        self.scale = system_scale()
        tb = taskbar_rect()
        self.height = min(tb[3] - tb[1], round(48 * self.scale))
        self._build_renderer()

        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.label = tk.Label(self.root, bd=0, highlightthickness=0, cursor="hand2")
        self.label.pack()

        self.menu = ContextMenu(self.root, self.scale, self.light)

        self.label.bind("<Button-3>", self.show_menu)
        self.label.bind("<ButtonPress-1>", self.drag_begin)
        self.label.bind("<B1-Motion>", self.drag_move)
        self.label.bind("<ButtonRelease-1>", self.drag_end)
        self.label.bind("<Enter>", self.on_enter)
        self.label.bind("<Leave>", self.on_leave)

        self.picker = None
        self.spikes = SpikeClock(self.feed, server_offset)
        self.news = NewsFeed()
        self.setups = SetupWatcher(self.feed, self.cfg, self.on_setup)
        self.toasts = Toasts(APP_ID)
        self.announced = None             # (setup, until): the chip shows it for a while
        self._service_checked = False
        self.chart = ChartPopup(self.root, self.feed, self.cfg, self.scale,
                                self.light, self.fmt, lambda: self.last_data,
                                self.save_chart_tf, self.open_picker, self.spikes, self.news,
                                on_theme=self.set_theme, setups=self.setups)
        self.updater = Updater(self.root, self.cfg, self.scale, self.light,
                               self.chip_rect, self.is_busy, self.quit_for_update)

        self.root.update_idletasks()
        self._setup_window_styles()
        self.redraw(force=True)
        self.root.after(50, self.tick)
        self.root.after(200, self.keep_on_top)
        self.updater.start()

    def _renderer_spec(self):
        dec = self.cfg["decimals"]
        self.decimals = dec if isinstance(dec, int) else None
        shown = self.decimals if self.decimals is not None else (
            self.feed.digits if self.feed.info else 3)
        badge = self.cfg.get("badge") or ["Au", None, None]
        int_digits = len(str(int(abs(self.last_bid)))) if self.last_bid else 4
        return (shown, self.cfg["label"], tuple(map(lambda v: tuple(v) if isinstance(v, list)
                                                   else v, badge)), int_digits)

    def _build_renderer(self):
        """(Re)create the chip renderer when symbol, label or price size change."""
        spec = self._renderer_spec()
        if getattr(self, "_spec", None) == spec:
            return False
        self._spec = spec
        dec, label, badge, int_digits = spec
        self.renderer = ChipRenderer(self.scale, self.height, dec, label, badge, int_digits)
        return True

    def _setup_window_styles(self):
        hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        style = (style | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE) & ~WS_EX_APPWINDOW
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        self.hwnd = hwnd

    # placement --------------------------------------------------------------
    def target_pos(self):
        left, top, right, bottom = taskbar_rect()
        w = self.renderer.w
        if self.cfg["x"] is None:
            tl = tray_left()
            x = (tl if tl else right - 300) - w - round(6 * self.scale)
        else:
            x = self.cfg["x"]
        x = min(max(left, x), right - w)
        y = top + ((bottom - top) - self.height) // 2
        return x, y

    def place(self):
        x, y = self.target_pos()
        if (self.root.winfo_x(), self.root.winfo_y(), self.root.winfo_width()) != (
                x, y, self.renderer.w):
            self.root.geometry(f"{self.renderer.w}x{self.height}+{x}+{y}")

    def dock_to_tray(self):
        self.cfg["x"] = None
        save_config(self.cfg)
        self.place()

    def keep_on_top(self):
        # The taskbar raises itself whenever it is clicked or redrawn; put us
        # back above it. Hide while a fullscreen app (video/game) is in front.
        try:
            if self.chart.state == "full":
                pass                      # our own full-screen chart: leave it on top
            elif fullscreen_app_active():
                if not self.hidden:
                    if not self.chart.expanded:   # the chart window is a normal app
                        self.chart.hide()
                    self.root.withdraw()
                    self.hidden = True
            else:
                if self.hidden:
                    self.root.deiconify()
                    self._setup_window_styles()
                    self.hidden = False
                tb = taskbar_hwnd()
                if tb and not is_above(self.hwnd, tb):
                    user32.SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
                if not self.drag:
                    self.place()
            self._theme_poll += 1
            if self._theme_poll % 5 == 0:         # about once a second
                self.apply_theme()
        except Exception:
            pass
        self.root.after(200, self.keep_on_top)

    # Day / Night ------------------------------------------------------------
    def set_theme(self, mode):
        """From the menu's Theme choice or the chart's sun/moon button."""
        self.cfg["theme"] = mode
        save_config(self.cfg)
        self.apply_theme()

    def apply_theme(self):
        """Re-theme every open part of the app if the Day/Night palette has
        changed (a new setting, or Windows' app mode while on Auto)."""
        light = T.is_light(self.cfg)
        if light == self.light:
            return
        self.light = light
        self.chart.set_theme(light)
        self.menu.set_theme(light)
        self.updater.light = light
        p = self.picker
        if p is not None and p.alive:             # rebuild it in the new colours
            query, geom = p.query.get(), p.win.geometry()
            p.close()
            self.open_picker()
            self.picker.win.geometry(geom)
            self.picker.query.set(query)

    # background colour sampled from the taskbar so the chip blends in
    def sample_bg(self):
        now = time.time()
        if self.bg is not None and now - self.bg_checked < 3:
            return self.bg
        self.bg_checked = now
        left, top, right, bottom = taskbar_rect()
        y = (top + bottom) // 2
        wx = self.root.winfo_x()
        for x in (left + 3, right - 3):
            if wx <= x <= wx + self.renderer.w:
                continue
            px = screen_pixel(x, y)
            if px:
                self.bg = px
                break
        if self.bg is None:
            self.bg = (243, 243, 243) if light_taskbar() else (32, 32, 32)
        light = T.luminance(self.bg) > 140         # the taskbar's real shade decides
        if light != self.theme.light:
            self.theme = Theme(light)
        return self.bg

    # dragging (horizontal only, stays on the taskbar) -----------------------
    def drag_begin(self, e):
        self.hide_tip()
        self.menu.close()      # clicking the chip itself doesn't take focus from the menu
        self.drag = (e.x_root, self.root.winfo_x())

    def drag_move(self, e):
        if not self.drag:
            return
        x0, wx0 = self.drag
        left, top, right, bottom = taskbar_rect()
        x = min(max(left, wx0 + e.x_root - x0), right - self.renderer.w)
        y = top + ((bottom - top) - self.height) // 2
        self.root.geometry(f"+{x}+{y}")

    def drag_end(self, e):
        if self.drag and abs(e.x_root - self.drag[0]) > 2:
            self.cfg["x"] = self.root.winfo_x()
            save_config(self.cfg)
        self.drag = None

    # menu / hover / tooltip -------------------------------------------------
    def show_menu(self, e):
        self.hide_tip()
        if self.menu.is_open:
            self.menu.close()
            return
        items = [
            Item("Change pair…", self.open_picker, ""),
            SEPARATOR,
            Item("Reconnect to MT5", self.reconnect, ""),
            Item("Dock next to tray", self.dock_to_tray, ""),
            Item("Account setup…", self.open_setup, ""),
            Item("Start with Windows", lambda: set_startup(not startup_enabled()),
                 "", toggle=startup_enabled),
            Item("Spike-time alerts", self.toggle_spike_alerts, "",
                 toggle=lambda: self.cfg.get("spike_alerts", True)),
            Item("High-impact news alerts", self.toggle_news_alerts, "",
                 toggle=lambda: self.cfg.get("news_alerts", True)),
            *([Item("Trade setup alerts", self.toggle_setup_alerts, "\ue7c1",
                    toggle=lambda: self.cfg.get("setup_notify", True))] if self.setups.any_on else []),
            Item("Theme", self.set_theme, "\ue706", choices=T.MODES,
                 choice=lambda: T.mode(self.cfg)),
            (Item(f"Install update {self.updater.pending_version()}",
                  self.updater.install_now, "")
             if self.updater.pending_version() else
             Item(f"Check for updates  (v{APP_VERSION})",
                  lambda: self.updater.check(manual=True), "")),
            SEPARATOR,
            Item("Exit", self.quit, "", danger=True),
        ]
        text, fill, fg = self._spec[2]
        badge = badge_image(text, fill, fg, round(28 * self.scale))
        sub = self.feed.description or "MetaTrader 5"
        if self.last_data:
            sub = f"{self.fmt(self.last_data['bid'])}  ·  {sub}"
        self.menu.open(e.x_root, e.y_root, items,
                       header=(self.cfg["label"], sub), badge=badge)

    def on_enter(self, _e):
        self.hover = True
        self.redraw(force=True)
        if not self.drag and not self.menu.is_open:
            self.chart.request_show((self.root.winfo_rootx(), self.root.winfo_rooty(),
                                     self.renderer.w, self.height))

    def on_leave(self, _e):
        self.hover = False
        self.chart.request_hide()
        self.redraw(force=True)

    def hide_tip(self, _e=None):
        if not self.chart.expanded:       # the flyout, not the chart window
            self.chart.hide()

    def toggle_news_alerts(self):
        self.cfg["news_alerts"] = not self.cfg.get("news_alerts", True)
        save_config(self.cfg)
        self.redraw(force=True)

    def toggle_spike_alerts(self):
        self.cfg["spike_alerts"] = not self.cfg.get("spike_alerts", True)
        save_config(self.cfg)
        self.redraw(force=True)

    def toggle_setup_alerts(self):
        self.cfg["setup_notify"] = not self.cfg.get("setup_notify", True)
        save_config(self.cfg)
        self.redraw(force=True)

    # trade setups -----------------------------------------------------------
    def setup_text(self, su):
        """A setup in words: (title, lines), for its notification. Windows shows four rows
        below the title, so what matters least comes last."""
        about = [f"{BY_KEY[su.strategy].name}: {su.about(lambda t: clock(server_time(t)))}"]
        if su.against:                       # its name says which charts it goes with
            about.append(f"against the {su.against} trend")
        if su.ahead:
            about.append(f"{su.next_zone} at {self.fmt(su.ahead_at)}")
        about.append(self.news.ahead(relevant_currencies(self.feed.info)))
        about += su.why[1:] if su.against else su.why
        if su.fast:
            about.append(f"fast market, {su.candle5:.0f}-pip 5m candles")
        return (f"{su.word} {self.cfg['label']} at {self.fmt(su.entry)}  \u00b7  {su.ratio}",
                (f"Stop {self.fmt(su.stop)} ({su.risk:.0f} pips) \u00b7 "
                 f"Target {self.fmt(su.target)} ({su.reward:.0f} pips)",
                 " \u00b7 ".join(a for a in about if a)))

    def on_setup(self, su):
        """A strategy's setup has just completed (called once per setup)."""
        if self.cfg.get("setup_notify", True):
            self.announced = (su, time.time() + SETUP_SHOW_S)
            self.toasts.show(*self.setup_text(su), tag=su, sound=self.cfg.get("setup_sound", True))

    def toast_events(self):
        """React to what happened to our notifications since the last tick."""
        event = self.toasts.poll()
        if event is None:
            return
        what, su = event
        if what == "clicked":
            self.show_setup(su)
        elif what == "failed":                    # Windows won't show it: use our own card
            c = LIGHT if self.light else DARK
            if self.cfg.get("setup_sound", True):
                winsound.PlaySound("SystemExclamation", winsound.SND_ALIAS | winsound.SND_ASYNC)
            show_card(self.root, self.chip_rect, self.scale, c, *self.setup_text(su),
                      accent=c["down" if su.side == SELL else "up"],
                      on_click=lambda: self.show_setup(su))

    def show_setup(self, su):
        """Open the chart window at a setup."""
        self.announced = None                     # seen
        if su.symbol != self.feed.symbol:
            self.change_symbol(su.symbol)
        self.chart.open_window(self.chip_rect())
        if su.symbol == self.feed.symbol:         # else that pair can't be opened right now
            self.chart.show_setup(su)

    def save_chart_tf(self, tf):
        self.cfg["chart_tf"] = tf
        save_config(self.cfg)

    # data loop --------------------------------------------------------------
    def fmt(self, v, sign=False):
        dec = self.decimals if self.decimals is not None else self.feed.digits
        return f"{v:{'+' if sign else ''},.{dec}f}"

    def reconnect(self):
        mt5.shutdown()
        self.feed.connected = False
        self.next_retry = 0.0

    def tick(self):
        try:
            if not self.feed.connected and time.time() >= self.next_retry:
                if not self.feed.connect():
                    self.next_retry = time.time() + 5
            data = self.feed.read()
        except Exception as exc:  # never let the loop die
            self.feed.last_error = str(exc)
            self.feed.connected = False
            data = None
        self.last_data = data
        if data:
            try:
                self.chart.learn_offset()     # broker clock, needed to place spike times
                self.spikes.step(mt5)         # at most one small history chunk per tick
                self.news.maybe_refresh()     # background fetch, at most every 30 min
                if not self._service_checked:     # put the calendar service into MT5 once
                    self._service_checked = True
                    ti = mt5.terminal_info()
                    if ti is not None:
                        install_service(ti.data_path)
            except Exception:
                pass
            self.setups.step(mt5, data)       # the trade-setup strategies, a small step too
            bid = data["bid"]
            if self.last_bid is not None and bid != self.last_bid:
                self.flash_color = self.theme.up if bid > self.last_bid else self.theme.down
                self.flash_until = time.time() + 0.45
            self.last_bid = bid
        else:
            self.last_bid = None
        self.toast_events()
        if self._build_renderer():          # price got wider/narrower, or symbol changed
            self.place()
            self.redraw(force=True)
        else:
            self.redraw()
        self.root.after(self.cfg["refresh_ms"], self.tick)

    def compose(self):
        t = self.theme
        d = self.last_data
        if d is None:
            return {"price": "—", "price_color": t.dim, "pct": "MT5",
                    "chg": "offline", "chg_color": t.dim}
        price_color = self.flash_color if time.time() < self.flash_until else t.fg
        tick_utc = d["time"] - server_offset()  # tick times are broker-server time
        stale = time.time() - tick_utc > 120    # no ticks: quiet, or closed
        closed = feed_closed(tick_utc)          # weekend, holiday, daily break
        if d["change"] is None:
            return {"price": self.fmt(d["bid"]), "price_color": price_color,
                    "pct": "", "chg": "Closed" if closed else "", "chg_color": t.dim}
        up = d["change"] >= 0
        color = t.flat if stale else (t.up if up else t.down)
        lines = {"price": self.fmt(d["bid"]), "price_color": price_color,
                 "pct": f"{'▲' if up else '▼'} {abs(d['pct']):.2f}%",
                 "chg": self.fmt(d["change"], sign=True), "chg_color": color}
        if closed:
            lines.update(chg="Closed", chg_color=t.dim)   # no countdowns while shut
        if stale:
            return lines
        # a trade setup has just completed: what to do, over the entry price
        if self.announced:
            su, until = self.announced
            if time.time() < until and su.status == "active":
                sell = su.side == SELL
                lines.update(pct="▼ SELL" if sell else "▲ BUY", pct_color=t.down if sell else t.up,
                             chg=self.fmt(su.entry), chg_color=t.fg, alert="setup")
                return lines
            self.announced = None
        # high-impact news for this symbol close: the percent line becomes a red countdown
        if self.cfg.get("news_alerts", True):
            nxt = self.news.next_high(relevant_currencies(self.feed.info))
            if nxt and nxt[1] <= NEWS_WARN_S:
                lines.update(pct=countdown(nxt[1]).upper(), pct_color=t.news, alert="news")
                return lines
        # spike time close: an amber countdown
        nxt = self.spikes.upcoming() if self.cfg.get("spike_alerts", True) else None
        if nxt and -LIVE_S < nxt[1] <= WARN_S:
            lines.update(pct=countdown(nxt[1]).upper(), pct_color=t.spike, alert="spike")
        return lines

    def redraw(self, force=False):
        lines = self.compose()
        bg = self.sample_bg()
        key = (tuple(sorted(lines.items())), bg, self.hover)
        if not force and key == self.last_key:
            return
        self.last_key = key
        img = self.renderer.render(bg, self.theme, self.hover, lines)
        self.photo = ImageTk.PhotoImage(img)
        self.label.config(image=self.photo)

    # change pair ------------------------------------------------------------
    def open_picker(self):
        self.hide_tip()
        if self.picker is not None and self.picker.alive:
            self.picker._focus()
            return
        self.picker = SymbolPicker(self.root, self.scale, self.light,
                                   self.feed.symbol or self.cfg["symbol"],
                                   self.cfg.get("recent_symbols", []), self.change_symbol)
        entries = []
        if self.feed.connected:
            try:
                entries = symbols.load_catalog()
            except Exception:
                entries = []
        self.picker.load(entries)

    def change_symbol(self, name):
        if name == self.feed.symbol or not self.feed.set_symbol(name):
            return
        info = self.feed.info
        cat = symbols.category(info)
        self.cfg["symbol"] = name
        self.cfg["label"] = symbols.display_label(info)
        # Gold reads best with 2 decimals; everything else uses the broker's digits.
        self.cfg["decimals"] = 2 if cat == "Metals" and info.currency_base == "XAU" else None
        self.cfg["badge"] = list(symbols.badge(info, cat))
        recent = [name] + [s for s in self.cfg.get("recent_symbols", []) if s != name]
        self.cfg["recent_symbols"] = recent[:6]
        save_config(self.cfg)
        self.last_bid = self.last_data = None
        self.flash_until = 0.0
        self.spikes.reset()
        self.setups.reset()
        self.announced = None
        self.chart.reset_symbol()
        self.tick_now()

    def tick_now(self):
        """Refresh the chip immediately (instead of waiting for the next poll)."""
        data = self.feed.read()
        self.last_data = data
        self.last_bid = data["bid"] if data else None
        self._build_renderer()
        self.place()
        self.redraw(force=True)

    def open_setup(self):
        # Re-run the first-run wizard in a fresh process, then exit this one.
        self.quit()
        release_instance()
        subprocess.Popen(self_command("--setup"), close_fds=True)

    def quit(self):
        mt5.shutdown()
        self.root.destroy()

    # updates ----------------------------------------------------------------
    def chip_rect(self):
        return (self.root.winfo_rootx(), self.root.winfo_rooty(), self.renderer.w, self.height)

    def is_busy(self):
        picker_open = self.picker is not None and self.picker.alive
        return self.menu.is_open or self.chart.visible or picker_open or bool(self.drag)

    def quit_for_update(self):
        self.quit()
        release_instance()             # let the new version start right away

    def run(self):
        self.root.mainloop()
