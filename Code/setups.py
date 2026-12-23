"""Trade setups: strategies that watch the market and say when a setup is complete.

A strategy is a small state machine fed with closed candles, oldest first.
It never looks ahead: a swing counts only after the candles that confirm it
have closed, so replaying history gives exactly the alerts that would have
been sent at the time, and an alert never disappears afterwards.

Trend Retest (the owner's strategy): a break of structure on the small chart, at
a main level of the big chart, in the direction of the trend.
  1. Trend     the 4H market structure sets the direction: lower highs and lower
               lows is bearish (sells only), higher highs and higher lows bullish.
               1H and 30m need not agree. Against it, they are the pullback that
               carries price to the level; the alert says which ones do agree.
  2. Level     price pulls back to a main support/resistance zone of the 4H or
               1H chart and respects it: no 15m candle closes through it.
  3. Break     the pullback fails: a 1m or 5m candle closes beyond its last swing.
  4. Retest    price leaves the level it broke, then comes back to it. (Closing
               back over it before leaving was a false break: wait for the next.)
  5. Sweep     not a condition, with one exception. A new session often runs the
               last session's high or low first, so in the first hours after
               Asia, London or New York opens a sell waits while the last
               session's high is untaken within the stop's reach (a buy: its
               low). Any other sweep is only noted.
  6. Candle    a good reversal candle on 1m or 5m closes in the trend's
               direction. That is the entry: stop beyond the retest's extreme,
               never more than 40 pips; target 100 pips.

Prices are handled "as a sell": for a buy every price is negated, so highs
become lows and one set of rules serves both directions.

SetupWatcher runs the strategies that are switched on: it replays the last week
to learn where each one stands, then feeds it every candle as it closes.
"""

import json
import os
import time
from dataclasses import asdict, dataclass, fields

import numpy as np

import symbols
from chart_popup import TF_CODE, _swings, server_offset, sr_zones
from common import DATA_DIR, save_config
from session_liquidity import TRACKED
from sessions import windows

SEC = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1H": 3600, "4H": 14400}
SELL, BUY = 1, -1                 # also the sign that turns a price into sell form
TREND_TFS = ("4H", "1H", "30m")

# stages, in order
TREND, LEVEL, BREAK, RETEST, CONFIRM, ACTIVE = range(6)


@dataclass(frozen=True)
class Rules:
    """Every number the strategy uses. The pip distances are the owner's; the
    others are in average candle ranges, so they scale with volatility."""
    stop_max: float = 40        # pips: a setup that needs a wider stop is skipped
    stop_min: float = 20        # pips: a tighter stop sits inside normal candle noise
    target: float = 100         # pips
    trend_k: int = 3            # candles each side that confirm a 30m/1H/4H swing
    level_tfs: tuple = ("4H", "1H")
    level_tests: int = 2        # rejections a zone needs (the chart's S/R zones)
    reach: float = 0.1          # a pullback has reached a zone within this many 1H ranges
    bos_tfs: tuple = ("1m", "5m")
    swing_k: int = 2            # candles each side that confirm a 5m swing
    swing_k1: int = 3           # ...and a 1m swing
    away: float = 1.0           # price must leave the broken level by this much first,
    away_bars: int = 2          # for at least this many candles,
    near: float = 0.25          # ...then return to within this much of it
    late: float = 1.0           # a break further from the main level than this many 1H
                                # candle ranges has already left without us
    entry_tfs: tuple = ("1m", "5m")
    level_h: float = 12         # hours a touched level is watched for a break
    retest_h: float = 4         # hours to wait for the retest
    confirm_h: float = 2        # hours the retest may take to print its candle
    open_h: float = 3           # hours after a session opens in which it is expected to
                                # run the last session's high or low


class Side:
    """One timeframe's candles in sell form (negated and mirrored for a buy)."""
    __slots__ = ("o", "h", "l", "c", "peak", "trough")

    def __init__(self, o, h, l, c, peak, trough):
        self.o, self.h, self.l, self.c, self.peak, self.trough = o, h, l, c, peak, trough


