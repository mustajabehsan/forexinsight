"""Forex news: the economic calendar for the coming days, from two sources.

Forex Factory  The public weekly feed (this week, and next week once it is
               published, which is usually only at the weekend). It is
               fetched on a background thread (network waits release the
               GIL, unlike MetaTrader calls), at most every REFRESH_S, and
               cached on disk. Only an anonymous GET is sent.
MT5 calendar   MetaTrader 5's built-in calendar, which runs well past Forex
               Factory's week. The MetaTrader5 Python package can't read it,
               so the ForexInsightCalendar service (mql5/) exports it every
               five minutes to the terminal's common Files folder.

Forex Factory wins for the days it covers, so the list matches its website.
MT5 fills in the days after that.
"""

import hashlib
import json
import os
import shutil
import threading
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime

from common import APP_VERSION, DATA_DIR, resource_path
from sessions import pk_clock

FEEDS = ("https://nfs.faireconomy.media/ff_calendar_thisweek.json",
         "https://nfs.faireconomy.media/ff_calendar_nextweek.json")   # 404 until published
CACHE_PATH = os.path.join(DATA_DIR, "news_cache.json")
MT5_FILE = os.path.join(os.environ.get("APPDATA", ""), "MetaQuotes", "Terminal", "Common",
                        "Files", "ForexInsight", "calendar.json")
SERVICE_NAME = "ForexInsightCalendar.ex5"
REFRESH_S = 30 * 60        # the feed asks clients not to poll it often
RETRY_S = 5 * 60           # after a failed fetch
TIMEOUT_S = 15
MT5_CHECK_S = 10           # how often the MT5 export file is checked for changes
MT5_STALE_S = 30 * 60      # an export older than this means the service isn't running
WARN_S = 5 * 60            # chip warns this long before a high-impact release
AFTER_S = 2 * 60           # ...and keeps the warning this long after it
AHEAD_S = 2 * 3600         # a new trade setup mentions a release this close (most last less)
DAY = 86400

IMPACT_RANK = {"High": 3, "Medium": 2, "Low": 1, "Holiday": 0}


@dataclass(frozen=True)
class Event:
    utc: float
    currency: str
    impact: str           # High / Medium / Low / Holiday
    title: str
    forecast: str
    previous: str
    actual: str = ""
    source: str = "ff"    # "ff" (Forex Factory) or "mt5"
    all_day: bool = False

    @property
    def rank(self):
        return IMPACT_RANK.get(self.impact, 0)


def parse(items):
    """Forex Factory feed items -> Events."""
    out = []
    for it in items or ():
        try:
            utc = datetime.fromisoformat(it["date"]).timestamp()
        except (KeyError, TypeError, ValueError):
            continue
        impact = str(it.get("impact", ""))
        out.append(Event(utc, str(it.get("country", "")).upper(), impact,
                         str(it.get("title", "")).strip(), str(it.get("forecast") or ""),
                         str(it.get("previous") or ""), all_day=impact == "Holiday"))
    return out


