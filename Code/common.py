"""Shared paths, config, startup registration and Win32 helpers."""

import ctypes
import json
import os
import sys
import winreg

APP_NAME = "Forex Insight"
APP_ID = "ForexInsight"                     # registry / mutex / taskbar identity
APP_VERSION = "1.3.1"
REG_KEY = r"Software\ForexInsight"          # written by the installer too

# Names used before the rename to Forex Insight (settings are carried over).
OLD_APP_NAME, OLD_APP_ID = "XAUUSD Ticker", "XAUUSDTicker"

MT5_DOWNLOAD_URL = ("https://download.mql5.com/cdn/web/"
                    "metaquotes.software.corp/mt5/mt5setup.exe")

FROZEN = getattr(sys, "frozen", False)
DATA_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP_NAME)
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")

DEFAULT_CONFIG = {
    "symbol": "XAUUSD",          # broker symbol; auto-detected if not found
    "label": "XAU/USD",          # text shown on the chip
    "terminal_path": "",         # path to terminal64.exe (set by setup)
    "refresh_ms": 250,           # how often to poll MT5
    "decimals": 2,               # price decimals shown (null = broker digits)
    "x": None,                   # fixed x on screen; null = dock left of the tray
    "chart_tf": "5m",            # hover chart timeframe: 1m, 5m, 15m, 30m, 1H, 4H, 1D
    "chart_liquidity": False,    # BSL/SSL liquidity levels on the hover chart
    "chart_sr": False,           # support/resistance zones on the hover chart
    "onboarded": False,          # first-run setup finished
}


def resource_path(name):
    """Path to a bundled asset, both from source and from the PyInstaller exe."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "assets", name)


def set_dpi_aware():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def migrate_from_old_name():
    """One-time carry-over of settings and autostart from 'XAUUSD Ticker'."""
    appdata = os.environ.get("APPDATA", os.path.expanduser("~"))
    old_cfg = os.path.join(appdata, OLD_APP_NAME, "config.json")
    if not os.path.exists(CONFIG_PATH) and os.path.exists(old_cfg):
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            with open(old_cfg, "rb") as src, open(CONFIG_PATH, "wb") as dst:
                dst.write(src.read())
        except OSError:
            pass
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
            winreg.QueryValueEx(k, OLD_APP_ID)
            winreg.DeleteValue(k, OLD_APP_ID)
            winreg.SetValueEx(k, APP_ID, 0, winreg.REG_SZ, self_command())
    except OSError:
        pass


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except OSError:
        pass


def installer_terminal_path():
    """terminal64.exe path picked on the installer's MetaTrader 5 page."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_KEY) as k:
            return winreg.QueryValueEx(k, "TerminalPath")[0]
    except OSError:
        return ""


# Startup registration ------------------------------------------------------
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def self_command(*args):
    if FROZEN:
        parts = [sys.executable]
    else:
        pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        parts = [pythonw, os.path.join(os.path.dirname(os.path.abspath(__file__)), "main.py")]
    return " ".join(f'"{p}"' for p in parts + list(args))


def startup_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_ID)
            return True
    except OSError:
        return False


def set_startup(enabled):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, APP_ID, 0, winreg.REG_SZ, self_command())
        else:
            try:
                winreg.DeleteValue(k, APP_ID)
            except OSError:
                pass


_mutex = None


def single_instance():
    """Named mutex so a second launch just exits."""
    global _mutex
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, f"Local\\{APP_ID}")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        # Don't keep the other instance's mutex alive.
        kernel32.CloseHandle(ctypes.c_void_p(handle))
        return False
    _mutex = handle
    return True


def release_instance():
    global _mutex
    if _mutex:
        ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(_mutex))
        _mutex = None
