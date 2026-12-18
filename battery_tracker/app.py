"""Wiring for the background app: logging, tray, sampler, single instance."""
from __future__ import annotations

import ctypes
import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import gui, tray
from .db import Database
from .singleinstance import SingleInstance
from .tracker import Tracker

DEFAULT_INTERVAL = 300   # seconds
DEFAULT_LOW = 30
DEFAULT_HIGH = 85
PORT = 48632             # loopback port used for the single-instance guard

log = logging.getLogger(__name__)


class _LogStream:
    """Stand-in for stderr when running under pythonw (where it is None),
    so tracebacks from background threads end up in the log file."""

    def write(self, message):
        if message.strip():
            logging.getLogger("stderr").error(message.rstrip())

    def flush(self):
        pass


def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "BatteryTracker"


def default_db_path() -> Path:
    return data_dir() / "battery.db"


def setup_logging() -> Path:
    log_dir = data_dir()
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "tracker.log"

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    handler = RotatingFileHandler(log_path, maxBytes=512_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(handler)
    if sys.stderr is None:
        sys.stdout = sys.stderr = _LogStream()
    else:
        root.addHandler(logging.StreamHandler())
    return log_path


def enable_dpi_awareness() -> None:
    """Keep text crisp on scaled displays; must run before any window is created."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass  # older Windows, or awareness already set


def run(args) -> int:
    setup_logging()
    enable_dpi_awareness()

    db = Database(args.db)
    notifier = tray.TrayNotifier()
    tracker = Tracker(db, notifier, interval=args.interval, low=args.low, high=args.high)
    instance = SingleInstance(PORT, on_show=lambda: gui.open_dashboard(tracker))
    if not instance.acquire():
        log.info("Another instance is already running; asked it to show the dashboard")
        return 0

    log.info("Starting: db=%s interval=%ss low=%s%% high=%s%%", db.path, args.interval, args.low, args.high)
    try:
        tray.run(tracker, notifier)
    finally:
        instance.close()
        gui.shutdown()   # free Tcl on its own thread; never during interpreter exit
        tracker.stop()
        db.close()
    log.info("Stopped")
    return 0