def parse_mt5(items):
    out = []
    for it in items or ():
        try:
            out.append(Event(float(it["utc"]), str(it.get("currency", "")).upper(),
                             str(it.get("impact", "Low")), str(it.get("title", "")).strip(),
                             str(it.get("forecast") or ""), str(it.get("previous") or ""),
                             str(it.get("actual") or ""), "mt5", bool(it.get("all_day"))))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def ff_week_end(events):
    """End (UTC) of the last Forex Factory week we hold: its weeks run Sunday
    to Saturday, New York time."""
    from sessions import SESSIONS, utc_offset
    ny = SESSIONS[3]
    end = None
    for e in events:
        local = e.utc + utc_offset(ny, e.utc)
        day = int(local // DAY)
        sunday = day - (day + 4) % 7                 # 1970-01-04 was a Sunday
        week_end = (sunday + 7) * DAY - utc_offset(ny, (sunday + 7) * DAY)
        end = week_end if end is None else max(end, week_end)
    return end


def relevant_currencies(info):
    """Currencies whose news moves a symbol. Metals, oil, indices and crypto
    quoted in dollars react to USD news; forex pairs to both legs."""
    if info is None:
        return {"USD"}
    cur = {getattr(info, a, "") or "" for a in ("currency_base", "currency_profit")}
    cur = {c.upper() for c in cur if len(c) == 3}
    known = {"USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF", "CNY"}
    rel = cur & known
    return rel or {"USD"}


def install_service(data_path):
    """Copy the calendar service into the terminal's MQL5\\Services folder
    when it is missing or outdated. Returns True when the file is in place."""
    try:
        src = resource_path(SERVICE_NAME)
        dst_dir = os.path.join(data_path, "MQL5", "Services")
        dst = os.path.join(dst_dir, SERVICE_NAME)
        if not os.path.isfile(src):
            return os.path.isfile(dst)

        def digest(p):
            with open(p, "rb") as f:
                return hashlib.sha256(f.read()).hexdigest()

        if not os.path.isfile(dst) or digest(src) != digest(dst):
            os.makedirs(dst_dir, exist_ok=True)
            shutil.copyfile(src, dst)
        return True
    except OSError:
        return False


class NewsFeed:
    def __init__(self):
        self.ff_events = []
        self.mt5_events = []
        self.updated = None        # when Forex Factory was fetched (UTC seconds)
        self.mt5_generated = None  # when the MT5 service last exported
        self.error = ""
        self._busy = False
        self._last_try = 0.0
        self._mt5_mtime = None
        self._mt5_checked = 0.0
        self._merged_key = None
        self._merged = []
        self._load_cache()
        self._check_mt5(force=True)

    # disk cache -------------------------------------------------------------
    def _load_cache(self):
        try:
            with open(CACHE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.ff_events = sorted(parse(data.get("items")), key=lambda e: (e.utc, -e.rank))
            self.updated = float(data.get("fetched_at") or 0) or None
        except (OSError, ValueError, AttributeError):
            pass

    def _save_cache(self, items):
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            tmp = CACHE_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"fetched_at": self.updated, "items": items}, f)
            os.replace(tmp, CACHE_PATH)
        except OSError:
            pass

    # MT5 export -------------------------------------------------------------
    def _check_mt5(self, force=False):
        now = time.time()
        if not force and now - self._mt5_checked < MT5_CHECK_S:
            return
        self._mt5_checked = now
        try:
            mtime = os.path.getmtime(MT5_FILE)
        except OSError:
            return
        if mtime == self._mt5_mtime:
            return
        try:
            with open(MT5_FILE, "r", encoding="utf-8", errors="replace") as f:
                data = json.load(f)
            self.mt5_events = sorted(parse_mt5(data.get("items")), key=lambda e: (e.utc, -e.rank))
            self.mt5_generated = float(data.get("generated_utc") or mtime)
            self._mt5_mtime = mtime
        except (OSError, ValueError, AttributeError):
            pass                                  # caught mid-write; next check gets it

    @property
    def mt5_running(self):
        return self.mt5_generated is not None and time.time() - self.mt5_generated < MT5_STALE_S

    # fetching ---------------------------------------------------------------
    def maybe_refresh(self):
        """Pick up a new MT5 export and start a Forex Factory fetch when due;
        never blocks."""
        self._check_mt5()
        if self._busy:
            return
        now = time.time()
        due = self.updated is None or now - self.updated >= REFRESH_S
        wait = RETRY_S if self.error else 0
        if not due or now - self._last_try < max(wait, 20):
            return
        self._busy, self._last_try = True, now
        threading.Thread(target=self._fetch, daemon=True).start()

    def _fetch(self):
        items, err = [], ""
        for i, url in enumerate(FEEDS):
            try:
                req = urllib.request.Request(url, headers={
                    "User-Agent": f"ForexInsight/{APP_VERSION}", "Accept": "application/json"})
                with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
                    data = json.loads(r.read().decode("utf-8"))
                if isinstance(data, list):
                    items += data
            except Exception as exc:          # next week's file is missing most of the week
                if i == 0:
                    err = str(exc) or exc.__class__.__name__
        if items:
            seen, uniq = set(), []
            for it in items:
                k = (it.get("date"), it.get("country"), it.get("title"))
                if k not in seen:
                    seen.add(k)
                    uniq.append(it)
            self.updated = time.time()
            self.ff_events = sorted(parse(uniq), key=lambda e: (e.utc, -e.rank))
            self.error = ""
            self._save_cache(uniq)
        else:
            self.error = err or "no data"
        self._busy = False

    # queries ----------------------------------------------------------------
    @property
    def ff_until(self):
        """Forex Factory covers everything before this UTC time (None: nothing)."""
        return ff_week_end(self.ff_events) if self.ff_events else None

    @property
    def events(self):
        """Forex Factory's weeks, then MT5 for the days after them."""
        ff, mt = self.ff_events, self.mt5_events
        key = (id(ff), id(mt))
        if key != self._merged_key:
            until = self.ff_until
            extra = [e for e in mt if until is None or e.utc >= until]
            self._merged = sorted(ff + extra, key=lambda e: (e.utc, -e.rank))
            self._merged_key = key
        return self._merged

    @property
    def loading(self):
        return self._busy and not self.events

    def select(self, currencies=None, min_rank=0, start=None, end=None):
        return [e for e in self.events
                if e.rank >= min_rank and (currencies is None or e.currency in currencies
                                           or e.currency == "ALL")
                and (start is None or e.utc >= start) and (end is None or e.utc < end)]

    def next_high(self, currencies, now=None):
        """The next (or just released) high-impact event for these currencies:
        (event, seconds until it) with seconds down to -AFTER_S, or None."""
        now = time.time() if now is None else now
        for e in self.select(currencies, 3):
            if e.utc - now > -AFTER_S and not e.all_day:
                return e, e.utc - now
        return None

    def ahead(self, currencies):
        """'USD news 6:30 PM' if a high-impact release is due soon enough to meet
        a trade that starts now, else ''. A spike on news can run any stop."""
        for e in self.select(currencies, 3, time.time(), time.time() + AHEAD_S):
            if not e.all_day:
                return f"{e.currency} news {pk_clock(e.utc)}"
        return ""
