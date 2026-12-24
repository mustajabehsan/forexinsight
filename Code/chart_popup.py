"""Hover flyout above the taskbar chip: an interactive candle chart.

Interaction (TradingView-style):
  * mouse wheel over the chart     zoom in/out around the pointer (more/fewer candles)
  * drag the chart                 pan back in time (and up/down once auto-scale is off)
  * drag / wheel on the price axis stretch or squeeze candles vertically
  * double-click the price axis    or click AUTO: back to auto-scale
  * double-click the chart         reset zoom to the latest candles
  * Shift + wheel                  pan

The flyout is drawn with Pillow into one image (crisp candles, exact alignment).
Static parts and rounded "pill" shapes are cached so redraws stay fast enough
to animate zoom smoothly.
"""

import ctypes
import ctypes.wintypes as wt
import math
import os
import time
import tkinter as tk
from datetime import datetime, timedelta, timezone

import MetaTrader5 as mt5
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from PIL import Image, ImageDraw, ImageFont, ImageWin

from common import resource_path, save_config
import session_liquidity as SL
import sessions as S
from spikes import WARN_S, countdown

MODES = (("chart", "Chart"), ("sessions", "Sessions"), ("news", "News"), ("setups", "Setups"))
SESS_LABEL, SETUP_LABEL = "Session H/L", "Setups"
OVERLAYS = {"liq_on": "chart_liquidity", "sr_on": "chart_sr", "smc_on": "chart_smc",
            "sess_on": "chart_session_liq"}       # what makes way for a setup on show

TIMEFRAMES = [("1m", mt5.TIMEFRAME_M1, 60), ("5m", mt5.TIMEFRAME_M5, 300),
              ("15m", mt5.TIMEFRAME_M15, 900), ("30m", mt5.TIMEFRAME_M30, 1800),
              ("1H", mt5.TIMEFRAME_H1, 3600), ("4H", mt5.TIMEFRAME_H4, 14400),
              ("1D", mt5.TIMEFRAME_D1, 86400)]
TF_CODE = {name: code for name, code, _ in TIMEFRAMES}
TF_SECONDS = {name: sec for name, _, sec in TIMEFRAMES}

HISTORY = 600            # candles loaded per timeframe
DEEPEST = 45000          # ...and at most, to reach back to a setup (a month of 1m candles)
DEFAULT_BARS = 40        # candles visible when the flyout opens
MIN_BARS, MAX_BARS = 8, 400
RIGHT_MARGIN = 2.0       # empty candle slots right of the live candle
ZOOM_STEP = 0.85         # visible-bar factor per wheel notch
SHOW_DELAY_MS = 300
HIDE_DELAY_MS = 250      # only for crossing the gap from the chip to the flyout
REFRESH_MS = 1000
FRAME_MS = 15
LIQ_PIVOT = 5            # a swing needs this many lower/higher candles on each side
SR_PIVOT = 3             # swings that seed support/resistance zones
SR_MIN_TESTS = 2         # a zone must have held at least this often to be drawn
SR_PER_SIDE = 3          # nearest zones shown above and below the price
FVG_MIN_ATR = 0.25       # a fair value gap must be at least this many ATRs tall
FVG_FILLED = 0.1         # an FVG with less than this share left unfilled counts as filled
DISPLACE_BODY = 0.55     # displacement candle: body is at least this share of its range
OB_LOOKBACK = 5          # candles searched back from the displacement for the OB candle
SWEEP_WINDOW = 5         # liquidity taken this many candles before the move = a sweep
NEAR_LIQ_ATR = 1.0       # a resting pool this close (in ATRs) counts as nearby
SMC_PER_SIDE = 2         # nearest OBs and FVGs shown above and below the price

FONT_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")

DARK = {
    "bg": (32, 32, 32), "border": (58, 58, 58), "fg": (243, 243, 243),
    "dim": (150, 150, 150), "faint": (110, 110, 110), "grid": (42, 42, 42),
    "track": (45, 45, 45), "tab_on": (227, 179, 65), "tab_on_fg": (29, 22, 0),
    "tab_hover": (58, 58, 58), "band": (44, 44, 44), "axis_hover": (40, 40, 40),
    "up": (38, 194, 129), "down": (240, 83, 80), "flat": (150, 150, 150),
    "live_line": (120, 120, 120),
    "cross": (170, 170, 170), "cross_tag": (78, 78, 78), "cross_fg": (255, 255, 255),
    "bsl": (72, 156, 255), "ssl": (255, 150, 64),
    "res": (240, 83, 80), "sup": (38, 166, 154),
    "bull_z": (0, 188, 212), "bear_z": (236, 64, 122),
    "spike": (255, 183, 3), "spike_fg": (40, 28, 0),
    "s_sydney": (149, 117, 205), "s_tokyo": (255, 128, 96), "s_london": (66, 165, 245),
    "s_newyork": (76, 175, 80), "pd": (205, 205, 205),
}
LIGHT = {
    "bg": (249, 249, 249), "border": (220, 220, 220), "fg": (26, 26, 26),
    "dim": (100, 100, 100), "faint": (150, 150, 150), "grid": (236, 236, 236),
    "track": (236, 236, 236), "tab_on": (227, 179, 65), "tab_on_fg": (29, 22, 0),
    "tab_hover": (222, 222, 222), "band": (238, 238, 238), "axis_hover": (240, 240, 240),
    "up": (8, 153, 97), "down": (214, 54, 56), "flat": (120, 120, 120),
    "live_line": (150, 150, 150),
    "cross": (120, 120, 120), "cross_tag": (60, 60, 60), "cross_fg": (255, 255, 255),
    "bsl": (28, 115, 220), "ssl": (214, 108, 20),
    "res": (214, 54, 56), "sup": (0, 137, 123),
    "bull_z": (0, 151, 167), "bear_z": (194, 24, 91),
    "spike": (204, 132, 0), "spike_fg": (255, 255, 255),
    "s_sydney": (126, 87, 194), "s_tokyo": (230, 92, 60), "s_london": (30, 120, 210),
    "s_newyork": (56, 142, 60), "pd": (80, 80, 80),
}


class FastDraw(ImageDraw.ImageDraw):
    """ImageDraw that keeps rendered text: a label drawn again (axis prices,
    times, tags, every frame while panning) is pasted from a cached
    anti-aliased mask instead of going through FreeType again."""

    _cache = {}

    def text(self, xy, text, fill=None, font=None, anchor=None, *args, **kwargs):
        if args or kwargs or font is None or not isinstance(text, str) or "\n" in text:
            return super().text(xy, text, fill, font, anchor, *args, **kwargs)
        key = (text, id(font), anchor)
        hit = self._cache.get(key)
        if hit is None:
            x0, y0, x1, y1 = font.getbbox(text, anchor=anchor)
            mask = Image.new("L", (max(1, x1 - x0), max(1, y1 - y0)), 0)
            ImageDraw.Draw(mask).text((-x0, -y0), text, fill=255, font=font, anchor=anchor)
            if len(self._cache) > 4000:
                self._cache.clear()
            hit = self._cache[key] = (mask, x0, y0)
        mask, x0, y0 = hit
        x, y = int(xy[0]), int(xy[1])
        self._image.paste(fill, (x + x0, y + y0, x + x0 + mask.width, y + y0 + mask.height), mask)


# A private user32 handle with exact prototypes, so they don't change the
# shared ctypes.windll.user32 the chip's code uses with its own argument types.
_U32 = ctypes.WinDLL("user32")
_U32.GetWindowLongW.argtypes = (wt.HWND, ctypes.c_int)
_U32.GetWindowLongW.restype = ctypes.c_long
_U32.SetWindowLongW.argtypes = (wt.HWND, ctypes.c_int, ctypes.c_long)
_U32.SetWindowPos.argtypes = (wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                              ctypes.c_int, ctypes.c_int, ctypes.c_uint)


def _font(name, size):
    try:
        return ImageFont.truetype(os.path.join(FONT_DIR, name), size)
    except OSError:
        return ImageFont.load_default()


def _rgb_hex(c):
    return "#%02x%02x%02x" % c[:3]


def nice_step(span, ticks):
    raw = span / max(ticks, 1)
    if raw <= 0:
        return 1.0
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


def step_decimals(step):
    dec = 0
    while dec < 6 and abs(step * 10 ** dec - round(step * 10 ** dec)) > 1e-9:
        dec += 1
    return dec


PKT = timezone(timedelta(hours=5), "PKT")   # Pakistan, no DST
PKT_SECONDS = 5 * 3600

# MT5 timestamps are broker server time expressed as epoch seconds, so the
# broker's UTC offset has to be removed before converting to Pakistan time.
# It's learned from live ticks (see ChartPopup.learn_offset); GMT+2 is the
# most common broker setting and serves until then.
_server_offset = 2 * 3600


def _mix(a, b, t):
    """Colour a blended toward b by t (0-1); the plot layer has no alpha."""
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def liquidity_levels(highs, lows, k=LIQ_PIVOT):
    """Resting liquidity at confirmed swing highs (buy-side) and lows (sell-side).

    Returns [(kind, start, level, swept_at)]: kind "bsl" or "ssl", start the
    swing candle, swept_at the first later candle that trades through the level,
    or None while the liquidity is still resting there.
    """
    out = []
    for kind, vals, sign in (("bsl", highs, 1.0), ("ssl", lows, -1.0)):
        v = np.asarray(vals, dtype=float) * sign      # lows become "highs" when negated
        for i in _swings(v, k):
            through = np.flatnonzero(v[i + 1:] > v[i])
            swept = int(i + 1 + through[0]) if len(through) else None
            out.append((kind, int(i), float(v[i] * sign), swept))
    return out


def _swings(v, k):
    """Indices that are the highest of the k candles either side (first of a tie)."""
    n = len(v)
    if n < 2 * k + 1:
        return np.array([], dtype=int)
    around = sliding_window_view(v, 2 * k + 1).max(axis=1)
    left = sliding_window_view(v, k).max(axis=1)
    idx = np.arange(k, n - k)
    return idx[(v[k:n - k] >= around) & (v[k:n - k] > left[:n - 2 * k])]


def sr_zones(highs, lows, closes, k=SR_PIVOT):
    """Support/resistance zones from closed candles.

    Swing highs and lows are grouped into zones about half an average candle
    range tall (wider on higher timeframes). Each zone is then replayed through
    the candles: every separate visit that closes back on the side it came
    from is a test (a rejection); one that closes through is a break.

    Returns [(lo, hi, tests)] where tests lists the candle index of each
    rejection, at the extreme that touched the zone.
    """
    highs, lows, closes = (np.asarray(a, dtype=float) for a in (highs, lows, closes))
    n = len(closes)
    if n < 30:
        return []
    tr = np.maximum(highs[1:], closes[:-1]) - np.minimum(lows[1:], closes[:-1])
    width = float(np.mean(tr[-200:])) * 0.6
    if width <= 0:
        return []
    pts = np.concatenate([highs[_swings(highs, k)], lows[_swings(-lows, k)]])
    pts.sort()

    zones, start = [], 0
    for i in range(1, len(pts) + 1):          # greedy: a zone spans at most one width
        if i == len(pts) or pts[i] - pts[start] > width:
            group = pts[start:i]
            if len(group) >= 2:
                mid = float(group.mean())
                zones.append((min(group[0], mid - width / 2), max(group[-1], mid + width / 2)))
            start = i

    out = []
    for lo, hi in zones:
        mid = (lo + hi) / 2
        inside_ = np.flatnonzero((highs >= lo) & (lows <= hi))
        if len(inside_) == 0:
            continue
        # visits: runs of candles in the zone, merged across gaps of < 3 candles
        cuts = np.flatnonzero(np.diff(inside_) > 3)
        tests = []
        for a, b in zip(np.r_[inside_[0], inside_[cuts + 1]], np.r_[inside_[cuts], inside_[-1]]):
            if a == 0 or b + 1 >= n:
                continue                       # no candle before, or the visit isn't over
            came_above = closes[a - 1] > mid
            left_above = closes[b + 1] > mid
            if came_above != left_above:
                continue                       # closed through: a break, not a test
            seg = slice(a, b + 1)
            tests.append(int(a + (np.argmin(lows[seg]) if came_above else np.argmax(highs[seg]))))
        out.append((float(lo), float(hi), tests))

    # Neighbouring zones in a choppy range would stack into one thick band:
    # keep the most-tested zone and drop any within one zone height of it.
    kept = []
    for z in sorted(out, key=lambda z: -len(z[2])):
        if all(z[1] + width < k_[0] or z[0] - width > k_[1] for k_ in kept):
            kept.append(z)
    return kept


def _atr(highs, lows, closes, n=200):
    """Average true range of the last n candles (0 without enough data)."""
    if len(closes) < 2:
        return 0.0
    tr = np.maximum(highs[1:], closes[:-1]) - np.minimum(lows[1:], closes[:-1])
    return float(np.mean(tr[-n:]))


def smc_zones(opens, highs, lows, closes, k=LIQ_PIVOT):
    """Fair value gaps and order blocks that sit at liquidity (closed candles).

    The ICT sequence: liquidity is taken (or rests nearby), price displaces
    away with a strong candle that leaves a three-candle gap (FVG), and the
    last opposite candle before that move is the order block (OB). The move
    must also close beyond the last swing on its side (a break of structure).

      FVG  bullish when low[i+1] > high[i-1] (bearish mirrored), at least
           FVG_MIN_ATR tall, with a displacement middle candle. The zone is
           the whole gap; later wicks fill part of it (open_lo..open_hi is
           what is still unfilled) and once (nearly) filled it is gone.
      OB   the last down candle (bullish) / up candle (bearish) in the
           OB_LOOKBACK candles before the displacement. A close beyond its
           far side invalidates it.

    Only zones with liquidity confluence are returned:
      "sweep"  the opposite pool (SSL under a bullish zone, BSL over a bearish
               one) was traded through in the SWEEP_WINDOW candles before
               the move started: a stop hunt, then displacement.
      "near"   a resting (untaken) pool lies within NEAR_LIQ_ATR of the zone.

    Returns dicts: kind ("ob"/"fvg"), side ("bull"/"bear"), start (candle
    index), lo, hi (the full gap for an FVG), touched (price came back
    into it), conf ("sweep"/"near"), liq ("bsl"/"ssl"), liq_level.
    """
    o, h, l, c = (np.asarray(a, dtype=float) for a in (opens, highs, lows, closes))
    n = len(c)
    if n < 30:
        return []
    atr = _atr(h, l, c)
    if atr <= 0:
        return []
    liq = liquidity_levels(h, l, k)
    swing_hi, swing_lo = _swings(h, SR_PIVOT), _swings(-l, SR_PIVOT)
    rng = h - l
    body = np.abs(c - o)

    def confluence(side, lo, hi, first):
        want = "ssl" if side == "bull" else "bsl"
        # stop hunt just before the move: strongest
        for kind, s_, level, swept in liq:
            if kind == want and swept is not None and first - SWEEP_WINDOW <= swept <= first + 1:
                return "sweep", kind, level
        # resting pool close by (inducement below/above, or the next target)
        best = None
        for kind, s_, level, swept in liq:
            if swept is not None:
                continue
            dist = max(0.0, level - hi, lo - level)
            if dist <= NEAR_LIQ_ATR * atr and (best is None or dist < best[0]):
                best = (dist, kind, level)
        return ("near", best[1], best[2]) if best else None

    def last_swing(swings, before):
        """Most recent swing confirmed before candle `before` (needs SR_PIVOT after it)."""
        ok = swings[swings + SR_PIVOT < before]
        return int(ok[-1]) if len(ok) else None

    out, seen_ob = [], set()
    for i in range(1, n - 1):
        if rng[i] <= 0 or body[i] < DISPLACE_BODY * rng[i]:
            continue
        if c[i] > o[i] and l[i + 1] > h[i - 1]:
            side, lo, hi = "bull", float(h[i - 1]), float(l[i + 1])
        elif c[i] < o[i] and h[i + 1] < l[i - 1]:
            side, lo, hi = "bear", float(h[i + 1]), float(l[i - 1])
        else:
            continue
        if hi - lo < FVG_MIN_ATR * atr:
            continue
        bull = side == "bull"

        # FVG: the zone is always the full three-candle gap; later wicks only
        # mark how much of it is filled (f_lo..f_hi is the part still open)
        later = slice(i + 2, n)
        if i + 2 < n:
            if bull:
                reach = float(l[later].min())
                filled, touched, top = reach <= lo, reach < hi, min(hi, reach)
                f_lo, f_hi = lo, top
            else:
                reach = float(h[later].max())
                filled, touched = reach >= hi, reach > lo
                f_lo, f_hi = max(lo, reach), hi
        else:
            filled, touched, f_lo, f_hi = False, False, lo, hi
        filled = filled or f_hi - f_lo < FVG_FILLED * (hi - lo)   # a sliver left: filled
        if not filled:
            conf = confluence(side, lo, hi, i - 1)
            if conf:
                out.append(dict(kind="fvg", side=side, start=i - 1, lo=lo, hi=hi,
                                open_lo=f_lo, open_hi=f_hi, touched=touched, conf=conf[0],
                                liq=conf[1], liq_level=conf[2]))

        # OB: last opposite candle before the displacement, if structure broke
        ob = None
        for j in range(i - 1, max(-1, i - 1 - OB_LOOKBACK), -1):
            if (c[j] < o[j]) if bull else (c[j] > o[j]):
                ob = j
                break
        if ob is None or ob in seen_ob:
            continue
        sw = last_swing(swing_hi if bull else swing_lo, ob)
        leg = c[i:min(n, i + 4)]
        if sw is None or not (leg.max() > h[sw] if bull else leg.min() < l[sw]):
            continue
        seen_ob.add(ob)
        o_lo, o_hi = float(l[ob]), float(h[ob])
        after = slice(i + 1, n)
        if bull:
            if i + 1 < n and (c[after] < o_lo).any():
                continue                       # closed through: now a breaker, not an OB
            touched = i + 2 < n and bool((l[i + 2:] <= o_hi).any())
        else:
            if i + 1 < n and (c[after] > o_hi).any():
                continue
            touched = i + 2 < n and bool((h[i + 2:] >= o_lo).any())
        conf = confluence(side, o_lo, o_hi, ob)
        if conf:
            out.append(dict(kind="ob", side=side, start=ob, lo=o_lo, hi=o_hi,
                            touched=touched, conf=conf[0], liq=conf[1], liq_level=conf[2]))
    return out