class Frame:
    """Closed candles of one timeframe and what the rules read from them."""

    def __init__(self, tf, rates, k, trend=False):
        self.tf, self.sec, self.k = tf, SEC[tf], k
        self.t = rates["time"].astype(np.int64)
        self.spread = rates["spread"]                               # in points
        o, h, l, c = (rates[f].astype(float) for f in ("open", "high", "low", "close"))
        self.o, self.h, self.l, self.c = o, h, l, c
        n = len(c)
        tr = h - l
        tr[1:] = np.maximum(h[1:], c[:-1]) - np.minimum(l[1:], c[:-1])
        cs = np.concatenate(([0.0], np.cumsum(tr)))
        w = np.minimum(np.arange(1, n + 1), 20)
        self.avg = (cs[1:] - cs[np.arange(1, n + 1) - w]) / w       # mean range of 20 candles
        hi, lo = np.zeros(n, bool), np.zeros(n, bool)
        hi[_swings(h, k)] = True
        lo[_swings(-l, k)] = True
        ph, pl = self._last(hi), self._last(lo)
        self.sides = {SELL: Side(o, h, l, c, ph, pl), BUY: Side(-o, -l, -h, -c, pl, ph)}
        self.is_hi, self.is_lo = hi, lo
        self.trend = structure(h, l, c, ph, pl) if trend else None
        self.zones = {}

    def _last(self, mark):
        """Per candle, the index of the newest swing confirmed by its close (-1: none)."""
        n = len(mark)
        idx = np.where(mark, np.arange(n), -1)
        out = np.full(n, -1)
        if n > self.k:
            out[self.k:] = np.maximum.accumulate(idx)[:n - self.k]
        return out

    def last(self, now):
        """Index of the newest candle closed by `now`."""
        return int(np.searchsorted(self.t, now - self.sec, side="right")) - 1

    def levels(self, i):
        """S/R zones known after candle i: [(lo, hi, tests, last test index)]."""
        z = self.zones.get(i)
        if z is None:
            a = max(0, i - 598)
            z = [(lo, hi, len(q), a + max(q)) for lo, hi, q in
                 sr_zones(self.h[a:i + 1], self.l[a:i + 1], self.c[a:i + 1]) if len(q) >= 2]
            self.zones[i] = z
        return z


def structure(h, l, c, last_hi, last_lo):
    """Market structure after each candle: SELL (lower lows), BUY (higher highs) or 0.

    The trend continues with every close beyond the last swing in its
    direction. It turns only when a candle closes beyond the swing that
    started the last leg (in a downtrend: the last lower high)."""
    n = len(c)
    out = np.zeros(n, np.int8)
    st, guard, used_hi, used_lo = 0, None, -1, -1
    for i in range(n):
        hi, lo = last_hi[i], last_lo[i]
        if st == SELL and c[i] > guard:
            st, guard, used_hi = BUY, l[max(0, used_lo):i + 1].min(), hi
        elif st == BUY and c[i] < guard:
            st, guard, used_lo = SELL, h[max(0, used_hi):i + 1].max(), lo
        elif st != BUY and lo > used_lo and c[i] < l[lo]:
            st, guard, used_lo = SELL, h[lo:i + 1].max(), lo
        elif st != SELL and hi > used_hi and c[i] > h[hi]:
            st, guard, used_hi = BUY, l[hi:i + 1].min(), hi
        out[i] = st
    return out


def good_candle(v, i, avg):
    """The reversal candle that completes a setup, in sell form: its name, or ''.

    A real candle (not much smaller than usual) that closes down, near its low,
    and takes back at least half of the pullback candle before it, in one of
    three shapes."""
    if i < 2:
        return ""
    o, h, l, c = v.o[i], v.h[i], v.l[i], v.c[i]
    o1, c1 = v.o[i - 1], v.c[i - 1]
    rng, body = h - l, o - c
    if body <= 0 or rng < 0.8 * avg or c - l > 0.35 * rng:
        return ""
    if c1 > o1 and c > (o1 + c1) / 2:
        return ""
    if c1 > o1 and c < o1 and body >= 0.5 * rng:
        return "Engulfing"                       # wipes out the last pullback candle
    if h - o >= 0.5 * rng and h >= v.h[i - 2:i].max():
        return "Rejection wick"                  # pushed to a new high and was thrown back
    if body >= 0.6 * rng and c < v.l[i - 1]:
        return "Strong close"                    # drives through the last candle's low
    return ""


@dataclass
class Setup:
    """A completed setup. Prices are real prices, times broker-server seconds."""
    side: int
    time: int                    # close of the entry candle
    tf: str
    candle: str
    entry: float
    stop: float
    target: float
    pip: float
    level: tuple                 # (lo, hi, tests, tf) of the main level
    level_t: int                 # when price reached it
    bos: float                   # the broken level...
    bos_from: int                # ...the swing it came from
    bos_t: int                   # ...and the close that broke it
    bos_tf: str
    retest_t: int
    sweep: float = None          # liquidity taken on the way...
    sweep_from: int = None       # ...the high or low it rested beyond
    sweep_t: int = None
    sweep_name: str = ""         # "Asia high"; "" for a small swing
    trends: tuple = ()           # 4H, 1H and 30m at the entry
    candle5: float = 0           # average 5m candle at the time, in pips
    fast: bool = False           # ...which was wider than the widest stop allowed
    status: str = "active"       # active / target / stopped
    closed_t: int = None
    strategy: str = ""
    symbol: str = ""
    alerted: bool = False        # the user was notified (else found in history)

    @property
    def key(self):
        return self.strategy, self.symbol, self.side, self.time

    @property
    def word(self):
        return "SELL" if self.side == SELL else "BUY"

    @property
    def trend_tfs(self):
        """The timeframes that trend its way: '4H + 1H'."""
        return " + ".join(tf for tf, d in zip(TREND_TFS, self.trends) if d == self.side)

    @property
    def why(self):
        """What speaks for it, in a few words: ['4H + 1H trend', 'Asia high swept']."""
        return ([f"{self.trend_tfs} trend"] if self.trend_tfs else []) + (
            [f"{self.sweep_name} swept"] if self.sweep_name else [])

    @property
    def risk(self):
        return abs(self.stop - self.entry) / self.pip

    @property
    def reward(self):
        return abs(self.target - self.entry) / self.pip

    def pips(self, bid=None, ask=None):
        """Result in pips: final once closed, else at the current price."""
        if self.status != "active":
            return self.reward if self.status == "target" else -self.risk
        if bid is None:
            return None
        return ((self.entry - ask) if self.side == SELL else (bid - self.entry)) / self.pip

    def hit(self, high, low, spread):
        """'stopped' / 'target' if a candle (bid prices) closes the trade, else ''.
        Both inside one candle counts as the stop."""
        if self.side == SELL:                     # a sell is closed at the ask
            stopped, done = high + spread >= self.stop, low + spread <= self.target
        else:
            stopped, done = low <= self.stop, high >= self.target
        return "stopped" if stopped else "target" if done else ""


