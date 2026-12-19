"""The flyout's Sessions and News tabs (the Chart tab lives in chart_popup.py).

Each view draws into the content area between the view switcher and the
footer, and handles its own clicks, wheel and hover. They borrow fonts,
colours and the pill sprite cache from the ChartPopup that owns them.
"""

import time
from datetime import datetime

import MetaTrader5 as mt5
from PIL import Image, ImageDraw

from chart_popup import FastDraw

import sessions as S
from common import save_config
from news import AFTER_S, relevant_currencies

WINDOW_DAYS = 1           # today only (Pakistan time)

DAY = 86400


def _mix(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def _fit(font, text, width):
    """Text cut with an ellipsis to fit a width."""
    if font.getlength(text) <= width:
        return text
    while text and font.getlength(text + "…") > width:
        text = text[:-1]
    return text + "…"


def _inside(r, x, y):
    return r[0] <= x <= r[2] and r[1] <= y <= r[3]


class _View:
    def __init__(self, popup):
        self.p = popup

    def segmented(self, img, d, x, y, h, items, selected, hover_key, font):
        """Small segmented control; returns [(key, rect)]."""
        p, c, s = self.p, self.p.c, self.p.s
        pad, gap = round(10 * s), round(2 * s)
        widths = [round(font.getlength(label) + pad * 2) for _, label in items]
        track = (x, y, x + sum(widths) + gap * 2, y + h)
        p._paste_pill(img, track, c["track"], 6)
        rects, cx = [], x + gap
        for (key, label), w in zip(items, widths):
            r = (cx, y + gap, cx + w, y + h - gap)
            if key == selected:
                p._paste_pill(img, r, c["tab_on"], 5)
            elif key == hover_key:
                p._paste_pill(img, r, c["tab_hover"], 5)
            col = (c["tab_on_fg"] if key == selected else c["fg"] if key == hover_key
                   else c["dim"])
            d.text(((r[0] + r[2]) / 2, (r[1] + r[3]) / 2), label, font=font, fill=col,
                   anchor="mm")
            rects.append((key, r))
            cx += w
        return rects

    def status(self):
        return "", None

    def press(self, x, y):
        return False

    def wheel(self, steps, x, y):
        return False

    def cursor(self, x, y):
        return ""

    def entered(self):
        pass


# Sessions ---------------------------------------------------------------------
class SessionsView(_View):
    """24-hour Pakistan-time timeline of the four forex sessions, with each
    session's status, its range on this symbol, the overlaps, spike times
    and high-impact news."""

    def __init__(self, popup):
        super().__init__(popup)
        self._rates = None
        self._rates_key = None

    def _m5(self):
        """Recent 5-minute candles of the symbol, refreshed every 30 s."""
        feed = self.p.feed
        if not (feed.connected and feed.symbol):
            return None
        key = (feed.symbol, int(time.time() // 30))
        if key != self._rates_key:
            self._rates_key = key
            try:
                self._rates = mt5.copy_rates_from_pos(feed.symbol, mt5.TIMEFRAME_M5, 0, 700)
            except Exception:
                self._rates = None
        return self._rates

    def session_range(self, w, now):
        r = self._m5()
        if r is None or not len(r):
            return None
        utc = r["time"].astype("int64") - self.p.offset()
        sel = (utc >= w.start) & (utc < min(w.end, now))
        if not sel.any():
            return None
        return float(r["high"][sel].max()), float(r["low"][sel].min())

    def status(self):
        now = time.time()
        if not S.market_open(now):
            nxt = S.next_open(now)
            when = datetime.fromtimestamp(nxt.start, S.PKT).strftime("%a") if nxt else ""
            return (f"Weekend · {nxt.session.name} opens {when} {S.pk_clock(nxt.start)}"
                    if nxt else "Weekend"), self.p.c["dim"]
        cur = S.current(now)
        nxt = S.next_open(now)
        names = " + ".join(w.session.name for w in cur) or "Between sessions"
        tail = f" · {nxt.session.name} in {S.span(nxt.start - now)}" if nxt else ""
        return names + (" open" if cur else "") + tail, self.p.c["fg"]

    def render(self, img, d, area):
        p, c, s = self.p, self.p.c, self.p.s
        x0, y0, x1, y1 = area
        now = time.time()
        day0 = (int(now) + 5 * 3600) // DAY * DAY - 5 * 3600     # Pakistan midnight
        day1 = day0 + DAY

        name_w, stat_w = round(92 * s), round(124 * s)
        tl0, tl1 = x0 + name_w, x1 - stat_w

        def tx(u):
            return tl0 + (u - day0) / DAY * (tl1 - tl0)

        # heading: date + legend
        d.text((x0, y0 + round(9 * s)),
               datetime.fromtimestamp(now, S.PKT).strftime("%A %d %B") + "  ·  Pakistan time",
               font=p.f_tab, fill=c["fg"], anchor="lm")
        if not S.market_open(now):
            d.text((x1, y0 + round(9 * s)), "Market closed for the weekend", font=p.f_axis,
                   fill=c["down"], anchor="rm")

        axis_y = y0 + round(30 * s)
        row_y0 = axis_y + round(14 * s)
        row_h = round(38 * s)
        rows_y1 = row_y0 + row_h * len(S.SESSIONS)

        # overlaps: shaded columns behind the rows (most liquid hours)
        ovs = S.overlaps(day0, day1, now)
        for a, b, ss in ovs:
            strong = {x.key for x in ss} == {"london", "newyork"}
            d.rectangle((round(tx(a)), row_y0 - round(2 * s), round(tx(b)), rows_y1),
                        fill=_mix(c["bg"], c["tab_on"], 0.13 if strong else 0.06))

        # hour grid + labels every 3 hours
        for hh in range(0, 25, 3):
            x = round(tx(day0 + hh * 3600))
            d.line((x, axis_y + round(6 * s), x, rows_y1), fill=c["grid"])
            if hh < 24:
                lab = f"{hh % 12 or 12}{'a' if hh < 12 else 'p'}"
                d.text((x, axis_y), lab, font=p.f_axis, fill=c["faint"], anchor="mm")

        # spike times (bolts) and relevant high-impact news (dots) on the axis
        from chart_popup import _bolt
        bh = round(8 * s)
        if p.spikes and p.spikes.spikes:
            for sp in p.spikes.spikes:
                u = day0 + (sp.minute * 60 - day0) % DAY     # its UTC minute inside this day
                if not p.spikes.weekends and not S.market_open(u):
                    continue                                 # no spike while the market is shut
                _bolt(d, tx(u) - bh * 0.35, axis_y + round(8 * s), bh, c["spike"])
        if p.news:
            cur = relevant_currencies(p.feed.info)
            for e in p.news.select(cur, 3):
                if day0 <= e.utc < day1:
                    x, r = tx(e.utc), round(2.6 * s)
                    yy = axis_y + round(8 * s)
                    d.ellipse((x - r, yy - r, x + r, yy + r), fill=c["down"])

        # one row per session
        for k, sess in enumerate(S.SESSIONS):
            ry = row_y0 + k * row_h
            cy = ry + row_h / 2
            col = c["s_" + sess.key]
            mine = [w for w in S.windows(now, days_back=2) if w.session.key == sess.key]
            open_w = next((w for w in mine if w.is_open(now)), None)
            for w in mine:
                if w.end <= day0 or w.start >= day1:
                    continue
                a, b = max(tx(w.start), tl0), min(tx(w.end), tl1)
                live = w is open_w
                bar_h = round(14 * s)
                rect = (round(a), round(cy - bar_h / 2), round(b), round(cy + bar_h / 2))
                p._paste_pill(img, rect, _mix(c["bg"], col, 0.85 if live else 0.32), 4)
                if live and rect[2] - rect[0] > 40 * s:
                    d.text((rect[0] + round(6 * s), cy), "OPEN", font=p.f_small,
                           fill=(255, 255, 255), anchor="lm")

            # name and the window shown for today
            show = open_w or next((w for w in mine if w.start > now), None)
            d.text((x0, cy - round(6 * s)), sess.name, font=p.f_tab,
                   fill=c["fg"] if open_w else c["dim"], anchor="lm")
            d.ellipse((x0 - round(9 * s), cy - round(9 * s), x0 - round(4 * s),
                       cy - round(4 * s)), fill=col if open_w else c["faint"])
            if show:
                same_day = day0 <= show.start < day1
                hours = f"{S.pk_clock(show.start)} – {S.pk_clock(show.end)}"
                if not same_day:
                    hours = datetime.fromtimestamp(show.start, S.PKT).strftime("%a ") + S.pk_clock(show.start)
                d.text((x0, cy + round(8 * s)), hours, font=p.f_small, fill=c["faint"],
                       anchor="lm")

            # status + this symbol's range in the current (or last) session
            sx = x1
            if open_w:
                line1, col1 = f"Open · {S.span(open_w.end - now)} left", col
            else:
                nxt = S.next_open(now, sess)
                if nxt and nxt.start - now < DAY:
                    line1 = f"Opens in {S.span(nxt.start - now)}"
                elif nxt:
                    line1 = datetime.fromtimestamp(nxt.start, S.PKT).strftime("Opens %a ") + S.pk_clock(nxt.start)
                else:
                    line1 = "Closed"
                col1 = c["dim"]
            d.text((sx, cy - round(6 * s)), line1, font=p.f_tab, fill=col1, anchor="rm")
            last = S.latest(sess, now)
            rng = self.session_range(last, now) if last else None
            if rng:
                d.text((sx, cy + round(8 * s)),
                       f"{'Range' if open_w else 'Last range'} {p.fmt(rng[0] - rng[1])}",
                       font=p.f_small, fill=c["faint"], anchor="rm")

        # now line across the timeline
        nx = round(tx(now))
        d.line((nx, axis_y + round(10 * s), nx, rows_y1), fill=c["fg"], width=max(1, round(s)))
        r = round(3 * s)
        d.ellipse((nx - r, axis_y + round(10 * s) - r, nx + r, axis_y + round(10 * s) + r),
                  fill=c["fg"])

        # footnotes: the overlap that matters and the next open
        fy = rows_y1 + round(14 * s)
        main = next((o for o in ovs if {x.key for x in o[2]} == {"london", "newyork"}), None)
        if main:
            a, b, _ = main
            state = ("now" if a <= now < b else f"in {S.span(a - now)}" if now < a else "done today")
            text = f"London + New York overlap {S.pk_clock(a)} – {S.pk_clock(b)}: most liquid hours ({state})"
            p._paste_pill(img, (x0, fy - round(8 * s), x0 + round(8 * s), fy + round(8 * s)),
                          _mix(c["bg"], c["tab_on"], 0.5), 3)
            d.text((x0 + round(14 * s), fy), _fit(p.f_axis, text, x1 - x0 - round(14 * s)),
                   font=p.f_axis, fill=c["dim"], anchor="lm")
        fy += round(20 * s)
        legend = []
        if p.spikes and p.spikes.spikes:
            legend.append(("bolt", "Spike times"))
        if p.news:
            legend.append(("dot", "High-impact news"))
        lx = x0
        for kind, text in legend:
            if kind == "bolt":
                _bolt(d, lx, fy, bh, c["spike"])
            else:
                rr = round(2.6 * s)
                d.ellipse((lx + 2 * s - rr, fy - rr, lx + 2 * s + rr, fy + rr), fill=c["down"])
            d.text((lx + round(12 * s), fy), text, font=p.f_axis, fill=c["dim"], anchor="lm")
            lx += round(12 * s) + p.f_axis.getlength(text) + round(18 * s)


# News ---------------------------------------------------------------------------
IMPACTS = (("3", "High"), ("2", "Med+"), ("0", "All"))


class NewsView(_View):
    """The week's economic calendar, filtered to the symbol's currencies and
    an impact level, scrolled so the next release is at the top."""

    def __init__(self, popup):
        super().__init__(popup)
        self.scroll = 0.0
        self.target = None            # where a wheel scroll is gliding to
        self._glide_t = None
        self.auto = True              # keep the next event in view until the user scrolls
        self.seg_rects = []
        self.hover_seg = None
        self.list_rect = (0, 0, 0, 0)
        self._content_h = 0

    # filters ------------------------------------------------------------------
    @property
    def scope(self):
        return self.p.cfg.get("news_scope", "mine")

    @property
    def impact(self):
        return str(self.p.cfg.get("news_impact", "2"))

    def currencies(self):
        return relevant_currencies(self.p.feed.info)

    def events(self):
        if not self.p.news:
            return []
        cur = None if self.scope == "all" else self.currencies()
        # today only (Pakistan time): earlier and later days are hidden
        today0 = (int(time.time()) + 5 * 3600) // DAY * DAY - 5 * 3600
        return self.p.news.select(cur, int(self.impact), today0, today0 + WINDOW_DAYS * DAY)

    def window_end(self):
        today0 = (int(time.time()) + 5 * 3600) // DAY * DAY - 5 * 3600
        return today0 + WINDOW_DAYS * DAY

    def missing_days(self):
        """Pakistan date from which the list is incomplete (Forex Factory has
        stopped and the MT5 service isn't exporting), or None."""
        n = self.p.news
        if not n or n.mt5_running:
            return None
        until = n.ff_until
        if until is None or until >= self.window_end():
            return None
        return datetime.fromtimestamp(until, S.PKT).date()

    def entered(self):
        self.auto = True
        if self.p.news:
            self.p.news.maybe_refresh()

    def status(self):
        n = self.p.news
        if not n:
            return "", None
        nxt = n.next_high(self.currencies())
        c = self.p.c
        if nxt and nxt[0].utc >= self.window_end():
            nxt = None                          # only today's releases count here
        if nxt:
            e, sec = nxt
            when = "now" if sec <= 0 else f"in {S.span(sec)}"
            return f"Next high impact: {e.currency} {e.title} {when}", c["down"] if sec < 3600 else c["fg"]
        if not S.market_open(time.time()):
            return "Market closed for the weekend · no releases", c["dim"]
        return f"No high-impact {'/'.join(sorted(self.currencies()))} news left today", c["dim"]

    # input --------------------------------------------------------------------
    def press(self, x, y):
        for key, r in self.seg_rects:
            if _inside(r, x, y):
                group, val = key
                self.p.cfg["news_scope" if group == "scope" else "news_impact"] = val
                save_config(self.p.cfg)
                self.auto = True
                return True
        return False

    def wheel(self, steps, x, y):
        if self.target is None:
            self.target = self.scroll
        self.target -= steps * 3 * 24 * self.p.s
        self.auto = False
        return True

    def cursor(self, x, y):
        self.hover_seg = next((k for k, r in self.seg_rects if _inside(r, x, y)), None)
        return "hand2" if self.hover_seg else ""

    # drawing ------------------------------------------------------------------
    def render(self, img, d, area):
        p, c, s = self.p, self.p.c, self.p.s
        x0, y0, x1, y1 = area
        now = time.time()
        if p.news:
            p.news.maybe_refresh()

        # filters
        h = round(22 * s)
        mine = " · ".join(sorted(self.currencies()))
        hov = self.hover_seg
        r1 = self.segmented(img, d, x0, y0, h, [(("scope", "mine"), mine), (("scope", "all"), "All")],
                            ("scope", self.scope), hov, p.f_small)
        start2 = r1[-1][1][2] + round(10 * s)
        r2 = self.segmented(img, d, start2, y0, h, [(("impact", k), lab) for k, lab in IMPACTS],
                            ("impact", self.impact), hov, p.f_small)
        self.seg_rects = r1 + r2
        n = p.news
        if n is None:
            note = ""
        elif n.loading:
            note = "Loading…"
        elif n.updated:
            note = ("Offline · " if n.error else "Updated ") + S.pk_clock(n.updated)
        else:
            note = "Offline"
        d.text((x1, y0 + h / 2), note, font=p.f_small, fill=c["faint"], anchor="rm")

        # list
        top = y0 + h + round(10 * s)
        self.list_rect = (x0, top, x1, y1)
        lw, lh = x1 - x0, y1 - top
        layer = Image.new("RGB", (lw, lh), c["bg"])
        ld = FastDraw(layer)
        evs = self.events()
        if not evs:
            msg = ("Loading the economic calendar…" if n and n.loading else
                   "News unavailable — check the internet connection" if n and n.error and not n.events
                   else "No news today for this filter")
            ld.text((lw / 2, lh / 2), msg, font=p.f_sub, fill=c["dim"], anchor="mm")
            img.paste(layer, (x0, top))
            return

        # rows: day headers and events
        day_h, ev_h = round(22 * s), round(26 * s)
        rows, y, last_day, next_y, now_y = [], 0, None, None, None
        nxt = next((e for e in evs if e.utc > now - AFTER_S), None)
        for e in evs:
            dt = datetime.fromtimestamp(e.utc, S.PKT)
            day = dt.date()
            if day != last_day:
                if now_y is None and e.utc > now and last_day is not None:
                    now_y = y                   # divider goes above the new day's header
                rows.append(("day", y, day))
                if nxt is e:
                    next_y = y
                y += day_h
                last_day = day
            if now_y is None and e.utc > now:
                now_y = y
            if nxt is e and next_y is None:
                next_y = y
            rows.append(("ev", y, e))
            y += ev_h
        self._content_h = y
        max_scroll = max(0, y + round(30 * s) - lh)
        if self.auto:
            # the next release near the top, with its day header / one earlier row above
            target = max_scroll if next_y is None else max(0, next_y - day_h - ev_h // 2)
            self.scroll = min(target, max_scroll)
            self.target = None
        if self.target is not None:
            # glide towards the wheel's target, eased by elapsed time
            self.target = min(max(self.target, 0), max_scroll)
            t = time.perf_counter()
            dt = min(t - (self._glide_t or t - 0.015), 0.1)
            self._glide_t = t
            self.scroll += (self.target - self.scroll) * (1 - 0.68 ** (dt / 0.015))
            if abs(self.target - self.scroll) < 0.5:
                self.scroll, self.target, self._glide_t = self.target, None, None
            else:
                p.root.after(15, p._redraw)
        self.scroll = min(max(self.scroll, 0), max_scroll)
        off = -round(self.scroll)

        today = datetime.fromtimestamp(now, S.PKT).date()
        ptr = p.pointer
        hover_y = ptr[1] - top - off if ptr and _inside(self.list_rect, *ptr) else None
        imp_col = {"High": c["down"], "Medium": (255, 152, 0), "Low": (230, 196, 60),
                   "Holiday": c["faint"]}
        time_w, cur_w = round(58 * s), round(36 * s)
        right_w = round(118 * s)
        mt5_days = {datetime.fromtimestamp(e.utc, S.PKT).date() for e in evs if e.source == "mt5"}

        def day_header(yy, day):
            diff = (day - today).days
            lab = {0: "Today", 1: "Tomorrow", -1: "Yesterday"}.get(diff, day.strftime("%A"))
            ld.rectangle((0, yy, lw, yy + day_h - 1), fill=c["bg"])
            text = f"{lab}  ·  {day.strftime('%d %b')}"
            ld.text((0, yy + day_h / 2), text, font=p.f_tab,
                    fill=c["fg"] if diff == 0 else c["dim"], anchor="lm")
            if day in mt5_days:
                ld.text((p.f_tab.getlength(text) + round(10 * s), yy + day_h / 2),
                        "MT5 calendar", font=p.f_small, fill=c["faint"], anchor="lm")
            ld.line((0, yy + day_h - 2, lw, yy + day_h - 2), fill=c["grid"])

        pinned = None
        for kind, ry, obj in rows:
            yy = ry + off
            if kind == "day" and yy <= 0:
                pinned = obj                    # the day the top of the list is in
            if yy > lh or yy + ev_h < 0:
                continue
            if kind == "day":
                day_header(yy, obj)
                continue
            e = obj
            past = e.utc <= now - AFTER_S
            cy = yy + ev_h / 2
            if hover_y is not None and ry <= hover_y < ry + ev_h:
                ld.rectangle((0, yy, lw, yy + ev_h - 1), fill=c["band"])
            if e is nxt:
                ld.rectangle((0, yy, lw, yy + ev_h - 1), fill=_mix(c["bg"], c["spike"], 0.12))
            fg = c["faint"] if past else c["fg"]
            # time
            tlabel = "All day" if e.all_day else S.pk_clock(e.utc)
            ld.text((round(4 * s), cy), tlabel, font=p.f_axis,
                    fill=c["faint"] if past else c["dim"], anchor="lm")
            # impact bar
            bx = time_w
            icol = imp_col.get(e.impact, c["faint"])
            p._paste_pill(layer, (bx, round(cy - 7 * s), bx + round(4 * s), round(cy + 7 * s)),
                          _mix(c["bg"], icol, 0.45 if past else 1.0), 2)
            # currency
            cx0 = bx + round(10 * s)
            p._paste_pill(layer, (cx0, round(cy - 8 * s), cx0 + cur_w, round(cy + 8 * s)),
                          c["track"], 4)
            ld.text((cx0 + cur_w / 2, cy), e.currency, font=p.f_small, fill=fg, anchor="mm")
            # title
            tx0 = cx0 + cur_w + round(8 * s)
            ld.text((tx0, cy), _fit(p.f_axis, e.title, lw - right_w - tx0 - round(6 * s)),
                    font=p.f_axis, fill=fg, anchor="lm")
            # forecast / previous, or a countdown for the next release
            if e is nxt:
                sec = e.utc - now
                txt = "Released now" if sec <= 0 else f"in {S.span(sec)}"
                pw = p.f_small.getlength(txt) + round(14 * s)
                hot = sec < 3600
                rect = (round(lw - pw - 4 * s), round(cy - 8 * s), round(lw - 4 * s), round(cy + 8 * s))
                p._paste_pill(layer, rect, c["spike"] if hot else _mix(c["bg"], c["spike"], 0.3), 5)
                ld.text(((rect[0] + rect[2]) / 2, cy), txt, font=p.f_small,
                        fill=c["spike_fg"] if hot else c["fg"], anchor="mm")
            else:
                parts = []
                if e.actual:
                    parts.append(f"A {e.actual}")
                if e.forecast:
                    parts.append(f"F {e.forecast}")
                if e.previous:
                    parts.append(f"P {e.previous}")
                ld.text((lw - round(6 * s), cy), _fit(p.f_small, "  ·  ".join(parts), right_w),
                        font=p.f_small, fill=c["faint"], anchor="rm")

        # "now" divider between released and upcoming events (after the last
        # row when everything this week is already out)
        gap_day = self.missing_days()
        end = self._content_h + off + round(18 * s)
        if gap_day and end <= lh:
            ld.text((lw / 2, end), f"From {gap_day:%a %d %b}: start the Forex Insight Calendar "
                    "service in MT5 (Navigator → Services) to see these days",
                    font=p.f_small, fill=c["spike"], anchor="mm")
        if now_y is None:
            now_y = self._content_h
            if not gap_day and end <= lh:
                ld.text((lw / 2, end), "Nothing more scheduled today for this filter",
                        font=p.f_small, fill=c["faint"], anchor="mm")
        if now_y is not None and any(e.utc <= now for e in evs):    # nothing above: no divider
            yy = now_y + off
            if 0 <= yy <= lh:
                ld.line((time_w - round(4 * s), yy, lw, yy), fill=_mix(c["bg"], c["down"], 0.7))
                p._paste_pill(layer, (0, round(yy - 6 * s), round(time_w - 6 * s), round(yy + 6 * s)),
                              _mix(c["bg"], c["down"], 0.85), 4)
                ld.text(((time_w - 6 * s) / 2, yy), "now", font=p.f_small, fill=(255, 255, 255),
                        anchor="mm")

        # the current day's header stays pinned while its events scroll under it
        nxt_day = next((ry for kind, ry, _ in rows if kind == "day" and ry + off > 0), None)
        if pinned is not None:
            push = min(0, (nxt_day + off - day_h) if nxt_day is not None else 0)
            day_header(push, pinned)

        # scrollbar
        if self._content_h > lh:
            frac = lh / self._content_h
            bar_h = max(round(20 * s), round(lh * frac))
            by = round((lh - bar_h) * (self.scroll / max(1, self._content_h - lh)))
            p._paste_pill(layer, (lw - round(3 * s), by, lw, by + bar_h), c["border"], 2)
        img.paste(layer, (x0, top))
