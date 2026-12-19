# Forex Insight: developer notes for Claude

Forex Insight is a Windows taskbar app. A small price chip sits on the taskbar and shows a live MetaTrader 5 price. Hovering it opens a flyout with an interactive candle chart and Sessions and News tabs. The chart can also open as a normal window or go full screen. It's built with Python 3.11, Tkinter, Pillow, numpy and the `MetaTrader5` package. It ships as a PyInstaller exe inside an Inno Setup installer and updates itself from mustajabsolutions.com.

**Read `Code/README.md` first.** It documents every user-facing feature, the build, and the update and release process. This file covers how the code works and the traps found while building it.

The owner trades gold (broker symbol `XAUUSDm` on Exness, server time = UTC+0) and lives in Pakistan (PKT = UTC+5). Times shown in the UI are Pakistan time. They want features "implemented professionally": verify them against live MT5 data, and keep the visual polish consistent with what already exists.

## Layout

```
forex-insight/
  Code/                 source (this is the project; run.bat starts it from source)
  Installer/            built setups + latest.json (ForexInsight-Setup-<ver>.exe)
  Installed Software/   the owner's own installed copy (Start menu / Windows search opens THIS)
```

| File | Role |
|---|---|
| `main.py` | Entry: single-instance mutex, DPI awareness, AppUserModelID, splash, first-run wizard, then the widget |
| `common.py` | `APP_VERSION` (the only version source), config load/save (`%APPDATA%\Forex Insight\config.json`), `resource_path`, startup registration |
| `widget.py` | `TaskbarWidget` (the chip), `Mt5Feed`, `ChipRenderer`, `Theme`. `tick()` is the main loop (polls MT5, steps SpikeClock, refreshes news). `compose()` builds the chip text, including news and spike alert countdowns. `keep_on_top()` keeps the chip above the taskbar |
| `chart_popup.py` | `ChartPopup`: flyout, chart window and full screen. All chart drawing, the ICT/SMC overlays, input handling and the GDI blit |
| `popup_views.py` | `SessionsView` and `NewsView`: the non-chart tabs, drawn into an area that `ChartPopup` hands them |
| `session_liquidity.py` | Last Asian/London/NY session and previous-day highs and lows, plus when each was swept |
| `sessions.py` | Session hours with hand-written DST rules (us/eu/au; tzdata isn't bundled), overlaps, market open, `pk_clock`, `span` |
| `spikes.py` | Learns recurring high-activity minutes from 30k one-minute bars (`SpikeClock.step` loads 2,000 bars per tick) |
| `news.py` | Forex Factory weekly JSON feed (background thread, disk cache, 30-minute refresh), plus an optional MT5 calendar export |
| `mql5/ForexInsightCalendar.mq5` | Optional MT5 service that exports MT5's calendar to the common Files folder (a fallback only) |
| `updater.py` | Auto-update: `latest.json` → download → SHA-256 check → silent install |
| `symbols.py`, `symbol_picker.py` | Broker symbol catalogue and the Change pair window |
| `context_menu.py` | Custom-drawn right-click menu (Item, toggles) |
| `onboarding.py`, `mt5_detect.py`, `splash.py` | First-run wizard, MT5 detection, splash |
| `build/build.ps1`, `build/setup.iss`, `build/publish.ps1` | Build the exe and installer; publish to the server |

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
- **Broker time.** MT5 candle times are server time. The module-global `_server_offset` (server minus UTC, learned from live ticks in `learn_offset()` and saved as `cfg["server_utc_offset"]`) converts them: `utc = server_time - _server_offset`.

## Hard-won gotchas

- **MetaTrader5 calls hold the GIL.** Don't put them in threads; split heavy history loads across ticks, as `SpikeClock.step` does. Network I/O (news, updater) is fine on threads.
- **Never write `config.json` with a BOM.** PowerShell's `Set-Content`/`Out-File` add one, `json.load` then fails, and the app silently falls back to defaults and overwrites the user's settings. Edit it with Python (`json.dump`), never with Windows PowerShell 5.1.
- **In this environment the Bash tool mangles backslashes** in heredocs and sed: `\\` is halved and `\u` can become something else. For edits that contain backslashes, write a Python patch script or use the Edit tool, and use `chr(92)` if needed. After any scripted patch, scan for control characters. The README once got a TAB inside `C:\path\to`.
- **The single-instance mutex**: stop the running app before starting another. From source it's `python main.py` (look it up via `Win32_Process` CommandLine); installed, it's `ForexInsight.exe`.
- **Compile MetaEditor via PowerShell `Start-Process`.** Git Bash rewrites the `/compile:` argument.
- **Forex Factory's website is behind Cloudflare. Don't scrape or bypass it.** Use only the public JSON feed `nfs.faireconomy.media/ff_calendar_thisweek.json`. `nextweek.json` returns 404 until it's published.
- **The News tab deliberately shows today only (Pakistan time)**, at the owner's request.
- **`widget.keep_on_top()` hides the chip while a full-screen app is in front.** It must not close the chart window and must ignore our own full-screen state (`chart.state == "full"`).

## Running, testing, verifying

- **Run from source:** `Code\run.bat`, or `python main.py` from `Code`. Add `--setup` to rerun the wizard. You must restart the app (stop the old process first) to see changes. Python is at `C:\Users\Muhammad Mustajab\AppData\Local\Programs\Python\Python311\python.exe`.
- **Verify drawing offline.** Write a scratch script that builds `ChartPopup(None, feed, cfg, scale, light, fmt, get_tick, ...)` with a `SimpleNamespace` feed, sets `p.rates = mt5.copy_rates_from_pos(...)`, then calls `p.render().save(...)`, and look at the PNG. For other sizes: `p._resize_views(W); p.state = "window"; p._layout(W, H)`. Patch `save_config` to a no-op in tests.
- **Verify window behaviour** with a real `tk.Tk()` root, after `set_dpi_aware()`. Drive `_show()`, `toggle_max()`, `win.state(...)` and `toggle_full()` with `root.after` steps, read `winfo_*` and window styles, and use `ImageGrab` for screenshots. The owner has 2 monitors: the primary at 1920×1200 and a second to its left at 1920×1080. Display scale is 150%.
- **Performance budget** at 1920×1128: about 9 ms to render and about 4.5 ms for the DIB, so 60 fps. Profile with `cProfile` before adding per-frame work. Cache anything derived from candles by a key such as `(tf, len, last time)`.

## Build, install, release

- **Build:** `powershell -ExecutionPolicy Bypass -File Code\build\build.ps1` → `Installer\ForexInsight-Setup-<APP_VERSION>.exe`. New modules are picked up automatically through imports; check `%TEMP%\ForexInsightBuild\work\ForexInsight\PYZ-00.toc` if in doubt.
- **Reinstall the owner's copy** after a build, so Windows search opens the new version:
  1. Stop `ForexInsight.exe`.
  2. Run the setup with `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DIR="E:\Project Workspace\Learn\forex-insight\Installed Software"` and wait only for the installer process (`$p.WaitForExit()`), not `Start-Process -Wait`. That also waits for the app the installer launches, and hangs.
- **Release to users:** bump `APP_VERSION` in `common.py`, then run `build\publish.ps1 -Notes "..." -Server ubuntu@<ip> -Key <pem>`. It uploads the installer first and `latest.json` last. Installed apps (1.1.0 and later) update themselves silently within 6 hours. Never overwrite an installer version that `latest.json` already references; bump the version instead.
- **Status:** version 1.2.0 is built and installed on the owner's machine but **not published**. The live server still serves 1.1.3. Publishing, and any upload, needs the owner's go-ahead.

## Feature history (in order)

1. **OB/FVG at liquidity** (ICT/SMC research-based). The FVG box was fixed to cover the full three-candle gap.
2. **Spike times.** The owner asked about the daily 10:30 PKT gold spike; the app now learns recurring spike minutes, marks them on the chart, and counts down on the chip and in the footer.
3. **Sessions and News tabs.** News is USD-relevant for gold, today only.
4. **Maximize/full screen**, then smooth rendering (frame coalescing, cached text/dashes, GDI blit), then the blink fix (`bg=""`), then instant hide when the pointer leaves the flyout.
5. **Session H/L liquidity** with text tags, and the chart as a real, movable, minimizable window across monitors.
