"""Notification delivery."""

import logging

log = logging.getLogger(__name__)


class Notifier:
    """Base notifier that only logs; the tray installs the real toast backend."""

    def show(self, title: str, message: str) -> None:
        log.info("Notification: %s - %s", title, message)
