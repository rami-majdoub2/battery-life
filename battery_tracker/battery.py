"""Read the system battery state on Windows.

Uses ``GetSystemPowerStatus`` from kernel32 through ctypes, so measuring the
battery needs no third-party dependency.
"""
from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass
from datetime import datetime, timezone

# ACLineStatus
AC_OFFLINE = 0   # running on battery
AC_ONLINE = 1    # mains power connected
AC_UNKNOWN = 255

# BatteryFlag bits
FLAG_HIGH = 1
FLAG_LOW = 2
FLAG_CRITICAL = 4
FLAG_CHARGING = 8
FLAG_NO_BATTERY = 128
FLAG_UNKNOWN = 255

PERCENT_UNKNOWN = 255
TIME_UNKNOWN = 0xFFFFFFFF


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("Reserved1", ctypes.c_ubyte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


if sys.platform == "win32":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.GetSystemPowerStatus.argtypes = [ctypes.POINTER(_SYSTEM_POWER_STATUS)]
    _kernel32.GetSystemPowerStatus.restype = ctypes.c_int
else:  # only reached by the unit tests on another OS
    _kernel32 = None


@dataclass(frozen=True)
class Reading:
    percent: int            # 0-100
    ac_online: bool         # mains power connected
    charging: bool          # battery is charging right now
    time_left: int | None   # seconds of charge left, None when unknown
    taken_at: datetime      # aware UTC timestamp


def read_battery() -> Reading | None:
    """Return the current battery state, or ``None`` if there is no battery."""
    if _kernel32 is None:
        raise RuntimeError("Battery readings are only available on Windows")

    status = _SYSTEM_POWER_STATUS()
    if not _kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        raise ctypes.WinError(ctypes.get_last_error())

    no_battery = bool(status.BatteryFlag & FLAG_NO_BATTERY) or status.BatteryLifePercent == PERCENT_UNKNOWN
    if no_battery:
        return None

    time_left = None if status.BatteryLifeTime == TIME_UNKNOWN else status.BatteryLifeTime
    return Reading(
        percent=status.BatteryLifePercent,
        ac_online=status.ACLineStatus == AC_ONLINE,
        charging=bool(status.BatteryFlag & FLAG_CHARGING),
        time_left=time_left,
        taken_at=datetime.now(timezone.utc),
    )
