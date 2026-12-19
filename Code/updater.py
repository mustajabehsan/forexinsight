"""Automatic updates from mustajabsolutions.com.

The website hosts a small manifest next to the installer:

    https://www.mustajabsolutions.com/download/latest.json
    {"version": "1.1.0",
     "url": "https://www.mustajabsolutions.com/download/ForexInsight-Setup-1.1.0.exe",
     "sha256": "<hex digest of that file>",
     "notes": "What changed"}

The installed app checks it shortly after start and every few hours. When the
version is newer it downloads the installer in the background and verifies the
SHA-256, then asks the user: "Update now", "In 1 hour" or "Tomorrow". A
snooze is saved in cfg["update_snooze"], so it survives a restart, and while an
update waits the right-click menu offers "Install update <version>". Installing
runs the installer silently; it closes this app and starts the new version.

build/publish.ps1 writes latest.json and uploads both files.
"""

import hashlib
import json
import os
import subprocess
import tempfile
import threading
import time
import tkinter as tk
import urllib.parse
import urllib.request

from common import APP_ID, APP_VERSION, FROZEN, save_config

MANIFEST_URL = os.environ.get("FOREX_INSIGHT_UPDATE_URL",
                              "https://www.mustajabsolutions.com/download/latest.json")
FIRST_CHECK_MS = 45 * 1000
CHECK_EVERY_MS = 6 * 3600 * 1000
BUSY_RETRY_MS = 20 * 1000            # wait while the user has a menu/chart open
SNOOZE_CHOICES = (("In 1 hour", 3600), ("Tomorrow", 24 * 3600))
CLOSE_SNOOZE = 3600                  # closing the prompt = ask again in an hour
NOTICE_MS = 3500                     # how long the "Updating…" notice shows before installing
RETRY_SAME_AFTER = 24 * 3600         # don't retry a version that failed to install for a day
MAX_SIZE = 300 * 1024 * 1024
TIMEOUT = 30


def parse_version(v):
    return tuple(int(p) for p in str(v).strip().lstrip("v").split("."))


def _allowed(url):
    """https only, on the manifest's own host (plain http only for local tests)."""
    u, m = urllib.parse.urlparse(url), urllib.parse.urlparse(MANIFEST_URL)
    if u.hostname != m.hostname:
        return False
    return u.scheme == "https" or (u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost"))


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": f"{APP_ID}/{APP_VERSION} updater",
                                               "Cache-Control": "no-cache"})
    return urllib.request.urlopen(req, timeout=TIMEOUT)


def fetch_manifest():
    with _get(MANIFEST_URL) as r:
        m = json.loads(r.read(64 * 1024).decode("utf-8-sig"))
    parse_version(m["version"])                      # raises on a malformed version
    if not _allowed(m["url"]) or len(m.get("sha256", "")) != 64:
        raise ValueError("manifest points somewhere unexpected")
    return m


