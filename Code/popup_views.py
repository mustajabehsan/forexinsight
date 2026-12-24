"""The flyout's Sessions, News and Setups tabs (the Chart tab lives in chart_popup.py).

Each view draws into the content area between the view switcher and the
footer, and handles its own clicks, wheel and hover. They borrow fonts,
colours and the pill sprite cache from the ChartPopup that owns them.
"""

import time
from datetime import datetime

import MetaTrader5 as mt5
from PIL import Image

from chart_popup import FastDraw, _font, clock, server_offset, server_time

import sessions as S
from common import save_config
from context_menu import ICON_FONT, switch_sprite
from news import AFTER_S, relevant_currencies
from setups import SELL, STRATEGIES, WARM_S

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
        self.scroll = 0.0
        self.target = None            # where a wheel scroll is gliding to
        self._glide_t = None

    def glide(self, max_scroll):
        """Move the scroll towards the wheel's target, eased by elapsed time;
        returns the (negative) offset to draw the content at."""
        if self.target is not None:
            self.target = min(max(self.target, 0), max_scroll)
            t = time.perf_counter()
            dt = min(t - (self._glide_t or t - 0.015), 0.1)
            self._glide_t = t
            self.scroll += (self.target - self.scroll) * (1 - 0.68 ** (dt / 0.015))
            if abs(self.target - self.scroll) < 0.5:
                self.scroll, self.target, self._glide_t = self.target, None, None
            else:
                self.p.root.after(15, self.p._redraw)
        self.scroll = min(max(self.scroll, 0), max_scroll)
        return -round(self.scroll)

    def scrollbar(self, layer, content_h):
        lw, lh = layer.size
        if content_h > lh:
            s = self.p.s
            bar_h = max(round(20 * s), round(lh * lh / content_h))
            by = round((lh - bar_h) * min(self.scroll / (content_h - lh), 1))
            self.p._paste_pill(layer, (lw - round(3 * s), by, lw, by + bar_h), self.p.c["border"], 2)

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
        off = self.glide(max_scroll)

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

        self.scrollbar(layer, self._content_h)
        img.paste(layer, (x0, top))


