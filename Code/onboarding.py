"""First-run wizard: make sure MT5 is installed and logged in to a demo account."""

import os
import subprocess
import tempfile
import threading
import tkinter as tk
import urllib.request
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

import mt5_detect
import theme
from common import (APP_NAME, APP_VERSION, MT5_DOWNLOAD_URL, load_config,
                    resource_path, save_config, set_startup, startup_enabled)

# Day / Night palettes (theme.py); _use_palette() picks one before any widget
# is built. Names are module globals so the code below reads them directly.
NIGHT = dict(
    BG="#202020", SIDEBAR="#191919", CARD="#2b2b2b", CARD_BORDER="#363636",
    FG="#f3f3f3", DIM="#a3a3a3", FAINT="#6b6b6b",
    ACCENT="#e3b341", ACCENT_HOVER="#f0c55a", ACCENT_FG="#1d1600", LINK="#e3b341",
    BTN="#333333", BTN_HOVER="#3d3d3d", BTN_OFF="#3a3a3a", BTN_OFF_FG="#777777",
    TROUGH="#3a3a3a", STEP="#333333", STEP_DONE="#2f4f3a",
    GREEN="#4ade80", RED="#f87171", AMBER="#fbbf24",
)
DAY = dict(
    BG="#f6f6f7", SIDEBAR="#ececee", CARD="#ffffff", CARD_BORDER="#e1e1e4",
    FG="#1a1a1a", DIM="#5c5c63", FAINT="#9a9aa1",
    ACCENT="#e3b341", ACCENT_HOVER="#edc25a", ACCENT_FG="#1d1600", LINK="#94660a",
    BTN="#e6e6e9", BTN_HOVER="#dadade", BTN_OFF="#efeff1", BTN_OFF_FG="#a3a3a8",
    TROUGH="#e1e1e4", STEP="#dfdfe3", STEP_DONE="#d7efdf",
    GREEN="#13804a", RED="#c42b1c", AMBER="#a86200",
)
globals().update(NIGHT)


def _use_palette(light):
    globals().update(DAY if light else NIGHT)

STEPS = ["MetaTrader 5", "Demo account", "Finish"]


class Button(tk.Label):
    """Flat button with hover state (tk.Button can't be styled on Windows)."""

    def __init__(self, parent, text, command, primary=False, **kw):
        self.primary = primary
        self.command = command
        self.enabled = True
        super().__init__(parent, text=text, cursor="hand2", padx=18, pady=7,
                         font=("Segoe UI Semibold" if primary else "Segoe UI", 10), **kw)
        self._paint(False)
        self.bind("<Enter>", lambda e: self._paint(True))
        self.bind("<Leave>", lambda e: self._paint(False))
        self.bind("<Button-1>", lambda e: self.enabled and self.command())

    def _paint(self, hover):
        if not self.enabled:
            self.config(bg=BTN_OFF, fg=BTN_OFF_FG, cursor="arrow")
        elif self.primary:
            self.config(bg=ACCENT_HOVER if hover else ACCENT, fg=ACCENT_FG, cursor="hand2")
        else:
            self.config(bg=BTN_HOVER if hover else BTN, fg=FG, cursor="hand2")

    def set_enabled(self, on):
        self.enabled = on
        self._paint(False)


