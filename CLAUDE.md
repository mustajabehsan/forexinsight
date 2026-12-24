# Forex Insight: developer notes for Claude

Forex Insight is a Windows taskbar app. A small price chip sits on the taskbar and shows a live MetaTrader 5 price. Hovering it opens a flyout with an interactive candle chart and Sessions, News and Setups tabs. The chart can also open as a normal window or go full screen. The owner's trading strategies run in the background and send a notification when a trade setup is complete. It's built with Python 3.11, Tkinter, Pillow, numpy and the `MetaTrader5` package. It ships as a PyInstaller exe inside an Inno Setup installer and updates itself from mustajabsolutions.com.

**Read `Code/README.md` first.** It documents every user-facing feature, the build, and the update and release process. This file covers how the code works and the traps found while building it.

The owner trades gold (broker symbol `XAUUSDm` on Exness, server time = UTC+0) and lives in Pakistan (PKT = UTC+5). Times shown in the UI are Pakistan time. They want features "implemented professionally": verify them against live MT5 data, and keep the visual polish consistent with what already exists.

> **After every code change, also update the owner's installed copy.** The owner uses the installed app (Start menu / Windows search opens `%LOCALAPPDATA%\Programs\Forex Insight\ForexInsight.exe`), not the source. Once a change is verified, rebuild and reinstall, then confirm the new exe is running:
> 1. `powershell -ExecutionPolicy Bypass -File Code\build\build.ps1` (5 to 25 minutes on this ARM VM)
> 2. `powershell -ExecutionPolicy Bypass -File Code\build\reinstall.ps1`: it stops the app, installs silently over it with settings kept, and the installer restarts it.
>
> Run both in a Terminal-panel tab (`run_in_terminal`), not the sandboxed shell: the installer writes HKCU and the Start menu. Raise `APP_VERSION` for user-visible features. This only updates this PC; publishing to users is a separate step that needs the owner's go-ahead.

## Layout

```
forex-insight/
  Code/                 source (this is the project; run.bat starts it from source)
  Installer/            built setups + latest.json (ForexInsight-Setup-<ver>.exe)
```

