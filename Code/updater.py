"""Automatic updates from mustajabsolutions.com.

The website hosts a small manifest next to the installer:

    https://www.mustajabsolutions.com/download/latest.json
    {"version": "1.1.0",
     "url": "https://www.mustajabsolutions.com/download/ForexInsight-Setup-1.1.0.exe",
     "sha256": "<hex digest of that file>",
     "notes": "What changed"}

The installed app checks it shortly after start and every few hours. When the
version is newer it downloads the installer in the background, verifies the
SHA-256, shows a short notice, then runs the installer silently. The installer
closes this app and starts the new version when it's done.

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

    def start(self):
        if FROZEN or "FOREX_INSIGHT_UPDATE_URL" in os.environ:
            self.root.after(FIRST_CHECK_MS, self._scheduled)

    def _scheduled(self):
        self.check()
        self.root.after(CHECK_EVERY_MS, self._scheduled)

    # checking -----------------------------------------------------------------
    def check(self, manual=False):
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
            self._install_when_idle(*value)
        elif self.manual:
            if kind == "error":
                self.show_notice("Couldn't check for updates. Try again later.", 4000)
            else:
                self.show_notice(f"Forex Insight {APP_VERSION} is up to date.", 3000)

    # installing ---------------------------------------------------------------
    def _install_when_idle(self, m, path):
        if self.busy() and not self.manual:
            self.root.after(BUSY_RETRY_MS, lambda: self._install_when_idle(m, path))
            return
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
        try:                                       # Windows 11 rounded corners + border
            import ctypes
            hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
            pref = ctypes.c_int(2)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), 4)
            r, g, b = c["border"]
            color = ctypes.c_uint(r | (g << 8) | (b << 16))
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(color), 4)
        except Exception:
            pass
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