def download(m):
    """Download and verify the installer; returns its path."""
    folder = os.path.join(tempfile.gettempdir(), f"{APP_ID}Update")
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, f"ForexInsight-Setup-{m['version']}.exe")
    want = m["sha256"].lower()
    if os.path.exists(dest) and _sha256(dest) == want:
        return dest                                  # already downloaded earlier
    part = dest + ".part"
    h, size = hashlib.sha256(), 0
    with _get(m["url"]) as r, open(part, "wb") as f:
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_SIZE:
                raise ValueError("installer is too large")
            h.update(chunk)
            f.write(chunk)
    if h.hexdigest() != want:
        os.remove(part)
        raise ValueError("installer checksum does not match")
    os.replace(part, dest)
    return dest


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class Updater:
    """Background update checks for the taskbar widget.

    anchor()  -> (x, y, w, h) of the chip, for placing the notice
    busy()    -> True while the user is interacting (menu, chart, picker open)
    quit()    -> close the widget so the installer can replace it
    """

    def __init__(self, root, cfg, scale, light, anchor, busy, quit):
        self.root, self.cfg, self.s = root, cfg, scale
        self.light, self.anchor, self.busy, self.quit = light, anchor, busy, quit
        self.thread = None
        self.result = None
        self.manual = False
        self.notice = None
        self.prompt = None
        self.pending = None              # (manifest, installer path) waiting for the user
        self._remind_id = None

    def start(self):
        if FROZEN or "FOREX_INSIGHT_UPDATE_URL" in os.environ:
            self.root.after(FIRST_CHECK_MS, self._scheduled)

    def _scheduled(self):
        self.check()
        self.root.after(CHECK_EVERY_MS, self._scheduled)

    # checking -----------------------------------------------------------------
    def check(self, manual=False):
        if manual and self.pending is not None:      # already downloaded: just ask
            self.hide_notice()
            self.show_prompt(*self.pending)
            return
        if self.thread is not None:
            if manual:
                self.manual = True
                self.show_notice("Checking for updates…")
            return
        self.manual = manual
        if manual:
            self.show_notice("Checking for updates…")
        self.result = None
        self.thread = threading.Thread(target=self._work, daemon=True)
        self.thread.start()
        self.root.after(300, self._poll)

    def _work(self):
        try:
            m = fetch_manifest()
            if parse_version(m["version"]) <= parse_version(APP_VERSION):
                self.result = ("current", None)
                return
            tried = self.cfg.get("update_attempt") or {}
            if (not self.manual and tried.get("version") == m["version"]
                    and time.time() - tried.get("time", 0) < RETRY_SAME_AFTER):
                self.result = ("skipped", m)     # installed before but we're still old
                return
            self.result = ("ready", (m, download(m)))
        except Exception as exc:
            self.result = ("error", exc)

    def _poll(self):
        if self.thread.is_alive():
            self.root.after(300, self._poll)
            return
        self.thread = None
        kind, value = self.result
        if kind == "ready":
            self.pending = value
            if self.manual:
                self.hide_notice()
            self._offer(*value, manual=self.manual)
        elif self.manual:
            if kind == "error":
                self.show_notice("Couldn't check for updates. Try again later.", 4000)
            else:
                self.show_notice(f"Forex Insight {APP_VERSION} is up to date.", 3000)

    # asking -------------------------------------------------------------------
    def pending_version(self):
        """Version of a downloaded update waiting to be installed, or None."""
        return self.pending[0]["version"] if self.pending else None

    def _offer(self, m, path, manual=False):
        """Ask about this update now, or when its snooze runs out."""
        self._cancel_remind()
        if self.prompt is not None:
            return
        if not manual:
            snooze = self.cfg.get("update_snooze") or {}
            left = snooze.get("until", 0) - time.time()
            if snooze.get("version") == m["version"] and left > 0:
                self._remind(m, path, left * 1000)
                return
            if self.busy():
                self._remind(m, path, BUSY_RETRY_MS)
                return
        self.show_prompt(m, path)

    def _remind(self, m, path, ms):
        ms = int(min(max(ms, 1000), CHECK_EVERY_MS))
        self._remind_id = self.root.after(ms, lambda: self._offer(m, path))

    def _cancel_remind(self):
        if self._remind_id is not None:
            self.root.after_cancel(self._remind_id)
            self._remind_id = None

    def _snooze(self, m, path, seconds):
        self.hide_prompt()
        self.cfg["update_snooze"] = {"version": m["version"], "until": time.time() + seconds}
        save_config(self.cfg)
        self._remind(m, path, seconds * 1000)

    def install_now(self):
        """Install the waiting update (the menu's "Install update" item)."""
        if self.pending is not None:
            self._start_install(*self.pending)

    # installing ---------------------------------------------------------------
    def _start_install(self, m, path):
        self.hide_prompt()
        self._cancel_remind()
        self.cfg.pop("update_snooze", None)
        self.show_notice(f"Updating Forex Insight to {m['version']}…", NOTICE_MS + 2000)
        self.root.after(NOTICE_MS, lambda: self._install(m, path))

    def _install(self, m, path):
        if not FROZEN:
            self.show_notice(f"Update {m['version']} downloaded (installs only from the app, "
                             "not from source).", 5000)
            return
        self.cfg["update_attempt"] = {"version": m["version"], "time": time.time()}
        save_config(self.cfg)
        try:
            # The installer closes this app, replaces it and starts the new version.
            subprocess.Popen([path, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-"],
                             close_fds=True)
        except OSError:
            self.show_notice("Couldn't start the update. It will retry later.", 4000)
            return
        self.quit()

    # notice -------------------------------------------------------------------
    def show_notice(self, text, ms=None):
        """Small rounded note above the chip; replaces any earlier one."""
        from chart_popup import DARK, LIGHT, _rgb_hex
        c = LIGHT if self.light else DARK
        self.hide_notice()
        s = self.s
        win = self.notice = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=_rgb_hex(c["bg"]))
        tk.Label(win, text=text, bg=_rgb_hex(c["bg"]), fg=_rgb_hex(c["fg"]),
                 font=("Segoe UI", 10), padx=round(14 * s), pady=round(9 * s)).pack()
        win.update_idletasks()
        ax, ay, aw, _ = self.anchor()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        sw = win.winfo_screenwidth()
        x = min(max(0, ax + aw // 2 - w // 2), sw - w - round(8 * s))
        win.geometry(f"+{x}+{ay - h - round(10 * s)}")
        win.update_idletasks()
        _round_corners(win, c["border"])
        win.bind("<Button-1>", lambda e: self.hide_notice())
        if ms:
            win.after(ms, lambda w=win: self.hide_notice(w))

    def hide_notice(self, only=None):
        if self.notice is not None and (only is None or only is self.notice):
            try:
                self.notice.destroy()
            except tk.TclError:
                pass
            self.notice = None

    # prompt -------------------------------------------------------------------
    def show_prompt(self, m, path):
        """Ask whether to install now: "Update now", "In 1 hour" or "Tomorrow"."""
        from chart_popup import DARK, LIGHT, _rgb_hex
        c = LIGHT if self.light else DARK
        hx = lambda k: _rgb_hex(c[k])
        self.hide_prompt()
        s = self.s
        pad = round(16 * s)
        win = self.prompt = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=hx("bg"))
        body = tk.Frame(win, bg=hx("bg"), padx=pad, pady=round(14 * s))
        body.pack(fill="both", expand=True)

        head = tk.Frame(body, bg=hx("bg"))
        head.pack(fill="x")
        tk.Label(head, text="Update available", bg=hx("bg"), fg=hx("fg"),
                 font=("Segoe UI Semibold", 11)).pack(side="left")
        close = tk.Label(head, text="\u2715", bg=hx("bg"), fg=hx("dim"),
                         font=("Segoe UI", 9), cursor="hand2", padx=round(4 * s))
        close.pack(side="right")
        close.bind("<Button-1>", lambda e: self._snooze(m, path, CLOSE_SNOOZE))

        tk.Label(body, text=f"Forex Insight {m['version']} is ready to install. "
                            f"You have {APP_VERSION}.",
                 bg=hx("bg"), fg=hx("dim"), font=("Segoe UI", 9), justify="left",
                 wraplength=round(300 * s)).pack(anchor="w", pady=(round(4 * s), 0))
        notes = str(m.get("notes") or "").strip()
        if notes:
            tk.Label(body, text=f"What's new: {notes}", bg=hx("bg"), fg=hx("fg"),
                     font=("Segoe UI", 9), justify="left",
                     wraplength=round(300 * s)).pack(anchor="w", pady=(round(6 * s), 0))
        tk.Label(body, text="The app restarts by itself after updating.", bg=hx("bg"),
                 fg=hx("faint"), font=("Segoe UI", 8)).pack(anchor="w", pady=(round(6 * s), 0))

        row = tk.Frame(body, bg=hx("bg"))
        row.pack(fill="x", pady=(round(12 * s), 0))
        self._button(row, "Update now", c, primary=True,
                     command=lambda: self._start_install(m, path)).pack(side="left")
        for label, secs in SNOOZE_CHOICES:
            self._button(row, label, c, command=lambda t=secs: self._snooze(m, path, t)).pack(
                side="left", padx=(round(8 * s), 0))
        win.bind("<Escape>", lambda e: self._snooze(m, path, CLOSE_SNOOZE))

        win.update_idletasks()
        ax, ay, aw, _ = self.anchor()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        sw = win.winfo_screenwidth()
        x = min(max(0, ax + aw // 2 - w // 2), sw - w - round(8 * s))
        win.geometry(f"+{x}+{max(0, ay - h - round(10 * s))}")
        win.update_idletasks()
        _round_corners(win, c["border"])

    def _button(self, parent, text, c, command, primary=False):
        from chart_popup import _rgb_hex
        bg = c["tab_on"] if primary else c["track"]
        fg = c["tab_on_fg"] if primary else c["fg"]
        hover = c["tab_on"] if primary else c["tab_hover"]
        b = tk.Label(parent, text=text, bg=_rgb_hex(bg), fg=_rgb_hex(fg), cursor="hand2",
                     font=("Segoe UI Semibold" if primary else "Segoe UI", 9),
                     padx=round(12 * self.s), pady=round(5 * self.s))
        b.bind("<Enter>", lambda e: b.configure(bg=_rgb_hex(hover)))
        b.bind("<Leave>", lambda e: b.configure(bg=_rgb_hex(bg)))
        b.bind("<Button-1>", lambda e: command())
        return b

    def hide_prompt(self):
        if self.prompt is not None:
            try:
                self.prompt.destroy()
            except tk.TclError:
                pass
            self.prompt = None


def _round_corners(win, border):
    """Windows 11 rounded corners and a 1 px border in the palette's colour."""
    try:
        import ctypes
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        pref = ctypes.c_int(2)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), 4)
        r, g, b = border
        color = ctypes.c_uint(r | (g << 8) | (b << 16))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(color), 4)
    except Exception:
        pass