@dataclass
class Pool:
    """A past session's high or low: stops rest beyond it until price takes it."""
    name: str                    # "Asia high"
    price: float                 # in sell form
    at: int                      # its candle
    opened: int                  # when the session after it opened
    taken: int = None            # close of the first candle that went beyond it


class TrendRetest:
    """The state machine. Feed it with on_bar() for every closed 5m and 1m
    candle in time order (5m first when both close together). offset is the
    broker's server time minus UTC: it places the trading sessions."""

    def __init__(self, pip, rules, offset=0):
        self.pip, self.r, self.offset = pip, rules, offset
        self.side, self.trends = 0, (0, 0, 0)
        self.live = None
        self.pools = {SELL: [], BUY: []}     # the last two sessions' Pools, newest first
        self.next_open = 0                   # when the next session opens (UTC)
        self._start()

    def frame(self, tf, rates):
        trend = tf in TREND_TFS
        k = self.r.trend_k if trend else self.r.swing_k1 if tf == "1m" else self.r.swing_k
        return Frame(tf, rates, k, trend)

    def _start(self):
        self.stage = LEVEL if self.side else TREND
        self.level = self.level_t = self.next_level = None
        self.bos = self.bos_from = self.bos_t = self.bos_tf = self.peak = None
        self.trigger = {}                    # tf -> (price, time) of the swing to break
        self.retest_t, self.far = None, False
        self._no_sweep()

    def _no_sweep(self):
        self.sweep = None                    # (price, candle, time, name) the retest has taken
        self.wait_for = None                 # the Pool that should be swept first

    def _levels(self, F, t):
        """Main levels in sell form: (lo, hi, tests, tf)."""
        out = []
        for tf in self.r.level_tfs:
            for lo, hi, q, _ in F[tf].levels(F[tf].last(t)):
                if q >= self.r.level_tests:
                    out.append((lo, hi, q, tf) if self.side == SELL else (-hi, -lo, q, tf))
        return out

    # candles ------------------------------------------------------------------
    def on_bar(self, F, tf, i, spread=0.0):
        """Advance by one closed candle; returns a Setup when one completes."""
        f = F[tf]
        t = int(f.t[i]) + f.sec
        fine = tf == ("1m" if "1m" in F else "5m")   # the candles that follow price: a 5m
        # candle's high may date from before the break, its 1m candles are in order
        if t - self.offset >= self.next_open:
            self._session_opened(F["5m"], t)
        if fine:
            for side, pools in self.pools.items():
                for p in pools:
                    if p.taken is None and f.sides[side].h[i] > p.price:
                        p.taken = t
        if self.live is not None:
            return None
        if tf == "5m":
            self.trends = tuple(int(F[k].trend[F[k].last(t)]) for k in TREND_TFS)
            side = self.trends[0]            # the biggest timeframe leads
            self.avg1h = F["1H"].avg[F["1H"].last(t)]
            if side != self.side:
                self.side = side
                self._start()
        if not self.side or i < 3:
            return None
        r, v = self.r, f.sides[self.side]
        h, l, c = v.h[i], v.l[i], v.c[i]
        avg5 = F["5m"].avg[i if tf == "5m" else F["5m"].last(t)]

        if self.stage == LEVEL:
            if tf == "5m":
                self._look_for_level(F, v, i, t)
            return None

        # the level has to hold: a 15m close through it means it broke
        if tf == "5m" and self.stage >= BREAK:
            k = F["15m"].last(t)
            if F["15m"].sides[self.side].c[k] > self.level[1] and F["15m"].t[k] >= self.level_t - 900:
                self._start()
                self._look_for_level(F, v, i, t)
                return None

        if self.stage == BREAK:
            if t - self.level_t > r.level_h * 3600:
                self._start()
            elif tf in r.bos_tfs:
                self._look_for_break(v, f, i, t)
            return None

        if tf == "5m" and c > self.peak:
            # a 5m close beyond the last lower high: not a retest or a sweep, the
            # structure turned back, so the next break is what counts. (1m closes
            # don't: a sweep often spends minutes up there.)
            self.stage = BREAK
            self._no_sweep()
            return None

        if self.stage == RETEST:
            if fine:
                self.low = min(self.low, l)
            if (fine and self.far and h >= self.bos - r.near * self.unit
                    and t > self.bos_t + r.away_bars * SEC[self.bos_tf]):
                self.stage, self.retest_t, self.top = CONFIRM, t, h
            elif tf == self.bos_tf and not self.far and c > self.bos:
                self.stage = BREAK           # closed back before it got away: a false break
                return None
            else:
                self.far = self.far or self.bos - self.low >= r.away * self.unit
                gone = self.bos - self.low >= r.target * self.pip
                if gone or t - self.bos_t > r.retest_h * 3600:
                    self._start()
                elif tf in r.bos_tfs:
                    self._look_for_break(v, f, i, t)       # a newer, closer break
                return None

        # in the retest: liquidity first, then the candle
        if fine:
            self.top, self.low = max(self.top, h), min(self.low, l)
        if self.bos - self.low >= r.target * self.pip:
            self._start()                                     # the move ran without us
            return None
        if t - self.retest_t > r.confirm_h * 3600:
            self._start()
            return None
        if fine:
            self._watch_liquidity(F, t, c)
        if tf not in r.entry_tfs or self.wait_for is not None or f.t[i] < self.bos_t:
            return None
        held = self.bos if self.sweep is None else self.sweep[0]
        if c >= held or v.h[i - 1:i + 1].max() < held - r.near * self.unit:
            return None               # not back below the level yet, or no longer at it
        name = good_candle(v, i, f.avg[i])
        if not name:
            return None
        entry = c if self.side == SELL else c - spread        # a buy pays the ask
        stop = max(self.top + max(0.05 * avg5, 1 * self.pip) + (spread if self.side == SELL else 0),
                   entry + r.stop_min * self.pip)
        if stop - entry > r.stop_max * self.pip:
            return None
        return self._complete(t, tf, name, entry, stop, avg5 / self.pip)

    def _session_opened(self, f5, t):
        """Asia, London or New York has opened: note the high and low of the two
        sessions before it. A session's range ends where the next one opens."""
        names, utc = dict(TRACKED), t - self.offset
        opens = [(int(w.start) + self.offset, names[w.session.key])
                 for w in windows(utc, 5, 4) if w.session.key in names]
        past = [o for o in opens if o[0] <= t]
        self.next_open = opens[len(past)][0] - self.offset
        self.pools = {SELL: [], BUY: []}
        for (t0, name), (t1, _) in ((past[-2], past[-1]), (past[-3], past[-2])):
            a, b, n = (int(x) for x in np.searchsorted(f5.t, (t0, t1, t - f5.sec + 1)))
            if b - a < 12:                   # a holiday: nothing to speak of was traded
                continue
            for side, word in ((SELL, "high"), (BUY, "low")):
                h = f5.sides[side].h
                j = a + int(h[a:b].argmax())
                p = Pool(f"{name} {word}", float(h[j]), int(f5.t[j]), t1)
                over = np.flatnonzero(h[b:n] > p.price)
                if len(over):
                    p.taken = int(f5.t[b + over[0]]) + f5.sec
                self.pools[side].append(p)

    def _look_for_level(self, F, v, i, t):
        """A main level this candle reached from the other side, with no 15m close
        through it in the last two hours."""
        came = v.c[max(0, i - 24):i].min()
        k = F["15m"].last(t)
        held = max(F["15m"].sides[self.side].c[max(0, k - 7):k + 1].max(), v.c[i])
        levels = self._levels(F, t)
        high = v.h[i] + self.r.reach * self.avg1h
        hit = [z for z in levels if came < z[0] <= high and held <= z[1]]
        if hit:
            self.level = max(hit, key=lambda z: (z[2] * (2 if z[3] == "4H" else 1)))
            self.level_t, self.stage, self.trigger = t, BREAK, {}
        self.next_level = min((z for z in levels if z[0] > v.c[i]), key=lambda z: z[0], default=None)

    def _look_for_break(self, v, f, i, t):
        """A close beyond the last swing of the pullback."""
        j = v.trough[i]
        if j < 0:
            return
        self.trigger[f.tf] = (v.l[j], int(f.t[j])) if v.c[i] >= v.l[j] else None
        if not v.c[i] < v.l[j] <= v.c[i - 1]:
            return
        if self.stage == RETEST and v.l[j] >= self.bos:
            return
        if self.level[0] - v.l[j] > self.r.late * self.avg1h:
            return
        seg = v.h[j:i + 1]
        self.bos, self.bos_from, self.bos_t = v.l[j], int(f.t[j]), t
        self.bos_tf, self.unit = f.tf, f.avg[i]
        self.peak, self.peak_t = float(seg.max()), int(f.t[j + int(seg.argmax())])
        self.low, self.far = v.l[i], self.bos - v.l[i] >= self.r.away * f.avg[i]
        self._no_sweep()
        self.stage = RETEST

    def _watch_liquidity(self, F, t, c):
        """Stops rest above the highs between the break and the retest, and above
        the last sessions' highs. Note the highest one the retest has taken. Only
        one is worth waiting for: the last session's, while a new session is
        opening and our own stop would sit within its reach."""
        pools = {self.peak: (self.peak_t, "")}
        for tf in ("5m", "1m"):
            if tf in F:
                f = F[tf]
                v, mark = f.sides[self.side], f.is_hi if self.side == SELL else f.is_lo
                a, n = int(np.searchsorted(f.t, self.peak_t)), f.last(t)
                for j in range(a, n - f.k + 1):
                    if mark[j] and int(f.t[j]) + f.sec <= self.retest_t - 60:
                        pools[float(v.h[j])] = (int(f.t[j]), "")
        for p in self.pools[self.side]:
            if p.taken is None or p.taken >= self.retest_t:
                pools[p.price] = (p.at, p.name)
        top = max((x for x in pools if self.bos < x < self.top), default=None)
        if top is not None and (self.sweep is None or top > self.sweep[0]):
            self.sweep = (top, pools[top][0], t, pools[top][1])
        self.wait_for = next((p for p in self.pools[self.side] if p.taken is None
                              and t - p.opened <= self.r.open_h * 3600
                              and p.price <= c + self.r.stop_max * self.pip), None)

    def _swept(self, c):
        """The liquidity to name at price c: (price, candle, time, name) or None.
        A session's, if this pullback ran it and price is back inside; else what
        the retest has taken."""
        for p in self.pools[self.side]:
            if p.taken and p.taken >= self.level_t - 3600 and c < p.price:
                return p.price, p.at, p.taken, p.name
        return self.sweep

    def real(self, p):
        """A sell-form price as a real one."""
        return None if p is None else float(p * self.side)

    def real_level(self, z):
        """A sell-form (lo, hi, tests, tf) level with real prices."""
        lo, hi, q, tf = z
        return (float(lo), float(hi), q, tf) if self.side == SELL else (float(-hi), float(-lo), q, tf)

    def _complete(self, t, tf, name, entry, stop, candle5):
        swept = self._swept(entry) or (None, None, None, "")
        self.live = Setup(
            side=self.side, time=t, tf=tf, candle=name, entry=self.real(entry), stop=self.real(stop),
            target=self.real(entry - self.r.target * self.pip), pip=self.pip,
            level=self.real_level(self.level), level_t=self.level_t,
            bos=self.real(self.bos), bos_from=self.bos_from, bos_t=self.bos_t, bos_tf=self.bos_tf,
            retest_t=self.retest_t, sweep=self.real(swept[0]), sweep_from=swept[1], sweep_t=swept[2],
            sweep_name=swept[3], trends=self.trends, candle5=float(candle5),
            fast=bool(candle5 > self.r.stop_max))
        self.stage = ACTIVE
        return self.live

    def track(self, high, low, t, spread=0.0):
        """Follow the open setup through a candle (or a tick: high = low = bid).
        Returns it when it reaches its stop or target."""
        su = self.live
        if su is None or t <= su.time:
            return None
        how = su.hit(high, low, spread)
        if not how:
            return None
        su.status, su.closed_t = how, t
        self.live = None
        self._start()
        return su

    # for the screen -------------------------------------------------------------
    def steps(self, fmt, when):
        """Where the strategy stands: [(name, state, note, text)].

        state is "done", "now", "todo" or "none" (not needed this time); note is
        a short fact, text says what the current step waits for. fmt formats a
        price, when a server time."""
        arrow = {SELL: "▼", BUY: "▲", 0: "–"}
        sell, su = self.side == SELL, self.live
        kind = "resistance" if sell else "support"
        beyond, back = ("below", "up") if sell else ("above", "down")
        at = CONFIRM + 1 if self.stage == CONFIRM and self.wait_for is None else self.stage
        zone = lambda z: f"{fmt(z[0])} – {fmt(z[1])}"

        trend = "  ".join(f"{tf} {arrow[d]}" for tf, d in zip(TREND_TFS, self.trends))
        rows = [["Trend", trend, "Waiting for the 4H chart to show a trend"]]

        z = self.level or self.next_level
        z = su.level if su else z and self.real_level(z)
        rows.append(["Level", f"{zone(z)}  ({z[3]})" if z else "",
                     f"Waiting for a pullback {back} to {z[3]} {kind} {zone(z)}" if z else
                     f"Waiting for a pullback {back} to a main {kind}"])

        swings = [q[0] for q in self.trigger.values() if q]
        first = f" {fmt(self.real(max(swings)))}" if swings else \
            f" the last swing {'low' if sell else 'high'}"
        bos, bos_t, bos_tf = ((su.bos, su.bos_t, su.bos_tf) if su else
                              (self.real(self.bos), self.bos_t, self.bos_tf))
        rows.append(["Break", f"{fmt(bos)}  ({bos_tf}, {when(bos_t)})" if bos else "",
                     f"Holding {kind}: waiting for a 1m or 5m close {beyond}{first}"])

        rt = su.retest_t if su else self.retest_t
        rows.append(["Retest", when(rt) if rt else "",
                     (f"Broke {fmt(bos)}: waiting for price to " +
                      ("come back to it" if self.far else "move away, then come back to it"))
                     if bos else ""])

        if su:
            swept, name = su.sweep, su.sweep_name
        else:
            q = self._swept(self.low) if self.stage >= RETEST else None
            swept, name = (self.real(q[0]), q[3]) if q else (None, "")
        p = self.wait_for
        rows.append(["Sweep", f"{name or fmt(swept)} taken" if swept else f"{p.name} open" if p else "",
                     f"Retesting: waiting for the {p.name} at {fmt(self.real(p.price))} to be swept"
                     if p else ""])
        rows.append(["Candle", f"{su.candle}  ({su.tf})" if su else "",
                     f"Retesting: waiting for a {'bearish' if sell else 'bullish'} "
                     "reversal candle on 1m or 5m"])

        out = []
        for k, (name, note, text) in enumerate(rows):
            state = "done" if su or k < at else "now" if k == at else "todo"
            if name == "Sweep" and state == "done" and not swept:
                state, note = "none", "Not needed"
            if state == "todo":
                note = ""
            out.append((name, state, note, text))
        return out

    def marks(self):
        """What to draw on the chart while a setup forms: [(kind, lo, hi, from, text)]
        with kind "level", "bos" or "pool" and `from` a server time (None: all along)."""
        out = []
        if self.live is not None or not self.side:
            return out
        z = self.level or self.next_level
        if z:
            lo, hi, q, tf = self.real_level(z)
            out.append(("level", lo, hi, self.level_t,
                        f"{tf} {'resistance' if self.side == SELL else 'support'} · {q} tests"))
        if self.stage in (RETEST, CONFIRM):
            p = self.real(self.bos)
            out.append(("bos", p, p, self.bos_from,
                        "BOS · retesting" if self.stage == CONFIRM else "BOS · waiting for retest"))
        if self.stage == CONFIRM and self.wait_for:
            q = self.wait_for
            p = self.real(q.price)
            out.append(("pool", p, p, q.at, f"{q.name} · waiting for sweep"))
        return out


