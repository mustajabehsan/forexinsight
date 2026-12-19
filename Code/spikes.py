"""Spike times: minutes of the day when a symbol reliably bursts in activity.

Some minutes move the market almost every day regardless of news, because a
big venue opens or resumes then (gold at 05:30 UTC / 10:30 PKT, when the
Shanghai markets come back from lunch). They are learned from the symbol's
own 1-minute history instead of being hard-coded, so every symbol and broker
gets its own.

For each 1-minute candle the tick volume is compared with the median of the
30 candles before it. A minute of the day is a spike time when, over the
days in the history, that ratio is at least SPIKE_X on SPIKE_HIT of the days,
its median is at least SPIKE_X too, and the candles are typically RANGE_X
bigger than normal (more ticks without a bigger move is just spread churn). Back-to-back spike minutes are
merged into one spike that starts at the first of them.

All times here are UTC seconds; the caller removes the broker's offset.
"""

import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

import sessions as S

HISTORY_M1 = 30000     # 1-minute candles studied (about three weeks of a 23h market)
CHUNK = 2000           # candles fetched per step, so a first download never freezes the chip
BASELINE = 30          # candles before a minute that set its "normal" activity
SPIKE_X = 2.0          # activity must reach this multiple of normal...
SPIKE_HIT = 0.7        # ...on at least this share of days
RANGE_X = 1.5          # and its candles must typically be this much bigger than normal
MIN_DAYS = 8           # a minute needs this many days of history to be judged
REFRESH_S = 6 * 3600   # relearn this often (and whenever the symbol or offset changes)
WARN_S = 120           # the chip warns this long before a spike
LIVE_S = 60            # ...and while the spike minute itself is running

PKT = timezone(timedelta(hours=5), "PKT")


@dataclass(frozen=True)
class Spike:
    minute: int          # minute of the day, UTC (330 = 05:30 UTC)
    length: int          # consecutive spike minutes starting here
    days: int            # days that had this minute in the history
    hits: int            # days on which it was a spike
    vol_x: float         # median activity, as a multiple of normal
    range_x: float       # median candle range, as a multiple of normal
    move: float          # median candle range in price
    ups: int             # days the spike candle closed up
    downs: int           # ...and down

    def label(self):
        """Pakistan wall-clock time like '10:30 AM'."""
        h, m = divmod((self.minute + 5 * 60) % 1440, 60)
        return f"{h % 12 or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"

    def summary(self, fmt=lambda v: f"{v:,.2f}"):
        return (f"Spike {self.label()}  ·  {self.vol_x:.1f}× activity  ·  "
                f"{self.hits}/{self.days} days  ·  ~{fmt(self.move)} move  ·  "
                f"{self.ups}▲ {self.downs}▼")


def find_spike_times(utc, volume, high, low, open_, close):
    """Recurring spike minutes in 1-minute candles (times in UTC seconds)."""
    utc = np.asarray(utc, dtype=np.int64)
    vol = np.asarray(volume, dtype=float)
    rng = np.asarray(high, dtype=float) - np.asarray(low, dtype=float)
    body = np.asarray(close, dtype=float) - np.asarray(open_, dtype=float)
    n = len(utc)
    if n < BASELINE + 1000:
        return []

    # baseline: median of the BASELINE candles before each candle, only where
    # those candles are back to back (no session break or weekend inside)
    idx = np.arange(BASELINE, n)
    base_v = np.median(sliding_window_view(vol, BASELINE)[:-1], axis=1)
    base_r = np.median(sliding_window_view(rng, BASELINE)[:-1], axis=1)
    whole = (utc[idx] - utc[idx - BASELINE]) == BASELINE * 60
    ok = whole & (base_v > 0) & (base_r > 0)
    idx, base_v, base_r = idx[ok], base_v[ok], base_r[ok]
    vx = vol[idx] / base_v
    rx = rng[idx] / base_r
    minute = (utc[idx] % 86400) // 60

    order = np.argsort(minute, kind="stable")
    minute, vx, rx, idx = minute[order], vx[order], rx[order], idx[order]
    bounds = np.flatnonzero(np.diff(minute)) + 1
    found = {}
    for grp in np.split(np.arange(len(minute)), bounds):
        if len(grp) < MIN_DAYS:
            continue
        hits = int((vx[grp] >= SPIKE_X).sum())
        med = float(np.median(vx[grp]))
        if (hits >= SPIKE_HIT * len(grp) and med >= SPIKE_X
                and np.median(rx[grp]) >= RANGE_X):
            b = body[idx[grp]]
            found[int(minute[grp[0]])] = Spike(
                minute=int(minute[grp[0]]), length=1, days=len(grp), hits=hits, vol_x=med,
                range_x=float(np.median(rx[grp])), move=float(np.median(rng[idx[grp]])),
                ups=int((b > 0).sum()), downs=int((b < 0).sum()))

    # merge runs of spike minutes (10:30, 10:31, ...) into the first one
    out = []
    for m in sorted(found):
        if (m - 1) % 1440 in found:
            continue
        length = 1
        while (m + length) % 1440 in found:
            length += 1
        s = found[m]
        out.append(Spike(**{**s.__dict__, "length": length}))
    return out