# Setups -------------------------------------------------------------------------
class SetupsView(_View):
    """The trade-setup strategies: a card each with its switch, how far the
    current setup has come and what it waits for, then the setups of the last
    week, below or, in a wide window, beside them. A click on one of those
    shows it on the chart. In the flyout the cards are short, so that the
    newest setups still fit below them."""

    TWO = 1100                    # from this width: two columns
    WIDE = 760                    # from this column width each step has its facts below it
    ROOM = 100                    # below the full cards, for a few recent setups
    MAX_W = 900                   # a wider column would only pull its contents apart

    def __init__(self, popup):
        super().__init__(popup)
        s = popup.s
        self.hits = []            # [(rect, action)]: everything clickable, as last drawn
        self.f_icon = _font(ICON_FONT, round(9.5 * s))
        self.f_check = _font(ICON_FONT, round(6.5 * s))

    # input --------------------------------------------------------------------
    def press(self, x, y):
        for r, action in self.hits:
            if _inside(r, x, y):
                action()
                return True
        return False

    def wheel(self, steps, x, y):
        self.target = (self.scroll if self.target is None else self.target) - steps * 72 * self.p.s
        return True

    def cursor(self, x, y):
        return "hand2" if any(_inside(r, x, y) for r, _ in self.hits) else ""

    def _flip(self, key):
        self.p.cfg[key] = not self.p.cfg.get(key, True)
        save_config(self.p.cfg)

    # words --------------------------------------------------------------------
    @staticmethod
    def _clock(t):
        return clock(server_time(t))

    @staticmethod
    def _when(t):
        """'Today 2:35 PM', 'Mon 2:35 PM' or '15 Dec 2:35 PM' of a server time."""
        dt = server_time(t)
        days = (datetime.now(S.PKT).date() - dt.date()).days
        day = "Today" if days == 0 else dt.strftime("%a" if days < 7 else "%d %b")
        return f"{day} {clock(dt)}"

    @staticmethod
    def pips(v):
        return ("+" if v >= 0 else "\u2212") + f"{abs(v):.0f} pips"

    def _money(self, pips):
        """A pip distance as a price distance: '$4.00' for gold, '0.0040' for EUR/USD."""
        w, info = self.p.setups, self.p.feed.info
        text = self.p.fmt(pips * w.pip)
        return "$" + text if info.currency_profit == "USD" and w.pip >= 0.01 else text

    def status(self):
        w, c = self.p.setups, self.p.c
        if w is None:
            return "", None
        tick = self.p.get_tick()
        now = [(su, su.pips(tick["bid"], tick["ask"])) for su in w.active()] if tick else []
        if now:
            text = "  \u00b7  ".join(f"{su.word} {self.pips(v)}" for su, v in now) if len(now) > 1 else \
                f"{now[0][0].word} from {self.p.fmt(now[0][0].entry)}: {self.pips(now[0][1])}"
            return text, c["up" if sum(v for _, v in now) >= 0 else "down"]
        if not w.any_on:
            return "No strategy is switched on", c["dim"]
        week = [su for su in w.recent() if su.time > w.now - WARM_S]
        if w.state != "live" or not week:
            return ("No setups in the last 7 days" if w.state == "live" else ""), c["dim"]
        won, lost = (sum(su.status == k for su in week) for k in ("target", "stopped"))
        return f"Last 7 days: {len(week)} setups, {won} hit target, {lost} stopped", c["dim"]

    def _state(self, st):
        """(pill text, pill colour, message) of a strategy that is switched on;
        message None: it is running, show its steps."""
        p, w, c = self.p, self.p.setups, self.p.c
        if not p.feed.connected:
            return "Offline", c["faint"], "MetaTrader 5 is not connected"
        if w.state == "unsupported":
            return "Not for this pair", c["faint"], \
                f"{p.cfg.get('label')} isn't priced in pips. Works on gold, silver and forex pairs."
        if w.state == "history":
            return "Loading", c["faint"], "Waiting for MetaTrader 5 to download this pair's candles"
        run = w.runner(st.key)
        if w.state != "live" or run is None:
            return "Loading", c["faint"], f"Reading the last week of candles: {w.progress:.0%}"
        e = run.engine
        if e.live:
            return f"{e.live.word} open", c["down" if e.live.side == SELL else "up"], None
        if e.idle or S.feed_closed(w.now - server_offset()):
            return "Standing by" if e.idle else "Market closed", c["faint"], e.idle
        text = next((text for kind, *_, text in e.marks() if kind == "entry"),      # "SELL waiting"
                    f"Watching for a {'sell' if e.side == SELL else 'buy'}")
        return text, c["down" if e.side == SELL else "up"], None

    # drawing ------------------------------------------------------------------
    def render(self, img, d, area):
        p, c, s = self.p, self.p.c, self.p.s
        x0, y0, x1, y1 = area
        self.hits = []
        w = p.setups
        if w is None:
            return
        two, gutter = x1 - x0 >= self.TWO * s, round(28 * s)
        col_w = min((x1 - x0 - gutter) // 2 if two else x1 - x0, round(self.MAX_W * s))
        self.wide = col_w >= self.WIDE * s
        # heading, with the alert switches on the right
        h = round(22 * s)
        cy = y0 + h / 2
        d.text((x0, cy), "Strategies", font=p.f_tab, fill=c["fg"], anchor="lm")
        right = x0 + col_w
        for key, label, icons in (("setup_sound", "Sound", "\ue767\ue74f"),
                                  ("setup_notify", "Notify", "\uea8f\ue7ed")):
            on = p.cfg.get(key, True)
            bw = round(p.f_small.getlength(label) + 30 * s)
            r = (right - bw, y0, right, y0 + h)
            hot = p.pointer and _inside(r, *p.pointer)
            p._paste_pill(img, r, c["tab_on"] if on else c["tab_hover"] if hot else c["track"], 6)
            col = c["tab_on_fg"] if on else c["fg"] if hot else c["dim"]
            d.text((r[0] + round(13 * s), cy), icons[0 if on else 1], font=self.f_icon, fill=col, anchor="mm")
            d.text((r[0] + round(23 * s), cy), label, font=p.f_small, fill=col, anchor="lm")
            self.hits.append((r, lambda k=key: self._flip(k)))
            right -= bw + round(6 * s)

        # everything else scrolls: the strategies' cards and the recent setups
        cards = [(st, self._state(st) if w.is_on(st.key) else None) for st in STRATEGIES]
        recent = [] if w.state == "loading" else w.recent()
        top = y0 + h + round(8 * s)
        self.tight = y1 - top < (138 * len(cards) + (0 if two else self.ROOM)) * s
        gap, row_h = round((6 if self.tight else 8) * s), round(24 * s)
        cards_h = sum(self._card_h(st, state) + gap for st, state in cards)
        table_h = round(26 * s) + max(1, len(recent)) * row_h
        if two:
            columns = [((x0, top, col_w, y1 - top), cards, None, cards_h),
                       ((x0 + col_w + gutter, y0, col_w, y1 - y0), (), recent, table_h)]
        else:
            columns = [((x0, top, col_w, y1 - top), cards, recent, cards_h + table_h)]
        self.glide(max(0, *(content - org[3] for org, _, _, content in columns)))
        for org, some, rows, content in columns:       # one scroll moves both, each to its end
            self._org = org
            cx, cy, lw, lh = org
            layer = Image.new("RGB", (lw, lh), c["bg"])
            ld = FastDraw(layer)
            y = -min(round(self.scroll), max(0, content - lh))
            for st, state in some:
                self._card(layer, ld, y, lw, st, state)
                y += self._card_h(st, state) + gap
            if rows is not None:
                self._recent(layer, ld, y, lw, rows, row_h)
            self.scrollbar(layer, content)
            img.paste(layer, (cx, cy))

    def _hit(self, rect, action):
        """Make a part of the scrolling layer clickable; True if the pointer is on it."""
        ox, oy, lw, lh = self._org
        r = (ox + rect[0], oy + max(0, rect[1]), ox + rect[2], oy + min(lh, rect[3]))
        if r[3] <= r[1]:
            return False
        self.hits.append((r, action))
        return bool(self.p.pointer and _inside(r, *self.p.pointer))

    def _card_h(self, st, state):
        if state is None:
            h = 48 if self.tight else 52
        elif state[2]:
            h = 48 if self.tight else 66
        elif self.tight:                     # an open trade has a second line there
            h = 95 if self.p.setups.runner(st.key).engine.live else 80
        else:
            h = 130 if self.wide else 122
        return round(h * self.p.s)

    def _card(self, layer, d, y, w, st, state):
        """One strategy. state None: switched off."""
        p, c, s, tight = self.p, self.p.c, self.p.s, self.tight
        h, pad = self._card_h(st, state), round(12 * s)
        if y > layer.height or y + h < 0:
            return
        bg = _mix(c["bg"], c["track"], 0.75)
        p._paste_pill(layer, (0, y, w - round(6 * s), y + h), bg, 7)
        w -= round(6 * s)
        cy = y + round((16 if tight else 17) * s)
        d.text((pad, cy), st.name, font=p.f_tab, fill=c["fg"] if state else c["dim"], anchor="lm")
        sw = switch_sprite(s, bool(state), c["tab_on"], c["tab_on_fg"], c["dim"])
        sx, sy = w - pad - sw.width, round(cy - sw.height / 2)
        layer.paste(sw, (sx, sy), sw)
        self._hit((sx - pad, y, w, sy + sw.height + round(6 * s)), lambda: self.p.setups.toggle(st.key))
        room = w - pad * 2
        if state is None:
            d.text((pad, y + round((34 if tight else 35) * s)), _fit(p.f_axis, st.about, room),
                   font=p.f_axis, fill=c["dim"], anchor="lm")
            return
        # what it is doing
        text, col, message = state
        px = pad + p.f_tab.getlength(st.name) + round(10 * s)
        r = (px, cy - round(7 * s), px + p.f_small.getlength(text) + round(23 * s), cy + round(7 * s))
        p._paste_pill(layer, r, _mix(bg, col, 0.2), 7)
        dot = round(2.5 * s)
        dx = r[0] + round(9 * s)
        p._paste_pill(layer, (dx - dot, cy - dot, dx + dot, cy + dot), col, 2.5)
        d.text((r[0] + round(16 * s), cy), text, font=p.f_small, fill=_mix(col, c["fg"], 0.25), anchor="lm")
        run = p.setups.runner(st.key) if p.setups.state == "live" else None
        steps = run.engine.steps(p.fmt, self._clock) if run else ()
        if not tight:
            ru, money = st.rules, lambda pips: ""
            if p.setups.state not in ("off", "unsupported") and p.feed.info:
                money = lambda pips: f" ({self._money(pips)})"
            ways = " or ".join(f"1:{k:g}" for k in ru.ratios)
            plan = (f"Stop up to {ru.stop_max:.0f} pips{money(ru.stop_max)}  \u00b7  Target "
                    f"{ways + ', up to ' if ways else ''}{ru.target:.0f} pips{money(ru.target)}")
            d.text((pad, y + round(33 * s)), _fit(p.f_axis, plan, room), font=p.f_axis,
                   fill=c["dim"], anchor="lm")
        elif steps:                          # instead of the facts below: which way the charts trend
            text = _fit(p.f_small, steps[0][2], sx - r[2] - round(20 * s))
            d.text((sx - round(10 * s), cy), text, font=p.f_small, fill=c["dim"], anchor="rm")
        if message:
            d.text((pad, y + round((34 if tight else 51) * s)), _fit(p.f_axis, message, room),
                   font=p.f_axis, fill=c["fg"], anchor="lm")
            return

        # the steps: done, the one it is waiting for, still to come
        n, ny = len(steps), y + round((37 if tight else 54) * s)
        wide = self.wide and not tight
        edge = round((70 if wide else 18) * s)
        xs = [pad + edge + k * (w - 2 * (pad + edge)) / (n - 1) for k in range(n)]
        rr = round(6 * s)
        ring = max(1, round(1.4 * s))
        for k in range(n - 1):
            ahead = steps[k + 1][1] == "todo"
            d.rectangle((round(xs[k] + rr + 3 * s), ny, round(xs[k + 1] - rr - 3 * s), ny + max(0, round(s) - 1)),
                        fill=c["border"] if ahead else _mix(bg, c["tab_on"], 0.75))
        for x, (name, how, note, _) in zip(xs, steps):
            box = (round(x) - rr, ny - rr, round(x) + rr, ny + rr)
            inner = (box[0] + ring, box[1] + ring, box[2] - ring, box[3] - ring)
            if how == "done":
                p._paste_pill(layer, box, c["tab_on"], 6)
                d.text((round(x), ny), "\ue73e", font=self.f_check, fill=c["tab_on_fg"], anchor="mm")
            else:
                p._paste_pill(layer, box, c["tab_on"] if how == "now" else c["faint"], 6)
                p._paste_pill(layer, inner, bg, 6)
                if how == "now":
                    k3 = round(3 * s)
                    p._paste_pill(layer, (round(x) - k3, ny - k3, round(x) + k3, ny + k3), c["tab_on"], 3)
                elif how == "none":
                    d.line((round(x - 2.5 * s), ny, round(x + 2.5 * s), ny), fill=c["faint"], width=ring)
            d.text((x, ny + round((13 if tight else 14) * s)), name, font=p.f_small, anchor="mm",
                   fill=c["fg"] if how == "now" else c["dim"] if how in ("done", "none") else c["faint"])
            if wide and note:
                d.text((x, ny + round(26 * s)), note, font=p.f_small, fill=c["faint"], anchor="mm")

        # what it waits for, or the open trade
        su = run.engine.live
        y1, y2 = (y + round(k * s) for k in ((67, 82) if tight else (101, 116) if wide else (89, 105)))
        if su:
            fmt = p.fmt
            line = (f"{su.word} from {fmt(su.entry)}  \u00b7  stop {fmt(su.stop)} ({su.risk:.0f} pips)  \u00b7  "
                    f"target {fmt(su.target)} ({su.reward:.0f} pips, {su.ratio})")
            sub = [self._when(su.time), su.about(self._clock),
                   p.news.ahead(relevant_currencies(p.feed.info)) if p.news else "",
                   f"{su.next_zone} ahead at {fmt(su.ahead_at)}" if su.ahead else "",
                   f"fast market: 5m candles average {su.candle5:.0f} pips" if su.fast else "", *su.why]
            sub = "  \u00b7  ".join(part for part in sub if part)
            self._hit((0, ny - round(10 * s), w, y + h), lambda: p.show_setup(su))
        else:
            line = next((t for _, how, _, t in steps if how == "now"), "")
            facts = [note for _, how, note, _ in steps if note and (how == "done" or steps[0][1] == "now")]
            sub = "" if wide or tight else "   \u00b7   ".join(facts)
        if not sub and not tight:
            y1 = (y1 + y2) // 2
        d.text((pad, y1), _fit(p.f_axis, line, room), font=p.f_axis, fill=c["fg"], anchor="lm")
        if sub:
            d.text((pad, y2), _fit(p.f_small, sub, room), font=p.f_small,
                   fill=c["spike"] if su and su.fast else c["dim"], anchor="lm")

    def _recent(self, layer, d, y, w, rows, row_h):
        """The setups of the last week and every one alerted before, newest first."""
        p, c, s = self.p, self.p.c, self.p.s
        w -= round(6 * s)
        cy = y + round(11 * s)
        if rows or p.setups.state in ("off", "live"):
            d.text((0, cy), "Recent setups", font=p.f_tab, fill=c["fg"], anchor="lm")
        if not rows:
            text = {"off": "Switch a strategy on to look for setups",
                    "live": "None in the last 7 days"}.get(p.setups.state, "")
            d.text((0, y + round(26 * s) + row_h / 2), text, font=p.f_axis, fill=c["dim"], anchor="lm")
            return
        # columns: side, time, what it was (with room), entry, stop, target, result (right aligned)
        mark = {st.key: st.tag for st in STRATEGIES}
        marked = len({su.strategy for su in rows}) > 1
        x_time, x_res = round((60 if marked else 44) * s), w - round(6 * s)
        x_why = x_time + round(96 * s)
        why_w = round(190 * s) if w >= 560 * s else 0
        x_entry = x_why + why_w
        step = (x_res - round(74 * s) - x_entry) / 3
        cols = [x_entry + round(k * step) for k in range(3)]
        for x, name in zip(cols, ("Entry", "Stop", "Target")):
            d.text((x, cy), name, font=p.f_small, fill=c["faint"], anchor="lm")
        if why_w:
            d.text((x_why, cy), "Setup", font=p.f_small, fill=c["faint"], anchor="lm")
        d.text((x_res, cy), "Result", font=p.f_small, fill=c["faint"], anchor="rm")
        y += round(24 * s)
        tick = p.get_tick()
        open_now = p.setups.active()
        for su in rows:
            if -row_h < y < layer.height:
                if self._hit((0, y, w, y + row_h - 1), lambda su=su: p.show_setup(su)):
                    p._paste_pill(layer, (0, y, w, y + row_h), c["band"], 5)
                cy = y + row_h / 2
                col = c["down" if su.side == SELL else "up"]
                p._paste_pill(layer, (round(4 * s), round(cy - 7.5 * s), round(36 * s), round(cy + 7.5 * s)),
                              _mix(c["bg"], col, 0.85), 4)
                d.text((round(20 * s), cy), su.word, font=p.f_small, fill=(255, 255, 255), anchor="mm")
                if marked:
                    d.text((round(41 * s), cy), mark.get(su.strategy, ""), font=p.f_small, fill=c["dim"],
                           anchor="lm")
                d.text((x_time, cy), self._when(su.time), font=p.f_axis, fill=c["fg"], anchor="lm")
                if why_w:
                    d.text((x_why, cy), _fit(p.f_axis, f"{su.zone}, {su.candle.lower()}", why_w - round(8 * s)),
                           font=p.f_axis, fill=c["dim"], anchor="lm")
                for x, v, k in zip(cols, (su.entry, su.stop, su.target), ("fg", "dim", "dim")):
                    d.text((x, cy), p.fmt(v), font=p.f_axis, fill=c[k], anchor="lm")
                live = any(su is o for o in open_now)
                if su.status == "active" and not (live and tick):
                    # no price right now, or its strategy is off
                    text, col = "Open" if live else "Not followed", c["faint"]
                else:
                    v = su.pips(tick["bid"], tick["ask"]) if live else su.pips()
                    text, col = self.pips(v), c["up" if v >= 0 else "down"]
                    if live:
                        text = "Open  " + text
                d.text((x_res, cy), text, font=p.f_tag, fill=col, anchor="rm")
            y += row_h