# Strategies ---------------------------------------------------------------------
@dataclass(frozen=True)
class Strategy:
    """An entry of the Setups tab. To add a strategy, write an engine with
    TrendRetest's methods (frame, on_bar, track, steps, marks, live) and list it."""
    key: str                     # its switch: cfg["setups"][key]
    name: str
    about: str                   # shown while it is off
    engine: type
    rules: Rules


STRATEGIES = (
    Strategy("trend_retest", "Trend Retest",
             "Break of structure at a main 4H/1H level, retest and a good candle, with the trend",
             TrendRetest, Rules()),
)
BY_KEY = {s.key: s for s in STRATEGIES}


def pip_size(info):
    """The price of one pip, or None where pips aren't used (indices, crypto...).

    Gold: $0.10, the usual meaning in gold trading, so 40 pips = $4.00. (Some
    brokers call the second decimal a pip; a 40-cent stop would sit inside a
    single 1-minute candle.)"""
    base, quote = (info.currency_base or "").upper(), (info.currency_profit or "").upper()
    if base == "XAU":
        return 0.10
    if base == "XAG":
        return 0.01
    if symbols.category(info) == "Forex":
        return 0.01 if quote in ("JPY", "HUF", "KRW", "THB") else 0.0001
    return None


# Watching the market ----------------------------------------------------------------
ORDER = ("4H", "1H", "30m", "15m", "5m", "1m")         # a new candle is fetched in this order
KEEP = {"4H": 1500, "1H": 1500, "30m": 1500, "15m": 700, "5m": 2100, "1m": 2400}
NEED = {"4H": 200, "1H": 250, "30m": 250, "15m": 60, "5m": 300, "1m": 300}
WARM_S = 7 * 86400        # history replayed when a strategy starts
WARM_M1 = 7200            # ...and the 1m candles that takes (a trading week)
CHUNK = 2400              # most candles fetched in one step
SLICE_S = 0.012           # most time one step spends replaying history
ALERT_AGE = 90            # a setup found later than this after its candle is history
RETRY_S = 15              # wait for the terminal to download missing history
LOG_MAX = 300             # alerted setups kept on disk


