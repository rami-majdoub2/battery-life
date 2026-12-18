"""Start the tracker automatically when the user signs in.

Uses the per-user Run key, which needs no admin rights and shows up under
Task Manager > Startup apps (and Settings > Apps > Startup) so it can be
disabled from there.
"""

from __future__ import annotations

import sys
import winreg
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "BatteryTracker"


def launcher_command() -> str:
    """The command the Run entry executes: the console-free interpreter plus run.pyw.

    Prefers the project venv: depending on how this is invoked, ``sys.executable``
    can point at the base interpreter (venv launchers re-exec it), which would
    not have the app's dependencies installed.
    """
    project_root = Path(__file__).resolve().parent.parent
    venv_pythonw = project_root / ".venv" / "Scripts" / "pythonw.exe"
    pythonw = venv_pythonw if venv_pythonw.exists() else Path(sys.executable).with_name("pythonw.exe")
    return f'"{pythonw}" "{project_root / "run.pyw"}"'


def installed_command() -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            command, _ = winreg.QueryValueEx(key, VALUE_NAME)
            return command
    except FileNotFoundError:
        return None


def install(command: str) -> None:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, command)


def remove() -> bool:
    """Delete the Run entry. Returns False if there was nothing to remove."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, VALUE_NAME)
        return True
    except FileNotFoundError:
        return False
