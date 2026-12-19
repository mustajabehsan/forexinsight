"""Find an installed MetaTrader 5 terminal and check which account it is on."""

import ctypes
import ctypes.wintypes as wt
import glob
import os
import winreg

import MetaTrader5 as mt5

from common import installer_terminal_path

UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"


def _uninstall_entries():
    views = [(winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
             (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
             (winreg.HKEY_CURRENT_USER, 0)]
    for hive, view in views:
        try:
            root = winreg.OpenKey(hive, UNINSTALL, 0, winreg.KEY_READ | view)
        except OSError:
            continue
        with root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                try:
                    with winreg.OpenKey(root, winreg.EnumKey(root, i)) as k:
                        values = {}
                        for name in ("DisplayName", "InstallLocation", "DisplayIcon"):
                            try:
                                values[name] = winreg.QueryValueEx(k, name)[0]
                            except OSError:
                                values[name] = ""
                        yield values
                except OSError:
                    continue


def _running_terminals():
    """Paths of terminal64.exe processes that are running right now."""
    psapi = ctypes.WinDLL("psapi")
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.restype = wt.HANDLE
    pids = (wt.DWORD * 4096)()
    needed = wt.DWORD()
    if not psapi.EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(needed)):
        return []
    paths = []
    for pid in pids[: needed.value // ctypes.sizeof(wt.DWORD)]:
        h = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not h:
            continue
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wt.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                if os.path.basename(buf.value).lower() == "terminal64.exe":
                    paths.append(buf.value)
        finally:
            kernel32.CloseHandle(h)
    return paths


def find_terminals():
    """All terminal64.exe paths found on this PC, best guesses first."""
    found = []

    def add(path):
        if path and os.path.isfile(path):
            norm = os.path.normcase(os.path.abspath(path))
            if norm not in [os.path.normcase(p) for p in found]:
                found.append(os.path.abspath(path))

    for p in _running_terminals():
        add(p)
    add(installer_terminal_path())
    for e in _uninstall_entries():
        if "metatrader 5" in e["DisplayName"].lower() or "mt5" in e["DisplayName"].lower():
            if e["InstallLocation"]:
                add(os.path.join(e["InstallLocation"], "terminal64.exe"))
            icon = e["DisplayIcon"].split(",")[0].strip('"')
            if icon:
                add(os.path.join(os.path.dirname(icon), "terminal64.exe"))
    for base in {os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramW6432", r"C:\Program Files"),
                 os.environ.get("LOCALAPPDATA", "") + r"\Programs"}:
        for p in glob.glob(os.path.join(base, "*", "terminal64.exe")):
            add(p)
    return found


def is_running(path=None):
    running = [os.path.normcase(p) for p in _running_terminals()]
    if path is None:
        return bool(running)
    return os.path.normcase(os.path.abspath(path)) in running


# Account check -------------------------------------------------------------
NOT_RUNNING, NOT_LOGGED_IN, REAL, DEMO = "not_running", "not_logged_in", "real", "demo"


def check_account(path):
    """Return (status, info). Never launches the terminal itself."""
    if not is_running(path):
        return NOT_RUNNING, None
    try:
        if not mt5.initialize(path=path, timeout=5000):
            return NOT_LOGGED_IN, {"error": str(mt5.last_error())}
        acc = mt5.account_info()
        if acc is None or not acc.login:
            return NOT_LOGGED_IN, {"error": str(mt5.last_error())}
        info = {"login": acc.login, "server": acc.server, "name": acc.name,
                "company": acc.company}
        if acc.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO:
            return DEMO, info
        return REAL, info
    finally:
        mt5.shutdown()
