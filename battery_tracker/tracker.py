"""The sampling loop: read the battery every few minutes, store it, evaluate alerts."""
from __future__ import annotations

import logging
import threading
import time

from . import alerts
from .battery import Reading, read_battery
from .db import Database
from .notify import Notifier

log = logging.getLogger(__name__)


class Tracker:
    def __init__(
        self,
        db: Database,
        notifier: Notifier | None = None,
        *,
        interval: int = 300,
        low: int = alerts.LOW_THRESHOLD,
        high: int = alerts.HIGH_THRESHOLD,
        reader=read_battery,
    ):
        self.db = db
        self.notifier = notifier
        self.interval = interval
        self.low = low
        self.high = high
        self.reader = reader
        self.state = alerts.AlertState()
        self.paused = False
        self.last_reading: Reading | None = None
        self.last_alert: alerts.Alert | None = None
        self.next_check_at: float | None = None
        self._listeners: list = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def subscribe(self, callback) -> None:
        """Register ``callback(reading, alert)`` to run after every check."""
        self._listeners.append(callback)

    def unsubscribe(self, callback) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="sampler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def check(self) -> Reading | None:
        """Take one sample, store it and alert if a threshold was crossed."""
        try:
            reading = self.reader()
        except Exception:
            log.exception("Could not read the battery")
            return None
        if reading is None:
            log.info("No battery detected, nothing to record")
            return None

        self.db.add_reading(reading)
        self.last_reading = reading
        self.last_alert = None
        if not self.paused:
            alert = alerts.evaluate(reading, self.state, self.low, self.high)
            if alert is not None:
                log.info("Alert: %s at %d%%", alert.kind, alert.percent)
                self.db.add_alert(alert.kind, alert.percent, reading.taken_at)
                if self.notifier is not None:
                    self.notifier.show(alert.title, alert.message)
                self.last_alert = alert
        log.info(
            "Sample: %d%%, %s", reading.percent,
            "plugged in" if reading.ac_online else "on battery",
        )

        for callback in list(self._listeners):
            try:
                callback(reading, self.last_alert)
            except Exception:
                log.exception("A check listener failed")
        return reading

    def _loop(self) -> None:
        self.check()
        next_due = time.time() + self.interval
        while True:
            self.next_check_at = next_due
            remaining = next_due - time.time()
            if remaining <= 0:
                self.check()
                next_due = time.time() + self.interval
                continue
            # Re-read the wall clock at least once a minute so waking from
            # sleep is noticed without waiting out the rest of the interval.
            if self._stop.wait(min(remaining, 60)):
                return
