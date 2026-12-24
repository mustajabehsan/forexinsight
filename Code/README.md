# Forex Insight

Live market prices from MetaTrader 5, shown as a small chip on the Windows taskbar. It covers gold, oil, forex, crypto, indices and stocks, with an interactive candle chart on hover and alerts when one of your trade setups forms.

```
( Au )  XAU/USD      ▼ 0.46%
        4,043.99      -18.73
```

## Folder structure

```
forex-insight/
├── Installer/                 FOR USERS: only the setup file
│   ├── ForexInsight-Setup-<ver>.exe, ForexInsight-Setup.exe (same file, fixed name)
│   └── latest.json            update manifest, written by publish.ps1
└── Code/                      FOR YOU: the source code
    ├── main.py … widget.py    Python modules (see table below)
    ├── run.bat                Run from source (add --setup for the wizard)
    ├── requirements.txt
    ├── assets/                icon.ico, logo.png, brand.png (bundled into the app); logo.svg, logo-1024.png (brand mark, from build/make_assets.py)
    └── build/                 build.ps1, reinstall.ps1, publish.ps1, setup.iss, make_assets.py, artwork/
```

The setup installs the app into `%LOCALAPPDATA%\Programs\Forex Insight\` by default, on this PC too, and remembers the folder for future updates. Settings are kept in `%APPDATA%\Forex Insight\config.json`, the trade setups you were alerted to in `setups.json` next to it. Temporary build files go to `%TEMP%\ForexInsightBuild`, not into the project.

## What users get: `Installer\ForexInsight-Setup.exe`

1. **Installer, Welcome page.**
2. **Installer, MetaTrader 5 page.** Setup looks for MT5 on the PC. If it isn't there, *Download and install MetaTrader 5* fetches the official installer from MetaQuotes and runs it. *Check again* and *Browse…* are there for unusual install locations.
3. **Installer, install and Finish.** This adds **Forex Insight** to Start → All apps, so Windows Search finds it. A desktop icon is optional. The Finish page offers to launch the app.
4. **App first run: Demo account step.** The page checks the MT5 login and turns green once a demo account is logged in.
5. **App first run: Finish step.** It offers *Start with Windows*, then shows the price on the taskbar.

Installing needs no admin prompt (only the MT5 installer asks for one). Uninstall from Settings → Apps. It removes the app, its shortcut, its startup entry and its settings. MetaTrader 5 is left installed.

## Using the widget

- The price flashes green or red on each tick. The change shown is since today's D1 open.
- **Hover** to open the flyout. Its **Chart / Sessions / News / Setups** switcher (top left) remembers the last tab you used.
- **Chart window:** the buttons at the top right of the flyout open the chart as a normal Windows window:
  - **Open as window** (square icon), or **double-click the flyout's header**: the chart opens maximized the first time. After that it opens where you left it: same monitor, size, and maximized or not.
  - It works like any app: a taskbar button, **minimize / maximize / close** in its title bar, resizing from the edges, Aero Snap, and **dragging by the title bar to another monitor**. Double-clicking the header inside also maximizes or restores it.
  - **Full screen** (corner icon, or **F11**) covers the monitor the window is on, taskbar included. **Esc**, F11 or the corner icon again goes back to the window; in full screen a **✕** closes it.
  - The window stays open until you close it, and the chip's hover flyout works as usual meanwhile. Candles keep their width, so a wider chart shows more history. All tabs work at any size, and the title bar follows the light or dark theme.
- The small flyout closes as soon as the pointer leaves it. Leaving the chip waits a quarter second, so you can move up into the flyout.
- **Chart tab:** an interactive candle chart with timeframes 1m, 5m, 15m, 30m, 1H, 4H and 1D.
  - **Mouse wheel** zooms (8 to 400 candles). **Drag** to pan; **Shift + wheel** also pans. **Double-click** jumps back to the latest candles.
  - **Drag the price axis** to stretch or squeeze the candles vertically. Click **AUTO** to fit them again.
  - The crosshair shows the exact price and time at the pointer.
  - The live price tag counts down to the candle's close, like TradingView.
  - **S/R** (top right, off by default) draws support and resistance zones from each timeframe's own swings. Every zone shows how often price was rejected there ("R · 4 tests"), with a mark on each test candle. A visit that closes through the zone counts as a break, not a test. Only zones tested at least twice are shown, the 3 nearest above and below the price.
  - **Liquidity** (top right, off by default) marks buy-side (BSL) liquidity at swing highs and sell-side (SSL) at swing lows, on every timeframe. Resting levels run to the right edge; once price trades through one it turns dotted and ends at the sweep candle.
  - **Setups** (top right, there while a strategy is switched on in the Setups tab) draws the trade setups on 1m to 1H charts. While one forms, you see what the strategy is watching: the main level, the broken level, liquidity that still has to be swept, and the entry and stop of a setup that waits for a better price ("SELL waiting"). A completed setup shows its main level, the break of structure ("BOS"), the sweep, and the trade as two boxes from the entry: stop in red, target in green. Its tag gives the result ("SELL · Trend Retest · +100 pips"). An open trade also has its prices on the axis. A setup you open from a notification or from the Setups tab gets the chart to itself, with every step labelled (see **Recent setups** below).
  - **Session H/L** (top right, in the row of the tab switcher, on by default) marks the high and low of the last completed **Asian**, **London** and **New York** sessions and of the **previous trading day** (the broker's daily candle), coloured like the Sessions tab, with the previous day in grey. A thick segment spans the session itself. The level then runs on as a solid line while it is untaken, tagged like "London High · BSL" (or "Asia Low · Fri" for an older day). Once price trades through it, it turns dotted up to the sweep candle, with a small circle and the tag "Asia High · swept". Levels at the same price share one tag ("Prev Day Low + NY Low · SSL"). Session times come from the sessions shown in the Sessions tab; highs and lows from 5-minute candles, refreshed every 20 seconds and checked against the live price in between.
  - **OB · FVG** (top right, off by default) draws order blocks and fair value gaps that sit at liquidity, on every timeframe. A fair value gap is a three-candle imbalance left by a strong displacement candle (at least a quarter of the average candle range tall). An order block is the last opposite candle before that displacement, kept only if the move closed beyond the previous swing (a break of structure). A zone is shown only with liquidity confluence: **swept** when the opposite pool (SSL under a bullish zone, BSL over a bearish one) was taken in the 5 candles before the move, a stop hunt followed by displacement; **near** when an untaken pool rests within one average candle range of it. Bullish zones are cyan, bearish pink. Order blocks have solid edges; FVGs dotted edges and a dotted 50% line. An FVG box always covers the full three-candle gap (candle 1 high to candle 3 low for a bullish one); the part later wicks have filled is shaded fainter, and the FVG disappears once 90% of it is filled; an order block disappears once a candle closes through it. Zones price has already revisited are drawn fainter. The 2 nearest of each kind are shown above and below the price.
- **Spike times.** Some minutes of the day burst with activity almost every day, news or not, because a big market opens or resumes then. For gold that includes 6:00 AM and 10:30 AM Pakistan time, when the Shanghai markets open and come back from lunch. The app learns these minutes for each symbol from its last three weeks of 1-minute candles (about 30,000). A minute counts when its tick volume is at least 2× the 30 minutes before it on 70% of days or more, and its candles are typically 1.5× bigger than normal. Learning runs in small steps so the chip never freezes, and repeats every 6 hours or when you change pair.
  - The chart footer counts down to the next one ("Spike 6:00 PM in 7:05:53"). It turns solid amber in the last 2 minutes.
  - On 1m to 30m charts, every candle that held a spike gets an amber band and a bolt. Hover one to see how it behaves: activity multiple, days it happened, typical move, and up/down count. A dashed line marks where the next one will start. Click the footer countdown to hide or show these markers.
  - The taskbar chip warns too: for 2 minutes before a spike and during its first minute, the percent change is replaced by an amber countdown ("⚡ 01:45", then "⚡ NOW"). Turn this off with **Spike-time alerts** in the right-click menu.
  - It tells you when to expect volatility, not which way. Gold's 10:30 spike closed up on 12 of 22 days and down on 10.
- **Sessions tab:** a 24-hour timeline in Pakistan time of the four forex sessions: Sydney 7–16, Tokyo 9–18, London 8–17 and New York 8–17, each in its own local time.
  - Each city's daylight saving time is applied, so the times shift by themselves through the year. In November London opens at 1:00 PM and New York at 6:00 PM; in July both open an hour earlier.
  - Each row shows the session's hours, whether it's open ("Open · 2h 53m left" or "Opens in 1h 53m"), and this symbol's high-to-low range in the current or last session.
  - Shaded columns mark where sessions overlap. The London + New York overlap, the most liquid hours, is the strongest and is named under the timeline.
  - The axis also shows this symbol's spike times (⚡) and today's high-impact news (red dots). A white line marks now.
  - On weekends (Friday 5 PM to Sunday 5 PM New York time) it shows when the market reopens.
- **News tab:** today's economic calendar only (Pakistan time), from Forex Factory's public feed (`nfs.faireconomy.media`), so it matches the Forex Factory website. Earlier and later days are hidden. Today's released events stay, dimmed, above a red "now" line.
  - **Fallback: MT5 calendar.** If Forex Factory's file doesn't cover today, for example right at its weekly rollover, the app fills today from MetaTrader 5's built-in calendar. Those days are tagged "MT5 calendar". This needs the optional service below; otherwise the tab says the day is missing.
  - **The optional MT5 calendar service.** The MetaTrader5 Python package can't read the calendar, so `mql5/ForexInsightCalendar.mq5` runs as an MT5 service. Every 5 minutes it writes the next 9 days to `%APPDATA%\MetaQuotes\Terminal\Common\Files\ForexInsight\calendar.json`. It only reads data and never trades.
  - The app copies the compiled service (`assets/ForexInsightCalendar.ex5`) into the terminal's `MQL5\Services` folder when it connects. Starting it is a one-time step in MT5: **Navigator → Services → right-click Forex Insight Calendar → Add service → OK**. MT5 then restarts it with the terminal. Until it runs, the News tab says from which day events are missing.
  - To rebuild the service after editing it, run `MetaEditor64.exe /compile:"Code\mql5\ForexInsightCalendar.mq5"` and copy the `.ex5` into `Code\assets`.
  - It is filtered to the currencies that move this symbol by default: USD for gold, oil, US indices and crypto; both currencies for a forex pair. Switch to **All** for every currency.
  - Impact filter: **High**, **Med+** (default) or **All**. Each event shows a colour bar for its impact (red high, orange medium, yellow low), its currency, title, and the forecast and previous values. Days from the MT5 calendar also show the actual value once released; Forex Factory's feed has none.
  - It opens scrolled to the next release, which shows a countdown. A red "now" line separates released events from upcoming ones, and the day header stays pinned while you scroll.
  - The calendar is fetched in the background at most every 30 minutes and kept in `%APPDATA%\Forex Insight\news_cache.json`, so it still shows offline ("Offline · 9:40 AM"). Only an anonymous request is sent.
- **Setups tab:** strategies that watch the market for you and tell you when a trade setup is complete. Every strategy has a switch and is off until you turn it on. **The app only alerts. It never opens, changes or closes a trade.**
  - A strategy that is on shows which way it looks (**Watching for a sell** or **Watching for a buy**), how far the current setup has come, step by step, and what it waits for next ("Waiting for a pullback up to 1H resistance 3,584.88 – 3,595.61").
  - **Trend Retest** looks for a break of structure on the 5-minute chart, at a main level of the big chart, in the direction of the trend. The break, the retest and the entry candle are all 5-minute candles, so you can see each of them on the chart that opens. It reads each step from closed candles, never from one that is still moving, so an alert never changes or disappears afterwards.
    1. **Trend:** the 4H chart sets the direction. Lower highs and lower lows mean sells only, higher highs and higher lows buys only. The 1H and 30m don't have to agree: when they go the other way, that is the pullback. The alert names the charts that do agree ("4H + 1H trend").
    2. **Level:** price pulls back to a main resistance (for a sell) or support (for a buy) of the 4H or 1H chart, one that turned price away at least twice, and respects it: no 15m candle closes through it.
    3. **Break:** from that level, a 5m candle closes beyond the last swing of the pullback, a break of structure.
    4. **Retest:** price moves away from the broken level, then comes back to it: at least one 5m candle closes against the break, or the entry candle itself is a rejection wick at the level.
    5. **Sweep:** not needed, with one exception. A new session often takes the last session's high or low first. So in the first 3 hours after Asia, London or New York opens, a sell waits if the last session's high is still untaken and within 40 pips (a buy: its low). Any other sweep is only shown ("Asia high swept").
    6. **Candle:** a 5m reversal candle closes back beyond the broken level: a long rejection wick, an engulfing candle, or a strong close that takes back at least half of the pullback candle before it. An engulfing candle or strong close is red for a sell and green for a buy; a rejection wick may have a tiny body of the other colour.
    7. **Entry:** at that candle's close, if the stop is at most 40 pips away. If it is further, the setup isn't skipped: it waits until price comes back to where the same stop is 40 pips away, and enters there. The tab says what it waits for ("Waiting for price to come back up to 3,602.43, where the stop is 40 pips, not 71"). About 3 in 4 get there, most within a few minutes. The wait ends when the setup no longer holds: a 5m candle closes well back through the broken level, the main level breaks, the 4H trend turns, a session high or low has to be swept first, price has already run 100 pips, or 2 hours have passed since the retest.
  - **1H Trend Retest** takes the same steps the other way round: with the 1H and 30m trend while the 4H goes against them. When the 4H is down but the 1H and 30m are up, Trend Retest looks for a sell and this one looks for a buy, at the same time. (With the 4H up and the 1H and 30m down, it looks for a sell.) Its trades go against the big trend, so two things are different:
    - **More confirmation:** the 30m and the 15m have to trend the same way as the 1H when it enters. If one of them doesn't yet, the card says so ("waiting for the 15m trend to turn up too").
    - **A smaller target:** 1:3, three times the stop, or 1:2 if a main 4H or 1H level stands in the way. It is never more than 100 pips, so a 40-pip stop gives 100 pips (1:2.5) or 80 pips (1:2).

    While the 4H and 1H agree it has nothing to do and shows **Standing by**. It has its own switch; until you use one of the two switches, it is on when Trend Retest is on.
  - **Stop and target:** the stop goes just beyond the retest's extreme. If another high is just above it (for a buy: a low just below), it goes beyond that one too, because the market often takes the stops resting there first. It is always 20 to 40 pips from the entry. Trend Retest's target is 100 pips. A pip is $0.10 on gold (40 pips = $4.00), $0.01 on silver and the usual one on forex pairs. Oil, indices, crypto and stocks aren't priced in pips, so the strategy says "Not for this pair" there.
  - **The alert:** you get one per setup, when it is time to enter: the moment the entry candle closes or, if the entry had to wait, the moment price is back. Windows shows a notification with the entry, the ratio of stop to target ("1:2.5"), the stop and target, the strategy, the main level and the candle ("engulfing at 9:20 PM" if that was earlier), the charts that trend its way or "against the 4H trend", the session high or low it swept, and high-impact news due within the next 2 hours ("USD news 6:30 PM"), because a news spike can run through any stop. A 1H Trend Retest alert also names the main level that stands in the way ("4H resistance at 4,361.12"). For 3 minutes the chip shows **▼ SELL** or **▲ BUY** over the entry price. Click the notification to open the chart at the setup. If Windows' notifications are turned off for Forex Insight, the app shows its own card above the chip instead. The **Notify** and **Sound** buttons at the top of the tab switch these off; **Trade setup alerts** in the right-click menu is the same switch as Notify.
  - An alert says **Fast market** when the average 5m candle is wider than the 40-pip stop. Ordinary movement can reach the stop then.
  - **Recent setups** lists what the strategies found in the last 7 days and everything you were alerted to before, with the result in pips. If both strategies found some, **4H** (Trend Retest) or **1H** (1H Trend Retest) next to SELL or BUY says whose it is. In a wide window it also names each setup's level and candle. Click one and the chart opens at it on 5m, with only that setup on it: the main level ("1H resistance · 7 tests"), the break ("BOS"), the retest, the entry candle ("Rejection wick · SELL"), the place where price came back if the entry had to wait ("Price back · SELL"), the sweep if there was one, the main level in its way ("4H resistance ahead"), and the stop and target ("Target 80 pips · 1:2"). You can zoom, pan, change the timeframe and switch other overlays on; none of that is saved. The **✕** on its label, Esc or the **Setups** button closes it and brings your own timeframe and overlays back. Results include the spread, and a candle that touches both stop and target counts as stopped.
  - The strategies watch the chip's pair, whatever tab or timeframe is open, as long as the app and MetaTrader 5 are running. When a strategy is switched on, or the pair changes, it first reads the last week of candles, which takes about 20 seconds.
- **News alerts on the chip:** for 5 minutes before a high-impact release for this symbol's currencies, and 2 minutes after, the percent change becomes a red countdown ("● 04:12"). This takes priority over the spike countdown. Turn it off with **High-impact news alerts** in the right-click menu.
- **Day / Night theme:** **Theme: Auto · Day · Night** in the right-click menu, or the **sun/moon button** in the chart's header (top right, next to the full-screen button).
  - **Auto** (the default) follows Windows' app mode (Settings → Personalization → Colors) and switches by itself, within a second, when Windows does.
  - Switching takes effect at once in everything that's open: the flyout, the chart window and its title bar, the right-click menu, the Change pair window and update notices. The splash and the first-run wizard use it too.
  - The **taskbar chip** always matches the taskbar it sits on, whatever the theme, so its text stays readable.
- **Weekends and closed markets:** gold and forex close from Friday 5 PM to Sunday 5 PM New York time (Saturday 3 AM to Monday 3 AM Pakistan time in winter). While a symbol isn't trading:
  - The chip shows **Closed** under the last session's change, with no spike or news countdowns.
  - The chart header says which day the change belongs to ("−33.34 (−0.90%) Friday · closed").
  - Spike times skip the closed hours, and the footer names the next one's day ("Spike Mon 5:00 AM").
  - The Sessions timeline draws no spike marks on a closed day, and the News tab says the market is closed.

  "Not trading" is judged from the symbol's own ticks (none for 10 minutes), so it also covers holidays and daily breaks. Crypto, which trades at weekends, keeps its weekend spikes.
- **Right-click** opens the menu: Change pair, Reconnect, Dock next to tray, Account setup, Start with Windows, Spike-time alerts, High-impact news alerts, Trade setup alerts (while a strategy is on), Theme, Check for updates, Exit.
- **Change pair** searches everything your broker offers. "oil" finds USOIL and UKOIL, "gold" finds XAUUSD, "nas" finds USTEC.
- Drag the chip along the taskbar to move it. It hides while a fullscreen app is in front.

## Building

```
winget install Python.Python.3.11 --architecture x64
winget install JRSoftware.InnoSetup
python -m pip install -r Code/requirements.txt pyinstaller
powershell -ExecutionPolicy Bypass -File Code/build/build.ps1
```

To update the copy installed on this PC afterwards (stops the app, installs silently over it and restarts it, settings kept):

```
powershell -ExecutionPolicy Bypass -File Code/build/reinstall.ps1
```

Use the **x64** Python, even on an ARM PC: the `MetaTrader5` package only exists for x64 Windows. `build/python.ps1` finds that Python for `build.ps1` and `publish.ps1` even when it isn't on PATH; set `FOREX_INSIGHT_PYTHON` to use another one. On an ARM PC the build runs under emulation and takes several minutes.

| `Code/` file | What |
|---|---|
| `main.py` | Entry point. Plays the splash, runs the wizard on first run, then the widget. |
| `splash.py` | Animated "mustajab SOLUTIONS" startup splash (click to skip). |
| `common.py` | App name, settings, startup registration, migration from the old name. |
| `onboarding.py` | First-run wizard (MT5 and demo-account checks). |
| `mt5_detect.py` | Finds `terminal64.exe` and checks whether the account is demo or real. |
| `widget.py` | The taskbar chip. |
| `popup_views.py` | The flyout's Sessions, News and Setups tabs. |
| `setups.py` | The trade-setup strategies, and the watcher that runs them on live candles. |
| `notify.py` | Windows notifications, and the app's own card when Windows won't show them. |
| `sessions.py` | Forex session hours with each city's daylight-saving rules; overlaps; market open/closed. |
| `news.py` | Economic calendar feed: background fetch, disk cache, currency/impact filters. |
| `chart_popup.py` | The hover candle chart, and the chart window / full screen. |
| `session_liquidity.py` | Last Asian / London / New York session and previous-day highs and lows, and when each was swept. |
| `context_menu.py` | The right-click menu. |
| `theme.py` | Day / Night setting (Auto follows Windows). |
| `spikes.py` | Learns each symbol's recurring spike minutes from 1-minute history; next-spike countdown. |
| `symbols.py` | Broker symbol catalog: categories, labels, badges and search. |
| `symbol_picker.py` | The Change pair window. |
| `updater.py` | Automatic updates from mustajabsolutions.com. |

## Before distributing

- **Code-sign** the app exe and the setup exe. Unsigned installers trigger a Windows SmartScreen warning ("Windows protected your PC").
- The version lives only in `APP_VERSION` in `Code/common.py`. `build.ps1` passes it to the installer.

## Automatic updates

Installed apps (1.1.0 and later) read `https://www.mustajabsolutions.com/download/latest.json` 45 seconds after starting and every 6 hours. Users can also choose **Check for updates** in the right-click menu. When the version there is newer, the app:

