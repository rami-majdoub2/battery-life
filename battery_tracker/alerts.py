"""Decide when a battery reading deserves a notification."""
from __future__ import annotations

from dataclasses import dataclass

from .battery import Reading

LOW_THRESHOLD = 30
HIGH_THRESHOLD = 85
# Percentage points a reading must recover by before a tripped threshold
# re-arms; stops repeated alerts when the level hovers right on the line.
HYSTERESIS = 5


@dataclass(frozen=True)
class Alert:
    kind: str      # "low" or "high"
    percent: int
    title: str
    message: str


@dataclass
class AlertState:
    """Which thresholds are currently tripped.

    Each threshold notifies once per crossing rather than on every check: a
    tripped threshold stays "active" (silent) until the level has recovered
    into the normal range, after which the next crossing notifies again.
    """

    low_active: bool = False
    high_active: bool = False


def evaluate(
    reading: Reading,
    state: AlertState,
    low: int = LOW_THRESHOLD,
    high: int = HIGH_THRESHOLD,
) -> Alert | None:
    """Update ``state`` for ``reading`` and return the alert to send, if any."""
    alert = None

    if reading.percent < low:
        if not state.low_active:
            state.low_active = True
            alert = Alert(
                "low", reading.percent,
                f"Battery low: {reading.percent}%",
                f"Below {low}% - plug in your charger.",
            )
    elif reading.percent >= low + HYSTERESIS:
        state.low_active = False

    if reading.percent > high:
        if not state.high_active:
            state.high_active = True
            alert = Alert(
                "high", reading.percent,
                f"Battery high: {reading.percent}%",
                f"Above {high}% - unplug the charger to spare the battery.",
            )
    elif reading.percent <= high - HYSTERESIS:
        state.high_active = False

    return alert
