"""Notification-area icon: shows the charge level and hosts the menu."""
from __future__ import annotations

import logging

import pystray
from PIL import Image, ImageDraw

from . import gui
from .notify import Notifier
from .theme import taskbar_is_dark

log = logging.getLogger(__name__)

HINT_TITLE = "Battery Tracker is running"
HINT_MESSAGE = "It checks the battery every 5 minutes. Click the tray icon to see the graph."

# RGB for the battery fill: nothing yet, low, high, normal
UNKNOWN = (140, 140, 140)
LOW = (235, 70, 70)
HIGH = (240, 170, 30)
NORMAL = (60, 190, 90)


def render_icon(percent: int | None, low: int, high: int, dark_taskbar: bool) -> Image.Image:
    """A battery glyph whose fill level and colour encode the current charge."""
    size = 64
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    outline = (255, 255, 255, 255) if dark_taskbar else (35, 35, 35, 255)

    draw.rounded_rectangle((5, 19, 51, 45), radius=7, outline=outline, width=4)
    draw.rounded_rectangle((54, 27, 61, 37), radius=2, fill=outline)

    if percent is None:
        return image
    if percent < low:
        fill = LOW
    elif percent > high:
        fill = HIGH
    else:
        fill = NORMAL
    inner_x0, inner_x1 = 10, 46
    width = max(4, round((inner_x1 - inner_x0) * percent / 100))
    draw.rounded_rectangle((inner_x0, 24, inner_x0 + width, 40), radius=3, fill=fill)
    return image


class TrayNotifier(Notifier):
    """Windows toasts shown through the tray icon."""

    def __init__(self):
        self._icon: pystray.Icon | None = None

    def attach(self, icon: pystray.Icon) -> None:
        self._icon = icon

    def show(self, title: str, message: str) -> None:
        icon = self._icon
        if icon is None or not icon.visible:
            log.warning("Toast dropped, tray icon not ready: %s", title)
            return
        try:
            icon.notify(message, title=title)
        except Exception:
            log.exception("Toast failed: %s", title)


def run(tracker, notifier: TrayNotifier) -> None:
    """Show the tray icon and block until the user picks Quit."""
    dark = taskbar_is_dark()
    low, high = tracker.low, tracker.high

    def open(_icon, _item):
        gui.open_dashboard(tracker)

    def check_now(_icon, _item):
        tracker.check()

    def toggle_pause(_icon, _item):
        tracker.paused = not tracker.paused

    def quit(icon, _item):
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem("Open dashboard", open, default=True),
        pystray.MenuItem("Check now", check_now),
        pystray.MenuItem(lambda item: "Resume alerts" if tracker.paused else "Pause alerts", toggle_pause),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", quit),
    )
    icon = pystray.Icon("battery_tracker", render_icon(None, low, high, dark), "Battery Tracker", menu)
    notifier.attach(icon)

    def on_check(reading, alert):
        icon.icon = render_icon(reading.percent, low, high, dark)
        icon.title = f"Battery {reading.percent}% - {'plugged in' if reading.ac_online else 'on battery'}"
        # A first-run welcome, but never on top of an alert toast.
        if alert is None and tracker.db.get_setting("hint_shown") is None:
            tracker.db.set_setting("hint_shown", "1")
            notifier.show(HINT_TITLE, HINT_MESSAGE)

    tracker.subscribe(on_check)

    def setup(icon):
        # With a setup callback pystray leaves the icon hidden until told.
        icon.visible = True
        tracker.start()

    try:
        icon.run(setup)
    finally:
        tracker.unsubscribe(on_check)