def pick_smc(zones, price, per_side=SMC_PER_SIDE):
    """The zones worth drawing: per kind, the nearest few above and below the
    price plus the one the price is inside."""
    keep = []
    for kind in ("ob", "fvg"):
        zs = [z for z in zones if z["kind"] == kind]
        above = sorted((z for z in zs if z["lo"] > price), key=lambda z: z["lo"])
        below = sorted((z for z in zs if z["hi"] < price), key=lambda z: -z["hi"])
        keep += above[:per_side] + below[:per_side]
        keep += [z for z in zs if z["lo"] <= price <= z["hi"]][:1]
    return keep


def _fit_text(font, text, width):
    """Text cut with an ellipsis to fit a width."""
    if font.getlength(text) <= width:
        return text
    while text and font.getlength(text + "…") > width:
        text = text[:-1]
    return text + "…"


def server_offset():
    """Broker server time minus UTC, in seconds (learned from live ticks)."""
    return _server_offset


def _bolt(d, x, cy, h, color):
    """Small lightning-bolt glyph, left edge at x, centred on cy, h tall."""
    pts = ((0.62, 0), (0.08, 0.56), (0.42, 0.56), (0.28, 1), (0.86, 0.40), (0.50, 0.40),
           (0.70, 0))
    w = h * 0.7
    d.polygon([(x + px * w, cy - h / 2 + py * h) for px, py in pts], fill=color)


def server_time(ts):
    """Pakistan local time of an MT5 server timestamp."""
    return datetime.fromtimestamp(int(ts) - _server_offset, PKT)


def pk_shift():
    """Seconds to add to a server timestamp to get Pakistan wall-clock seconds."""
    return PKT_SECONDS - _server_offset


def clock(dt):
    """12-hour time like '3:05 PM'."""
    return f"{dt.hour % 12 or 12}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def inside(rect, x, y):
    return rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]


def _overlaps(rect, taken):
    """Whether a tag's rectangle touches one that is already placed."""
    return any(rect[0] < r[2] + 2 and r[0] < rect[2] + 2 and rect[1] < r[3] + 1
               and r[1] < rect[3] + 1 for r in taken)


class View:
    """What part of the history is on screen, for one timeframe."""

    def __init__(self):
        self.count = float(DEFAULT_BARS)      # visible candles (float while animating)
        self.end_off = RIGHT_MARGIN           # right edge, in bars, relative to the live end
        self.target_count = self.count
        self.target_end_off = self.end_off
        self.auto = True                      # auto-fit price scale to visible candles
        self.lo = self.hi = None              # fixed price range when auto is off

    def go_manual(self, rng):
        if self.auto:
            self.auto = False
            self.lo, self.hi = rng