1. downloads the installer in the background (from the same site, HTTPS only);
2. checks its SHA-256 against `latest.json` and discards it on a mismatch;
3. waits until no menu or chart is open, then asks in a small window above the chip: **Update now**, **In 1 hour** or **Tomorrow** (closing it means in 1 hour). The choice is saved, so a restart doesn't ask again early. While an update waits, the right-click menu shows **Install update x.y.z** instead of Check for updates, and Check for updates always asks at once;
4. on Update now it shows "Updating Forex Insight to x.y.z…" and runs the installer silently;
5. the installer replaces the app in the same folder, keeps settings and the MT5 path, and starts the new version.

A version that was installed but didn't take is not retried for 24 hours, so a bad release can't loop. Copies older than 1.1.0 have no updater; those users install 1.1.0 by hand once.

### Releasing an update

1. Bump `APP_VERSION` in `Code/common.py` (for example `1.1.0` to `1.2.0`).
2. Build, write `latest.json` and upload in one step:

   ```
   powershell -ExecutionPolicy Bypass -File Code/build/publish.ps1 -Notes "What changed" -Server ubuntu@<server-ip> -Key C:\path\to\aws-key.pem
   ```

   It uploads the installer first and `latest.json` last, then reads the live `latest.json` back to confirm. Leave out `-Server` to only build; then upload the three files in `Installer\` yourself, `latest.json` last.

### One-time server setup (AWS, nginx)

The site is a Next.js app behind nginx. The update files are served by nginx straight from a folder, so uploading never needs a website rebuild.

```
sudo mkdir -p /var/www/downloads
sudo chown ubuntu:ubuntu /var/www/downloads
```

In the nginx `server { … }` block for www.mustajabsolutions.com that has `listen 443` (for example `/etc/nginx/sites-available/default`), above the `location /` that proxies to Next.js:

```
location = /download/latest.json {
    alias /var/www/downloads/latest.json;
    default_type application/json;
    add_header Cache-Control "no-cache, must-revalidate";
}
location /download/ {
    alias /var/www/downloads/;
    autoindex off;
}
```

```
sudo nginx -t && sudo systemctl reload nginx
```

The page at `/download` (no trailing slash) stays with Next.js, so the website can still have a download page. Its button can link to `https://www.mustajabsolutions.com/download/ForexInsight-Setup.exe`, which always holds the newest installer.

Whoever can write to `/var/www/downloads` can push a program to every user. Keep the server's SSH key private. Code-signing the installer also protects against this.