class SpikeClock:
    """Learns the spike times of the chip's symbol and answers 'when is the next one'."""

    def __init__(self, feed, get_offset):
        self.feed = feed
        self.get_offset = get_offset     # broker server time minus UTC, in seconds
        self.spikes = []
        self.weekends = False            # does the symbol trade on Saturdays/Sundays?
        self._key = None
        self._at = 0.0
        self._job = None                 # (key, next position, chunks) while loading

    def step(self, mt5):
        """Advance learning by at most one history chunk; call it every tick.

        MetaTrader5 holds the GIL while it fetches, so a thread wouldn't help:
        the history is pulled CHUNK candles per call instead, and relearned
        when the symbol or broker offset changes, or every REFRESH_S.
        """
        if not (self.feed.connected and self.feed.symbol):
            return
        key = (self.feed.symbol, self.get_offset())
        if self._job is None or self._job[0] != key:
            if key == self._key and time.time() - self._at < REFRESH_S:
                return
            if key[0] != (self._key or (None,))[0]:
                self.spikes = []         # another symbol: don't show the old one's spikes
            self._job = (key, 0, [])
        key, pos, parts = self._job
        try:
            r = mt5.copy_rates_from_pos(key[0], mt5.TIMEFRAME_M1, pos, CHUNK)
        except Exception:
            r = None
        if r is not None and len(r):
            parts.append(r)
        if r is not None and len(r) == CHUNK and pos + CHUNK < HISTORY_M1:
            self._job = (key, pos + CHUNK, parts)
            return
        self._job = None
        self._key, self._at = key, time.time()
        if not parts:
            self.spikes = []
            return
        r = np.concatenate(parts[::-1])
        r = r[np.unique(r["time"], return_index=True)[1]]   # sorted, no seam duplicates
        utc = r["time"].astype(np.int64) - key[1]
        self.spikes = find_spike_times(utc[:-1], r["tick_volume"][:-1], r["high"][:-1],
                                       r["low"][:-1], r["open"][:-1], r["close"][:-1])
        # Trades at the weekend (crypto)? Count Saturday candles by the broker's
        # own clock, which needs no UTC offset: forex/metals have none (they
        # close Friday evening), crypto has a seventh of its candles there.
        server = r["time"].astype(np.int64)
        wd = ((server // 86400) + 3) % 7       # 1970-01-01 was a Thursday; 5 = Saturday
        self.weekends = bool((wd == 5).mean() > 0.03)

    def reset(self):
        self.spikes, self._key, self._job = [], None, None

    def minutes(self):
        return {s.minute: s for s in self.spikes}

    def at(self, utc_start, seconds):
        """The spike running at any minute of [utc_start, utc_start + seconds), if any."""
        if not self.spikes:
            return None
        m0 = (int(utc_start) % 86400) // 60
        span = max(1, int(seconds) // 60)
        for s in self.spikes:
            if (s.minute - m0) % 1440 < span or (m0 - s.minute) % 1440 < s.length:
                return s
        return None

    def upcoming(self, now=None):
        """(spike, seconds until it starts) for the next spike, or None.

        A spike that started less than LIVE_S ago is returned with a negative
        countdown, so callers can show it as running.
        """
        if not self.spikes:
            return None
        now = time.time() if now is None else now
        best = None
        for s in self.spikes:
            day = datetime.fromtimestamp(now, timezone.utc).replace(
                hour=0, minute=0, second=0, microsecond=0)
            for add in range(8):
                start = (day + timedelta(days=add, minutes=s.minute)).timestamp()
                if start - now < -LIVE_S:
                    continue
                # a symbol that rests at the weekend has no spike while it is
                # closed: Friday 17:00 to Sunday 17:00 New York time (not the UTC
                # calendar day: Sunday evening's reopen counts, Friday night doesn't)
                if not self.weekends and not S.market_open(start):
                    continue
                if best is None or start - now < best[1]:
                    best = (s, start - now)
                break
        return best


def countdown(sec):
    """'12:05', '1:12:05', or 'now' for a running spike."""
    if sec <= 0:
        return "now"
    sec = int(sec + 0.999)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"
