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
  3. Break     from that level the pullback fails: a 5m candle closes beyond its
               last swing. (Closing well back over it: a false break, wait for
               the next.)
  4. Retest    price leaves the level it broke, then comes back to it.
  5. Sweep     not a condition, with one exception. A new session often runs the
               last session's high or low first, so in the first hours after
               Asia, London or New York opens a sell waits while the last
               session's high is untaken within the stop's reach (a buy: its
               low). Any other sweep is only noted.
  6. Candle    a good reversal candle on 5m closes back beyond the broken level.
               The stop belongs beyond the retest's extreme, and beyond a high
               just over it.
  7. Entry     at that close, if the stop is at most 40 pips away. If it is
               further, the entry waits until price has come back to 40 pips from
               the same stop, for as long as the setup holds. Target 100 pips.
The break, the retest and the candle are all read on the 5m chart, so whoever
opens it there sees what the strategy saw. (Breaks and candles of the 1m chart
counted until 1.5.1: more than half of those setups had no break on 5m at all.)

1H Trend Retest (the owner's too) is the same engine with other Rules, for the
other direction: with the 1H and 30m trend while the 4H goes the other way. So
while the 4H falls and the 1H rises, one looks for a sell and the other for a
buy. Its trades go against the big trend, so it asks for more and aims for less:
  - Trend      the 1H sets the direction, and only while the 4H trends the other
               way. The 30m and 15m have to trend with it when it enters.
  - Target     3 times the risk or, if a main 4H/1H level stands in the way,
               2 times; never more than 100 pips.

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
TREND_TFS = ("4H", "1H", "30m", "15m")          # the biggest first
ARROW = {SELL: "▼", BUY: "▲", 0: "–"}

# stages, in order
TREND, LEVEL, BREAK, RETEST, CONFIRM, ACTIVE = range(6)


@dataclass(frozen=True)
class Rules:
    """Every number the strategy uses. The pip distances are the owner's; the
    others are in average candle ranges, so they scale with volatility."""
    stop_max: float = 40        # pips: a setup that needs more waits for a better price
    stop_min: float = 20        # pips: a tighter stop sits inside normal candle noise
    target: float = 100         # pips
    charts: tuple = TREND_TFS[:3]       # the trends it looks at, the biggest first
    lead: str = "4H"            # the one it trades with. If that isn't the biggest: only while
                                # the biggest goes another way (else both find the same setups)
    agree: tuple = ()           # charts that have to trend its way too when it enters
    ratios: tuple = ()          # targets as multiples of the risk, up to `target` pips: the
                                # first one that ends before the next main level, else the last
    trend_k: int = 3            # candles each side that confirm a swing of those charts
    level_tfs: tuple = ("4H", "1H")
    level_tests: int = 2        # rejections a zone needs (the chart's S/R zones)
    reach: float = 0.1          # a pullback has reached a zone within this many 1H ranges
    held: float = 0.25          # the leg that breaks must have started within this many of it
    late: float = 1.0           # a break further from the zone than this many has left without us
    swing_k: int = 2            # candles each side that confirm a 5m swing
    back: float = 0.5           # a close back over the broken level by more than this many 5m
                                # ranges: the break has failed
    away: float = 0.5           # price must leave the broken level by this much first,
    near: float = 0.25          # ...then return to within this much of it
    level_h: float = 12         # hours a touched level is watched for a break
    retest_h: float = 4         # hours to wait for the retest
    confirm_h: float = 2        # hours from the retest to the entry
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


WICK = "Rejection wick"


def good_candle(v, i, avg):
    """The reversal candle that completes a setup, in sell form: its name, or ''.

    A real candle (not much smaller than usual) that closes near its low. Either
    it was thrown back from its high (then its body may be a little up), or it
    closes down and takes back at least half of the pullback candle before it."""
    if i < 2:
        return ""
    o, h, l, c = v.o[i], v.h[i], v.l[i], v.c[i]
    o1, c1 = v.o[i - 1], v.c[i - 1]
    rng, body = h - l, o - c
    if rng < 0.6 * avg or c - l > 0.4 * rng:
        return ""
    if h - max(o, c) >= 0.5 * rng and body >= -0.15 * rng:
        return WICK
    if body < 0.4 * rng or c1 > o1 and c > (o1 + c1) / 2:
        return ""
    if c1 > o1 and c < o1:
        return "Engulfing"                       # wipes out the last pullback candle
    return "Strong close"


@dataclass
class Setup:
    """A completed setup. Prices are real prices, times broker-server seconds."""
    side: int
    time: int                    # the entry: close of its candle, or the minute price came back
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
    peak: float = None           # where the main level turned price: the high (or low)...
    peak_t: int = None           # ...of the leg that broke, and its candle
    sweep: float = None          # liquidity taken on the way...
    sweep_from: int = None       # ...the high or low it rested beyond
    sweep_t: int = None
    sweep_name: str = ""         # "Asia high"; "" for a small swing
    trends: tuple = ()           # 4H, 1H, 30m (and 15m, if the rules use it) at the entry
    ahead: tuple = None          # the next main level, like `level`, if it is nearer than the
                                 # biggest target the rules allow
    candle_t: int = None         # close of the entry candle, if price had to come back first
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
    def zone(self):
        """The main level it formed at: '1H resistance'."""
        return f"{self.level[3]} {'resistance' if self.side == SELL else 'support'}"

    @property
    def next_zone(self):
        """The main level on its way: '4H resistance', or ''."""
        return self.ahead and f"{self.ahead[3]} {'support' if self.side == SELL else 'resistance'}" or ""

    @property
    def ahead_at(self):
        """...and where price meets it."""
        return self.ahead[1 if self.side == SELL else 0]

    def about(self, when):
        """'1H resistance, engulfing', with the candle's time if the entry came later."""
        return f"{self.zone}, {self.candle.lower()}" + (
            f" at {when(self.candle_t)}" if self.candle_t else "")

    @property
    def start(self):
        """Its first candle worth seeing: where the main level turned price."""
        return min(t for t in (self.bos_from, self.peak_t) if t)

    @property
    def against(self):
        """The biggest chart, if it trends the other way: '4H', else ''."""
        return TREND_TFS[0] if self.trends and self.trends[0] == -self.side else ""

    @property
    def why(self):
        """What it goes by, in a few words: ['4H + 1H trend', 'Asia high swept']."""
        trend = f"{self.trend_tfs} trend" + (f", against the {self.against}" if self.against else "")
        return ([trend] if self.trend_tfs else []) + (
            [f"{self.sweep_name} swept"] if self.sweep_name else [])

    @property
    def risk(self):
        return abs(self.stop - self.entry) / self.pip

    @property
    def reward(self):
        return abs(self.target - self.entry) / self.pip

    @property
    def ratio(self):
        """Risk to reward: '1:2', '1:2.5'."""
        return f"1:{round(self.reward / self.risk, 1):g}"

    def pips(self, bid=None, ask=None):
        """Result in pips: final once closed, else at the current price."""
        if self.status != "active":
            return self.reward if self.status == "target" else -self.risk
        if bid is None:
            return None
        return ((self.entry - ask) if self.side == SELL else (bid - self.entry)) / self.pip

    def hit(self, high, low, spread, t):
        """'stopped' / 'target' if a candle that closed at t (bid prices) ends the
        trade, else ''. Both inside one candle counts as the stop. In the minute
        price came back to the entry, only the stop counts: the rest of that
        candle may be older than the trade."""
        if self.side == SELL:                     # a sell is closed at the ask
            stopped, done = high + spread >= self.stop, low + spread <= self.target
        else:
            stopped, done = low <= self.stop, high >= self.target
        if self.candle_t and t <= self.time + 60:
            done = False
        return "stopped" if stopped else "target" if done else ""


@dataclass
class Order:
    """The trade a candle has completed. If its stop is too far from there, it is
    entered where stop_max reaches it, once price comes back. Prices in sell form."""
    entry: float
    touch: float                 # the bid at which that is (a buy pays the ask)
    stop: float
    target: float
    ahead: tuple                 # see Setup
    needed: float                # pips from the candle's close to the stop
    candle: str
    candle5: float
    time: int                    # close of the candle


@dataclass
class Pool:
    """A past session's high or low: stops rest beyond it until price takes it."""
    name: str                    # "Asia high"
    price: float                 # in sell form
    at: int                      # its candle
    opened: int                  # when the session after it opened
    taken: int = None            # close of the first candle that went beyond it


class TrendRetest:
    """The state machine. Feed it with on_bar() for every closed candle in time
    order; it moves on the 5m ones and looks the other charts up. Prices go to
    enter() and track() as well, by 1m candle or live. offset is the broker's
    server time minus UTC: it places the trading sessions."""

    def __init__(self, pip, rules, offset=0):
        self.pip, self.r, self.offset = pip, rules, offset
        self.side, self.trends = 0, (0,) * len(rules.charts)
        self.live = None
        self.pools = {SELL: [], BUY: []}     # the last two sessions' Pools, newest first
        self.next_open = 0                   # when the next session opens (UTC)
        self._start()

    @property
    def reads(self):
        """How it reads candles: engines that agree on this can share their Frames."""
        return type(self), self.r.trend_k, self.r.swing_k

    def frame(self, tf, rates):
        trend = tf in TREND_TFS
        return Frame(tf, rates, self.r.trend_k if trend else self.r.swing_k, trend)

    def _start(self):
        self.stage = LEVEL if self.side else TREND
        self.level = self.level_t = self.next_level = None
        self.bos = self.bos_from = self.bos_t = self.peak = self.peak_t = None
        self.trigger = None                  # the swing a close has to break
        self.retest_t, self.far, self.pulled = None, False, False
        self._no_retest()

    def _no_retest(self):
        self.sweep = None                    # (price, candle, time, name) the retest has taken
        self.wait_for = None                 # the Pool that should be swept first
        self.order = None                    # the Order that waits for a better price

    def _direction(self):
        """The side to trade: the leading chart's trend (see Rules.lead)."""
        lead = self.trends[self.r.charts.index(self.r.lead)]
        return lead if self.r.lead == self.r.charts[0] or lead != self.trends[0] else 0

    def _missing(self):
        """Charts that still have to turn its way before it may enter."""
        return [tf for tf, d in zip(self.r.charts, self.trends) if tf in self.r.agree and d != self.side]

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
        if tf != "5m":
            return None
        f = F[tf]
        t = int(f.t[i]) + f.sec
        if t - self.offset >= self.next_open:
            self._session_opened(f, t)
        for side, pools in self.pools.items():
            for p in pools:
                if p.taken is None and f.sides[side].h[i] > p.price:
                    p.taken = t
        if self.live is not None:
            return None
        self.trends = tuple(int(F[k].trend[F[k].last(t)]) for k in self.r.charts)
        self.avg1h = F["1H"].avg[F["1H"].last(t)]
        side = self._direction()
        if side != self.side:
            self.side = side
            self._start()
        if not self.side or i < 3:
            return None
        r, v = self.r, f.sides[self.side]
        h, l, c = v.h[i], v.l[i], v.c[i]

        # the level has to hold: a 15m close through it means it broke
        if self.stage >= BREAK:
            k = F["15m"].last(t)
            if F["15m"].sides[self.side].c[k] > self.level[1] and F["15m"].t[k] >= self.level_t - 900:
                self._start()
        if self.stage == LEVEL:
            self._look_for_level(F, v, i, t)
            return None

        if self.stage == BREAK:
            if t - self.level_t > r.level_h * 3600:
                self._start()
            else:
                self._look_for_break(v, f, i, t)
            return None

        # the break has to hold too: closing well back over the level, or beyond
        # the high it came from, turns the structure back
        if c > min(self.bos + r.back * self.unit, self.peak):
            self.stage = BREAK
            self._no_retest()
            return None

        self.pulled = self.pulled or c > v.o[i]        # a candle against the break: it comes back
        if self.stage == RETEST:
            if self.far and h >= self.bos - r.near * self.unit:
                self.stage, self.retest_t, self.top = CONFIRM, t, h
            else:
                self.low = min(self.low, l)
                self.far = self.far or self.bos - self.low >= r.away * self.unit
                if self.bos - self.low >= r.target * self.pip or t - self.bos_t > r.retest_h * 3600:
                    self._start()            # it ran without us, or never came back
                else:
                    self._look_for_break(v, f, i, t)       # a newer, closer break
                return None

        # in the retest: liquidity first, then the candle
        self.top, self.low = max(self.top, h), min(self.low, l)
        start = max(self.bos, self.order.entry) if self.order else self.bos
        if start - self.low >= r.target * self.pip or t - self.retest_t > r.confirm_h * 3600:
            self._start()                    # it ran without us, or took too long
            return None
        self._watch_liquidity(v, f, i, t)
        if self.wait_for is not None or self._missing():
            self.order = None                # it takes a new candle after that
            return None
        if c >= self.bos or v.h[i - 1:i + 1].max() < self.bos - r.near * self.unit:
            return None               # not back below the level yet, or no longer at it
        name = good_candle(v, i, f.avg[i])
        if not name or not (self.pulled or name == WICK):     # still falling: no retest to see
            return None
        close = c if self.side == SELL else c - spread        # a buy pays the ask
        stop = self._stop(v, f, i, close, spread if self.side == SELL else 0)
        entry = max(close, stop - r.stop_max * self.pip)
        order = Order(entry, entry + c - close, stop, *self._target(F, t, entry, stop),
                      (stop - close) / self.pip, name, f.avg[i] / self.pip, t)
        if entry > close:
            self.order = order
            return None
        return self._complete(t, order)

    def _stop(self, v, f, i, entry, spread):
        """Beyond the retest's high. Stops rest over the other highs since the
        break began, so if one is just above, ours goes beyond that one as well."""
        room = max(0.1 * f.avg[i], self.pip) + spread
        top = self.top
        for j in range(i - 1, int(np.searchsorted(f.t, self.peak_t)) - 1, -1):
            if v.h[j] > max(top, v.h[j - 1]) and v.h[j] + room - entry <= self.r.stop_max * self.pip:
                top = v.h[j]
        return max(top + room, entry + self.r.stop_min * self.pip)

    def _target(self, F, t, entry, stop):
        """The target, and the main level that comes before the biggest one allowed
        (price often turns there), if any."""
        most = self.r.target * self.pip
        if not self.r.ratios:
            return entry - most, None
        ways = [min(k * (stop - entry), most) for k in self.r.ratios]
        ahead = max((z for z in self._levels(F, t) if z[1] < entry), key=lambda z: z[1], default=None)
        room = entry - ahead[1] if ahead else np.inf
        return entry - next((w for w in ways if w <= room), ways[-1]), ahead if room < ways[0] else None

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
            self.level_t, self.stage, self.trigger = t, BREAK, None
        self.next_level = min((z for z in levels if z[0] > v.c[i]), key=lambda z: z[0], default=None)

    def _look_for_break(self, v, f, i, t):
        """A close beyond the last swing of the pullback, by a leg that came from
        the main level."""
        j = v.trough[i]
        if j < 0:
            return
        self.trigger = v.l[j] if v.c[i] >= v.l[j] else None
        if not v.c[i] < v.l[j] <= v.c[i - 1]:
            return
        if self.stage == RETEST and v.l[j] >= self.bos:
            return
        seg = v.h[j:i + 1]
        if (self.level[0] - v.l[j] > self.r.late * self.avg1h
                or self.level[0] - seg.max() > self.r.held * self.avg1h):
            return
        self.bos, self.bos_from, self.bos_t, self.unit = v.l[j], int(f.t[j]), t, f.avg[i]
        self.peak, self.peak_t = float(seg.max()), int(f.t[j + int(seg.argmax())])
        self.low, self.far = v.l[i], self.bos - v.l[i] >= self.r.away * f.avg[i]
        self.pulled = False
        self._no_retest()
        self.stage = RETEST

    def _watch_liquidity(self, v, f, i, t):
        """Stops rest above the highs since the break began, and above the last
        sessions' highs. Note the highest one the retest has taken. Only one is
        worth waiting for: the last session's, while a new session is opening and
        our own stop would sit within its reach."""
        a = int(np.searchsorted(f.t, self.peak_t))
        n = int(np.searchsorted(f.t, self.retest_t - f.sec))       # the retest's first candle
        pools = {float(v.h[j]): (int(f.t[j]), "") for j in range(a, n - 1)
                 if v.h[j] > v.h[j - 1] and v.h[j] >= v.h[j + 1]}
        for p in self.pools[self.side]:
            if p.taken is None or p.taken >= self.retest_t:
                pools[p.price] = (p.at, p.name)
        top = max((x for x in pools if self.bos < x < self.top), default=None)
        if top is not None and (self.sweep is None or top > self.sweep[0]):
            self.sweep = (top, pools[top][0], t, pools[top][1])
        self.wait_for = next((p for p in self.pools[self.side] if p.taken is None
                              and t - p.opened <= self.r.open_h * 3600
                              and p.price <= v.c[i] + self.r.stop_max * self.pip), None)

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

    def _complete(self, t, o):
        """Order o is entered at time t: at its candle's close, or later."""
        swept = self._swept(o.entry) or (None, None, None, "")
        self.live = Setup(
            side=self.side, time=t, tf="5m", candle=o.candle, entry=self.real(o.entry),
            stop=self.real(o.stop), target=self.real(o.target), pip=self.pip,
            level=self.real_level(self.level), level_t=self.level_t,
            bos=self.real(self.bos), bos_from=self.bos_from, bos_t=self.bos_t, bos_tf="5m",
            retest_t=self.retest_t, peak=self.real(self.peak), peak_t=self.peak_t,
            sweep=self.real(swept[0]), sweep_from=swept[1], sweep_t=swept[2], sweep_name=swept[3],
            trends=self.trends, ahead=o.ahead and self.real_level(o.ahead),
            candle_t=o.time if o is self.order else None, candle5=float(o.candle5),
            fast=bool(o.candle5 > self.r.stop_max))
        self.stage, self.order = ACTIVE, None
        return self.live

    def enter(self, high, low, t):
        """The price of a 1m candle that opened at t (or of a tick: high = low = bid),
        after every candle before it. Returns the Setup that waited for it, if any:
        entered in that minute, whether a live tick or the closed candle showed it."""
        o = self.order
        if o is None or t >= self.retest_t + self.r.confirm_h * 3600 + 300:
            return None                      # (too late: on_bar() ends it, but not over a weekend)
        if (high if self.side == SELL else -low) < o.touch:
            return None
        return self._complete(int(t) // 60 * 60, o)

    def track(self, high, low, t, spread=0.0):
        """Follow the open setup through a candle that closed at t (or a tick).
        Returns it when it reaches its stop or target."""
        su = self.live
        if su is None or t < su.time:        # the same second: a price just after the entry
            return None
        how = su.hit(high, low, spread, t)
        if not how:
            return None
        su.status, su.closed_t = how, t
        self.live = None
        self._start()
        return su

    # for the screen -------------------------------------------------------------
    @property
    def idle(self):
        """What has to change before it looks for a trade at all; '' if it does."""
        if self.side or self.live:
            return ""
        lead, big = self.r.lead, self.r.charts[0]
        way = ARROW[self.trends[self.r.charts.index(lead)]]
        if way == ARROW[0]:
            return f"Waiting for the {lead} chart to show a trend"
        return f"{big} {way} and {lead} {way} agree now. Starts when the {lead} turns against the {big}"

    def steps(self, fmt, when):
        """Where the strategy stands: [(name, state, note, text)].

        state is "done", "now", "todo" or "none" (not needed this time); note is
        a short fact, text says what the current step waits for. fmt formats a
        price, when a server time."""
        sell, su = self.side == SELL, self.live
        kind = "resistance" if sell else "support"
        beyond, back = ("below", "up") if sell else ("above", "down")
        at, o = self.stage, self.order
        if at == CONFIRM and self.wait_for is None:
            at = CONFIRM + (2 if o else 1)
        zone = lambda z: f"{fmt(z[0])} – {fmt(z[1])}"

        trend = "  ".join(f"{tf} {ARROW[d]}" for tf, d in zip(TREND_TFS, self.trends))
        rows = [["Trend", trend, self.idle]]

        z = self.level or self.next_level
        z = su.level if su else z and self.real_level(z)
        rows.append(["Level", f"{zone(z)}  ({z[3]})" if z else "",
                     f"Waiting for a pullback {back} to {z[3]} {kind} {zone(z)}" if z else
                     f"Waiting for a pullback {back} to a main {kind}"])

        first = f" {fmt(self.real(self.trigger))}" if self.trigger is not None else \
            f" the last swing {'low' if sell else 'high'}"
        bos, bos_t = (su.bos, su.bos_t) if su else (self.real(self.bos), self.bos_t)
        rows.append(["Break", f"{fmt(bos)}  ({when(bos_t)})" if bos else "",
                     f"Holding {z[3] if z else 'main'} {kind}: waiting for a 5m close {beyond}{first}"])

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
        candle, candle_t = (su.candle, su.candle_t or su.time) if su else (o.candle, o.time) if o else ("", 0)
        turn = " and ".join(self._missing())
        rows.append(["Candle", f"{candle}  ({when(candle_t)})" if candle else "",
                     f"Retesting {fmt(bos)}: waiting for " + (
                         f"the {turn} trend to turn {'down' if sell else 'up'} too" if turn else
                         f"a {'bearish' if sell else 'bullish'} reversal candle on 5m") if bos else ""])
        rows.append(["Entry", fmt(su.entry) if su else "",
                     f"Waiting for price to come back {back} to {fmt(self.real(o.entry))}, where the "
                     f"stop is {self.r.stop_max:.0f} pips, not {o.needed:.0f}" if o else ""])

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
        with kind "level", "bos", "pool" or "entry" (lo and hi: the entry and its
        stop) and `from` a server time (None: all along)."""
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
        if self.order:
            a, b = self.real(self.order.entry), self.real(self.order.stop)
            out.append(("entry", min(a, b), max(a, b), self.order.time,
                        f"{'SELL' if self.side == SELL else 'BUY'} waiting"))
        return out


# Strategies ---------------------------------------------------------------------
@dataclass(frozen=True)
class Strategy:
    """An entry of the Setups tab. To add a strategy, write an engine with TrendRetest's
    methods (reads, frame, on_bar, enter, track, steps, marks, live, idle) and list it."""
    key: str                     # its switch: cfg["setups"][key]
    name: str
    about: str                   # shown while it is off
    engine: type
    rules: Rules
    like: str = ""               # until its switch is used, it is on when this one is
    tag: str = ""                # marks its setups in a list with those of others


STRATEGIES = (
    Strategy("trend_retest", "Trend Retest",
             "5m break of structure at a main 4H/1H level, retest and a good candle, with the trend",
             TrendRetest, Rules(), tag="4H"),
    Strategy("trend_retest_1h", "1H Trend Retest",
             "The same with the 1H and 30m trend, while the 4H goes the other way. Target 1:3 or 1:2",
             TrendRetest, Rules(charts=TREND_TFS, lead="1H", agree=("30m", "15m"), ratios=(3, 2)),
             like="trend_retest", tag="1H"),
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
        on = self.cfg.get("setups") or {}
        return bool(on.get(key, on.get(BY_KEY[key].like)))

    @property
    def any_on(self):
        return any(self.is_on(s.key) for s in STRATEGIES)

    def toggle(self, key):
        on = {s.key: self.is_on(s.key) for s in STRATEGIES}
        on[key] = not on[key]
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

    def forming(self):
        """What the strategies are waiting for, to draw: [(side, mark)] (see marks())."""
        return [(r.engine.side, m) for r in self.runners if self.state == "live"
                for m in r.engine.marks()]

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
            stale = self._stale()
            if not stale:
                bid = tick["bid"]
                for r in self.runners:
                    self._price(r, bid, bid, self.now, self.now, tick["ask"] - bid)
            elif self._sync(mt5, stale):     # what has closed counts before the live price: it may have
                for r in self.runners:       # called an entry off, or stopped a trade while the PC slept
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
                for tf in ORDER:
                    self._read(tf)
                for r in self.runners:
                    r.seen = {"1m": t0, "5m": t0}
            return
        end = time.perf_counter() + SLICE_S  # then replay it, a few ms per step, side by side
        if all(self._advance(r, end) for r in sorted(self.runners, key=lambda r: r.seen["1m"])):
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

    def _read(self, tf):
        """Give the strategies a timeframe's closed candles. Those that read them alike
        share one Frame: finding its S/R zones is most of the work."""
        rates, made = self._closed(tf), {}
        for r in self.runners:
            way = r.engine.reads
            if way not in made:
                made[way] = r.engine.frame(tf, rates)
            r.F[tf] = made[way]

    def _stale(self):
        """Timeframes with a closed candle that hasn't been fetched yet."""
        return [tf for tf in ORDER if self.slot[tf] != self.now // SEC[tf]]

    def _sync(self, mt5, stale):
        """After a candle closes, fetch it on every timeframe it closed on, one
        per step. True once all of it is here."""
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
        self._read(tf)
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
                done = (f1.t[i] - f1.t[0]) / max(1, f1.t[-1] - f1.t[0])
                self.progress = max(self.progress, 0.3 + 0.7 * float(done))
                return False
            t, spread = int(f1.t[i]) + 60, float(f1.spread[i]) * self.point
            self._price(r, f1.h[i], f1.l[i], t - 60, t, spread)
            while k < len(f5.t) and f5.t[k] + 300 <= t:
                self._note(r, e.on_bar(r.F, "5m", k, spread))
                r.seen["5m"] = int(f5.t[k])
                k += 1
            self._note(r, e.on_bar(r.F, "1m", i, spread))
            r.seen["1m"] = int(f1.t[i])
            i += 1
        return True

    def _price(self, r, high, low, t0, t, spread):
        """Hand a strategy the prices from t0 to t: one that waits for its price may
        get it, an open one may end."""
        new = r.engine.enter(high, low, t0)
        done = r.engine.track(high, low, t, spread)
        self._note(r, new)                   # after track(): it may be over already
        if done:
            self._save(done)

    # setups -----------------------------------------------------------------------
    def _note(self, r, su):
        """A setup completed: alert once if that has only just happened."""
        if su is None:
            return
        su.strategy, su.symbol = r.strategy.key, self.feed.symbol
        r.found.append(su)
        k = next((k for k, old in enumerate(self.log) if old.key == su.key), None)
        if k is not None:                    # alerted before a restart
            su.alerted = True
            self.log[k] = su
        elif self.now - su.time <= ALERT_AGE and su.status == "active":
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
                    t = int(b["time"]) + SEC[tf]
                    how = su.hit(b["high"], b["low"], float(b["spread"]) * self.point, t)
                    if how:
                        su.status, su.closed_t = how, t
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
                su.ahead = su.ahead and tuple(su.ahead)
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