class ChartPopup:
    def __init__(self, root, feed, cfg, scale, light, fmt, get_tick, on_tf_change,
                 on_change_pair, spikes=None, news=None, on_theme=None, setups=None):
        self.root = root
        self.setups = setups              # SetupWatcher: the trade-setup strategies
        self.setup_on = bool(cfg.get("chart_setups", True))
        self.hover_setup = False
        self.focus = None                 # the setup on show: a click gives it the chart
        self._kept = {}                   # ...and how the chart was before
        self.focus_rect = (0, 0, 0, 0)    # its caption; a click closes it
        self.hover_focus = False
        self.on_theme = on_theme          # header sun/moon button: on_theme("day" / "night")
        self._icons = {}
        self.news = news                  # NewsFeed: the week's economic calendar
        mode = cfg.get("popup_view", "chart")
        self.mode = mode if mode in dict(MODES) else "chart"
        self.hover_mode = None
        self.spikes = spikes              # SpikeClock: recurring high-activity minutes
        self.spike_on = bool(cfg.get("chart_spikes", True))
        self.spike_rect = (0, 0, 0, 0)    # footer countdown pill; click toggles the markers
        self.hover_spike = False
        self.on_change_pair = on_change_pair
        self.symbol_rect = (0, 0, 0, 0)       # clickable header title ("XAU/USD ⌄")
        self.hover_symbol = False
        self.feed = feed
        self.cfg = cfg
        self.s = scale
        self.c = LIGHT if light else DARK
        self.fmt = fmt                  # price formatter shared with the chip
        self.get_tick = get_tick        # latest tick dict from the chip loop
        self.on_tf_change = on_tf_change
        self.win = None
        self.show_job = self.hide_job = self.refresh_job = self.anim_job = None
        self.frame_job = None
        self._anim_t = None
        self._dib = None
        self.rates = None
        self.views = {}
        tf = cfg.get("chart_tf", "5m")
        self.tf = tf if tf in TF_CODE else "5m"
        global _server_offset
        if isinstance(cfg.get("server_utc_offset"), int):
            _server_offset = cfg["server_utc_offset"]
        self._last_tick_time = None       # (symbol, tick time) seen by learn_offset
        self._tick_seen = None            # (that key, when it was first seen)
        self._close_checked = None        # frozen tick already judged as a closing tick
        self.liq_on = bool(cfg.get("chart_liquidity", False))
        self.hover_liq = False
        self.sess_on = bool(cfg.get("chart_session_liq", True))   # session highs/lows
        self.hover_sess = False
        self._sess_key = None
        self._sess = []
        self._liq_key = self._liq = None
        self.sr_on = bool(cfg.get("chart_sr", False))
        self.hover_sr = False
        self._sr_key = self._sr = None
        self.smc_on = bool(cfg.get("chart_smc", False))
        self.hover_smc = self.hover_spike = False
        self._smc_key = self._smc = None

        self.hover_tab = None
        self.hover_axis = False
        self.pointer = None             # (x, y) inside the flyout, or None
        self.drag = None
        self._base_key = None
        self._pills = {}
        self._masks = {}

        s = scale
        # "compact" hover flyout, "window" (a normal, movable window) or
        # "full" (that window in full screen). The window stays open until
        # closed instead of hiding when the pointer leaves.
        self.state = "compact"
        self._was_zoomed = True
        self._normal_geom = None
        self._fs_busy = False
        self.hover_win = None
        self.win_rects = []
        self.compact_size = (round(512 * s), round(398 * s))

        self.f_sym = _font("seguisb.ttf", round(13 * s))
        self.f_sub = _font("segoeui.ttf", round(10 * s))
        self.f_price = _font("seguisb.ttf", round(18 * s))
        self.f_chg = _font("seguisb.ttf", round(10 * s))
        self.f_tab = _font("seguisb.ttf", round(10 * s))
        self.f_axis = _font("segoeui.ttf", round(9 * s))
        self.f_tag = _font("seguisb.ttf", round(9 * s))
        self.f_small = _font("seguisb.ttf", round(7.5 * s))
        self.f_cd = _font("segoeui.ttf", round(8.5 * s))
        self.f_ohlc_k = _font("segoeui.ttf", round(9.5 * s))
        self.f_ohlc_v = _font("seguisb.ttf", round(9.5 * s))
        from popup_views import NewsView, SessionsView, SetupsView
        self.panes = {"sessions": SessionsView(self), "news": NewsView(self),
                      "setups": SetupsView(self)}
        self._layout(*self.compact_size)

    @property
    def expanded(self):
        return self.state != "compact"

    @property
    def light(self):
        return self.c is LIGHT

    def set_theme(self, light):
        """Switch Day/Night live: palette, the open flyout or window, its
        title bar and border. Cached sprites are keyed by colour, so only the
        static background has to be rebuilt."""
        c = LIGHT if light else DARK
        if c is self.c:
            return
        self.c = c
        self._base_key = None
        if self.win is None:
            return
        try:
            self.win.configure(bg=_rgb_hex(c["bg"]))
        except tk.TclError:
            return
        if self.state == "compact":
            self._style_window()
        else:
            self._style_app_window()
        self._redraw()

    def _layout(self, W, H):
        """Place every control for a W x H window. The header and the
        controls keep their size; the chart and the panes take the rest."""
        s = self.s
        self.W, self.H = W, H
        p = self.pad = round(16 * s)
        self.mode_y = round(64 * s)               # Chart / Sessions / News / Setups switcher
        self.tabs_y, self.tab_h = round(98 * s), round(26 * s)
        self.axis_w = round(68 * s)
        self.chart = (p, round(136 * s), W - p - self.axis_w, H - round(72 * s))
        self.axis = (self.chart[2], self.chart[1], W, self.chart[3])
        self.time_y = H - round(64 * s)
        self.sep_y = H - round(42 * s)
        self.footer_y = H - round(21 * s)
        self.auto_rect = (self.chart[2] + round(10 * s), self.time_y - round(2 * s),
                          W - p, self.time_y + round(15 * s))
        self._base_key = None

        # window buttons, top right: the Day/Night switch, then the flyout's
        # full screen + open as a window. As a window Windows' own title bar
        # has minimize/maximize/close, so only full screen; full screen (no
        # title bar) adds close.
        keys = {"compact": ["theme", "full", "max"], "window": ["theme", "full"],
                "full": ["theme", "full", "close"]}[self.state]
        bw, bh, gap = round(28 * s), round(24 * s), round(2 * s)
        x1, y0 = W - p + round(6 * s), round(10 * s)
        self.win_rects = []
        for key in reversed(keys):
            self.win_rects.insert(0, (key, (x1 - bw, y0, x1, y0 + bh)))
            x1 -= bw + gap
        self.price_x = x1 - round(8 * s)          # header price sits left of the buttons

        seg_w, gap = round(36 * s), round(2 * s)
        self.tab_rects = []
        for i, (name, _, _) in enumerate(TIMEFRAMES):
            x0 = p + gap + i * seg_w
            self.tab_rects.append((name, (x0, self.tabs_y + gap, x0 + seg_w,
                                          self.tabs_y + self.tab_h - gap)))
        self.tab_track = (p, self.tabs_y, p + len(TIMEFRAMES) * seg_w + gap * 2,
                          self.tabs_y + self.tab_h)
        # overlay toggles, laid out right to left and sized to their labels
        x1 = self.W - p
        rects = []
        for text in ("Liquidity", "OB · FVG", "S/R"):
            w = round(32 * s + self.f_tab.getlength(text))
            rects.append((x1 - w, self.tabs_y, x1, self.tabs_y + self.tab_h))
            x1 -= w + round(6 * s)
        self.liq_rect, self.smc_rect, self.sr_rect = rects
        # session highs/lows toggle: right end of the view-switcher row
        w = round(32 * s + self.f_tab.getlength(SESS_LABEL))
        self.sess_rect = (W - p - w, self.mode_y, W - p, self.mode_y + self.tab_h)
        # trade setups toggle, left of it (shown while a strategy is on)
        x1 = self.sess_rect[0] - round(6 * s)
        w = round(32 * s + self.f_tab.getlength(SETUP_LABEL))
        self.setup_rect = (x1 - w, self.mode_y, x1, self.mode_y + self.tab_h)
        # view switcher, sized to its labels
        gap, x = round(2 * s), p + round(2 * s)
        self.mode_rects = []
        for key, label in MODES:
            w = round(self.f_tab.getlength(label) + 24 * s)
            self.mode_rects.append((key, (x, self.mode_y + gap, x + w,
                                          self.mode_y + self.tab_h - gap)))
            x += w
        self.mode_track = (p, self.mode_y, x + gap, self.mode_y + self.tab_h)

    def offset(self):
        """Broker server time minus UTC, in seconds."""
        return _server_offset

    def set_mode(self, mode):
        if mode == self.mode:
            return
        self.mode = mode
        self.cfg["popup_view"] = mode
        save_config(self.cfg)
        self.drag = None
        if mode in self.panes:
            self.panes[mode].entered()
        if self.win is not None and self.label.cget("cursor"):
            self.label.config(cursor="")
        self._redraw()

    @property
    def view(self):
        if self.tf not in self.views:
            v = self.views[self.tf] = View()
            v.count = v.target_count = min(self.default_bars(), MAX_BARS)
        return self.views[self.tf]

    # visibility -------------------------------------------------------------
    @property
    def visible(self):
        return self.win is not None

    def request_show(self, anchor):
        """anchor: (x, y, w, h) of the chip on screen."""
        self.cancel_hide()
        self.anchor = anchor
        if self.win is None and self.show_job is None:
            self.show_job = self.root.after(SHOW_DELAY_MS, self._show)

    def request_hide(self):
        if self.show_job:
            self.root.after_cancel(self.show_job)
            self.show_job = None
        if (self.win is not None and self.hide_job is None and self.drag is None
                and not self.expanded):
            self.hide_job = self.root.after(HIDE_DELAY_MS, self.hide)

    def cancel_hide(self):
        if self.hide_job:
            self.root.after_cancel(self.hide_job)
            self.hide_job = None

    def hide(self):
        self.close_setup()
        for job in (self.show_job, self.hide_job, self.refresh_job, self.anim_job,
                    self.frame_job):
            if job:
                self.root.after_cancel(job)
        self.show_job = self.hide_job = self.refresh_job = self.anim_job = None
        self.frame_job = None
        if self.win is not None:
            self._remember_window()
            self.win.destroy()
            self.win = None
        self._dib = None
        self.pointer = self.drag = self.hover_tab = self.hover_mode = self.hover_win = None
        self.hover_axis = self.hover_symbol = self.hover_liq = self.hover_sr = False
        self.hover_sess = self.hover_setup = False
        self.hover_smc = self.hover_spike = self.hover_focus = False
        if self.expanded:                 # next hover opens the normal flyout again
            self._resize_views(self.compact_size[0])
            self.state = "compact"
            self._layout(*self.compact_size)

    # window size --------------------------------------------------------------
    def _monitor(self, hwnd=None):
        """(monitor rect, work-area rect) of the screen the chip is on, or of
        the screen a window is on."""
        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT),
                        ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]

        user32 = ctypes.windll.user32
        ax, ay, aw, ah = self.anchor
        user32.MonitorFromPoint.restype = wt.HMONITOR
        user32.MonitorFromPoint.argtypes = (wt.POINT, wt.DWORD)
        if hwnd is not None:
            user32.MonitorFromWindow.restype = wt.HMONITOR
            user32.MonitorFromWindow.argtypes = (wt.HWND, wt.DWORD)
            hmon = user32.MonitorFromWindow(hwnd, 2)                            # NEAREST
        else:
            hmon = user32.MonitorFromPoint(wt.POINT(ax + aw // 2, ay + ah // 2), 2)
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if hmon and user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            m, w = mi.rcMonitor, mi.rcWork
            return (m.left, m.top, m.right, m.bottom), (w.left, w.top, w.right, w.bottom)
        sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        return (0, 0, sw, sh), (0, 0, sw, sh)

    def _resize_views(self, new_w):
        """Keep candles the same width when the chart gets wider or narrower:
        show proportionally more (or fewer) of them."""
        old_cw = self.chart[2] - self.chart[0]
        new_cw = new_w - self.pad - self.axis_w - self.pad
        if old_cw <= 0 or new_cw <= 0:
            return
        f = new_cw / old_cw
        for v in (*self.views.values(), *self._kept.get("views", {}).values()):
            v.count = min(max(v.count * f, MIN_BARS), MAX_BARS)
            v.target_count = min(max(v.target_count * f, MIN_BARS), MAX_BARS)

    def default_bars(self):
        cw0 = self.compact_size[0] - self.pad * 2 - self.axis_w
        return DEFAULT_BARS * (self.chart[2] - self.chart[0]) / cw0

    # The flyout ("compact") is a borderless popup tied to the chip. "window"
    # turns it into an ordinary Windows window: title bar, taskbar button,
    # minimize / maximize / close, resizable, Aero Snap, and it can be dragged
    # to another monitor. "full" is that window in full screen (F11).
    def set_state(self, state):
        if self.win is None or state == self.state:
            return
        if state == "compact":
            self.hide()
        elif state == "window":
            if self.state == "full":
                self._set_fullscreen(False)
            else:
                self._open_window()
        elif state == "full":
            if self.state == "compact":
                self._open_window()
            self._set_fullscreen(True)

    def toggle_max(self):
        """Flyout's maximize button: open the chart as a window."""
        if self.state == "compact":
            self.set_state("window")

    def toggle_full(self):
        self.set_state("window" if self.state == "full" else "full")

    def _on_escape(self, _e=None):
        if self.focus is not None:
            self.close_setup()
        elif self.state == "full":
            self.set_state("window")

    def _toggle_zoom(self):
        """Double-click on the header, like on a title bar."""
        if self.state == "window":
            self.win.state("normal" if self.win.state() == "zoomed" else "zoomed")
        elif self.state == "compact":
            self.set_state("window")

    # building the windows -----------------------------------------------------
    def _new_surface(self, win):
        """The drawing surface plus all mouse/keyboard bindings."""
        # A plain surface: frames are copied onto it with GDI (see _blit),
        # not through a Tk photo image, which costs ~25 ms per full-screen frame.
        # bg="": Tk never paints this frame. With a colour it repaints it on
        # every cursor change (move, click), wiping the chart for a moment.
        self.label = tk.Frame(win, bd=0, highlightthickness=0, width=self.W,
                              height=self.H, bg="")
        self.label.pack(fill="both", expand=True)
        self._dib = None
        lb = self.label.bind
        # Tk repaints the frame's background at idle after an expose; put
        # the chart back on top of it right after.
        lb("<Expose>", lambda e: self.win is not None and self.root.after_idle(self._blit))
        lb("<Enter>", lambda e: self.cancel_hide())
        lb("<Leave>", self._on_leave)
        lb("<Motion>", self._on_motion)
        lb("<ButtonPress-1>", self._on_press)
        lb("<B1-Motion>", self._on_drag)
        lb("<ButtonRelease-1>", self._on_release)
        lb("<Double-Button-1>", self._on_double)
        lb("<MouseWheel>", self._on_wheel)
        lb("<Shift-MouseWheel>", self._on_shift_wheel)
        win.bind("<F11>", lambda e: self.toggle_full())
        win.bind("<Escape>", self._on_escape)

    def _show(self):
        self.show_job = None
        self.state = "compact"
        self.win = tk.Toplevel(self.root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.configure(bg=_rgb_hex(self.c["bg"]))
        self._new_surface(self.win)
        self._place()
        self._style_window()
        self._refresh()

    def _open_window(self):
        """Replace the flyout with a normal window, on the chip's monitor the
        first time and where it was left after that."""
        for job in (self.hide_job, self.anim_job, self.frame_job):
            if job:
                self.root.after_cancel(job)
        self.hide_job = self.anim_job = self.frame_job = None
        old = self.win
        self.drag = None
        self.state = "window"
        self._layout(self.W, self.H)              # window buttons for this state
        win = self.win = tk.Toplevel(self.root)
        win.withdraw()
        win.title(self._title())
        try:
            win.iconbitmap(resource_path("icon.ico"))
        except tk.TclError:
            pass
        win.configure(bg=_rgb_hex(self.c["bg"]))
        win.minsize(*self.compact_size)
        win.protocol("WM_DELETE_WINDOW", self.hide)
        self._new_surface(win)
        win.bind("<Configure>", self._on_move)
        self.label.bind("<Configure>", self._on_resize)
        win.bind("<FocusIn>", lambda e: self._redraw())
        if old is not None:
            old.destroy()

        saved = self.cfg.get("chart_window") or {}
        geom = saved.get("geom")
        if not (isinstance(geom, str) and self._geometry_visible(geom)):
            _, work = self._monitor()
            w = round((work[2] - work[0]) * 0.8)
            h = round((work[3] - work[1]) * 0.8)
            geom = f"{w}x{h}+{work[0] + (work[2] - work[0] - w) // 2}+" \
                   f"{work[1] + (work[3] - work[1] - h) // 2}"
        self._normal_geom = geom
        win.geometry(geom)
        win.attributes("-alpha", 0.0)             # style the title bar before it is seen
        win.deiconify()
        win.update_idletasks()
        self._style_app_window()
        if saved.get("zoomed", True):
            win.state("zoomed")
        win.attributes("-alpha", 1.0)
        win.lift()
        win.focus_force()
        self._redraw()

    def open_window(self, anchor):
        """Open the chart as a window, or bring the open one to the front."""
        self.anchor = anchor
        if self.win is None:
            if self.show_job:
                self.root.after_cancel(self.show_job)
                self.show_job = None
            self._open_window()
            self._refresh()
        elif self.state == "compact":
            self.set_state("window")
        else:
            if self.win.state() == "iconic":
                self.win.deiconify()
            self.win.lift()
            self.win.focus_force()

    def _set_fullscreen(self, on):
        """Full screen on the monitor the window is on (Tk's own -fullscreen
        always uses the primary monitor): drop the frame and cover the
        monitor, the way browsers do; the taskbar button stays."""
        if self.win is None:
            return
        user32 = _U32                              # own prototypes; see _U32
        hwnd = self._hwnd()
        FRAME = 0x00C00000 | 0x00040000            # WS_CAPTION | WS_THICKFRAME
        SWP = 0x0020 | 0x0004 | 0x0040             # FRAMECHANGED | NOZORDER | SHOWWINDOW
        self._fs_busy = True
        try:
            if on:
                self._was_zoomed = self.win.state() == "zoomed"
                if self._was_zoomed:
                    self.win.state("normal")
                    self.win.update_idletasks()
                mon = self._monitor(hwnd)[0]
                self._fs_style = user32.GetWindowLongW(hwnd, -16)
                user32.SetWindowLongW(hwnd, -16, self._fs_style & ~FRAME)
                user32.SetWindowPos(hwnd, None, mon[0], mon[1], mon[2] - mon[0],
                                    mon[3] - mon[1], SWP)
                self.state = "full"
            else:
                user32.SetWindowLongW(hwnd, -16, getattr(self, "_fs_style", 0) or
                                      (user32.GetWindowLongW(hwnd, -16) | FRAME))
                self.state = "window"
                user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, SWP | 0x0001 | 0x0002)
                self.win.geometry(self._normal_geom)   # back where it was, then
                self.win.update_idletasks()            # re-maximize from there
                if self._was_zoomed:
                    self.win.state("zoomed")
            self.win.update_idletasks()
        finally:
            self._fs_busy = False
        self._layout(self.W, self.H)
        self.win.focus_force()
        self._redraw()

    def _title(self):
        return f"{self.cfg.get('label') or 'Chart'} · Forex Insight"

    def _geometry_visible(self, geom):
        """Whether a saved 'WxH+X+Y' still lands on a connected monitor."""
        try:
            size, x, y = geom.replace("+", " ").replace("-", " -").split()[:3]
            w, h = (int(v) for v in size.split("x"))
            x, y = int(x), int(y)
        except ValueError:
            return False
        user32 = ctypes.windll.user32
        user32.MonitorFromPoint.restype = wt.HMONITOR
        user32.MonitorFromPoint.argtypes = (wt.POINT, wt.DWORD)
        return bool(user32.MonitorFromPoint(wt.POINT(x + w // 2, y + 20), 0))  # NULL if none

    def _remember_window(self):
        if self.state == "compact" or self.win is None:
            return
        try:
            zoomed = self.win.state() == "zoomed" or (self.state == "full" and self._was_zoomed)
        except tk.TclError:
            return
        self.cfg["chart_window"] = {"geom": self._normal_geom, "zoomed": bool(zoomed)}
        save_config(self.cfg)

    def _on_move(self, e):
        """Remember where the window sits while it is a normal (restored) window."""
        if e.widget is not self.win or self.state != "window" or self._fs_busy:
            return
        st = self.win.state()
        if st == "normal":
            self._normal_geom = self.win.geometry()
        if st != "iconic":
            self._was_zoomed = st == "zoomed"

    def _on_resize(self, e):
        """The drawing surface changed size: lay the chart out again."""
        w, h = e.width, e.height
        if self.state == "compact" or w < 200 or h < 200 or (w, h) == (self.W, self.H):
            return
        self._resize_views(w)
        self._layout(w, h)
        if self.rates is not None:
            for v in self.views.values():
                self._clamp(v)
                self._clamp(v, target=True)
        self._redraw()

    def _place(self):
        """The flyout: centred over the chip, just above it."""
        ax, ay, aw, _ = self.anchor
        _, work = self._monitor()
        x = min(max(work[0], ax + aw // 2 - self.W // 2),
                work[2] - self.W - round(8 * self.s))
        y = ay - self.H - round(10 * self.s)
        self.label.config(width=self.W, height=self.H)
        self.win.geometry(f"{self.W}x{self.H}+{x}+{y}")
        self.win.update_idletasks()

    def _hwnd(self):
        user32 = ctypes.windll.user32
        user32.GetParent.restype = wt.HWND
        user32.GetParent.argtypes = (wt.HWND,)
        return wt.HWND(user32.GetParent(self.win.winfo_id()) or self.win.winfo_id())

    def _style_app_window(self):
        """Title bar in the chart's colours (dark mode on Windows 10/11, the
        exact background colour on Windows 11)."""
        hwnd = self.hwnd = self._hwnd()
        try:
            dwm = ctypes.windll.dwmapi
            dark = ctypes.c_int(0 if self.c is LIGHT else 1)
            dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), 4)   # immersive dark mode
            for attr, (r, g, b) in ((35, self.c["bg"]), (36, self.c["fg"]), (34, self.c["border"])):
                col = ctypes.c_uint(r | (g << 8) | (b << 16))
                dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(col), 4)
            # repaint the title bar now (a live theme switch), not at the next activation
            _U32.SetWindowPos(hwnd, None, 0, 0, 0, 0,
                              0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)  # FRAMECHANGED
        except Exception:
            pass

    def _style_window(self):
        """The flyout: tool window (no taskbar button) that never takes focus,
        with Windows 11 rounded corners and a subtle border."""
        user32 = ctypes.windll.user32
        hwnd = self.hwnd = self._hwnd()
        user32.GetWindowLongW.argtypes = (wt.HWND, ctypes.c_int)
        user32.SetWindowLongW.argtypes = (wt.HWND, ctypes.c_int, ctypes.c_long)
        ex = user32.GetWindowLongW(hwnd, -20)
        user32.SetWindowLongW(hwnd, -20, ((ex | 0x80) & ~0x40000) | 0x08000000)
        try:
            dwm = ctypes.windll.dwmapi
            pref = ctypes.c_int(2)                                    # DWMWCP_ROUND
            dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), 4)
            r, g, b = self.c["border"]
            color = ctypes.c_uint(r | (g << 8) | (b << 16))
            dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(color), 4)
        except Exception:
            pass

    # data -------------------------------------------------------------------
    def _refresh(self):
        self.refresh_job = None
        if self.win is None:
            return
        if self.expanded:
            try:
                iconic = self.win.state() == "iconic"
                if self.win.title() != self._title():
                    self.win.title(self._title())
            except tk.TclError:
                return
            if iconic:                    # minimized: nothing to draw
                self.refresh_job = self.root.after(REFRESH_MS, self._refresh)
                return
        self.learn_offset()
        if self.focus is not None:        # the watcher may have started over: its newest copy
            self.focus = next((su for su in self.setups.recent() if su.key == self.focus.key), self.focus)
        if self.mode == "chart":
            self._load()
        if self.news:
            self.news.maybe_refresh()
        self._redraw()
        # land just after each whole second so the candle countdown ticks evenly
        delay = REFRESH_MS - int(time.time() * 1000) % 1000 + 20
        self.refresh_job = self.root.after(delay, self._refresh)

    def learn_offset(self):
        """Measure the broker's UTC offset (server time minus UTC).

        Market open: from a tick that has just arrived (its time changed since
        the last call, for the same symbol, and it sits within 90 s of a
        half-hour offset), whose server time minus the real clock is the
        offset. A frozen tick is never used: its age grows all weekend and
        would pass a "near a half hour" test by chance every 30 minutes.

        Weekend: the last tick was printed just before the weekly close
        (Friday 17:00 New York), so its server time minus that close, rounded
        to the half hour, is the offset; it repairs a wrong saved value.
        """
        global _server_offset
        tick = self.get_tick()
        t = tick and tick.get("time")
        if not t:
            return
        key = (self.feed.symbol, t)
        prev, self._last_tick_time = self._last_tick_time, key
        now = time.time()
        if self._tick_seen is None or self._tick_seen[0] != key:
            self._tick_seen = (key, now)              # when we first saw this tick
        arrived = prev is not None and prev[0] == key[0] and prev[1] != t
        if arrived:                                   # a live tick (any day: crypto too)
            raw = t - now
            offset = round(raw / 1800) * 1800
            if abs(raw - offset) >= 90:
                return
        elif (not S.market_open(now) and now - self._tick_seen[1] >= 60
              and self._close_checked != key):
            # frozen for a minute over the weekend: judge it once as a closing tick
            self._close_checked = key
            raw = t - S.last_close(now)
            offset = round(raw / 1800) * 1800
            if not -15 * 60 <= raw - offset <= 2 * 60:   # printed in the last minutes
                return
        else:
            return
        if abs(offset) <= 14 * 3600 and offset != _server_offset:
            _server_offset = offset
            self.cfg["server_utc_offset"] = offset
            save_config(self.cfg)

    def _depth(self, tf):
        """How many candles to load: enough to reach back to a setup on show."""
        if self.focus is None:
            return HISTORY
        age = time.time() + _server_offset - self.focus.start
        return min(max(HISTORY, int(age / TF_SECONDS[tf]) + 200), DEEPEST)

    def _load(self):
        old = self.rates
        new = None
        if self.feed.connected and self.feed.symbol:
            try:
                r = mt5.copy_rates_from_pos(self.feed.symbol, TF_CODE[self.tf], 0,
                                            self._depth(self.tf))
                if r is not None and len(r):
                    new = r
            except Exception:
                new = None
        # When a new candle opens while the user is looking at the past, keep
        # the same candles on screen instead of letting them slide left.
        if old is not None and new is not None and len(old) and len(new):
            added = int((int(new["time"][-1]) - int(old["time"][-1])) // TF_SECONDS[self.tf])
            v = self.view
            if 0 < added < HISTORY and v.end_off < -0.5:
                v.end_off -= added
                v.target_end_off -= added
                self._clamp(v)
        self.rates = new

    def reset_symbol(self):
        """The chip switched to another symbol: drop candles and per-view state."""
        self.close_setup()
        self.rates = None
        self.views = {}
        self._sess_key, self._sess = None, []
        if self.win is not None:
            if self.refresh_job:
                self.root.after_cancel(self.refresh_job)
            self._refresh()

    def set_tf(self, tf):
        if tf == self.tf or self.mode != "chart":
            return
        self.tf = tf
        self.rates = None
        if self.focus is None:
            self.on_tf_change(tf)
        else:                             # the same setup, on this timeframe
            self._load()
            self._frame_setup()
        if self.refresh_job:
            self.root.after_cancel(self.refresh_job)
        self._refresh()

    # view math --------------------------------------------------------------
    def _n(self):
        return len(self.rates) if self.rates is not None else 0

    def _clamp(self, v, target=False):
        n = max(self._n(), MIN_BARS)
        count = v.target_count if target else v.count
        count = min(max(count, MIN_BARS), min(MAX_BARS, n + RIGHT_MARGIN))
        lo_off = count * 0.7 - n                 # can't scroll far past the oldest candle
        hi_off = count * 0.6                     # nor far into the empty future
        end_off = v.target_end_off if target else v.end_off
        end_off = min(max(end_off, lo_off), hi_off)
        if target:
            v.target_count, v.target_end_off = count, end_off
        else:
            v.count, v.end_off = count, end_off

    def _window(self):
        """(start, end) of the visible range in candle-index units."""
        v = self.view
        end = self._n() + v.end_off
        return end - v.count, end

    def _countdown(self):
        """Time left in the live candle, like '04:37' or '2:15:09'; None when closed."""
        sec = TF_SECONDS[self.tf]
        now = time.time() + _server_offset          # broker server clock
        left = int(self.rates["time"][-1]) + sec - now
        if not 0 < left <= sec:                     # market closed / no fresh candle
            return None
        h, rem = divmod(math.ceil(left), 3600)
        m, s = divmod(rem, 60)
        return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"

    def _bar_at(self, x):
        cx0, _, cx1, _ = self.chart
        start, end = self._window()
        pos = start + (x - cx0) / (cx1 - cx0) * (end - start)
        i = math.floor(pos)
        return i if 0 <= i < self._n() else None

    def _price_range(self):
        """(lo, hi) of the price scale, or None without data."""
        rates = self.rates
        if rates is None:
            return None
        v = self.view
        if not v.auto:
            return v.lo, v.hi
        n = len(rates)
        start, end = self._window()
        i0, i1 = max(0, math.floor(start)), min(n, math.ceil(end))
        if i1 <= i0:
            i0, i1 = max(0, n - 1), n
        lo = float(rates["low"][i0:i1].min())
        hi = float(rates["high"][i0:i1].max())
        tick = self.get_tick()
        if tick and i1 == n:
            lo, hi = min(lo, tick["bid"]), max(hi, tick["bid"])
            if self._setups_shown():         # keep an open trade's stop and target in view
                for su in self.setups.active():
                    lo, hi = min(lo, su.stop, su.target), max(hi, su.stop, su.target)
                for _, (kind, p0, p1, *_) in self.setups.forming():
                    if kind == "entry":      # ...and an entry that price should come back to
                        lo, hi = min(lo, p0), max(hi, p1)
        if self.focus is not None and self._reaches_setup():     # its trade, and into its level
            su = self.focus
            z0, z1, room = su.level[0], su.level[1], 0.3 * abs(su.target - su.stop)
            edge = min(z0 + room, z1) if su.side > 0 else max(z1 - room, z0)
            ends = [su.stop, su.target, edge]
            if su.ahead:                     # ...and into the level that limits its target
                ends.append(su.ahead_at - 0.12 * abs(su.target - su.stop) * su.side)
            lo, hi = min(lo, *ends), max(hi, *ends)
        span = hi - lo or max(abs(hi) * 0.0005, 0.01)
        mid, half = (hi + lo) / 2, span / 2 * 1.12
        top = span * 26 * self.s / (self.chart[3] - self.chart[1]) if self.focus is not None else 0
        return mid - half, mid + half + top               # its caption stands above the candles

    def _scale_range(self, factor):
        """Stretch (factor < 1) or squeeze (factor > 1) the fixed price range."""
        v = self.view
        mid, half = (v.lo + v.hi) / 2, (v.hi - v.lo) / 2 * factor
        half = max(half, 0.005)
        v.lo, v.hi = mid - half, mid + half

    # animation --------------------------------------------------------------
    def _animate(self):
        self.anim_job = None
        v = self.view
        done = True
        # ease by elapsed time, not per frame: the glide takes the same time
        # whether a frame takes 5 ms (small flyout) or 30 ms (full screen)
        now = time.perf_counter()
        dt = min(now - (self._anim_t or now - FRAME_MS / 1000), 0.1)
        self._anim_t = now
        k = 1 - (1 - 0.32) ** (dt * 1000 / FRAME_MS)
        for cur, tgt in (("count", "target_count"), ("end_off", "target_end_off")):
            a, b = getattr(v, cur), getattr(v, tgt)
            if abs(b - a) > 0.01:
                setattr(v, cur, a + (b - a) * k)
                done = False
            else:
                setattr(v, cur, b)
        self._redraw()
        if not done and self.win is not None:
            self.anim_job = self.root.after(FRAME_MS, self._animate)
        else:
            self._anim_t = None

    def _start_anim(self):
        if self.anim_job is None:
            self._anim_t = None
            self.anim_job = self.root.after(0, self._animate)

    def zoom(self, steps, x):
        v = self.view
        cx0, _, cx1, _ = self.chart
        f = min(max((x - cx0) / (cx1 - cx0), 0.0), 1.0)
        n = self._n()
        start = n + v.target_end_off - v.target_count
        anchor = start + f * v.target_count          # candle under the pointer stays put
        v.target_count = v.target_count * (ZOOM_STEP ** steps)
        self._clamp(v, target=True)
        new_start = anchor - f * v.target_count
        v.target_end_off = new_start + v.target_count - n
        self._clamp(v, target=True)
        self._start_anim()

    def reset_zoom(self):
        if self.focus is not None:
            self._frame_setup()
            self._redraw()
            return
        v = self.view
        v.target_count, v.target_end_off = min(self.default_bars(), MAX_BARS), RIGHT_MARGIN
        self._clamp(v, target=True)
        self._start_anim()

    def _flip(self, attr):
        """Switch an overlay; while a setup is on show, only until it is closed."""
        on = not getattr(self, attr)
        setattr(self, attr, on)
        if self.focus is None:
            self.cfg[OVERLAYS[attr]] = on
            save_config(self.cfg)
        self._redraw()

    def toggle_session_liq(self):
        self._flip("sess_on")

    def _session_levels(self, last_px):
        """Last sessions' and previous day's highs/lows (session_liquidity),
        recomputed every 20 s; the live price marks fresh sweeps in between."""
        feed = self.feed
        if not (feed.connected and feed.symbol):
            return []
        key = (feed.symbol, _server_offset, int(time.time() // 20))
        if key != self._sess_key:
            self._sess_key = key
            try:
                m5 = mt5.copy_rates_from_pos(feed.symbol, mt5.TIMEFRAME_M5, 0, SL.M5_BARS)
                d1 = mt5.copy_rates_from_pos(feed.symbol, mt5.TIMEFRAME_D1, 0, 3)
                self._sess = SL.compute(m5, d1, _server_offset)
            except Exception:
                self._sess = []
        return SL.with_live(self._sess, last_px)

    def toggle_liquidity(self):
        self._flip("liq_on")

    def toggle_sr(self):
        self._flip("sr_on")

    def toggle_spikes(self):
        self.spike_on = not self.spike_on
        self.cfg["chart_spikes"] = self.spike_on
        save_config(self.cfg)
        self._redraw()

    def toggle_setups(self):
        if self.focus is not None:           # from one setup back to all of them
            self.close_setup()
            return
        self.setup_on = not self.setup_on
        self.cfg["chart_setups"] = self.setup_on
        save_config(self.cfg)
        self._redraw()

    def _setups_shown(self):
        """Whether this timeframe's chart draws trade setups."""
        return bool(self.focus or
                    self.setup_on and self.setups and TF_SECONDS[self.tf] <= 3600)

    def show_setup(self, su):
        """Give the chart to one setup: on the timeframe it was read on, with the
        whole of it in view and every step labelled. The other overlays are off
        meanwhile; close_setup() puts everything back."""
        if self.focus is None:
            self._kept = {k: getattr(self, k) for k in ("tf", "views", *OVERLAYS)}
            for k in OVERLAYS:
                setattr(self, k, False)
        self.focus, self.views, self.rates = su, {}, None
        self.set_mode("chart")
        tfs = list(TF_CODE)
        self.tf = next((tf for tf in tfs[tfs.index(su.tf):] if self._depth(tf) < DEEPEST), "1D")
        self._load()
        self._frame_setup()
        self._redraw()

    def close_setup(self):
        """Back to the chart as it was before show_setup()."""
        if self.focus is None:
            return
        self.focus = None
        if self._kept["tf"] != self.tf:
            self.rates = None
        for k, value in self._kept.items():
            setattr(self, k, value)
        self._kept, self.hover_focus = {}, False
        if self.win is not None:
            self._load()
            self._redraw()

    def _reaches_setup(self):
        """Whether the candles loaded go back to the setup on show."""
        return self.rates is not None and int(self.rates["time"][0]) <= self.focus.start

    def _frame_setup(self):
        """Put the setup on show in view, from where its level turned price to
        the end of the trade, or as much of that as stays readable."""
        if not self._reaches_setup():
            return
        su, t = self.focus, self.rates["time"].astype(np.int64)
        n = len(t)
        a, e = (int(k) - 1 for k in np.searchsorted(t, (su.start, su.time), side="right"))
        b = n if su.closed_t is None else int(np.searchsorted(t, su.closed_t))
        v, usual = self.view, self.default_bars()
        v.auto = True
        if TF_SECONDS[self.tf] > TF_SECONDS[su.tf]:       # a bigger chart: how its level came about
            v.count = min(1.2 * usual, MAX_BARS)
            start = a - 0.75 * v.count
        else:
            v.count = min(max((b - a) * 1.7, 0.7 * usual), 1.6 * usual, MAX_BARS)
            start = max(a - max(0.2 * v.count, (v.count - (b - a)) * 0.45),
                        e - 0.75 * v.count)               # the entry in any case
        v.end_off = min(start + v.count - n, 0.12 * v.count)
        self._clamp(v)
        v.target_count, v.target_end_off = v.count, v.end_off

    def toggle_smc(self):
        self._flip("smc_on")

    def _tail(self):
        """The candles the overlays are worked out from (the last HISTORY ones,
        also when a setup needs more) and the index of the first of them."""
        a = max(0, len(self.rates) - HISTORY)
        return self.rates[a:], a

    def _smc_zones(self):
        """smc_zones() for this timeframe's closed candles; cached per new candle."""
        r, a = self._tail()
        key = (self.tf, a, len(r), int(r["time"][-1]))
        if key != self._smc_key:
            self._smc_key = key
            self._smc = smc_zones(r["open"][:-1], r["high"][:-1], r["low"][:-1],
                                  r["close"][:-1])
            for z in self._smc:
                z["start"] += a
        return self._smc

    def _sr_zones(self):
        """sr_zones() for this timeframe's closed candles; cached per new candle."""
        r, a = self._tail()
        key = (self.tf, a, len(r), int(r["time"][-1]))
        if key != self._sr_key:
            self._sr_key = key
            self._sr = [(lo, hi, [i + a for i in tests]) for lo, hi, tests in
                        sr_zones(r["high"][:-1], r["low"][:-1], r["close"][:-1])]
        return self._sr

    def _liquidity(self, last_px):
        """liquidity_levels() for the loaded candles, with the live candle
        stretched to the current tick; cached until a candle changes."""
        r, a = self._tail()
        highs, lows = r["high"].astype(float), r["low"].astype(float)
        highs[-1], lows[-1] = max(highs[-1], last_px), min(lows[-1], last_px)
        key = (self.tf, a, len(r), int(r["time"][-1]), highs[-1], lows[-1])
        if key != self._liq_key:
            self._liq_key = key
            self._liq = [(kind, i + a, level, swept if swept is None else swept + a)
                         for kind, i, level, swept in liquidity_levels(highs, lows)]
        return self._liq

    def reset_scale(self):
        self.view.auto = True
        self._redraw()

    # interaction ------------------------------------------------------------
    def _on_leave(self, _e):
        if self.drag is not None:
            return                      # still dragging; Tk keeps sending us motion
        self.pointer, self.hover_tab, self.hover_mode, self.hover_win = None, None, None, None
        self.hover_axis = self.hover_symbol = self.hover_liq = self.hover_sr = False
        self.hover_sess = self.hover_setup = False
        self.hover_smc = self.hover_spike = self.hover_focus = False
        if not self.expanded and self._pointer_outside():
            self.hide()                 # left the flyout itself: close at once
            return
        self._redraw()
        self.request_hide()

    def _pointer_outside(self):
        """Whether the mouse is really off the flyout (Tk also sends Leave
        when a click grabs the pointer)."""
        try:
            x, y = self.win.winfo_pointerxy()
            wx, wy = self.win.winfo_rootx(), self.win.winfo_rooty()
        except tk.TclError:
            return True
        return not (wx <= x < wx + self.W and wy <= y < wy + self.H)

    def _on_motion(self, e):
        self.cancel_hide()
        self.pointer = (e.x, e.y)
        self.hover_mode = next((k for k, r in self.mode_rects if inside(r, e.x, e.y)), None)
        self.hover_win = next((k for k, r in self.win_rects if inside(r, e.x, e.y)), None)
        if self.mode != "chart":
            self.hover_symbol = inside(self.symbol_rect, e.x, e.y)
            self.hover_spike = inside(self.spike_rect, e.x, e.y)
            cursor = ("hand2" if self.hover_mode or self.hover_symbol or self.hover_spike
                      or self.hover_win
                      else self.panes[self.mode].cursor(e.x, e.y))
            if self.label.cget("cursor") != cursor:
                self.label.config(cursor=cursor)
            self._redraw()
            return
        self.hover_tab = next((n for n, r in self.tab_rects if inside(r, e.x, e.y)), None)
        self.hover_axis = inside(self.axis, e.x, e.y)
        self.hover_symbol = inside(self.symbol_rect, e.x, e.y)
        self.hover_liq = inside(self.liq_rect, e.x, e.y)
        self.hover_sess = inside(self.sess_rect, e.x, e.y)
        self.hover_setup = self._setup_toggle and inside(self.setup_rect, e.x, e.y)
        self.hover_sr = inside(self.sr_rect, e.x, e.y)
        self.hover_smc = inside(self.smc_rect, e.x, e.y)
        self.hover_spike = inside(self.spike_rect, e.x, e.y)
        self.hover_focus = self.focus is not None and inside(self.focus_rect, e.x, e.y)
        if (self.hover_tab or self.hover_symbol or self.hover_liq or self.hover_sr or self.hover_sess
                or self.hover_smc or self.hover_spike or self.hover_mode or self.hover_win
                or self.hover_setup or self.hover_focus
                or inside(self.auto_rect, e.x, e.y)):
            cursor = "hand2"
        elif self.hover_axis:
            cursor = "sb_v_double_arrow"
        elif inside(self.chart, e.x, e.y):
            cursor = "tcross"
        else:
            cursor = ""
        if self.label.cget("cursor") != cursor:
            self.label.config(cursor=cursor)
        self._redraw()

    def _on_press(self, e):
        for key, r in self.win_rects:
            if inside(r, e.x, e.y):
                if key == "close":
                    self.hide()
                elif key == "theme":
                    target = "night" if self.light else "day"
                    if self.on_theme is not None:
                        self.on_theme(target)          # the widget re-themes everything
                    else:
                        self.set_theme(target == "day")
                elif key == "max":
                    self.toggle_max()
                else:
                    self.toggle_full()
                return
        if inside(self.symbol_rect, e.x, e.y):
            if not self.expanded:
                self.hide()               # the window stays; the flyout makes way
            self.on_change_pair()
            return
        for key, r in self.mode_rects:
            if inside(r, e.x, e.y):
                self.set_mode(key)
                return
        if self.mode != "chart":
            if inside(self.spike_rect, e.x, e.y):
                self.toggle_spikes()
            elif self.panes[self.mode].press(e.x, e.y):
                self._redraw()
            return
        for name, r in self.tab_rects:
            if inside(r, e.x, e.y):
                self.set_tf(name)
                return
        if inside(self.auto_rect, e.x, e.y):
            self.reset_scale()
            return
        if inside(self.sess_rect, e.x, e.y):
            self.toggle_session_liq()
            return
        if self._setup_toggle and inside(self.setup_rect, e.x, e.y):
            self.toggle_setups()
            return
        if inside(self.liq_rect, e.x, e.y):
            self.toggle_liquidity()
            return
        if inside(self.sr_rect, e.x, e.y):
            self.toggle_sr()
            return
        if inside(self.smc_rect, e.x, e.y):
            self.toggle_smc()
            return
        if inside(self.spike_rect, e.x, e.y):
            self.toggle_spikes()
            return
        if self.focus is not None and inside(self.focus_rect, e.x, e.y):
            self.close_setup()
            return
        v = self.view
        if self.rates is None:
            return
        if inside(self.axis, e.x, e.y):
            v.go_manual(self._price_range())
            self.drag = ("axis", e.y, v.lo, v.hi)
        elif inside(self.chart, e.x, e.y):
            self.label.config(cursor="fleur")
            self.drag = ("pan", e.x, e.y, v.end_off, v.lo, v.hi)

    def _on_drag(self, e):
        if not self.drag:
            return
        v = self.view
        self.pointer = (e.x, e.y)
        cx0, cy0, cx1, cy1 = self.chart
        if self.drag[0] == "axis":
            _, y0, lo0, hi0 = self.drag
            # drag down = squeeze candles, drag up = stretch them (TradingView)
            factor = min(max(math.exp((e.y - y0) * 0.006), 0.02), 50.0)
            v.lo, v.hi = lo0, hi0
            self._scale_range(factor)
        else:
            _, x0, y0, end0, lo0, hi0 = self.drag
            v.end_off = end0 - (e.x - x0) * v.count / (cx1 - cx0)
            self._clamp(v)
            v.target_end_off = v.end_off
            if not v.auto:                 # free vertical pan once auto-scale is off
                shift = (e.y - y0) * (hi0 - lo0) / (cy1 - cy0)
                v.lo, v.hi = lo0 + shift, hi0 + shift
        self._redraw()

    def _on_release(self, e):
        self.drag = None
        self._on_motion(e)
        if not (0 <= e.x < self.W and 0 <= e.y < self.H):
            self.pointer = None
            if not self.expanded:
                self.hide()             # a drag that ended outside the flyout
            else:
                self.request_hide()

    def _on_double(self, e):
        # double-click the header (like a title bar): maximize / restore
        if (e.y < self.mode_y and not inside(self.symbol_rect, e.x, e.y)
                and not any(inside(r, e.x, e.y) for _, r in self.win_rects)):
            self._toggle_zoom()
            return
        if self.mode != "chart":
            return
        if inside(self.axis, e.x, e.y):
            self.reset_scale()
        elif inside(self.chart, e.x, e.y):
            self.reset_zoom()

    def _on_wheel(self, e):
        steps = e.delta / 120
        if steps and self.mode != "chart":
            if self.panes[self.mode].wheel(steps, e.x, e.y):
                self._redraw()
            return
        if not steps or self.rates is None:
            return
        if inside(self.axis, e.x, e.y):
            self.view.go_manual(self._price_range())
            self._scale_range(0.9 ** steps)
            self._redraw()
        else:
            self.zoom(steps, e.x)

    def _on_shift_wheel(self, e):
        steps = e.delta / 120
        if self.mode != "chart":
            self._on_wheel(e)
            return
        if not steps or self.rates is None:
            return
        v = self.view
        v.target_end_off -= steps * max(1.0, v.target_count * 0.1)
        self._clamp(v, target=True)
        self._start_anim()

    # rendering helpers ------------------------------------------------------
    def _pill(self, w, h, color, radius=None):
        """Anti-aliased rounded rectangle sprite (RGBA), cached."""
        key = (w, h, color, radius)
        img = self._pills.get(key)
        if img is None:
            SS = 4
            r = round((radius if radius is not None else 4) * self.s) * SS
            big = Image.new("RGBA", (w * SS, h * SS), color + (0,))
            ImageDraw.Draw(big).rounded_rectangle((0, 0, w * SS - 1, h * SS - 1), r,
                                                  fill=color + (255,))
            img = big.resize((w, h), Image.LANCZOS)
            if len(self._pills) > 256:
                self._pills.clear()
            self._pills[key] = img
        return img

    def _paste_pill(self, img, rect, color, radius=None):
        x0, y0, x1, y1 = (round(v) for v in rect)
        sprite = self._pill(max(1, x1 - x0), max(1, y1 - y0), color, radius)
        img.paste(sprite, (x0, y0), sprite)

    @property
    def _setup_toggle(self):
        """The chart's Setups toggle is there while a strategy is on."""
        return bool(self.setups and self.setups.any_on)

    def _base(self):
        """Background + timeframe control; only rebuilt when they change."""
        setups = self.setup_on or self.focus is not None
        key = (self.tf, self.hover_tab, self.liq_on, self.hover_liq, self.sr_on, self.hover_sr,
               self.smc_on, self.hover_smc, self.mode, self.hover_mode, self.W, self.H,
               self.sess_on, self.hover_sess, self._setup_toggle, setups, self.hover_setup)
        if key != self._base_key:
            img = Image.new("RGB", (self.W, self.H), self.c["bg"])
            self._draw_modes(img)
            if self.mode != "chart":
                self._base_img, self._base_key = img, key
                return self._base_img.copy()
            self._paste_pill(img, self.tab_track, self.c["track"], 7)
            for name, rect in self.tab_rects:
                if name == self.tf:
                    self._paste_pill(img, rect, self.c["tab_on"], 6)
                elif name == self.hover_tab:
                    self._paste_pill(img, rect, self.c["tab_hover"], 6)
            d = FastDraw(img)
            for name, (x0, y0, x1, y1) in self.tab_rects:
                col = (self.c["tab_on_fg"] if name == self.tf else
                       self.c["fg"] if name == self.hover_tab else self.c["dim"])
                d.text(((x0 + x1) / 2, (y0 + y1) / 2), name, font=self.f_tab, fill=col,
                       anchor="mm")
            # overlay toggles: gold like the selected timeframe when on
            c, s = self.c, self.s
            self._toggle(img, self.sr_rect, "S/R", self.sr_on, self.hover_sr, ("res", "sup"), "bars")
            self._toggle(img, self.smc_rect, "OB · FVG", self.smc_on, self.hover_smc,
                         ("bear_z", "bull_z"), "boxes")
            self._toggle(img, self.liq_rect, "Liquidity", self.liq_on, self.hover_liq,
                         ("bsl", "ssl"), "dots")
            self._toggle(img, self.sess_rect, SESS_LABEL, self.sess_on, self.hover_sess,
                         ("s_london", "s_tokyo"), "bars")
            left = self.sess_rect[0]
            if self._setup_toggle:
                self._toggle(img, self.setup_rect, SETUP_LABEL, setups, self.hover_setup,
                             ("down", "up"), "boxes")
                left = self.setup_rect[0]
            # usage hint between the view switcher and the toggles, when it fits
            d = FastDraw(img)
            hint = "Scroll to zoom · drag to pan · drag the price axis to stretch"
            room = left - self.mode_track[2] - round(24 * s)
            if self.f_axis.getlength(hint) <= room:
                d.text((left - round(12 * s),
                        (self.mode_track[1] + self.mode_track[3]) / 2),
                       hint, font=self.f_axis, fill=c["faint"], anchor="rm")
            self._base_img, self._base_key = img, key
        return self._base_img.copy()

    def _draw_win_buttons(self, img):
        """Full screen, open-as-window and (in full screen) close, as line icons."""
        c, s = self.c, self.s
        d = FastDraw(img)
        lw = max(1, round(1.2 * s))
        for key, rect in self.win_rects:
            hover = key == self.hover_win
            if hover:
                self._paste_pill(img, rect, (196, 43, 28) if key == "close" else c["tab_hover"], 5)
            col = (255, 255, 255) if hover and key == "close" else c["fg"] if hover else c["dim"]
            cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
            r = round(4.5 * s)
            if key == "theme":
                # the mode a click switches to: a moon by day, a sun at night
                sz = round(14 * s)
                mask = self._theme_icon("moon" if self.light else "sun", sz)
                x0, y0 = round(cx - sz / 2), round(cy - sz / 2)
                img.paste(col, (x0, y0, x0 + sz, y0 + sz), mask)
            elif key == "close":
                d.line((cx - r, cy - r, cx + r, cy + r), fill=col, width=lw)
                d.line((cx - r, cy + r, cx + r, cy - r), fill=col, width=lw)
            elif key == "max":                     # open as a window: a window outline
                d.rectangle((cx - r, cy - r, cx + r, cy + r), outline=col, width=lw)
                d.line((cx - r, cy - r + round(2 * s), cx + r, cy - r + round(2 * s)),
                       fill=col, width=lw)
            else:                                  # full screen: corner brackets
                k = round(3 * s)
                inward = self.state == "full"
                for sx in (-1, 1):
                    for sy in (-1, 1):
                        x, y = cx + sx * r, cy + sy * r
                        if inward:                 # exit: corners point to the centre
                            d.line((x - sx * k, y, x - sx * k, y - sy * k, x, y - sy * k),
                                   fill=col, width=lw)
                        else:
                            d.line((x - sx * k, y, x, y, x, y - sy * k), fill=col, width=lw)

    def _theme_icon(self, kind, size):
        """Anti-aliased sun or crescent moon as an 'L' paste mask, cached."""
        key = (kind, size)
        m = self._icons.get(key)
        if m is None:
            SS = 4
            n = size * SS
            m = Image.new("L", (n, n), 0)
            d = ImageDraw.Draw(m)
            c = n / 2
            if kind == "sun":
                core = n * 0.21
                d.ellipse((c - core, c - core, c + core, c + core), fill=255)
                w = max(SS, round(n * 0.085))
                for i in range(8):
                    a = i * math.pi / 4
                    r0, r1 = n * 0.34, n * 0.47
                    d.line((c + r0 * math.cos(a), c + r0 * math.sin(a),
                            c + r1 * math.cos(a), c + r1 * math.sin(a)), fill=255, width=w)
            else:
                r = n * 0.40
                d.ellipse((c - r, c - r, c + r, c + r), fill=255)
                ox, oy = n * 0.20, -n * 0.17          # bite out of the upper right
                rb = r * 0.86
                d.ellipse((c + ox - rb, c + oy - rb, c + ox + rb, c + oy + rb), fill=0)
            m = m.resize((size, size), Image.LANCZOS)
            self._icons[key] = m
        return m

    def _draw_modes(self, img):
        """The Chart / Sessions / News / Setups switcher."""
        c = self.c
        self._paste_pill(img, self.mode_track, c["track"], 7)
        d = FastDraw(img)
        for key, rect in self.mode_rects:
            on, hover = key == self.mode, key == self.hover_mode
            if on:
                self._paste_pill(img, rect, c["fg"], 6)
            elif hover:
                self._paste_pill(img, rect, c["tab_hover"], 6)
            d.text(((rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2), dict(MODES)[key],
                   font=self.f_tab, fill=c["bg"] if on else c["fg"] if hover else c["dim"],
                   anchor="mm")

    def _toggle(self, img, rect, text, on, hover, kinds, glyph):
        """On/off pill with a two-colour glyph (dots or bars) before its label."""
        c, s = self.c, self.s
        self._paste_pill(img, rect, c["tab_on"] if on else
                         c["tab_hover"] if hover else c["track"], 7)
        d = FastDraw(img)
        cy = (rect[1] + rect[3]) / 2
        gx, r = rect[0] + round(13 * s), round(2.5 * s)
        for dy, kind in ((-r - round(1 * s), kinds[0]), (r + round(1 * s), kinds[1])):
            col = c[kind] if on else c["faint"]
            if glyph == "dots":
                d.ellipse((gx - r, cy + dy - r, gx + r, cy + dy + r), fill=col)
            elif glyph == "boxes":
                d.rectangle((gx - r - round(1.5 * s), cy + dy - r + round(0.5 * s),
                             gx + r + round(1.5 * s), cy + dy + r - round(0.5 * s)), fill=col)
            else:
                d.rectangle((gx - r - round(1.5 * s), cy + dy - round(1 * s),
                             gx + r + round(1.5 * s), cy + dy + round(1 * s)), fill=col)
        d.text((gx + round(9 * s), cy), text, font=self.f_tab, anchor="lm",
               fill=c["tab_on_fg"] if on else c["fg"] if hover else c["dim"])

    def _dash_mask(self, length, on, period, vertical):
        """A 1-pixel dash pattern as a paste mask, cached: one paste draws a
        whole dashed line instead of hundreds of tiny line segments."""
        key = (length, on, period, vertical)
        m = self._masks.get(key)
        if m is None:
            row = bytes(255 if i % period < on else 0 for i in range(length))
            m = Image.frombytes("L", (1, length) if vertical else (length, 1), row)
            if len(self._masks) > 512:
                self._masks.clear()
            self._masks[key] = m
        return m

    def _dashed(self, d, x0, y0, length, color, on, gap, vertical=False):
        img = getattr(d, "_image", None)
        x0, y0, length = round(x0), round(y0), round(length)
        if length <= 0:
            return
        if img is None:                                  # fallback: plain segments
            p = 0
            while p < length:
                q = min(p + on - 1, length - 1)
                d.line((x0, y0 + p, x0, y0 + q) if vertical else (x0 + p, y0, x0 + q, y0),
                       fill=color)
                p += on + gap
            return
        mask = self._dash_mask(length, on, on + gap, vertical)
        box = (x0, y0, x0 + 1, y0 + length) if vertical else (x0, y0, x0 + length, y0 + 1)
        img.paste(color, box, mask)

    def _dotted_h(self, d, y, x0, x1, color):
        dot, gap = max(1, round(2 * self.s)), round(3 * self.s)
        self._dashed(d, x0, y, x1 - x0 + 1, color, dot + 1, max(0, gap - 1))

    def _dotted_v(self, d, x, y0, y1, color):
        dot, gap = max(1, round(2 * self.s)), round(3 * self.s)
        self._dashed(d, x, y0, y1 - y0 + 1, color, dot + 1, max(0, gap - 1), vertical=True)

    # Label spacings that land on natural boundaries (minutes, hours, days, weeks).
    LABEL_INTERVALS = (60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 14400, 21600,
                       43200, 86400, 172800, 604800)

    def _time_label_every(self, slot):
        """Seconds between time labels, or None for month boundaries."""
        min_px = 70 * self.s
        sec = TF_SECONDS[self.tf]
        for interval in self.LABEL_INTERVALS:
            if interval % sec == 0 and interval / sec * slot >= min_px:
                return interval
        return None

    def _redraw(self):
        """Ask for a frame. Mouse events only change state; the frame is drawn
        once Tk has no more input waiting, so a burst of motion/wheel events
        costs one render instead of a queue of stale ones (no lag behind
        the pointer, even when big frames take a while)."""
        if self.win is not None and self.frame_job is None:
            self.frame_job = self.root.after_idle(self._draw_frame)

    def _draw_frame(self):
        self.frame_job = None
        if self.win is None:
            return
        img = self.render()
        if self._dib is None or self._dib.size != img.size:
            self._dib = ImageWin.Dib("RGB", img.size)
        self._dib.paste(img)                 # into a Windows DIB (~2 ms full screen)
        self._blit()

    def _blit(self):
        """Copy the last frame onto the window."""
        if self.win is None or self._dib is None:
            return
        user32 = ctypes.windll.user32
        hwnd = self.label.winfo_id()
        hdc = user32.GetDC(hwnd)
        if hdc:
            try:
                self._dib.expose(hdc)
            finally:
                user32.ReleaseDC(hwnd, hdc)

    # rendering --------------------------------------------------------------
    def render(self):
        c, s, p, W = self.c, self.s, self.pad, self.W
        img = self._base()
        d = FastDraw(img)
        tick = self.get_tick()

        # header: clickable symbol title (opens Change pair) + description
        title = self.cfg.get("label") or "XAU/USD"
        tw = self.f_sym.getlength(title)
        ty = round(14 * s)
        th = round(18 * s)
        self.symbol_rect = (p - round(6 * s), ty - round(4 * s),
                            p + tw + round(26 * s), ty + th + round(2 * s))
        if self.hover_symbol:
            self._paste_pill(img, self.symbol_rect, c["tab_hover"], 6)
        d.text((p, ty), title, font=self.f_sym, fill=c["fg"], anchor="lt")
        chev_x, chev_y = p + tw + round(10 * s), ty + th / 2
        cw_ = round(4 * s)
        d.line((chev_x - cw_, chev_y - cw_ / 2, chev_x, chev_y + cw_ / 2,
                chev_x + cw_, chev_y - cw_ / 2), fill=c["dim"], width=max(1, round(1.4 * s)))
        sub = self.feed.description or ""
        if self.feed.symbol:
            sub = f"{sub}  ·  {self.feed.symbol}" if sub else self.feed.symbol
        d.text((p, round(38 * s)), sub, font=self.f_sub, fill=c["dim"], anchor="lt")
        px = self.price_x
        if tick:
            d.text((px, round(12 * s)), self.fmt(tick["bid"]), font=self.f_price,
                   fill=c["fg"], anchor="rt")
            if tick.get("change") is not None:
                col = c["up"] if tick["change"] >= 0 else c["down"]
                # closed (weekend, holiday): the move belongs to the last
                # session's broker day, so name that day instead of "today"
                when = (f"{datetime.fromtimestamp(int(tick['time']), timezone.utc):%A} · closed"
                        if S.feed_closed(tick.get("time") and tick["time"] - _server_offset)
                        else "today")
                d.text((W - p, round(39 * s)),
                       f"{self.fmt(tick['change'], sign=True)}  ({tick['pct']:+.2f}%)  {when}",
                       font=self.f_chg, fill=col, anchor="rt")
        else:
            d.text((px, round(16 * s)), "MT5 offline", font=self.f_chg,
                   fill=c["dim"], anchor="rt")
        self._draw_win_buttons(img)

        if self.mode != "chart":
            pane = self.panes[self.mode]
            text, col = pane.status()
            if text:
                room = W - p - self.mode_track[2] - round(12 * s)
                d.text((W - p, (self.mode_track[1] + self.mode_track[3]) / 2),
                       _fit_text(self.f_axis, text, room), font=self.f_axis,
                       fill=col or c["dim"], anchor="rm")
            pane.render(img, d, (p, self.tabs_y, W - p, self.sep_y - round(8 * s)))
            d.line((p, self.sep_y, W - p, self.sep_y), fill=c["grid"])
            note = {"sessions": "All times in Pakistan time",
                    "news": "Calendar: Forex Factory · today, Pakistan time",
                    "setups": "Watches the chip's pair · alerts when it's time to enter"}[self.mode]
            d.text((p, self.footer_y), note, font=self.f_ohlc_k, fill=c["dim"], anchor="lm")
            up = self.spikes.upcoming() if self.spikes and self.spikes.spikes else None
            if up:
                self._spike_pill(img, d, up, p + self.f_ohlc_k.getlength(note))
            else:
                self.spike_rect = (0, 0, 0, 0)
            return img

        rates = self.rates
        cx0, cy0, cx1, cy1 = self.chart
        cw, ch = cx1 - cx0, cy1 - cy0
        if rates is None:
            d.text(((cx0 + cx1) / 2 + self.axis_w / 2, (cy0 + cy1) / 2),
                   "Chart unavailable — MetaTrader 5 is not connected",
                   font=self.f_sub, fill=c["dim"], anchor="mm")
            return img

        v = self.view
        n = len(rates)
        start, end = self._window()
        slot = cw / (end - start)
        lo, hi = self._price_range()
        last_px = tick["bid"] if tick else float(rates["close"][-1])

        def xc(i):          # x centre of candle i (chart-local)
            return (i + 0.5 - start) * slot

        def yp(price):      # y of a price (chart-local)
            return (hi - price) / (hi - lo) * ch

        # The plot is drawn on its own layer so candles clip at the edges.
        layer = Image.new("RGB", (cw, ch), c["bg"])
        ld = FastDraw(layer)

        # horizontal grid
        step = nice_step(hi - lo, max(3, int(ch / (34 * s))))
        dec = step_decimals(step)
        grid_prices = []
        k = math.ceil(lo / step)
        while k * step <= hi:
            y = round(yp(k * step))
            ld.line((0, y, cw, y), fill=c["grid"])
            grid_prices.append((k * step, y))
            k += 1

        # vertical grid + time labels on round times
        i0, i1 = max(0, math.floor(start)), min(n, math.ceil(end))
        every = self._time_label_every(slot)
        times = rates["time"]
        time_marks = []
        # Marks fall on round Pakistan times, unless the candles themselves
        # don't (4H/1D candles open on server boundaries, e.g. 3 AM PKT).
        shift = pk_shift()
        if shift % TF_SECONDS[self.tf]:
            shift = 0
        for i in range(i0, i1):
            t = int(times[i])
            if every is None:               # month boundaries (zoomed-out daily chart)
                mark = i > 0 and server_time(t).month != server_time(times[i - 1]).month
            else:
                mark = (t + shift) % every == 0
            if mark:
                x = round(xc(i))
                ld.line((x, 0, x, ch), fill=c["grid"])
                time_marks.append((i, x, t))

        # hovered candle band + crosshair position
        ptr = self.pointer
        cross = ptr is not None and inside(self.chart, *ptr)
        hover_i = self._bar_at(ptr[0]) if cross else None
        if hover_i is not None and slot >= 4:
            x = xc(hover_i)
            ld.rectangle((round(x - slot / 2), 0, round(x + slot / 2) - 1, ch), fill=c["band"])

        # spike times: an amber band on every candle that holds one (intraday
        # charts only), and a dashed line where the next one will start
        tf_sec = TF_SECONDS[self.tf]
        spike_marks, hover_spike = [], None
        sclock = self.spikes if self.spikes and self.spikes.spikes and tf_sec < 3600 else None
        if sclock:
            off = _server_offset
            for i in range(i0, i1):
                sp = sclock.at(int(times[i]) - off, tf_sec)
                if sp is None:
                    continue
                if i == hover_i:
                    hover_spike = sp
                if self.spike_on:
                    x, half = xc(i), max(slot, 3) / 2
                    ld.rectangle((round(x - half), 0, round(x + half) - 1, ch),
                                 fill=_mix(c["bg"], c["spike"], 0.12 if i != hover_i else 0.2))
                    spike_marks.append(x)
            up = sclock.upcoming()
            if self.spike_on and up and up[1] > 0:
                fx = xc(n - 1 + (time.time() + up[1] + off - int(times[-1])) / tf_sec - 0.5)
                if 0 <= fx <= cw:
                    dash, gap_ = round(3 * s), round(3 * s)
                    self._dashed(ld, fx, 0, ch + 1, _mix(c["bg"], c["spike"], 0.7),
                                 dash + 1, max(0, gap_ - 1), vertical=True)
                    spike_marks.append(fx)

        # support / resistance: the nearest tested zones either side of the price
        sr_draw = []
        if self.sr_on:
            above = sorted((z for z in self._sr_zones() if len(z[2]) >= SR_MIN_TESTS
                            and z[0] > last_px), key=lambda z: z[0])[:SR_PER_SIDE]
            below = sorted((z for z in self._sr_zones() if len(z[2]) >= SR_MIN_TESTS
                            and z[1] < last_px), key=lambda z: -z[1])[:SR_PER_SIDE]
            at = [z for z in self._sr_zones() if len(z[2]) >= SR_MIN_TESTS
                  and z[0] <= last_px <= z[1]]
            for lo_, hi_, tests in above + below + at:
                kind = "res" if (lo_ + hi_) / 2 > last_px else "sup"
                y0, y1 = round(yp(hi_)), round(yp(lo_))
                if y1 < 0 or y0 > ch:
                    continue
                col = c[kind]
                ld.rectangle((0, max(0, y0), cw, min(ch, y1)), fill=_mix(c["bg"], col, 0.13))
                for yy in (y0, y1):
                    if 0 <= yy <= ch:
                        ld.line((0, yy, cw, yy), fill=_mix(c["bg"], col, 0.4))
                sr_draw.append((kind, y0, y1, tests, col))

        # order blocks and fair value gaps at liquidity: boxes from their origin
        # candle to the right edge (FVGs first so OBs sit on top of them)
        smc_draw = []
        if self.smc_on:
            zones = pick_smc(self._smc_zones(), last_px)
            for z in sorted(zones, key=lambda z: z["kind"] != "fvg"):
                y0, y1 = round(yp(z["hi"])), round(yp(z["lo"]))
                x0 = round(xc(z["start"]) - slot / 2)
                if y1 < 0 or y0 > ch or x0 > cw:
                    continue
                col = c["bull_z" if z["side"] == "bull" else "bear_z"]
                fresh = not z["touched"]
                yt, yb, xl = max(0, y0), min(ch, max(y1, y0 + 1)), max(0, x0)
                if z["kind"] == "ob":
                    ld.rectangle((xl, yt, cw, yb), fill=_mix(c["bg"], col, 0.24 if fresh else 0.15))
                    edge = _mix(c["bg"], col, 0.7 if fresh else 0.5)
                    for yy in (y0, y1):
                        if 0 <= yy <= ch:
                            ld.line((xl, yy, cw, yy), fill=edge)
                    if x0 >= 0:
                        ld.line((x0, yt, x0, yb), fill=edge)
                else:
                    # whole gap faint, the still-unfilled part stronger
                    ld.rectangle((xl, yt, cw, yb), fill=_mix(c["bg"], col, 0.06))
                    oy0 = max(0, round(yp(z["open_hi"])))
                    oy1 = min(ch, max(round(yp(z["open_lo"])), oy0 + 1))
                    if oy1 >= 0 and oy0 <= ch:
                        ld.rectangle((xl, oy0, cw, oy1), fill=_mix(c["bg"], col, 0.14))
                    edge = _mix(c["bg"], col, 0.55)
                    for yy in (y0, y1):
                        if 0 <= yy <= ch:
                            self._dotted_h(ld, yy, xl, cw, edge)
                    ce = round((y0 + y1) / 2)       # consequent encroachment (50%)
                    if y1 - y0 >= 6 * s and 0 <= ce <= ch:
                        self._dotted_h(ld, ce, xl, cw, _mix(c["bg"], col, 0.32))
                smc_draw.append((z, xl, yt, yb, col))

        # liquidity: resting levels run to the right edge, swept ones stop at the sweep
        liq_labels = []
        if self.liq_on:
            lw_ = max(1, round(s))
            for kind, i, level, swept in self._liquidity(last_px):
                y = round(yp(level))
                x0 = max(-2, xc(i))
                x1 = min(cw + 2, xc(swept)) if swept is not None else cw
                if not 0 <= y <= ch or x1 < 0 or x0 > cw:
                    continue
                if swept is not None and xc(i) < 0:
                    continue                 # old sweeps whose swing is off-screen: clutter
                col = c[kind]
                if swept is None:
                    ld.line((round(x0), y, cw, y), fill=_mix(c["bg"], col, 0.8), width=lw_)
                    liq_labels.append((kind, y, col))
                else:
                    self._dotted_h(ld, y, round(x0), round(x1), _mix(c["bg"], col, 0.55))
                    rr = round(2.5 * s)
                    ld.ellipse((round(x1) - rr, y - rr, round(x1) + rr, y + rr),
                               outline=_mix(c["bg"], col, 0.8), width=lw_)

        t_arr = times.astype("int64")

        def x_at(ts):                        # x (chart-local) of a server time
            k = int(np.searchsorted(t_arr, ts, side="right")) - 1
            if k < 0:
                return -1e9
            return (k + min((ts - int(t_arr[k])) / tf_sec, 1.0) - start) * slot

        # trade setups: the main level, the broken one, the sweep, the entry boxes
        setup_tags, setup_prices = [], []
        if self._setups_shown():
            setup_tags, setup_prices = self._draw_setups(ld, x_at, yp, cw, ch, slot)

        # session liquidity: last Asian / London / NY session and previous-day
        # highs and lows. A thick segment spans the session itself; from its
        # close the level runs on solid while untaken, dotted up to the
        # candle that swept it.
        sess_tags = []
        if self.sess_on:
            off = _server_offset

            def xt(utc):                     # x (chart-local) of a UTC moment
                return x_at(utc + off)

            lw_ = max(1, round(s))
            # previous day first, so session segments draw on top of it
            for lv in sorted(self._session_levels(last_px), key=lambda v: v.key != "pd"):
                y = round(yp(lv.price))
                if not 0 <= y <= ch:
                    continue
                col = c["pd" if lv.key == "pd" else "s_" + lv.key]
                xa, xb = xt(lv.start), xt(lv.end)
                if xb < 0 and lv.swept is not None and xt(lv.swept) < 0:
                    continue                 # level and its sweep both off to the left
                xa_, xb_ = max(0, xa), min(cw, max(0, xb))
                if xb_ > xa_:
                    ld.line((round(xa_), y, round(xb_), y), fill=_mix(c["bg"], col, 0.95),
                            width=max(2, round(2 * s)))
                if lv.swept is None:
                    ld.line((round(xb_), y, cw, y), fill=_mix(c["bg"], col, 0.7), width=lw_)
                    sess_tags.append((lv, y, col, None))
                else:
                    xs = min(cw, xt(lv.swept) + slot / 2)
                    if xs > xb_:
                        self._dotted_h(ld, y, round(xb_), round(xs), _mix(c["bg"], col, 0.6))
                    rr = round(2.5 * s)
                    if 0 <= xs <= cw:
                        ld.ellipse((round(xs) - rr, y - rr, round(xs) + rr, y + rr),
                                   outline=_mix(c["bg"], col, 0.85), width=lw_)
                    sess_tags.append((lv, y, col, xs))

        # candles
        body = slot * 0.68
        bw = max(1, int(body))
        if bw >= 3 and bw % 2 == 0:
            bw -= 1                          # odd width keeps the wick centred
        wick = max(1, round(s)) if slot >= 3 else 1
        opens, highs, lows, closes = rates["open"], rates["high"], rates["low"], rates["close"]
        for i in range(i0, i1):
            o, h, l, cl = float(opens[i]), float(highs[i]), float(lows[i]), float(closes[i])
            if i == n - 1:
                cl = last_px                 # live candle follows the tick
                h, l = max(h, cl), min(l, cl)
            col = c["up"] if cl > o else c["down"] if cl < o else c["flat"]
            x = round(xc(i))
            yh, yl = round(yp(h)), round(yp(l))
            ld.rectangle((x - wick // 2, yh, x - wick // 2 + wick - 1, max(yl, yh)), fill=col)
            if bw >= 2:
                top, bot = round(yp(max(o, cl))), round(yp(min(o, cl)))
                ld.rectangle((x - bw // 2, top, x - bw // 2 + bw - 1, max(bot, top + 1)),
                             fill=col)

        ly = yp(last_px)
        live_visible = 0 <= ly <= ch

        def live_line():
            if live_visible:
                dash, gap = round(4 * s), round(3 * s)
                self._dashed(ld, 0, ly, cw + 1, c["live_line"], dash + 1, max(0, gap - 1))

        taken = []                           # tag rectangles placed so far
        caption_x = 0
        if self.focus is not None or setup_tags:
            live_line()                      # under the setups' labels
        if self.focus is not None:
            caption_x = self._draw_caption(layer, ld, taken, cw)
        self._place_setup_tags(layer, ld, setup_tags, taken, cw, ch)

        # S/R: a mark on every test candle, and a tag with the test count
        used_sr = []
        for kind, y0, y1, tests, col in sr_draw:
            mark = _mix(c["bg"], col, 0.9)
            mr = max(2, round(2.2 * s))
            for i in tests:
                x = xc(i)
                if 0 <= x <= cw:
                    # a small triangle pointing back into the zone at the rejection
                    yy = max(0, y0) - mr - 1 if kind == "res" else min(ch, y1) + mr + 1
                    tip = (yy + mr) if kind == "res" else (yy - mr)
                    base = yy - mr if kind == "res" else yy + mr
                    ld.polygon([(x - mr, base), (x + mr, base), (x, tip)], fill=mark)
            text = f"{'R' if kind == 'res' else 'S'} · {len(tests)} tests"
            tw_ = self.f_small.getlength(text) + round(10 * s)
            th_ = round(13 * s)
            cy_ = min(max((max(0, y0) + min(ch, y1)) / 2, th_ / 2), ch - th_ / 2)
            rect = (round(4 * s), round(cy_ - th_ / 2), round(4 * s + tw_), round(cy_ + th_ / 2))
            if any(abs(cy_ - u) < th_ + 2 for u in used_sr) or _overlaps(rect, taken):
                continue
            used_sr.append(cy_)
            self._paste_pill(layer, rect, _mix(c["bg"], col, 0.85), 4)
            ld.text(((rect[0] + rect[2]) / 2, cy_), text, font=self.f_small,
                    fill=(255, 255, 255), anchor="mm")

        # OB / FVG tags at the start of each box: what it is and its liquidity
        th_ = round(13 * s)
        for z, xl, yt, yb, col in sorted(smc_draw, key=lambda t: t[0]["kind"] != "ob"):
            how = "swept" if z["conf"] == "sweep" else "near"
            text = f"{'OB' if z['kind'] == 'ob' else 'FVG'} · {how} {z['liq'].upper()}"
            tw_ = self.f_small.getlength(text) + round(10 * s)
            # keep clear of the BSL/SSL tags along the right edge
            x0_ = max(0, min(xl + round(4 * s), cw - tw_ - round(28 * s)))
            if yb - yt >= th_ + 2:
                cy_ = (yt + yb) / 2                  # inside a tall enough box
            elif z["side"] == "bull":
                cy_ = yb + th_ / 2 + 1               # under a thin bullish box
            else:
                cy_ = yt - th_ / 2 - 1               # over a thin bearish box
            cy_ = min(max(cy_, th_ / 2), ch - th_ / 2)
            rect = (round(x0_), round(cy_ - th_ / 2), round(x0_ + tw_), round(cy_ + th_ / 2))
            if _overlaps(rect, taken):
                continue
            taken.append(rect)
            self._paste_pill(layer, rect, _mix(c["bg"], col, 0.9 if not z["touched"] else 0.65), 4)
            ld.text(((rect[0] + rect[2]) / 2, cy_), text, font=self.f_small,
                    fill=(255, 255, 255), anchor="mm")

        # BSL / SSL tags at the right end of resting levels (no overlapping tags)
        used = []
        lab_h = round(10 * s)
        for kind, y, col in sorted(liq_labels, key=lambda t: t[1]):
            # BSL above its line, SSL below, unless that would leave the chart
            above = (kind == "bsl") if lab_h <= y <= ch - lab_h else y > lab_h
            ty_ = y - round(2 * s) if above else y + round(2 * s)
            if any(abs(ty_ - u) < 11 * s for u in used):
                continue
            used.append(ty_)
            ld.text((cw - round(4 * s), ty_), kind.upper(), font=self.f_small, fill=col,
                    anchor="rb" if above else "rt")

        # session-liquidity tags: "London High · BSL" left of the BSL/SSL
        # labels for untaken levels, "Asia Low · swept" just after the sweep.
        # Highs sit above their line, lows below; tags never overlap.
        th_ = round(13 * s)
        now_ = time.time()
        at = {id(t[0]): t[1:] for t in sess_tags}
        groups = SL.group([t[0] for t in sess_tags], (hi - lo) / max(1, ch))  # same pixel row
        for grp in sorted(groups, key=lambda g: g[0].swept is not None):
            lv = grp[0]
            y, col, xs = at[id(lv)]
            text = SL.label_for(grp, now_)
            tw_ = self.f_small.getlength(text) + round(10 * s)
            above = lv.high if th_ + 2 <= y <= ch - th_ - 2 else y > th_ + 2
            cy_ = y - th_ / 2 - round(2 * s) if above else y + th_ / 2 + round(2 * s)
            if xs is None:
                x1_ = cw - round(34 * s)
                x0_ = x1_ - tw_
            else:
                x0_ = min(max(xs + round(6 * s), 2), cw - tw_ - round(34 * s))
                x1_ = x0_ + tw_
            rect = (round(x0_), round(cy_ - th_ / 2), round(x1_), round(cy_ + th_ / 2))
            if rect[0] < 0 or _overlaps(rect, taken):
                continue
            taken.append(rect)
            swept = xs is not None
            self._paste_pill(layer, rect, _mix(c["bg"], col, 0.35 if swept else 0.85), 4)
            ld.text(((rect[0] + rect[2]) / 2, cy_), text, font=self.f_small,
                    fill=(_mix(c["bg"], col, 0.95) if swept else
                          c["bg"] if lv.key == "pd" else (255, 255, 255)), anchor="mm")

        # spike markers: a bolt at the top of each marked candle, and the
        # recurring stats of the hovered spike candle
        bh = round(8 * s)
        for x in spike_marks:
            if caption_x <= x <= cw:
                _bolt(ld, x - bh * 0.35, round(3 * s) + bh / 2, bh, c["spike"])
        if hover_spike is not None:
            text = hover_spike.summary(self.fmt)
            tw_ = self.f_small.getlength(text) + round(14 * s)
            th_ = round(15 * s)
            x0_ = min(max(xc(hover_i) - tw_ / 2, 2), cw - tw_ - 2)
            # top of the plot, unless the hovered candle reaches up there
            k_ = hover_i
            top_y = yp(max(float(highs[k_]), last_px if k_ == n - 1 else float(highs[k_])))
            y_ = round(14 * s) if top_y > 14 * s + th_ + 4 else round(ch - th_ - 6 * s)
            rect = (round(x0_), y_, round(x0_ + tw_), y_ + th_)
            self._paste_pill(layer, rect, c["spike"], 5)
            ld.text(((rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2), text, font=self.f_small,
                    fill=c["spike_fg"], anchor="mm")

        if self.focus is None and not setup_tags:
            live_line()

        # crosshair lines
        if cross:
            py = ptr[1] - cy0
            self._dotted_h(ld, py, 0, cw, c["cross"])
            vx = round(xc(hover_i)) if hover_i is not None else ptr[0] - cx0
            self._dotted_v(ld, vx, 0, ch, c["cross"])

        img.paste(layer, (cx0, cy0))

        # price axis -----------------------------------------------------------
        if self.hover_axis or (self.drag and self.drag[0] == "axis"):
            d.rectangle((cx1 + 1, cy0, W - 1, cy1), fill=c["axis_hover"])
        tag_h = round(18 * s)
        tag_x0, tag_x1 = cx1 + round(6 * s), W - p + round(4 * s)
        cross_tag = None
        # TradingView-style: time until the live candle closes, under its price
        countdown = self._countdown()
        cd_h = round(12 * s) if countdown else 0
        ty = min(max(cy0 + ly, cy0 + tag_h / 2), cy1 - tag_h / 2 - cd_h)   # pinned to the edge
        live_tag = (tag_x0, ty - tag_h / 2, tag_x1, ty + tag_h / 2 + cd_h)
        if cross:
            cy = ptr[1]
            cross_tag = (tag_x0, cy - tag_h / 2, tag_x1, cy + tag_h / 2)
        # an open setup's entry, stop and target, where they don't cover the live price
        marks = [live_tag, cross_tag]
        for price, col in setup_prices:
            yy, half = cy0 + yp(price), round(7.5 * s)
            tag = (tag_x0, yy - half, tag_x1, yy + half)
            if cy0 <= yy <= cy1 and not any(t and tag[1] < t[3] + 1 and t[1] < tag[3] + 1 for t in marks):
                marks.append(tag)
                self._paste_pill(img, tag, _mix(c["bg"], col, 0.22))
                d.text(((tag_x0 + tag_x1) / 2, yy), self.fmt(price), font=self.f_axis, fill=col, anchor="mm")
        for price, y in grid_prices:
            yy = cy0 + y
            if any(t and t[1] - 8 * s <= yy <= t[3] + 8 * s for t in marks):
                continue
            d.text((cx1 + round(10 * s), yy), f"{price:,.{dec}f}", font=self.f_axis,
                   fill=c["faint"], anchor="lm")

        last_open = float(opens[-1])
        live_col = c["up"] if last_px >= last_open else c["down"]
        covered = cross_tag and cross_tag[1] < live_tag[3] and live_tag[1] < cross_tag[3]
        self._paste_pill(img, live_tag, live_col)
        if not covered:
            tx = (live_tag[0] + live_tag[2]) / 2
            d.text((tx, ty), self.fmt(last_px), font=self.f_tag, fill=(255, 255, 255),
                   anchor="mm")
            if countdown:
                soft = tuple(round(255 * 0.82 + v * 0.18) for v in live_col)
                d.text((tx, ty + tag_h / 2 + cd_h / 2 - round(2 * s)), countdown,
                       font=self.f_cd, fill=soft, anchor="mm")
        if cross:
            price = hi - (ptr[1] - cy0) / ch * (hi - lo)
            self._paste_pill(img, cross_tag, c["cross_tag"])
            d.text(((cross_tag[0] + cross_tag[2]) / 2, (cross_tag[1] + cross_tag[3]) / 2),
                   self.fmt(price), font=self.f_tag, fill=c["cross_fg"], anchor="mm")

        # AUTO price-scale toggle
        on = v.auto
        self._paste_pill(img, self.auto_rect, c["tab_on"] if on else c["track"], 4)
        d.text(((self.auto_rect[0] + self.auto_rect[2]) / 2,
                (self.auto_rect[1] + self.auto_rect[3]) / 2), "AUTO", font=self.f_small,
               fill=c["tab_on_fg"] if on else c["dim"], anchor="mm")

        # time axis --------------------------------------------------------------
        time_tag = None
        if cross and hover_i is not None:
            dt = server_time(times[hover_i])
            text = (dt.strftime("%a %d %b %Y") if self.tf == "1D" else
                    f"{dt:%a %d %b}  {clock(dt)}")
            tw = self.f_tag.getlength(text) + round(14 * s)
            xx = min(max(cx0 + round(xc(hover_i)), cx0 + tw / 2), cx1 - tw / 2)
            time_tag = (text, xx, (xx - tw / 2, self.time_y - round(3 * s), xx + tw / 2,
                                   self.time_y + round(15 * s)))
        for i, x, t in time_marks:
            dt = server_time(t)
            if every is None:
                text = dt.strftime("%Y" if dt.month == 1 else "%b")
            elif every >= 86400 or (dt.hour, dt.minute) == (0, 0):
                text = dt.strftime("%d %b")
            else:
                text = clock(dt)
            half = self.f_axis.getlength(text) / 2
            xx = cx0 + x
            if xx - half < cx0 or xx + half > cx1:
                continue
            if time_tag and xx + half > time_tag[2][0] - 4 * s and xx - half < time_tag[2][2] + 4 * s:
                continue
            d.text((xx, self.time_y), text, font=self.f_axis, fill=c["faint"], anchor="mt")
        if time_tag:
            text, xx, rect = time_tag
            self._paste_pill(img, rect, c["cross_tag"])
            d.text((xx, (rect[1] + rect[3]) / 2), text, font=self.f_tag,
                   fill=c["cross_fg"], anchor="mm")

        # footer: OHLC of hovered (or live) candle --------------------------------
        d.line((p, self.sep_y, W - p, self.sep_y), fill=c["grid"])
        k = hover_i if hover_i is not None else n - 1
        o, h, l, cl = (float(opens[k]), float(highs[k]), float(lows[k]), float(closes[k]))
        if k == n - 1:
            cl = last_px
            h, l = max(h, cl), min(l, cl)
        col = c["up"] if cl >= o else c["down"]
        x = p
        fy = self.footer_y
        for key, val in (("O", o), ("H", h), ("L", l), ("C", cl)):
            d.text((x, fy), key, font=self.f_ohlc_k, fill=c["dim"], anchor="lm")
            x += round(12 * s)
            txt = self.fmt(val)
            d.text((x, fy), txt, font=self.f_ohlc_v, fill=col, anchor="lm")
            x += self.f_ohlc_v.getlength(txt) + round(12 * s)
        up = self.spikes.upcoming() if self.spikes and self.spikes.spikes else None
        if up:
            self._spike_pill(img, d, up, x)
            return img
        self.spike_rect = (0, 0, 0, 0)
        bars = max(1, round(v.count))
        right = f"{bars} candles"
        if k != n - 1:
            dt = server_time(times[k])
            right = (dt.strftime("%d %b %Y") if self.tf == "1D" else
                     f"{dt:%d %b}  {clock(dt)}")
        d.text((W - p, fy), right, font=self.f_ohlc_k, fill=c["dim"], anchor="rm")
        return img

    def _draw_setups(self, d, x_at, yp, cw, ch, slot):
        """Trade setups, under the candles. x_at(server time) and yp(price) give
        chart-local pixels. Returns the tags to put over the candles later,
        [(texts, colour, x, y, side)] with the wording and shorter ones for when it
        doesn't fit, and side "l"/"r" for the edge at x, where y may be two places to
        try ("up"/"down": over or under that point with a line to it, centred, or with
        ">"/"<" to one side of it);
        and an open trade's prices for the axis, [(price, colour)]."""
        c, s, bg = self.c, self.s, self.c["bg"]
        lw = max(1, round(s))
        th = round(13 * s)
        tags, prices = [], []

        def box(lo, hi, x0, x1, col, fill, edge=0.0):
            y0, y1 = round(yp(hi)), round(yp(lo))
            x0, x1 = max(0, round(x0)), min(cw, round(x1))
            if x1 <= x0 or y1 < 0 or y0 > ch:
                return
            d.rectangle((x0, max(0, y0), x1, min(ch, y1)), fill=_mix(bg, col, fill))
            for y in (y0, y1):
                if edge and 0 <= y <= ch:
                    d.line((x0, y, x1, y), fill=_mix(bg, col, edge))

        def level(z, x0, x1, side, fill=0.12):
            box(z[0], z[1], x0, x1, c["res" if side > 0 else "sup"], fill, 0.35)

        def swing_line(price, t0, t1, col, dotted=False):
            """A swing's level from its candle to another moment (None: the edge)."""
            y = round(yp(price))
            x0 = max(0, round(x_at(t0) + slot / 2))
            x1 = cw if t1 is None else min(cw, round(x_at(t1)))
            if 0 <= y <= ch and x1 > x0:
                if dotted:
                    self._dotted_h(d, y, x0, x1, col)
                else:
                    d.line((x0, y, x1, y), fill=col, width=lw)
                return x0, x1, y
            return None

        def fits(text, seg):
            """Only a line longer than its label carries one: on the higher
            timeframes both shrink to a candle or two, under the tags."""
            return seg and seg[1] - seg[0] >= self.f_small.getlength(text)

        if self.focus is not None:
            return self._draw_focus(d, x_at, yp, cw, ch, slot, box, swing_line)

        # a setup that is still forming: what the strategy is waiting for
        for side, (kind, lo, hi, t0, text) in self.setups.forming():
            if kind == "level":
                x0, y0, y1 = 0 if t0 is None else max(0, x_at(t0) - 3 * slot), max(0, yp(hi)), min(ch, yp(lo))
                level((lo, hi), x0, cw, side)
                if y1 > y0:                         # label the part in view
                    tags.append(((text,), c["res" if side > 0 else "sup"], x0 + 4 * s, (y0 + y1) / 2, "l"))
            elif kind == "entry":
                # complete, but the stop was too far: the trade as it will be, once price is back
                x0, col = max(0, round(x_at(t0))), c["down" if side > 0 else "up"]
                entry, stop = (lo, hi) if side > 0 else (hi, lo)
                box(lo, hi, x0, cw, c["down"], 0.2)
                for price, line in ((entry, c["fg"]), (stop, c["down"])):
                    self._dotted_h(d, round(yp(price)), x0, cw, _mix(bg, line, 0.8))
                    prices.append((price, line))
                out = (th / 2 + 3 * s) * (-1 if side > 0 else 1)
                tags[:0] = (((text, text.split()[0]), col, cw - 6 * s, yp(entry) + out, "r"),    # these first
                            (("Stop",), c["down"], cw - 6 * s, yp(stop) + out, "r"))
            else:
                col = c["fg"] if kind == "bos" else c["bsl" if side > 0 else "ssl"]
                seg = swing_line(lo, t0, None, _mix(bg, col, 0.75), dotted=kind == "pool")
                if seg and kind == "bos":           # by its swing: the newest candles stay free
                    tags.append(((text, "BOS"), col, seg[0], seg[2] + (th / 2 + 2 * s) * side, "l"))
                elif seg:
                    tags.append(((text,), col, cw - 34 * s, seg[2] - (th / 2 + 2 * s) * side, "r"))

        name = {st.key: st.name for st in self.setups.strategies}
        open_now = self.setups.active()
        for su in self.setups.recent():
            live = any(su is o for o in open_now)
            xe = x_at(su.time)
            xz = cw if live else max(x_at(su.closed_t or su.time), xe + 10 * s)
            if xz < 0 or x_at(su.level_t) > cw:
                continue
            sell = su.side > 0
            level(su.level, x_at(su.level_t) - 3 * slot, xz, su.side, 0.12 if live else 0.08)
            # the trade: risk and reward from the entry candle's close
            box(*sorted((su.entry, su.stop)), xe, xz, c["down"], 0.3 if live else 0.2)
            box(*sorted((su.entry, su.target)), xe, xz, c["up"], 0.26 if live else 0.16)
            ye = round(yp(su.entry))
            if 0 <= ye <= ch and xz > 0 and xe < cw:
                d.line((max(0, round(xe)), ye, min(cw, round(xz)), ye), fill=_mix(bg, c["fg"], 0.7), width=lw)
            # the broken level, solid up to the break and dotted to the entry
            col = _mix(bg, c["fg"], 0.75)
            seg = swing_line(su.bos, su.bos_from, su.bos_t, col)
            swing_line(su.bos, su.bos_t, su.time, _mix(bg, c["fg"], 0.45), dotted=True)
            if fits("BOS", seg):
                d.text(((seg[0] + seg[1]) / 2, seg[2] + (2 if sell else -2) * s), "BOS", font=self.f_small,
                       fill=col, anchor="mt" if sell else "mb")
            # liquidity the retest took
            if su.sweep is not None:
                col = c["bsl" if sell else "ssl"]
                seg = swing_line(su.sweep, su.sweep_from, su.sweep_t, _mix(bg, col, 0.8), dotted=True)
                if seg:
                    rr = round(2.5 * s)
                    d.ellipse((seg[1] - rr, seg[2] - rr, seg[1] + rr, seg[2] + rr), outline=col, width=lw)
                    # ends at the sweep, so it stays clear of the entry's tag
                    text = f"{su.sweep_name} swept" if su.sweep_name else "swept"
                    text = text if fits(text, seg) else "swept"
                    if fits(text, seg):
                        d.text((seg[1] + rr, seg[2] + (-3 if sell else 3) * s), text, font=self.f_small,
                               fill=col, anchor="rb" if sell else "rt")
            # what it was and how it went, outside the stop
            texts = (f"{su.word} \u00b7 {name.get(su.strategy, 'Setup')}", su.word)
            if su.status != "active":
                v = self.panes["setups"].pips(su.pips())
                texts = (f"{texts[0]} \u00b7 {v}", v)
            y = yp(su.stop) + (-(th / 2 + 3 * s) if sell else th / 2 + 3 * s)
            tags.append((texts, c["down" if sell else "up"], xe, y, "l"))
            if live:
                prices += [(su.entry, c["fg"]), (su.stop, c["down"]), (su.target, c["up"])]
                tags.append(((f"Stop {su.risk:.0f} pips", "Stop"), c["down"], cw - 6 * s,
                             yp(su.stop) + (th / 2 + 3 * s) * (1 if sell else -1), "r"))
                tags.append(((f"Target {su.reward:.0f} pips", "Target"), c["up"], cw - 6 * s,
                             yp(su.target) + (th / 2 + 3 * s) * (-1 if sell else 1), "r"))
        return tags, prices

    def _draw_focus(self, d, x_at, yp, cw, ch, slot, box, swing_line):
        """The setup on show, step by step: the main level, the break, the retest,
        the entry candle and the trade. Returns tags and prices like _draw_setups."""
        c, s, bg, su = self.c, self.s, self.c["bg"], self.focus
        sell, sec = su.side > 0, TF_SECONDS[self.tf]
        away, along = ("up", "down") if sell else ("down", "up")      # from the entry: stop, target
        lw, row = max(1, round(s)), round(16 * s)
        tags = []
        if not self._reaches_setup():
            return [((f"No {self.tf} candles from that day",), c["dim"], 5 * s, 38 * s, "l")], []

        # the main level, across the chart like any support or resistance
        lo, hi, tests, _ = su.level
        col = c["res" if sell else "sup"]
        box(lo, hi, -9, cw + 9, col, 0.17, 0.6)
        y = yp(lo) - row * 0.7 if sell else yp(hi) + row * 0.7        # inside, at the edge it held at
        if y < 34 * s:                                                 # ...unless the caption is there
            y = yp(lo) + row * 0.7
        tags.append(((f"{su.zone} \u00b7 {tests} tests",), col, 5 * s, y, "l"))
        if su.ahead:                                                   # why its target is a small one
            lo, hi = su.ahead[:2]
            col = c["sup" if sell else "res"]
            box(lo, hi, -9, cw + 9, col, 0.1, 0.45)
            tags.append(((f"{su.next_zone} ahead",), col, 5 * s, yp(su.ahead_at) + row * (0.7 if sell else -0.7), "l"))

        # the trade, from the entry candle's close, and its prices on to the axis
        live = su.status == "active"
        xe = x_at(su.time)
        xz = cw if live else max(x_at(su.closed_t), xe + 10 * s)
        box(*sorted((su.entry, su.stop)), xe, xz, c["down"], 0.3)
        box(*sorted((su.entry, su.target)), xe, xz, c["up"], 0.24)
        prices = [(su.entry, c["fg"]), (su.stop, c["down"]), (su.target, c["up"])]
        for price, col in prices:
            y = round(yp(price))
            if 0 <= y <= ch and xe < cw:
                x = min(cw, max(0, round(xz)))
                d.line((max(0, round(xe)), y, x, y), fill=_mix(bg, col, 0.8), width=lw)
                self._dotted_h(d, y, x, cw, _mix(bg, col, 0.5))
        for text, short, price, col, side in (
                (f"Stop {su.risk:.0f} pips", "Stop", su.stop, c["down"], away),
                (f"Target {su.reward:.0f} pips \u00b7 {su.ratio}", "Target", su.target, c["up"], along)):
            line, out = yp(price), row * 0.65 * (1 if side == "down" else -1)
            y = line + out
            if 0 <= line <= ch:                  # a line in view keeps its label: beyond it or, where
                y = tuple(min(max(v, row * 0.5), ch - row * 0.5)      # that is taken, on the near side
                          for v in (line + out, line - out))
            tags.append(((text, short), col, cw - 5 * s, y, "r"))
        # the entry, where it isn't its candle's close. Its tag stands beyond the stop:
        # price hasn't been there since the retest, so it covers no candle. It reaches
        # to the right and the retest's to the left: the two are often close together
        small = sec <= TF_SECONDS[su.tf]
        if su.candle_t and small:
            tags.append(((f"Price back \u00b7 {su.word}",), c["down" if sell else "up"], xe, yp(su.stop),
                         away + ">"))
        elif not small:
            tags.append(((f"{su.word} {self.fmt(su.entry)}",), c["down" if sell else "up"], xe,
                         yp(su.stop), away))
        ended = []                               # goes last: where it's crowded, the steps come first
        if not live:
            won = su.status == "target"
            ended.append((("Target hit" if won else "Stopped out",), c["up" if won else "down"], xz,
                          yp(su.target if won else su.stop), along if won else away))
        if not small:                            # its steps share a candle or two here
            return tags + ended, prices

        # the break: the swing's level up to the close beyond it, then up to the entry
        seg = swing_line(su.bos, su.bos_from, su.bos_t, c["fg"])
        swing_line(su.bos, su.bos_t, su.time, _mix(bg, c["fg"], 0.6), dotted=True)
        if seg:
            for k in range(1, max(2, round(1.6 * s))):
                d.line((seg[0], seg[2] + k, seg[1], seg[2] + k), fill=c["fg"])
            tags.append((("BOS",), c["fg"], (seg[0] + seg[1]) / 2, seg[2], along))

        def extreme(t0, t1, high):
            """Where the highest (or lowest) candle between two moments ends."""
            t = self.rates["time"].astype(np.int64)
            a, b = (int(k) for k in np.searchsorted(t, (t0, t1)))
            v = self.rates["high" if high else "low"][a:b]
            if not len(v):
                return None
            k = int(v.argmax() if high else v.argmin())
            return x_at(int(t[a + k])) + slot / 2, yp(float(v[k]))

        # liquidity the retest took, the retest itself, the candle that completed it
        # and, if its stop was too far from there, the wait for a better price
        if su.sweep is not None:
            col = c["bsl" if sell else "ssl"]
            seg = swing_line(su.sweep, su.sweep_from, su.sweep_t, _mix(bg, col, 0.9), dotted=True)
            if seg:
                rr = round(2.5 * s)
                d.ellipse((seg[1] - rr, seg[2] - rr, seg[1] + rr, seg[2] + rr), outline=col, width=lw)
                tags.append(((f"{su.sweep_name or ('High' if sell else 'Low')} swept",), col,
                             seg[1], seg[2], away))
        t1, col = su.candle_t or su.time, c["down" if sell else "up"]
        t0 = t1 - TF_SECONDS[su.tf]
        top, end = extreme(su.retest_t - TF_SECONDS[su.tf], t1, sell), extreme(t0, t1, not sell)
        if top:
            tags.append((("Retest",), c["tab_on"], *top, away + ("<" if su.candle_t else "")))
        if end:
            far = extreme(t0, t1, sell)[1]
            gap = round(3 * s)
            d.rectangle((round(x_at(t0)), round(min(far, end[1])) - gap,
                         round(x_at(t1)) - 1, round(max(far, end[1])) + gap),
                        fill=_mix(bg, c["tab_on"], 0.16), outline=_mix(bg, c["tab_on"], 0.8), width=lw)
            tags.append(((su.candle if su.candle_t else f"{su.candle} \u00b7 {su.word}",), col,
                         (x_at(t0) + x_at(t1)) / 2, end[1] + gap * (1 if sell else -1), along))
        if su.candle_t:
            y = round(yp(su.entry))
            if 0 <= y <= ch:
                self._dotted_h(d, y, max(0, round(x_at(t1))), min(cw, round(xe)), _mix(bg, c["fg"], 0.8))
        return tags + ended, prices

    def _draw_caption(self, layer, d, taken, cw):
        """What the setup on show is, top left on the chart; a click closes it.
        Returns where it ends."""
        c, s, su = self.c, self.s, self.focus
        dt, tick = server_time(su.time), self.get_tick()
        parts = [su.word, f"{dt:%a %d %b}, {clock(dt)}", *su.why]
        v = su.pips(tick["bid"], tick["ask"]) if tick else su.pips()
        if v is not None:
            parts.insert(2, self.panes["setups"].pips(v))
        h, pad, x_w = round(20 * s), round(8 * s), round(7 * s)
        room = cw - pad * 4 - x_w
        while len(parts) > 3 and self.f_tag.getlength("  \u00b7  ".join(parts)) > room:
            parts.pop()
        text = "  \u00b7  ".join(parts)
        rect = (round(5 * s), round(5 * s), round(5 * s + self.f_tag.getlength(text) + pad * 3.2 + x_w),
                round(5 * s) + h)
        self._paste_pill(layer, rect, c["tab_hover"] if self.hover_focus else c["track"], 5)
        cy = (rect[1] + rect[3]) / 2
        w = d.textlength(su.word, font=self.f_tag)
        d.text((rect[0] + pad, cy), su.word, font=self.f_tag, fill=c["down" if su.side > 0 else "up"],
               anchor="lm")
        d.text((rect[0] + pad + w, cy), text[len(su.word):], font=self.f_tag, fill=c["fg"], anchor="lm")
        x, r = rect[2] - pad - x_w / 2, x_w / 2
        col = c["fg"] if self.hover_focus else c["dim"]
        for k in (-1, 1):
            d.line((x - r, cy - k * r, x + r, cy + k * r), fill=col, width=max(1, round(1.2 * s)))
        taken.append(rect)
        cx0, cy0 = self.chart[:2]
        self.focus_rect = (cx0 + rect[0], cy0 + rect[1], cx0 + rect[2], cy0 + rect[3])
        return rect[2] + round(4 * s)

    def _place_setup_tags(self, layer, d, tags, taken, cw, ch):
        """Pills for _draw_setups' tags, in the longest wording that is free to stand."""
        c, s = self.c, self.s
        big = self.focus is not None
        font, th = (self.f_tag, round(16 * s)) if big else (self.f_small, round(13 * s))
        pills = []                               # drawn last: no line crosses a label
        for texts, col, x, y, side in tags:
            if side[0] in "ud":                  # move away from its point until it stands free
                tw, k = font.getlength(texts[0]) + round(12 * s), -1 if side[0] == "u" else 1
                if not (0 <= x <= cw and 0 <= y <= ch):
                    continue
                x0 = x - {">": 6 * s, "<": tw - 6 * s}.get(side[-1], tw / 2)
                x0 = min(max(x0, 2), cw - tw - 2)
                for step in range(9):
                    yc = y + k * (th * 1.1 + step * (th + 3) * 0.5)
                    rect = (round(x0), round(yc - th / 2), round(x0 + tw), round(yc + th / 2))
                    if not _overlaps(rect, taken) and 0 <= rect[1] and rect[3] <= ch:
                        break
                else:
                    continue
                taken.append(rect)
                fill = _mix(c["bg"], col, 0.9)
                d.line((round(x), round(y) + k, round(x), round(yc)), fill=fill, width=max(1, round(s)))
                pills.append((rect, fill, texts[0], c["bg"] if col is c["fg"] else c["tab_on_fg"]
                              if col is c["tab_on"] else (255, 255, 255)))
                continue
            ys = y if isinstance(y, tuple) else (y,)
            for text, y in ((text, y) for text in texts for y in ys):
                tw = font.getlength(text) + round(10 * s)
                x0 = x if side == "l" else x - tw
                if not -tw < x0 < cw or not 0 <= y <= ch:
                    continue
                x0 = min(max(x0, 2), cw - tw - 2)
                yc = min(max(y, th / 2 + 1), ch - th / 2 - 1)
                rect = (round(x0), round(yc - th / 2), round(x0 + tw), round(yc + th / 2))
                if _overlaps(rect, taken):
                    continue
                taken.append(rect)
                pills.append((rect, _mix(c["bg"], col, 0.85), text,
                              c["bg"] if col is c["fg"] else (255, 255, 255)))
                break
        for rect, fill, text, fg in pills:
            self._paste_pill(layer, rect, fill, 4)
            d.text(((rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2), text, font=font, fill=fg, anchor="mm")

    def _spike_pill(self, img, d, up, left_limit):
        """Footer countdown to the next spike time; it doubles as the marker toggle.

        Amber tint while counting down, solid amber in the last WARN_S seconds
        and while the spike runs, grey when the markers are off.
        """
        c, s = self.c, self.s
        sp, sec = up
        hot = sec <= WARN_S
        bh, pad = round(9 * s), round(8 * s)
        font = self.f_ohlc_v
        if sec > 12 * 3600:
            # far off (over a weekend or a closed day): the day and time, not a long clock
            day = datetime.fromtimestamp(time.time() + sec, S.PKT).strftime("%a")
            text = short = f"Spike {day} {sp.label()}"
        else:
            when = "now" if sec <= 0 else f"in {countdown(sec)}"
            text, short = f"Spike {sp.label()}  {when}", when
        room = self.W - self.pad - left_limit - round(6 * s)
        if bh + pad * 3 + font.getlength(text) > room:
            text = short                                  # narrow: just the countdown
        w = round(bh + pad * 2.6 + font.getlength(text))
        h = round(20 * s)
        fy = self.footer_y
        rect = (self.W - self.pad - w + round(4 * s), round(fy - h / 2),
                self.W - self.pad + round(4 * s), round(fy + h / 2))
        self.spike_rect = rect
        if hot and self.spike_on:
            bg, fg, bolt = c["spike"], c["spike_fg"], c["spike_fg"]
        elif self.spike_on:
            bg = _mix(c["bg"], c["spike"], 0.24 if self.hover_spike else 0.14)
            fg, bolt = c["spike"], c["spike"]
        else:
            bg = c["tab_hover"] if self.hover_spike else c["track"]
            fg, bolt = c["dim"], c["faint"]
        self._paste_pill(img, rect, bg, 6)
        _bolt(d, rect[0] + pad * 0.8, fy, bh, bolt)
        d.text((rect[0] + pad * 0.8 + bh * 0.7 + round(5 * s), fy), text, font=font, fill=fg,
               anchor="lm")
