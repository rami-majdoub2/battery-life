import unittest
from datetime import datetime, timezone

from battery_tracker.alerts import AlertState, evaluate
from battery_tracker.battery import Reading


def reading(percent):
    return Reading(percent, True, False, None, datetime(2026, 1, 1, tzinfo=timezone.utc))


class AlertTests(unittest.TestCase):
    def test_in_range_never_alerts(self):
        for pct in range(30, 86):
            self.assertIsNone(evaluate(reading(pct), AlertState()), pct)

    def test_boundaries_are_exclusive(self):
        self.assertIsNone(evaluate(reading(30), AlertState()))
        self.assertIsNone(evaluate(reading(85), AlertState()))
        self.assertEqual(evaluate(reading(29), AlertState()).kind, "low")
        self.assertEqual(evaluate(reading(86), AlertState()).kind, "high")

    def test_low_alerts_once_per_crossing(self):
        state = AlertState()
        self.assertEqual(evaluate(reading(29), state).kind, "low")
        self.assertIsNone(evaluate(reading(25), state))
        self.assertIsNone(evaluate(reading(10), state))
        self.assertIsNone(evaluate(reading(29), state))
        self.assertIsNone(evaluate(reading(40), state))      # back in range: re-arms
        self.assertEqual(evaluate(reading(29), state).kind, "low")

    def test_low_needs_buffer_to_rearm(self):
        state = AlertState()
        evaluate(reading(29), state)
        evaluate(reading(34), state)                          # above the line, but inside the buffer
        self.assertIsNone(evaluate(reading(31), state))
        self.assertIsNone(evaluate(reading(36), state))      # re-arms
        self.assertEqual(evaluate(reading(29), state).kind, "low")

    def test_high_alerts_once_per_crossing(self):
        state = AlertState()
        self.assertEqual(evaluate(reading(86), state).kind, "high")
        self.assertIsNone(evaluate(reading(100), state))
        self.assertIsNone(evaluate(reading(86), state))
        self.assertIsNone(evaluate(reading(80), state))      # back in range: re-arms
        self.assertEqual(evaluate(reading(86), state).kind, "high")

    def test_high_needs_buffer_to_rearm(self):
        state = AlertState()
        evaluate(reading(86), state)
        evaluate(reading(82), state)
        self.assertIsNone(evaluate(reading(84), state))
        self.assertIsNone(evaluate(reading(79), state))      # re-arms
        self.assertEqual(evaluate(reading(86), state).kind, "high")

    def test_custom_thresholds(self):
        self.assertEqual(evaluate(reading(45), AlertState(), low=50, high=95).kind, "low")
        self.assertEqual(evaluate(reading(96), AlertState(), low=50, high=95).kind, "high")

    def test_alert_describes_the_reading(self):
        alert = evaluate(reading(23), AlertState())
        self.assertEqual(alert.percent, 23)
        self.assertIn("23%", alert.title)
        self.assertIn("30%", alert.message)


if __name__ == "__main__":
    unittest.main()
