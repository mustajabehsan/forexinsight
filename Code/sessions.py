"""Forex trading sessions: when Sydney, Tokyo, London and New York are open.

Each session keeps its own local hours, so its time in Pakistan moves when
that city changes its clocks. The daylight-saving rules are written out here
(they have been stable for years) instead of depending on the tzdata package,
which Windows Python doesn't ship and the installer would have to bundle.

All times are UTC seconds.
"""

import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

PKT = timezone(timedelta(hours=5), "PKT")
DAY = 86400


@dataclass(frozen=True)
class Session:
    key: str
    name: str
    city_open: int        # local opening hour
    city_close: int       # local closing hour
    std_offset: int       # local standard time minus UTC, hours
    dst: str              # "us", "eu", "au" or "" (no daylight saving)


SESSIONS = (
    Session("sydney", "Sydney", 7, 16, 10, "au"),
    Session("tokyo", "Tokyo", 9, 18, 9, ""),
    Session("london", "London", 8, 17, 0, "eu"),
    Session("newyork", "New York", 8, 17, -5, "us"),
)


def _nth_sunday(year, month, n):
    """Date of the n-th Sunday of a month (n = -1 for the last one)."""
    if n > 0:
        first = datetime(year, month, 1, tzinfo=timezone.utc)
        return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (n - 1))
    nxt = datetime(year + month // 12, month % 12 + 1, 1, tzinfo=timezone.utc)
    last = nxt - timedelta(days=1)
    return last - timedelta(days=(last.weekday() + 1) % 7)


def dst_active(rule, utc):
    """Whether a daylight-saving rule is in effect at a UTC instant."""
    if not rule:
        return False
    y = datetime.fromtimestamp(utc, timezone.utc).year
    if rule == "us":      # 2nd Sunday of March 02:00 EST to 1st Sunday of November 02:00 EDT
        start = _nth_sunday(y, 3, 2) + timedelta(hours=7)
        end = _nth_sunday(y, 11, 1) + timedelta(hours=6)
        return start.timestamp() <= utc < end.timestamp()
    if rule == "eu":      # last Sunday of March to last Sunday of October, 01:00 UTC
        start = _nth_sunday(y, 3, -1) + timedelta(hours=1)
        end = _nth_sunday(y, 10, -1) + timedelta(hours=1)
        return start.timestamp() <= utc < end.timestamp()
    if rule == "au":      # southern hemisphere: off from 1st Sunday of April to 1st Sunday of October
        end = _nth_sunday(y, 4, 1) - timedelta(hours=8)       # 03:00 AEDT = 16:00 UTC Saturday
        start = _nth_sunday(y, 10, 1) - timedelta(hours=8)    # 02:00 AEST = 16:00 UTC Saturday
        return not (end.timestamp() <= utc < start.timestamp())
    return False


def utc_offset(session, utc):
    """The session city's offset from UTC (seconds) at a UTC instant."""
    return (session.std_offset + (1 if dst_active(session.dst, utc) else 0)) * 3600


@dataclass(frozen=True)
class Window:
    session: Session
    start: float          # UTC seconds
    end: float

    def is_open(self, now):
        return self.start <= now < self.end


def windows(now=None, days_back=1, days_ahead=7):
    """Every weekday opening of every session around now, sorted by start."""
    now = time.time() if now is None else now
    out = []
    for s in SESSIONS:
        std = s.std_offset * 3600
        local_day = (int(now) + std) // DAY
        for d in range(local_day - days_back, local_day + days_ahead + 1):
            if (d + 3) % 7 >= 5:                       # local Saturday/Sunday: no session
                continue
            guess = d * DAY + s.city_open * 3600 - std
            off = utc_offset(s, guess)
            start = d * DAY + s.city_open * 3600 - off
            end = d * DAY + s.city_close * 3600 - off
            out.append(Window(s, start, end))
    out.sort(key=lambda w: w.start)
    return out


def current(now=None):
    now = time.time() if now is None else now
    return [w for w in windows(now) if w.is_open(now)]


def next_open(now=None, session=None):
    """The next window to open (of one session, or of any)."""
    now = time.time() if now is None else now
    for w in windows(now):
        if w.start > now and (session is None or w.session.key == session.key):
            return w
    return None


def latest(session, now=None):
    """The session's window that is open now, or else the last one that closed."""
    now = time.time() if now is None else now
    best = None
    for w in windows(now):
        if w.session.key == session.key and w.start <= now:
            best = w
    return best


def overlaps(day_start, day_end, now=None):
    """Spans inside [day_start, day_end) where two or more sessions are open:
    [(start, end, (Session, ...))]."""
    ws = [w for w in windows(now if now is not None else day_start, days_back=2)
          if w.end > day_start and w.start < day_end]
    cuts = sorted({max(day_start, min(day_end, t)) for w in ws for t in (w.start, w.end)}
                  | {day_start, day_end})
    out = []
    for a, b in zip(cuts, cuts[1:]):
        if b <= a:
            continue
        open_ = tuple(w.session for w in ws if w.start <= a and w.end >= b)
        if len(open_) >= 2:
            if out and out[-1][1] == a and out[-1][2] == open_:
                out[-1] = (out[-1][0], b, open_)
            else:
                out.append((a, b, open_))
    return out


def market_open(now=None):
    """Forex trades from Sunday 17:00 to Friday 17:00 New York time."""
    now = time.time() if now is None else now
    ny = datetime.fromtimestamp(now + utc_offset(SESSIONS[3], now), timezone.utc)
    wd, h = ny.weekday(), ny.hour
    if wd == 5 or (wd == 4 and h >= 17) or (wd == 6 and h < 17):
        return False
    return True


def last_close(now=None):
    """The most recent weekly close (Friday 17:00 New York time) at or before
    now, in UTC seconds."""
    now = time.time() if now is None else now
    ny = SESSIONS[3]
    off = utc_offset(ny, now)
    local = datetime.fromtimestamp(now + off, timezone.utc)
    fri = (local - timedelta(days=(local.weekday() - 4) % 7)).replace(
        hour=17, minute=0, second=0, microsecond=0)
    if fri > local:
        fri -= timedelta(days=7)
    local_ts = fri.timestamp()
    return local_ts - utc_offset(ny, local_ts - off)


CLOSED_AFTER_S = 600    # no tick for this long: the symbol isn't trading now


def feed_closed(tick_time, now=None):
    """Whether a symbol is closed right now (weekend, holiday, daily break),
    judged from its own last tick, so it is right for every market:
    crypto trades on weekends, stocks close every evening."""
    now = time.time() if now is None else now
    return tick_time is not None and now - tick_time > CLOSED_AFTER_S


def pk_clock(utc):
    """'6:00 PM' in Pakistan time."""
    dt = datetime.fromtimestamp(utc, PKT)
    return f"{dt.hour % 12 or 12}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def span(sec):
    """'2d 5h', '3h 12m', '45m', '30s'."""
    sec = max(0, int(sec))
    h, rem = divmod(sec, 3600)
    m = rem // 60
    if h >= 24:
        return f"{h // 24}d {h % 24}h"
    if h:
        return f"{h}h {m:02d}m"
    if m:
        return f"{m}m"
    return f"{sec}s"