The owner's installed copy is in `%LOCALAPPDATA%\Programs\Forex Insight\`, the setup's default folder. (It used to be `Installed Software\` in this folder; that is gone.)

| File | Role |
|---|---|
| `main.py` | Entry: single-instance mutex, DPI awareness, AppUserModelID, splash, first-run wizard, then the widget |
| `common.py` | `APP_VERSION` (the only version source), config load/save (`%APPDATA%\Forex Insight\config.json`), `resource_path`, startup registration |
| `widget.py` | `TaskbarWidget` (the chip), `Mt5Feed`, `ChipRenderer`, `Theme`. `tick()` is the main loop (polls MT5, steps SpikeClock, refreshes news). `compose()` builds the chip text, including news and spike alert countdowns. `keep_on_top()` keeps the chip above the taskbar |
| `chart_popup.py` | `ChartPopup`: flyout, chart window and full screen. All chart drawing, the ICT/SMC overlays, input handling and the GDI blit |
| `popup_views.py` | `SessionsView`, `NewsView` and `SetupsView`: the non-chart tabs, drawn into an area that `ChartPopup` hands them |
| `setups.py` | Trade setups: the strategies (`STRATEGIES`, `TrendRetest`, `Rules`) and `SetupWatcher`, which runs the enabled ones from the chip's tick |
| `notify.py` | `Toasts`: Windows notifications through ctypes, clickable; `show_card()`: our own card when Windows refuses one |
| `session_liquidity.py` | Last Asian/London/NY session and previous-day highs and lows, plus when each was swept |
| `sessions.py` | Session hours with hand-written DST rules (us/eu/au; tzdata isn't bundled), overlaps, market open, `pk_clock`, `span` |
| `spikes.py` | Learns recurring high-activity minutes from 30k one-minute bars (`SpikeClock.step` loads 2,000 bars per tick) |
| `news.py` | Forex Factory weekly JSON feed (background thread, disk cache, 30-minute refresh), plus an optional MT5 calendar export |
| `mql5/ForexInsightCalendar.mq5` | Optional MT5 service that exports MT5's calendar to the common Files folder (a fallback only) |
| `updater.py` | Auto-update: `latest.json` → download → SHA-256 check → prompt (Update now / In 1 hour / Tomorrow, snooze in `cfg["update_snooze"]`) → silent install |
| `symbols.py`, `symbol_picker.py` | Broker symbol catalogue and the Change pair window |
| `context_menu.py` | Custom-drawn right-click menu (Item: actions, toggles and segmented `choices`) |
| `theme.py` | Day/Night setting: `cfg["theme"]` = auto / day / night, `is_light(cfg)`, Windows mode readers |
| `onboarding.py`, `mt5_detect.py`, `splash.py` | First-run wizard, MT5 detection, splash |
| `build/build.ps1`, `build/setup.iss`, `build/publish.ps1` | Build the exe and installer; publish to the server |
| `build/reinstall.ps1`, `build/python.ps1` | Update this PC's installed copy; find the x64 Python for the build scripts |

## How the chart works (`chart_popup.py`)

- **Everything is drawn with Pillow into one RGB image** per frame (`render()`). Static parts are cached (`_base()` is keyed on everything it draws), as are rounded pills (`_pill`), dash masks (`_dash_mask`) and text sprites (`FastDraw`, an `ImageDraw` subclass that caches text masks).
- **Display is a GDI blit, not a Tk PhotoImage.** The surface is a `tk.Frame` with `bg=""`. `_draw_frame()` pastes the image into a `PIL.ImageWin.Dib` and `_blit()` exposes it onto the frame's HDC. Tk PhotoImage cost about 25 ms per full-screen frame; the DIB costs about 4 ms.
  - **`bg=""` is essential.** With a colour, Tk repaints the frame on every cursor change and the chart blinks.
  - `<Expose>` re-blits at idle.
- **Frames are coalesced.** `_redraw()` only schedules `after_idle(_draw_frame)`. Input handlers change state and call `_redraw()`, so a burst of mouse events costs one render.
- **Zoom and scroll animations are time-based**, eased by elapsed time rather than per frame.
- **`_layout(W, H)` places every control for any size.** The chart, panes and footer are anchored to H; the header controls keep a fixed size. Call it whenever the size changes.
- **Window states (`self.state`):**
  - `"compact"`: the borderless, topmost, never-focused hover flyout (tool window style), placed over the chip. It hides immediately when the pointer leaves it. Leaving the chip waits `HIDE_DELAY_MS` so the pointer can cross the gap into the flyout.
  - `"window"`: a separate decorated Toplevel with a taskbar button, min/max/close, resizing and moving across monitors. The title bar is themed via DWM attributes 20/34/35/36. Its normal geometry and maximized flag are saved in `cfg["chart_window"]` and restored, but only if the saved position still lands on a connected monitor. `self.label <Configure>` triggers a relayout.
  - `"full"`: the window with the WS_CAPTION and THICKFRAME styles removed, then covering its own monitor via `SetWindowPos`. Tk's `-fullscreen` always uses the primary monitor, so don't use it. Esc or F11 goes back to `"window"`.
- **Use the private `_U32 = ctypes.WinDLL("user32")` for calls that need argtypes.** Setting argtypes on the shared `ctypes.windll.user32` would change the prototypes `widget.py` relies on.
- **Overlays.** Each toggle is a cfg key. All of them run on every timeframe and use the current timeframe's candles.
  - **Liquidity** (`chart_liquidity`): swing BSL/SSL levels with pivot 5. Resting levels are solid; swept ones are dotted and end in a circle.
  - **S/R** (`chart_sr`): zones from pivot-3 swings, at least 2 tests, the 3 nearest each side.
  - **OB · FVG** (`chart_smc`): `smc_zones()`.
    - A FVG is a three-candle gap: bullish when `low[i+1] > high[i-1]`. It needs a displacement candle (body at least 55% of its range) and a gap of at least 0.25 ATR.
    - **The box is the full gap** (candle 1's high to candle 3's low). The owner corrected this once, so never shrink it to later wicks. The unfilled part is tracked separately, and the gap counts as filled when less than 10% is left.
    - The OB is the last opposite candle within 5 bars before a displacement that breaks structure.
    - A zone only shows with liquidity confluence: **sweep** when the opposite pool was taken within the 5 candles before, or **near** when a resting pool is within 1 ATR.
  - **Session H/L** (`chart_session_liq`, on by default): `session_liquidity.compute(m5, d1, offset)`, refreshed every 20 s. Levels at the same price are grouped into one tag.
  - **Spike markers** (`chart_spikes`): amber bands with ⚡ on spike minutes, plus a footer countdown pill that doubles as the toggle.
  - **Setups** (`chart_setups`, on by default, the toggle is only there while a strategy is on): `_draw_setups()` on 1m to 1H charts. See the next section.
  - **Overlays always read the last 600 candles** (`_tail()` shifts their indexes), even when the setup view has loaded more to reach an old setup.
- **The setup view (`self.focus`).** A clicked setup gets the chart to itself: `show_setup()` switches to the timeframe it was read on (5m) and turns the other overlays off, `close_setup()` puts back what `_kept` holds (timeframe, views, overlays). While it is on show nothing goes to `cfg` (`_flip()`, `set_tf()`). It closes with the caption's ✕, Esc, the Setups toggle, `hide()` or a new symbol. `_draw_focus()` draws and labels every step. It exists because, with their own overlays on, the owner could not find the setup's level and BOS.
- **Weekends / closed markets.**
  - `sessions.market_open()` covers the weekly close (Friday 17:00 to Sunday 17:00 New York).
  - `sessions.feed_closed(tick_utc)` means no tick for 10 minutes: weekends, holidays and daily breaks, for any symbol.
  - `SpikeClock.upcoming()` skips spikes while `market_open` is False, unless the symbol trades at weekends. `weekends` is detected from Saturday candles in **server** time, so it doesn't depend on the offset.
  - The chip shows "Closed", the chart header names the broker day ("Friday · closed"), the spike pill shows the day and time when more than 12 h away, and the Sessions axis and News status respect the closure.
  - **Tick times are server time:** subtract `server_offset()` before comparing them with `time.time()`. The chip's stale check once forgot this.
- **Broker time.** MT5 candle times are server time. The module-global `_server_offset` (server minus UTC, learned from live ticks in `learn_offset()` and saved as `cfg["server_utc_offset"]`) converts them: `utc = server_time - _server_offset`.
  - **`learn_offset()` must never trust a frozen tick.** Its age grows all weekend and lands near a half-hour multiple every 30 minutes. The old rule accepted that and saved −10.5 h on the owner's PC, which shifted the spikes, the session H/L and the candle times.
  - Now, with the market open, it learns only from a tick that has just arrived (same symbol, new time, within 90 s of a half-hour offset).
  - At the weekend it judges a tick that has been frozen for a minute, once, against `sessions.last_close()`. It accepts it only if the tick was printed in the last 15 minutes before the close, and that repairs a bad saved offset.

## Trade setups (`setups.py`, `notify.py`)

The owner describes a strategy in words and it is coded as an engine. There are two so far, both run by `TrendRetest` with different `Rules`: **Trend Retest** (with the 4H trend) and **1H Trend Retest** (with the 1H and 30m trend while the 4H goes the other way). Expect more. The module docstring has the seven steps, `Rules` every number.

- **To add a strategy**, write an engine with `TrendRetest`'s methods (`reads`, `frame`, `on_bar`, `enter`, `track`, `steps`, `marks`, `live`, `idle`) and list it in `STRATEGIES`. The tab, chart, chip, notification and menu take it from there. `idle` is what the card says while there is no direction to look in. Engines whose `reads` are equal share their `Frame`s (finding the S/R zones is most of the work), so an engine must never write into one.
- **Config.** `cfg["setups"][key]` is a strategy's switch, **off by default**. A `Strategy` with `like` follows that one's switch until either switch is used; `toggle()` then writes every strategy's state, so from there on each switch changes only its own. `setup_notify` (notification and chip alert), `setup_sound` and `chart_setups` default to True. Setups the user was alerted to are kept in `%APPDATA%\Forex Insight\setups.json`.
- **An alert must never repaint.** An engine gets closed candles only, oldest first. `TrendRetest.on_bar` acts on 5m candles; 1m candles and live ticks only enter a setup that waits for its price (`enter`) and follow an open trade's stop and target (`track`). A swing counts only after the candles that confirm it have closed. Warm-up, live watch and replay run the same code, so a replay gives exactly the alerts that would have been sent. Test a rule change that way: replay months of 1m candles, then check that `SetupWatcher` fed tick by tick finds the same setups.
- **Closed candles count before the live price.** `_work()` hands a live tick to the engines only when no closed candle is unread. Until 1.6.0 a tick could end a trade first: after the PC slept through a stop, the trade was listed as "target" because price was there when it woke.
- **1H Trend Retest (1.6.0).** The owner saw the 4H down with the 1H and 30m up and asked for the buys too, "1:3 or 1:2", with the 15m and 5m as confirmation.
  - `lead` is the chart that sets the direction. When it isn't the biggest one, the engine only looks while the biggest trends the other way; otherwise both strategies would find the same setups.
  - `agree` (30m, 15m) has to trend its way at the entry, not earlier: on the pullback the 15m usually points the other way, and its turn is the confirmation.
  - `ratios` (3, 2): the first target that ends before the next main 4H/1H level, else the last. All are capped at 100 pips, so a 40-pip stop gives 1:2.5 or 1:2. `Setup.ahead` is that level when it is nearer than the largest target. Setups with a level even closer than 1:2 did no worse on any sample, so they are named, not skipped.
- **A notification shows four rows below its title** (about 330 px each at 100%). `setup_text()` puts what matters least last.
- **An entry may wait (`Order`, 1.5.3).** When the candle completes a setup but its stop is more than 40 pips away, the stop stays where it is and the entry waits 40 pips from it. `Setup.time` is then the start of the minute in which price came back, and `candle_t` the close of the candle (None for an entry at the close).
  - `enter()` gives the same setup from a live tick and from the closed 1m candle. A tick may only enter when no closed candle is still unread (`_stale()`), because that candle may have called the entry off.
  - In the entry minute only the stop counts (`Setup.hit`): the rest of that candle may be older than the trade. A setup that is over before it could be told is listed but not alerted.
  - There is one alert, when price is back. The waiting itself shows in the tab and on the chart (`SetupWatcher.forming()`), not as a notification.
  - A newer good candle replaces the order. The wait ends when the break or the level fails, the trend turns (for 1H Trend Retest also when a chart of `agree` does), a session pool has to be swept first, price has run 100 pips, or `confirm_h` after the retest.
- **Sell form.** `Side` negates and mirrors the prices for a buy, so the rules are written once, for a sell. State is kept as times and prices, never as candle indexes: the arrays get trimmed.
- **Sessions.** `TrendRetest.pools` holds the high and low of the last two sessions (Asia, London, New York; each range ends where the next session opens). Session times need the broker offset, so the watcher passes `server_offset()` to the engine and starts over when it changes. A test must set `chart_popup._server_offset` itself (this broker: 0): its default is 2 h.
- **`SetupWatcher.step()`** does at most one MT5 fetch or about 12 ms of replay per tick (the GIL, see below). It replays the last 7 days first (10 to 25 s), then fetches a timeframe each time one of its candles closes; a closed candle is in the engine within about half a second. A new symbol, switch or connection (`Mt5Feed.session`) starts over from history. An unexpected exception lands in `.error` and it starts over after 15 s.
- **Pips.** `pip_size()`: gold $0.10, silver $0.01, forex as usual, anything else None (the strategy doesn't run there). The $0.10 is the usual meaning for gold but an assumption: the owner said "40 pips", not dollars.
- **Everything an alert claims must be visible on the chart it opens.** 1.5.1 also took breaks, retests and candles from the 1m chart, but a click opened 5m. The owner looked and found no BOS, no level and no sell candle, and they were right: 54% of those setups had no break on 5m, 29% of the entries were against their own 5m candle. So the break, the retest (`pulled`) and the candle are read on 5m, and `good_candle` checks the colour. After a rule change, look at a contact sheet of the 5m charts, not only at the numbers.
- **What is the owner's and what isn't.** Stop at most 40 pips, target 100, 1:3 or 1:2 against the 4H, the timeframes and the order of the steps are theirs. The other numbers in `Rules` translate their words ("main level", "good candle") and may be tuned.
- **Don't turn the owner's sentences into hard conditions.** They found the first version (1.5.0) too strict: it needed the 4H, 1H and 30m trends to agree and waited for every nearby sweep. The core is a small-timeframe break of structure at a main 4H/1H level, with the trend. The 4H trend leads, and a sweep matters mostly when a session opens.
- **It has no proven edge; don't present it as profitable.** Replay of Trend Retest on gold (its rules are those of 1.5.3): 1m candles from September to December 2026, 80 setups (5.5 a week), 30% reached the target (break-even is about 26%), +5.3 pips on average, give or take 7.0; 5m candles of 16 months, 292 setups (4.4 a week), 26%, 0.0 pips, give or take 3.5. Neither differs from zero.
  - **1H Trend Retest** (1.6.0), average pips a trade: 1m candles of 3.3 months, 16 setups (1.1 a week), 31% reached the target (30% needed), +1.4, give or take 14.1; 5m candles of 16 months, 50 setups, 32%, +4.1, give or take 8.6; 15m candles of June 2024 to July 2025, 25 setups, 36%, +3.8, give or take 10.2. None differs from zero. The 1H goes against the 4H about a third of the time.
    - The 30m and 15m made it steadier across the samples, not provably better. With the same targets the 1H alone gave -9.9, -1.4 and +6.8 pips, with the 30m added -4.5, -2.1 and -0.3, with the 15m added +3.4, +3.2 and +1.2.
    - Always 1:3 or always 100 pips gave +6.5 to +9.4, always 1:2 gave -1.2 to +3.3: all inside the same noise, so the owner's "1:3 or 1:2" stayed.
    - It was hardly ever open together with a Trend Retest trade (2 of 91).
  - 1.5.2, which skipped the setups that now wait: 45 setups, 29%, +6.7 pips, give or take 8.9; over 16 months 145 setups, 23%, -1.5 pips, give or take 4.6.
  - 1.5.1 on the same months: 196 setups (13 a week), 20%, -2.9 pips, give or take 3.7. Random entries with the 4H trend, at the same hours and with the same stops, did the same: 19%, -3.3 pips. The strict 1.5.0 rules: 60 setups, 17%, -8.6 pips.
  - **The 40-pip limit decides how many alerts there are:** more than half of the otherwise complete setups need a wider stop (41 to 174 pips). Until 1.5.2 they were skipped. The owner chose to let them wait for a better price (1.5.3): 72% get it, half of those within a minute or two, 90% within 10. Over 16 months the ones that waited made +1.1 pips, give or take 5.0, so this doubles the alerts but proves no better result.
  - **Stops do get hunted, and the owner minds it.** `_stop()` goes beyond a near high when 40 pips allow it. A second entry after a hunted stop lost about 9 pips a time. Moving the stop to the entry after +80 pips saved 3 trades and spoiled 3 winners in 16 months (about 1.5 pips a trade worse); after +50 to +70 it did more harm.
  - Extra conditions were tried on 1m, 5m (16 months) and 15m candles (2024-25): agreeing trends, 4H or 1H levels only, more tests, a session sweep, bigger swings, time of day. None helped on all of them, so none is a rule. Rejection-wick entries did worse on all three, but they are few and leaving them out didn't change the result. Check a new condition on all three before adding it.
  - None of 12 other stop/target sizes made money with the old rules. The average 5m candle was often wider than the 40-pip stop, which is why an alert can say "Fast market" (`Setup.fast`).
- **News.** `NewsFeed.ahead()` adds high-impact news of the next 2 hours to the alert (91% of the trades end within 2 hours). It only warns: a setup is never held back for it.
- **Toasts** are WinRT calls on one thread of `Toasts`' own; the chip's tick collects "shown", "clicked" and "failed" with `poll()`. A click opens the chart window at the setup (`TaskbarWidget.show_setup`).
  - `IToastNotifier.Setting` fails with "Element not found" until an app ID has shown its first toast. That means unknown, not turned off.
  - While nobody is at the PC, Windows leaves a toast up and queues the next one behind it, so `_show()` hides an older one first.
  - An event handler must live as long as its toast can be clicked (`_kept`). Freed too early, a click crashes the app.

## Day / Night theme

- **The setting.** `cfg["theme"]` is `"auto"` (the default), `"day"` or `"night"`. `theme.is_light(cfg)` gives the palette; Auto reads Windows' `AppsUseLightTheme`. Users switch it with **Theme: Auto · Day · Night** in the right-click menu (a segmented `Item(choices=...)`), or with the sun/moon button in the chart header (`win_rects` key `"theme"`), which switches to the opposite of what is showing.
- **Live switching.** `TaskbarWidget.set_theme(mode)` saves the setting and calls `apply_theme()`, which re-themes everything open:
  - `ChartPopup.set_theme(light)` swaps `self.c` between `LIGHT` and `DARK`, clears `_base_key` and restyles the window: the flyout border, or the title bar via DWM attributes plus `SWP_FRAMECHANGED`, so it repaints at once.
  - `ContextMenu.set_theme`.
  - `Updater.light`.
  - The Change pair window is rebuilt with its query and position kept.

  `keep_on_top()` also calls `apply_theme()` about once a second, which is how Auto follows Windows.
- **Palettes.** All theme colours live in `chart_popup.LIGHT` / `DARK`; `popup_views`, `context_menu`, `symbol_picker` and `updater` build on them. Cached sprites (`_pill`, `_icons`) are keyed by colour, and `FastDraw` caches only masks, so a switch needs no cache flush beyond `_base`. **Never hard-code a UI colour outside these palettes.** White text on coloured tags is fine in both themes.
- **`splash.py` and `onboarding.py`** pick their palette at start from the same setting. `onboarding` sets module globals via `_use_palette()` from its `DAY` / `NIGHT` dicts.
- **The taskbar chip is deliberately not themed.** `widget.Theme` follows the luminance of the sampled taskbar background (`sample_bg`), so the chip always contrasts with the taskbar it sits on.

## Hard-won gotchas

- **MetaTrader5 calls hold the GIL.** Don't put them in threads; split heavy history loads across ticks, as `SpikeClock.step` does. Network I/O (news, updater) is fine on threads.
- **Never write `config.json` with a BOM.** PowerShell's `Set-Content`/`Out-File` add one, `json.load` then fails, and the app silently falls back to defaults and overwrites the user's settings. Edit it with Python (`json.dump`), never with Windows PowerShell 5.1.
- **In this environment the Bash tool mangles backslashes** in heredocs and sed: `\\` is halved and `\u` can become something else. For edits that contain backslashes, write a Python patch script or use the Edit tool, and use `chr(92)` if needed. After any scripted patch, scan for control characters. The README once got a TAB inside `C:\path\to`.
- **`sed -i` in Git Bash strips the CRs** from the CRLF files (`chart_popup.py`, `widget.py`, `updater.py` and others), and the diff then shows the whole file. Use the Edit tool, or Python in binary mode.
- **The single-instance mutex**: stop the running app before starting another. From source it's `python main.py` (look it up via `Win32_Process` CommandLine); installed, it's `ForexInsight.exe`.
- **Compile MetaEditor via PowerShell `Start-Process`.** Git Bash rewrites the `/compile:` argument.
- **Forex Factory's website is behind Cloudflare. Don't scrape or bypass it.** Use only the public JSON feed `nfs.faireconomy.media/ff_calendar_thisweek.json`. `nextweek.json` returns 404 until it's published.
- **The News tab deliberately shows today only (Pakistan time)**, at the owner's request.
- **`widget.keep_on_top()` hides the chip while a full-screen app is in front.** It must not close the chart window and must ignore our own full-screen state (`chart.state == "full"`).

## Running, testing, verifying

- **Run from source:** `Code\run.bat`, or `python main.py` from `Code`. Add `--setup` to rerun the wizard. You must restart the app (stop the old process first) to see changes. Python is at `C:\Users\Mustajab\AppData\Local\Programs\Python\Python311\python.exe`.
- **This PC is Windows 11 on ARM64 (a VM).** Python must be the **x64** build (`winget install Python.Python.3.11 --architecture x64`): the `MetaTrader5` package only ships `win_amd64` wheels, and the app ships as x64 anyway. It runs under emulation. `build\python.ps1` finds that Python for the build scripts, ignoring PATH and the Microsoft Store `python` alias; set `FOREX_INSIGHT_PYTHON` to override it. Inno Setup is at `%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe`. MT5 is at `C:\Program Files\MetaTrader 5`.
- **Verify drawing offline.** Write a scratch script that builds `ChartPopup(None, feed, cfg, scale, light, fmt, get_tick, ...)` with a `SimpleNamespace` feed, sets `p.rates = mt5.copy_rates_from_pos(...)`, then calls `p.render().save(...)`, and look at the PNG. For other sizes: `p._resize_views(W); p.state = "window"; p._layout(W, H)`. Patch `save_config` to a no-op in tests.
- **Verify window behaviour** with a real `tk.Tk()` root, after `set_dpi_aware()`. Drive `_show()`, `toggle_max()`, `win.state(...)` and `toggle_full()` with `root.after` steps, read `winfo_*` and window styles, and use `ImageGrab` for screenshots. The owner has 2 monitors: the primary at 1920×1200 and a second to its left at 1920×1080. Display scale is 150%. (On 2026-12-22 only the primary was connected, at 100%, so check both scales.)
- **Test the real widget without touching the owner's settings:** point `APPDATA` at a temporary folder before importing `common`, then run `TaskbarWidget` on live MT5, or on recorded candles through a fake `MetaTrader5` module and a patched `time.time`. Traps in such tests:
  - `event_generate` clicks need a real `time=`; without it two clicks in a row count as a double-click.
  - While the display sleeps, Windows draws no toasts and ignores clicks on them. Wake it first.
  - `FastDraw` keys its text masks by `id(font)`. The app creates its fonts once, but a test that builds several `ChartPopup`s must clear `FastDraw._cache` in between, or text shows up in the wrong size.
- **Performance budget** at 1920×1128: about 9 ms to render and about 4.5 ms for the DIB, so 60 fps. Profile with `cProfile` before adding per-frame work. Cache anything derived from candles by a key such as `(tf, len, last time)`.

## Build, install, release

- **Build:** `powershell -ExecutionPolicy Bypass -File Code\build\build.ps1` → `Installer\ForexInsight-Setup-<APP_VERSION>.exe`. New modules are picked up automatically through imports; check `%TEMP%\ForexInsightBuild\work\ForexInsight\PYZ-00.toc` if in doubt.
- **Reinstall the owner's copy** after a build, so Windows search opens the new version. `build\reinstall.ps1` does all of this. By hand:
  1. Stop `ForexInsight.exe`.
  2. Run the setup with `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART` (it finds the folder it was installed in) and wait only for the installer process (`$p.WaitForExit()`), not `Start-Process -Wait`. That also waits for the app the installer launches, and hangs.
- **Release to users:** bump `APP_VERSION` in `common.py`, then run `build\publish.ps1 -Notes "..." -Server ubuntu@<ip> -Key <pem>`. It uploads the installer first and `latest.json` last. Installed apps notice it within 6 hours; 1.4.0 and later ask the user first (1.1.0 to 1.3.x install silently). Never overwrite an installer version that `latest.json` already references; bump the version instead.
- **Status (2026-12-23):** 1.5.1 is **published** (1.4.1 and 1.4.0 before it; 1.5.0 never was). 1.6.0 is built and installed on this PC, but not published (neither are 1.5.2 and 1.5.3). The server (AWS, ubuntu@54.84.118.251) serves `/var/www/downloads` at `https://(www.)mustajabsolutions.com/download/` through `/etc/nginx/snippets/forexinsight-downloads.conf`, included in the mustajabsolutions.com site config (set up by `build/server-setup.sh`). The website runs from `/var/www/Mustajab-Solutions` with pm2 (`mustajabsolutions`); it runs branch `main`, which includes the Forex Insight product page and /downloads. The server's GitHub token is dead, so push branches to the server repo over SSH. Each further upload still needs the owner's go-ahead.

## Feature history (in order)

1. **OB/FVG at liquidity** (ICT/SMC research-based). The FVG box was fixed to cover the full three-candle gap.
2. **Spike times.** The owner asked about the daily 10:30 PKT gold spike; the app now learns recurring spike minutes, marks them on the chart, and counts down on the chip and in the footer.
3. **Sessions and News tabs.** News is USD-relevant for gold, today only.
4. **Maximize/full screen**, then smooth rendering (frame coalescing, cached text/dashes, GDI blit), then the blink fix (`bg=""`), then instant hide when the pointer leaves the flyout.
5. **Session H/L liquidity** with text tags, and the chart as a real, movable, minimizable window across monitors.
6. **Day-open fix** (the chip's daily change is keyed on the broker's day), the build set up on this ARM PC, and the **Day / Night theme** (1.3.0).
7. **Weekend-aware** (1.3.1): the broker offset is no longer learned from frozen weekend ticks; spikes, the chip, the chart header, the Sessions axis and the News status know when the market is closed.
8. **Update prompt** (1.4.0): updates are offered with Update now / In 1 hour / Tomorrow instead of installing silently; the menu shows "Install update x.y.z" while one waits.
9. **New logo** (1.4.1): the Mustajab Solutions "m" with candles in its legs, released together with the update prompt.
10. **Trade setups** (1.5.0): the owner's strategies as switchable watchers with a Setups tab, chart drawing, Windows notifications and a chip alert. First strategy: Trend Retest. Its rules were loosened in 1.5.1 after the owner's feedback. In 1.5.2 everything is read on the 5m chart, a clicked setup gets the chart to itself, and the alert names news that is due. Since 1.5.3 a setup whose stop would be over 40 pips waits for a better price instead of being skipped.
11. **1H Trend Retest** (1.6.0): the other direction, with the 1H and 30m trend while the 4H goes against them, with a target of 1:3 or 1:2. In the flyout, two strategies show as short cards.
