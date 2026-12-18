"""Light and dark palettes that follow the Windows app theme."""

from __future__ import annotations

import winreg

_PERSONALIZE = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"

LIGHT = {
    "bg": "#f3f4f6", "panel": "#ffffff", "fg": "#111827", "muted": "#6b7280",
    "grid": "#e5e7eb", "axis": "#4b5563",
    "low_band": "#fde8e8", "high_band": "#fdf3d6", "low_line": "#dc2626", "high_line": "#d97706",
    "plugged": "#16a34a", "on_battery": "#2563eb",
    "tip_bg": "#111827", "tip_fg": "#ffffff",
}

DARK = {
    "bg": "#1b1b1f", "panel": "#26262b", "fg": "#f3f4f6", "muted": "#9ca3af",
    "grid": "#37373d", "axis": "#d1d5db",
    "low_band": "#3d1b1b", "high_band": "#3b3012", "low_line": "#f87171", "high_line": "#fbbf24",
    "plugged": "#4ade80", "on_battery": "#60a5fa",
    "tip_bg": "#f3f4f6", "tip_fg": "#111827",
}


def _is_dark(value_name: str) -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _PERSONALIZE) as key:
            value, _ = winreg.QueryValueEx(key, value_name)
        return value == 0
    except OSError:
        return False


def palette() -> dict:
    """Colours for app windows, following the user's app theme."""
    return DARK if _is_dark("AppsUseLightTheme") else LIGHT


def taskbar_is_dark() -> bool:
    """Whether the taskbar (where the tray icon lives) uses the dark theme."""
    return _is_dark("SystemUsesLightTheme")