class Onboarding:
    def __init__(self):
        self.cfg = load_config()
        _use_palette(theme.is_light(self.cfg))
        self.finished = False
        self.step = 0
        self.terminal = self.cfg.get("terminal_path") or ""
        self.download_thread = None
        self.check_thread = None
        self.account = (None, None)
        self.after_id = None

        self.root = tk.Tk()
        self.root.title(f"{APP_NAME} Setup")
        self.root.configure(bg=BG)
        self.root.resizable(False, False)
        try:
            self.root.iconbitmap(resource_path("icon.ico"))
        except tk.TclError:
            pass
        self.s = self.root.winfo_fpixels("1i") / 96
        w, h = round(720 * self.s), round(480 * self.s)
        x = (self.root.winfo_screenwidth() - w) // 2
        y = (self.root.winfo_screenheight() - h) // 3
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.protocol("WM_DELETE_WINDOW", self.cancel)
        self._title_bar()

        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("Gold.Horizontal.TProgressbar", troughcolor=TROUGH,
                        background=ACCENT, bordercolor=TROUGH,
                        lightcolor=ACCENT, darkcolor=ACCENT)

        self._build_sidebar()
        self.body = tk.Frame(self.root, bg=BG)
        self.body.pack(side="left", fill="both", expand=True,
                       padx=round(32 * self.s), pady=(round(28 * self.s), round(20 * self.s)))
        self.content = tk.Frame(self.body, bg=BG)
        self.content.pack(fill="both", expand=True)
        nav = tk.Frame(self.body, bg=BG)
        nav.pack(fill="x", side="bottom")
        self.next_btn = Button(nav, "Next", self.next, primary=True)
        self.next_btn.pack(side="right")
        self.back_btn = Button(nav, "Back", self.back)
        self.back_btn.pack(side="right", padx=(0, 8))
        self.cancel_btn = Button(nav, "Cancel", self.cancel)
        self.cancel_btn.pack(side="left")

        self.show_step(0)

    def _title_bar(self):
        """Dark title bar for Night (Windows 10 2004+ / 11)."""
        try:
            import ctypes
            self.root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            dark = ctypes.c_int(0 if BG == DAY["BG"] else 1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), 4)
        except Exception:
            pass

    # layout -----------------------------------------------------------------
    def _build_sidebar(self):
        side = tk.Frame(self.root, bg=SIDEBAR, width=round(210 * self.s))
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        try:
            logo = Image.open(resource_path("logo.png")).resize(
                (round(44 * self.s),) * 2, Image.LANCZOS)
            self.logo = ImageTk.PhotoImage(logo)
            tk.Label(side, image=self.logo, bg=SIDEBAR).pack(
                anchor="w", padx=round(22 * self.s), pady=(round(28 * self.s), 8))
        except OSError:
            pass
        tk.Label(side, text=APP_NAME, font=("Segoe UI Semibold", 13), bg=SIDEBAR,
                 fg=FG).pack(anchor="w", padx=round(22 * self.s))
        tk.Label(side, text="Live market prices on your taskbar", font=("Segoe UI", 9),
                 bg=SIDEBAR, fg=DIM, justify="left", anchor="w",
                 wraplength=round(166 * self.s)).pack(anchor="w", fill="x",
                                                      padx=round(22 * self.s))

        steps = tk.Frame(side, bg=SIDEBAR)
        steps.pack(anchor="w", padx=round(22 * self.s), pady=(round(36 * self.s), 0))
        self.step_rows = []
        for i, name in enumerate(STEPS):
            row = tk.Frame(steps, bg=SIDEBAR)
            row.pack(anchor="w", pady=round(7 * self.s))
            dot = tk.Label(row, text=str(i + 1), width=2, font=("Segoe UI Semibold", 9),
                           bg=STEP, fg=DIM)
            dot.pack(side="left")
            lbl = tk.Label(row, text=name, font=("Segoe UI", 10), bg=SIDEBAR, fg=DIM)
            lbl.pack(side="left", padx=(10, 0))
            self.step_rows.append((dot, lbl))
        tk.Label(side, text=f"v{APP_VERSION}", font=("Segoe UI", 8), bg=SIDEBAR,
                 fg=FAINT).pack(side="bottom", anchor="w",
                                    padx=round(22 * self.s), pady=round(16 * self.s))

    def _paint_steps(self):
        for i, (dot, lbl) in enumerate(self.step_rows):
            if i < self.step:
                dot.config(text="✓", bg=STEP_DONE, fg=GREEN)
                lbl.config(fg=DIM, font=("Segoe UI", 10))
            elif i == self.step:
                dot.config(text=str(i + 1), bg=ACCENT, fg=ACCENT_FG)
                lbl.config(fg=FG, font=("Segoe UI Semibold", 10))
            else:
                dot.config(text=str(i + 1), bg=STEP, fg=DIM)
                lbl.config(fg=DIM, font=("Segoe UI", 10))

    def _clear(self):
        if self.after_id:
            self.root.after_cancel(self.after_id)
            self.after_id = None
        for w in self.content.winfo_children():
            w.destroy()

    def _title(self, title, subtitle):
        tk.Label(self.content, text=title, font=("Segoe UI Semibold", 17), bg=BG,
                 fg=FG, anchor="w").pack(fill="x")
        tk.Label(self.content, text=subtitle, font=("Segoe UI", 10), bg=BG, fg=DIM,
                 anchor="w", justify="left", wraplength=round(440 * self.s)).pack(
            fill="x", pady=(4, round(18 * self.s)))

    def _card(self):
        card = tk.Frame(self.content, bg=CARD, highlightthickness=1,
                        highlightbackground=CARD_BORDER, padx=round(16 * self.s),
                        pady=round(14 * self.s))
        card.pack(fill="x")
        return card

    def _status(self, parent, icon, color, title, detail=""):
        for w in parent.winfo_children():
            w.destroy()
        row = tk.Frame(parent, bg=CARD)
        row.pack(fill="x")
        tk.Label(row, text=icon, font=("Segoe UI Semibold", 14), bg=CARD, fg=color,
                 width=2).pack(side="left", anchor="n")
        txt = tk.Frame(row, bg=CARD)
        txt.pack(side="left", fill="x", expand=True, padx=(8, 0))
        tk.Label(txt, text=title, font=("Segoe UI Semibold", 10), bg=CARD, fg=FG,
                 anchor="w").pack(fill="x")
        if detail:
            tk.Label(txt, text=detail, font=("Segoe UI", 9), bg=CARD, fg=DIM, anchor="w",
                     justify="left", wraplength=round(400 * self.s)).pack(fill="x")
        return row

    def _link(self, parent, text, command):
        lbl = tk.Label(parent, text=text, font=("Segoe UI", 9, "underline"), bg=BG,
                       fg=LINK, cursor="hand2")
        lbl.bind("<Button-1>", lambda e: command())
        return lbl

    # navigation -------------------------------------------------------------
    def show_step(self, i):
        self.step = i
        self._clear()
        self._paint_steps()
        self.back_btn.set_enabled(i > 0)
        self.next_btn.config(text="Next")
        [self.step_mt5, self.step_login, self.step_finish][i]()

    def next(self):
        if self.step < 2:
            self.show_step(self.step + 1)
        else:
            self.finish()

    def back(self):
        if self.step > 0:
            self.show_step(self.step - 1)

    def cancel(self):
        if messagebox.askyesno(f"{APP_NAME} Setup",
                               "Setup isn't finished yet. Exit anyway?", parent=self.root):
            self.root.destroy()

    # step 1: MetaTrader 5 ---------------------------------------------------
    def step_mt5(self):
        self._title("Install MetaTrader 5",
                    f"{APP_NAME} reads live prices (gold, oil, forex and more) from the MetaTrader 5 "
                    "desktop terminal. It must be installed on this PC.")
        self.mt5_card = self._card()
        self.mt5_actions = tk.Frame(self.content, bg=BG)
        self.mt5_actions.pack(fill="x", pady=(round(14 * self.s), 0))
        self.next_btn.set_enabled(False)
        self._refresh_mt5()

    def _refresh_mt5(self):
        if self.step != 0:
            return
        if self.terminal and not os.path.isfile(self.terminal):
            self.terminal = ""
        if not self.terminal:
            found = mt5_detect.find_terminals()
            self.terminal = found[0] if found else ""
        for w in self.mt5_actions.winfo_children():
            w.destroy()

        if self.terminal:
            self._status(self.mt5_card, "✓", GREEN, "MetaTrader 5 is installed",
                         self.terminal)
            self._link(self.mt5_actions, "Use a different MetaTrader 5…",
                       self.browse_terminal).pack(anchor="w")
            self.next_btn.set_enabled(True)
            return

        self.next_btn.set_enabled(False)
        if self.download_thread and self.download_thread.is_alive():
            pass  # progress UI is already showing
        elif getattr(self, "installer_started", False):
            self._status(self.mt5_card, "…", AMBER, "Waiting for the MetaTrader 5 installer",
                         "Finish the MetaTrader 5 setup window. This page continues "
                         "automatically once it's installed.")
            self._link(self.mt5_actions, "Already installed somewhere else? Browse…",
                       self.browse_terminal).pack(anchor="w")
        else:
            self._status(self.mt5_card, "!", AMBER, "MetaTrader 5 was not found",
                         "Download the official installer from MetaQuotes (about 24 MB).")
            Button(self.mt5_actions, "Download and install MetaTrader 5",
                   self.download_mt5, primary=True).pack(anchor="w")
            self._link(self.mt5_actions, "Already installed somewhere else? Browse…",
                       self.browse_terminal).pack(anchor="w", pady=(10, 0))
        self.after_id = self.root.after(2000, self._refresh_mt5)

    def browse_terminal(self):
        path = filedialog.askopenfilename(
            parent=self.root, title="Select terminal64.exe",
            filetypes=[("MetaTrader 5 terminal", "terminal64.exe"), ("Programs", "*.exe")])
        if path:
            self.terminal = os.path.abspath(path)
            self.installer_started = False
            if self.after_id:
                self.root.after_cancel(self.after_id)
            self._refresh_mt5()

    def download_mt5(self):
        for w in self.mt5_actions.winfo_children():
            w.destroy()
        self._status(self.mt5_card, "↓", ACCENT, "Downloading MetaTrader 5…",
                     "From download.mql5.com")
        self.progress = ttk.Progressbar(self.mt5_card, style="Gold.Horizontal.TProgressbar",
                                        maximum=100)
        self.progress.pack(fill="x", pady=(12, 0))
        self.dl_state = {"pct": 0, "done": False, "error": None, "path": None}

        def work():
            dest = os.path.join(tempfile.gettempdir(), "mt5setup.exe")
            try:
                req = urllib.request.Request(MT5_DOWNLOAD_URL,
                                             headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=30) as r, open(dest, "wb") as f:
                    total = int(r.headers.get("Content-Length") or 0)
                    got = 0
                    while True:
                        chunk = r.read(64 * 1024)
                        if not chunk:
                            break
                        f.write(chunk)
                        got += len(chunk)
                        if total:
                            self.dl_state["pct"] = got * 100 / total
                self.dl_state["path"] = dest
            except Exception as exc:
                self.dl_state["error"] = str(exc)
            self.dl_state["done"] = True

        self.download_thread = threading.Thread(target=work, daemon=True)
        self.download_thread.start()
        self._poll_download()

    def _poll_download(self):
        st = self.dl_state
        if not st["done"]:
            self.progress["value"] = st["pct"]
            self.root.after(150, self._poll_download)
            return
        if st["error"]:
            self._status(self.mt5_card, "✕", RED, "Download failed", st["error"])
            Button(self.mt5_actions, "Try again", self.download_mt5,
                   primary=True).pack(anchor="w")
            return
        try:
            os.startfile(st["path"])   # ShellExecute: shows the UAC prompt if needed
            self.installer_started = True
        except OSError as exc:
            self._status(self.mt5_card, "✕", RED, "Couldn't start the installer", str(exc))
            return
        if self.after_id:
            self.root.after_cancel(self.after_id)
        self._refresh_mt5()

    # step 2: demo login -----------------------------------------------------
    def step_login(self):
        self._title("Log in to a demo account",
                    "Sign in to a MetaTrader 5 demo account. It's free and only used "
                    "to receive live prices.")
        steps = tk.Frame(self.content, bg=BG)
        steps.pack(fill="x", pady=(0, round(14 * self.s)))
        for n, text in enumerate([
            "Click Open MetaTrader 5 below.",
            "In MetaTrader 5, choose File → Open an Account, pick a server "
            "(for example MetaQuotes-Demo) and create a demo account. "
            "Already have one? Use File → Login to Trade Account.",
            "Tick Save password, then log in.",
        ], start=1):
            row = tk.Frame(steps, bg=BG)
            row.pack(fill="x", pady=2)
            tk.Label(row, text=f"{n}.", font=("Segoe UI Semibold", 10), bg=BG, fg=ACCENT,
                     width=2, anchor="nw").pack(side="left", anchor="n")
            tk.Label(row, text=text, font=("Segoe UI", 10), bg=BG, fg=FG, anchor="w",
                     justify="left", wraplength=round(420 * self.s)).pack(side="left", fill="x")
        self.login_card = self._card()
        self._status(self.login_card, "…", DIM, "Checking MetaTrader 5…")
        actions = tk.Frame(self.content, bg=BG)
        actions.pack(fill="x", pady=(round(14 * self.s), 0))
        self.open_btn = Button(actions, "Open MetaTrader 5", self.open_terminal)
        self.open_btn.pack(anchor="w")
        self.next_btn.set_enabled(self.account[0] == mt5_detect.DEMO)
        self._poll_account()

    def open_terminal(self):
        try:
            subprocess.Popen([self.terminal], cwd=os.path.dirname(self.terminal))
        except OSError as exc:
            messagebox.showerror(APP_NAME, f"Couldn't start MetaTrader 5:\n{exc}",
                                 parent=self.root)

    def _poll_account(self):
        if self.step != 1:
            return
        if self.check_thread is None or not self.check_thread.is_alive():
            def work():
                try:
                    self.account = mt5_detect.check_account(self.terminal)
                except Exception as exc:
                    self.account = (mt5_detect.NOT_LOGGED_IN, {"error": str(exc)})
            self.check_thread = threading.Thread(target=work, daemon=True)
            self.check_thread.start()
        self._render_account()
        self.after_id = self.root.after(1500, self._poll_account)

    def _render_account(self):
        status, info = self.account
        demo = status == mt5_detect.DEMO
        self.next_btn.set_enabled(demo)
        if status is None:
            return
        if status == mt5_detect.NOT_RUNNING:
            self._status(self.login_card, "○", DIM, "MetaTrader 5 is not running",
                         "Click Open MetaTrader 5 to start it.")
        elif status == mt5_detect.NOT_LOGGED_IN:
            self._status(self.login_card, "…", AMBER, "Waiting for you to log in",
                         "Make sure Save password is ticked on the login window.")
        elif status == mt5_detect.REAL:
            self._status(self.login_card, "!", RED, "This is a real (live) account",
                         f"#{info['login']} on {info['server']}. "
                         "Please log in to a demo account instead.")
        else:
            self._status(self.login_card, "✓", GREEN, "Demo account connected",
                         f"#{info['login']} · {info['server']}"
                         + (f" · {info['name']}" if info.get("name") else ""))

    # step 3: finish ---------------------------------------------------------
    def step_finish(self):
        self._title("You're all set",
                    f"{APP_NAME} will sit on your taskbar next to the clock and show "
                    "live prices. It starts with gold; right-click it to change the pair.")
        card = self._card()
        status, info = self.account
        self._status(card, "✓", GREEN, "Ready",
                     f"MetaTrader 5 · demo #{info['login']} · {info['server']}"
                     if info else "MetaTrader 5 connected")
        self.startup_var = tk.BooleanVar(value=True if not self.cfg["onboarded"]
                                         else startup_enabled())
        tk.Checkbutton(self.content, text="Start automatically when Windows starts",
                       variable=self.startup_var, font=("Segoe UI", 10), bg=BG, fg=FG,
                       selectcolor=CARD, activebackground=BG, activeforeground=FG,
                       highlightthickness=0, bd=0).pack(anchor="w",
                                                        pady=(round(16 * self.s), 0))
        tk.Label(self.content, text="Tip: drag the price along the taskbar to move it. "
                 "Right-click it for options.", font=("Segoe UI", 9), bg=BG, fg=DIM,
                 anchor="w").pack(fill="x", pady=(round(10 * self.s), 0))
        self.next_btn.config(text="Launch")
        self.next_btn.set_enabled(True)

    def finish(self):
        self.cfg["terminal_path"] = self.terminal
        self.cfg["onboarded"] = True
        save_config(self.cfg)
        try:
            set_startup(self.startup_var.get())
        except OSError:
            pass
        self.finished = True
        self.root.destroy()

    def run(self):
        self.root.mainloop()
        if self.check_thread:
            self.check_thread.join(timeout=6)
        return self.finished