class Runner:
    """One strategy that is switched on: its engine, candles and setups."""

    def __init__(self, strategy, pip, offset):
        self.strategy = strategy
        self.engine = strategy.engine(pip, strategy.rules, offset)
        self.F = {}
        self.seen = {"1m": 0, "5m": 0}       # newest candle handed to the engine
        self.found = []


class SetupWatcher:
    """Runs the strategies that are switched on for the chip's symbol.

    MetaTrader5 holds the GIL while it fetches, so like SpikeClock this works
    in small steps from the chip's tick instead of a thread: step() makes at
    most one fetch or replays a few milliseconds of history."""

    def __init__(self, feed, cfg, on_setup=None, path=None):
        self.feed, self.cfg, self.on_setup = feed, cfg, on_setup
        self.path = path or os.path.join(DATA_DIR, "setups.json")
        self.log = self._read_log()          # every setup the user was alerted to
        self.now = 0                         # newest tick, server time
        self.strategies = STRATEGIES
        self.error = None                    # the last unexpected exception, for debugging
        self.reset()

    # switches -----------------------------------------------------------------
    def is_on(self, key):
        return bool((self.cfg.get("setups") or {}).get(key))

    @property
    def any_on(self):
        return any(self.is_on(s.key) for s in STRATEGIES)

    def toggle(self, key):
        on = dict(self.cfg.get("setups") or {})
        on[key] = not on.get(key)
        self.cfg["setups"] = on
        save_config(self.cfg)

    # what the screen reads ------------------------------------------------------
    def runner(self, key):
        return next((r for r in self.runners if r.strategy.key == key), None)

    def recent(self):
        """This symbol's setups, newest first: found by the strategies that are
        on, plus everything the user was alerted to earlier."""
        out = {su.key: su for su in self.log if su.symbol == self.feed.symbol}
        for r in self.runners:
            out.update((su.key, su) for su in r.found)
        return sorted(out.values(), key=lambda su: -su.time)

    def active(self):
        """Setups still on their way to the stop or target."""
        return [r.engine.live for r in self.runners if self.state == "live" and r.engine.live]

    # running --------------------------------------------------------------------
    def reset(self):
        """Forget everything learned; the next step starts from history again."""
        self.state = "off"                   # off / loading / history / unsupported / live
        self.progress = 0.0                  # of loading, 0 to 1
        self.runners, self.raw, self.slot = [], {}, {}
        self._key = self._jobs = None
        self._retry = 0.0
        self._late = 0

    def step(self, mt5, tick):
        """Advance by one small piece of work; call it on every tick of the chip."""
        f = self.feed
        if not (f.connected and f.symbol and tick):
            return
        self.now = int(tick["time"])
        on = tuple(s.key for s in STRATEGIES if self.is_on(s.key))
        key = (f.symbol, f.session, on, server_offset())
        try:
            if key != self._key:
                self.reset()
                self._key = key
                self._begin(on)
            self._work(mt5, tick)
        except Exception as exc:             # odd data must not end the watch for good:
            self.error = exc                 # start over from history in a moment
            self.state, self._retry = "history", time.time() + RETRY_S

    def _work(self, mt5, tick):
        if self.state == "loading":
            self._load(mt5)
        elif self.state == "history" and time.time() >= self._retry:
            self._plan()
        elif self.state == "live":
            for r in self.runners:           # the live price reaches stops and targets first
                su = r.engine.track(tick["bid"], tick["bid"], self.now, tick["ask"] - tick["bid"])
                if su:
                    self._save(su)
            if self._sync(mt5):
                for r in self.runners:
                    self._advance(r)

    def _begin(self, on):
        if not on:
            return
        self.pip = pip_size(self.feed.info)
        if self.pip is None:
            self.state = "unsupported"
            return
        self.point = self.feed.info.point
        self._plan()

    def _plan(self):
        """Queue the history to load."""
        self.state, self.progress, self.raw = "loading", 0.0, {}
        self.runners = [Runner(BY_KEY[k], self.pip, self._key[3]) for k in self._key[2]]
        self._jobs = [(tf, 0, KEEP[tf]) for tf in ORDER[:-1]]
        # oldest first, overlapping a little: a candle may open between two fetches
        self._jobs += [("1m", pos, CHUNK + 5) for pos in range(WARM_M1 - CHUNK, -1, -CHUNK)]
        self._total = len(self._jobs)

    def _load(self, mt5):
        if self._jobs:                       # fetch, one piece per step
            tf, pos, n = self._jobs.pop(0)
            r = mt5.copy_rates_from_pos(self.feed.symbol, TF_CODE[tf], pos, n)
            if r is not None and len(r):
                self._merge(tf, r)
            if pos == 0:
                if len(self.raw.get(tf, ())) < NEED[tf]:
                    self.state, self._retry = "history", time.time() + RETRY_S
                    return
                self.slot[tf] = int(self.raw[tf]["time"][-1]) // SEC[tf]
            self.progress = 0.3 * (1 - len(self._jobs) / self._total)
            if not self._jobs:
                t0 = max(int(self.raw["1m"]["time"][0]), self.now - WARM_S)
                for r in self.runners:
                    r.F = {tf: r.engine.frame(tf, self._closed(tf)) for tf in ORDER}
                    r.seen = {"1m": t0, "5m": t0}
            return
        end = time.perf_counter() + SLICE_S  # then replay it, a few ms per step
        if all(self._advance(r, end) for r in self.runners):
            self._settle_log()
            for tf in self.raw:
                self.raw[tf] = self.raw[tf][-KEEP[tf]:]
            self.state = "live"

    def _merge(self, tf, r):
        old = self.raw.get(tf)
        if old is not None:
            r = np.concatenate([old[old["time"] < r["time"][0]], r])
        self.raw[tf] = r

    def _closed(self, tf):
        r = self.raw[tf]
        return r[r["time"].astype(np.int64) + SEC[tf] <= self.now]

    def _sync(self, mt5):
        """After a candle closes, fetch it on every timeframe it closed on, one
        per step. True once there is something new and all of it is here."""
        stale = [tf for tf in ORDER if self.slot[tf] != self.now // SEC[tf]]
        if not stale:
            return False
        tf = stale[0]
        slot = self.now // SEC[tf]
        r = mt5.copy_rates_from_pos(self.feed.symbol, TF_CODE[tf], 0,
                                    min(slot - self.slot[tf] + 2, KEEP[tf]))
        if r is None or not len(r) or (int(r["time"][-1]) // SEC[tf] < slot and self._late < 20):
            self._late += 1                  # the terminal hasn't opened the new candle yet
            return False
        self._late = 0
        self._merge(tf, r)
        self.raw[tf] = self.raw[tf][-KEEP[tf]:]
        self.slot[tf] = slot
        for run in self.runners:
            run.F[tf] = run.engine.frame(tf, self._closed(tf))
        return len(stale) == 1

    def _advance(self, r, end=None):
        """Hand a strategy every closed candle it hasn't seen, oldest first.
        False if `end` (perf_counter) came before the last one."""
        f1, f5, e = r.F["1m"], r.F["5m"], r.engine
        i = int(np.searchsorted(f1.t, r.seen["1m"], side="right"))
        k = int(np.searchsorted(f5.t, r.seen["5m"], side="right"))
        n = len(f1.t)
        while i < n:
            if end is not None and time.perf_counter() > end:
                if r is self.runners[0]:
                    done = (f1.t[i] - f1.t[0]) / max(1, f1.t[-1] - f1.t[0])
                    self.progress = 0.3 + 0.7 * float(done)
                return False
            t, spread = int(f1.t[i]) + 60, float(f1.spread[i]) * self.point
            su = e.track(f1.h[i], f1.l[i], t, spread)
            if su:
                self._save(su)
            while k < len(f5.t) and f5.t[k] + 300 <= t:
                self._note(r, e.on_bar(r.F, "5m", k, spread))
                r.seen["5m"] = int(f5.t[k])
                k += 1
            self._note(r, e.on_bar(r.F, "1m", i, spread))
            r.seen["1m"] = int(f1.t[i])
            i += 1
        return True

    # setups -----------------------------------------------------------------------
    def _note(self, r, su):
        """A setup completed: alert once if its candle has only just closed."""
        if su is None:
            return
        su.strategy, su.symbol = r.strategy.key, self.feed.symbol
        r.found.append(su)
        k = next((k for k, old in enumerate(self.log) if old.key == su.key), None)
        if k is not None:                    # alerted before a restart
            su.alerted = True
            self.log[k] = su
        elif self.now - su.time <= ALERT_AGE:
            su.alerted = True
            self.log.append(su)
            self._save(su)
            if self.on_setup:
                self.on_setup(su)

    def _settle_log(self):
        """Alerted setups the replay didn't reach (older, or from another
        version's rules): find out how they ended."""
        for su in self.log:
            if su.status != "active" or su.symbol != self.feed.symbol or any(
                    su is r.engine.live for r in self.runners):
                continue
            tf = next((tf for tf in ("1m", "5m", "30m", "1H", "4H")
                       if int(self.raw[tf]["time"][0]) <= su.time), "4H")
            for b in self._closed(tf):
                if b["time"] >= su.time:
                    how = su.hit(b["high"], b["low"], float(b["spread"]) * self.point)
                    if how:
                        su.status, su.closed_t = how, int(b["time"]) + SEC[tf]
                        break
        self._write_log()

    def _save(self, su):
        if su.alerted:
            self._write_log()

    def _read_log(self):
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                rows = json.load(fh)["setups"]
            names = {f.name for f in fields(Setup)}
            out = [Setup(**{k: v for k, v in row.items() if k in names}) for row in rows]
            for su in out:
                su.level, su.trends = tuple(su.level), tuple(su.trends)
            return out
        except (OSError, ValueError, KeyError, TypeError):
            return []

    def _write_log(self):
        self.log = self.log[-LOG_MAX:]
        if not self.log and not os.path.exists(self.path):
            return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"setups": [asdict(su) for su in self.log]}, fh)
            os.replace(tmp, self.path)       # never leave a half-written file
        except OSError:
            pass
