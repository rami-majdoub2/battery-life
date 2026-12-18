"""Command-line entry point: ``python -m battery_tracker [options]``.

With no options it starts the background app (tray icon, sampler, dashboard).
"""
from __future__ import annotations

import argparse
import sys

from . import __version__
from .alerts import AlertState, evaluate
from .app import DEFAULT_HIGH, DEFAULT_INTERVAL, DEFAULT_LOW, PORT, default_db_path, run, setup_logging
from .autostart import installed_command, launcher_command
from .autostart import install as install_autostart
from .autostart import remove as remove_autostart
from .battery import read_battery
from .db import Database
from .singleinstance import is_running


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="battery_tracker",
        description="Track the battery percentage in SQLite and notify below/above thresholds.",
    )
    parser.add_argument("--db", default=str(default_db_path()),
                        help="SQLite database file (default: %(default)s)")
    parser.add_argument("--interval", type=int, default=DEFAULT_INTERVAL,
                        help="seconds between checks (default: %(default)s)")
    parser.add_argument("--low", type=int, default=DEFAULT_LOW,
                        help="notify when the percentage drops below this (default: %(default)s)")
    parser.add_argument("--high", type=int, default=DEFAULT_HIGH,
                        help="notify when the percentage rises above this (default: %(default)s)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true",
                      help="take one reading, save it, report whether it would alert, then exit")
    mode.add_argument("--status", action="store_true", help="show the stored state and exit")
    mode.add_argument("--install-autostart", action="store_true",
                      help="start the tracker automatically when you sign in")
    mode.add_argument("--uninstall-autostart", action="store_true",
                      help="remove the automatic start entry")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _describe(reading) -> str:
    power = "plugged in" if reading.ac_online else "on battery"
    if reading.charging:
        power += ", charging"
    return f"{reading.percent}%, {power}"


def main(argv=None) -> int:
    args = _build_parser().parse_args(argv)

    if args.install_autostart:
        command = launcher_command()
        install_autostart(command)
        print(f"Autostart installed for the current user:\n  {command}")
        return 0

    if args.uninstall_autostart:
        if remove_autostart():
            print("Autostart entry removed.")
        else:
            print("No autostart entry was installed.")
        return 0

    if not (args.once or args.status):
        return run(args)   # the background app; it opens the database itself

    setup_logging()
    db = Database(args.db)
    try:
        if args.once:
            reading = read_battery()
            if reading is None:
                print("No battery detected.")
                return 1
            db.add_reading(reading)
            alert = evaluate(reading, AlertState(), args.low, args.high)
            print(_describe(reading))
            print(f"Saved to {db.path}")
            print(f"Alert check (below {args.low}% / above {args.high}%): "
                  f"{alert.kind if alert else 'none'}")
            return 0

        print(f"Database:  {db.path}")
        print(f"Samples:   {db.count_readings():,}")
        latest = db.latest_reading()
        if latest is not None:
            print(f"Latest:    {_describe(latest)} at {latest.taken_at.astimezone():%Y-%m-%d %H:%M:%S}")
        print(f"Running:   {'yes' if is_running(PORT) else 'no'}")
        print(f"Autostart: {installed_command() or 'not installed'}")
        print(f"Checks every {args.interval}s, alerts below {args.low}% / above {args.high}%")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
