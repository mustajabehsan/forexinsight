"""Session liquidity: the highs and lows of the last completed Asian, London
and New York sessions, and of the previous trading day.

Stops and breakout orders rest just beyond these levels (buy-side above a
high, sell-side below a low), so they are where price often reaches for
liquidity: a later session running the Asian high or low and then turning
is the classic case. Each level remembers whether price has traded through
it since the session closed (swept) and when.

All times are UTC seconds; MT5 candle times are broker-server times and are
converted with the broker's UTC offset.
"""

import time
from dataclasses import dataclass
from datetime import datetime

import numpy as np

import sessions as S

# sessions whose ranges are tracked (Sydney overlaps the Asian range)
TRACKED = (("tokyo", "Asia"), ("london", "London"), ("newyork", "NY"))
M5_BARS = 1500            # ~5 trading days: covers Monday looking back to Friday
DAY = 86400


@dataclass(frozen=True)
class Level:
    key: str              # "tokyo", "london", "newyork" or "pd" (previous day)
    name: str             # "Asia", "London", "NY", "Prev Day"
    high: bool            # True: session high (buy-side), False: low (sell-side)
    price: float
    start: float          # the session window, UTC
    end: float
    swept: float = None   # UTC of the first 5-minute candle that traded through it

    @property
    def side(self):
        return "BSL" if self.high else "SSL"

    def name_part(self, now=None):
        """'London High', 'Asia Low · Fri' (day shown when not today)."""
        text = f"{self.name} {'High' if self.high else 'Low'}"
        if self.key != "pd":
            now = time.time() if now is None else now
            day = datetime.fromtimestamp(self.start, S.PKT).date()
            if day != datetime.fromtimestamp(now, S.PKT).date():
                text += f" · {day:%a}"
        return text

    def label(self, now=None):
        """'London High · BSL', 'Asia Low · Fri · swept'."""
        return label_for([self], now)


def label_for(levels, now=None):
    """One tag for levels at the same price: 'NY Low · Mon + Prev Day Low · SSL'."""
    first = levels[0]
    tail = " · swept" if first.swept is not None else f" · {first.side}"
    return " + ".join(lv.name_part(now) for lv in levels) + tail


def group(levels, tol):
    """Levels on the same side within tol of each other, as lists."""
    out = []
    for lv in sorted(levels, key=lambda v: (v.high, v.price)):
        if out and out[-1][0].high == lv.high and abs(out[-1][0].price - lv.price) <= tol \
                and (out[-1][0].swept is None) == (lv.swept is None):
            out[-1].append(lv)
        else:
            out.append([lv])
    return out


def _first_through(utc, highs, lows, after, price, high):
    """UTC of the first candle at/after `after` that traded through price."""
    sel = utc >= after
    if not sel.any():
        return None
    hit = highs[sel] > price if high else lows[sel] < price
    if not hit.any():
        return None
    return float(utc[sel][int(np.argmax(hit))])


def compute(m5, d1, offset, now=None):
    """Levels from 5-minute candles (m5) and daily candles (d1), both MT5
    rate arrays in broker-server time; offset = server time minus UTC."""
    now = time.time() if now is None else now
    out = []
    if m5 is None or not len(m5):
        return out
    utc = m5["time"].astype("int64") - offset
    highs = m5["high"].astype(float)
    lows = m5["low"].astype(float)

    wins = S.windows(now, days_back=5, days_ahead=0)
    for key, name in TRACKED:
        done = [w for w in wins if w.session.key == key and w.end <= now]
        for w in reversed(done):                     # latest completed window with data
            sel = (utc >= w.start) & (utc < w.end)
            if not sel.any():
                continue
            hi, lo = float(highs[sel].max()), float(lows[sel].min())
            for high, price in ((True, hi), (False, lo)):
                out.append(Level(key, name, high, price, w.start, w.end,
                                 _first_through(utc, highs, lows, w.end, price, high)))
            break

    # previous trading day from the broker's daily candles
    if d1 is not None and len(d1) >= 2:
        today = int(now + offset) // DAY
        last = d1[-1] if int(d1[-1]["time"]) // DAY < today else d1[-2]   # weekend: Friday
        start = int(last["time"]) - offset
        end = start + DAY
        for high, price in ((True, float(last["high"])), (False, float(last["low"]))):
            out.append(Level("pd", "Prev Day", high, price, start, end,
                             _first_through(utc, highs, lows, end, price, high)))
    return out


def with_live(levels, price, now=None):
    """Mark levels the live price has just traded through (between refreshes)."""
    now = time.time() if now is None else now
    out = []
    for lv in levels:
        if lv.swept is None and now >= lv.end and (price > lv.price if lv.high else price < lv.price):
            lv = Level(lv.key, lv.name, lv.high, lv.price, lv.start, lv.end, now)
        out.append(lv)
    return out
