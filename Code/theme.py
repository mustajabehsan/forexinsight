"""Day / Night appearance for the flyout, chart window, menus and dialogs.

cfg["theme"] is "auto" (follow Windows' app mode, switching live when it
changes), "day" or "night". Picking Day or Night in the right-click menu or
with the sun/moon button in the chart header switches every open window at
once, no restart.

The taskbar chip is the exception: it always matches the taskbar it sits on
(its colours come from the sampled taskbar background), so its text stays
readable whatever the app theme is.
"""

import winreg

MODES = (("auto", "Auto"), ("day", "Day"), ("night", "Night"))
_PERSONALIZE = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"


def _reg_light(name, default):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _PERSONALIZE) as k:
            return winreg.QueryValueEx(k, name)[0] == 1
    except OSError:
        return default


def windows_apps_light():
    """Windows' 'default app mode' (Settings > Personalization > Colors)."""
    return _reg_light("AppsUseLightTheme", True)


def windows_taskbar_light():
    """Windows' 'default Windows mode': the taskbar and Start."""
    return _reg_light("SystemUsesLightTheme", False)


def mode(cfg):
    m = cfg.get("theme", "auto")
    return m if m in dict(MODES) else "auto"


def is_light(cfg):
    """True for the Day palette."""
    m = mode(cfg)
    return windows_apps_light() if m == "auto" else m == "day"


def luminance(rgb):
    """Perceived brightness 0-255 of an (r, g, b) colour."""
    r, g, b = rgb[:3]
    return 0.299 * r + 0.587 * g + 0.114 * b
