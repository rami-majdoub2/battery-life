import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from battery_tracker.battery import Reading
from battery_tracker.db import Database

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


def reading(percent, minutes=0, ac_online=True, time_left=None):
    return Reading(percent, ac_online, False, time_left, T0 + timedelta(minutes=minutes))


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "nested" / "battery.db"
        self.db = Database(self.path)

    def tearDown(self):
        self.db.close()
        self._tmp.cleanup()

    def test_creates_file_and_schema(self):
        self.assertTrue(self.path.exists())
        self.assertEqual(self.db.count_readings(), 0)
        self.assertIsNone(self.db.latest_reading())

    def test_reading_round_trip(self):
        row_id = self.db.add_reading(reading(73, ac_online=False, time_left=5400))
        latest = self.db.latest_reading()
        self.assertEqual(latest.id, row_id)
        self.assertEqual(latest.percent, 73)
        self.assertFalse(latest.ac_online)
        self.assertEqual(latest.time_left, 5400)
        self.assertEqual(latest.taken_at, T0)

    def test_readings_since_filters_and_orders(self):
        self.db.add_reading(reading(50, minutes=30))
        self.db.add_reading(reading(40, minutes=10))
        self.db.add_reading(reading(60, minutes=50))
        self.assertEqual([r.percent for r in self.db.readings_since(None)], [40, 50, 60])
        since = T0 + timedelta(minutes=20)
        self.assertEqual([r.percent for r in self.db.readings_since(since)], [50, 60])

    def test_rejects_out_of_range_percent(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.add_reading(reading(101))

    def test_alerts(self):
        self.db.add_alert("low", 28, T0)
        self.db.add_alert("high", 90, T0 + timedelta(hours=3))
        self.assertEqual([a.kind for a in self.db.alerts_since(None)], ["low", "high"])
        self.assertEqual([a.kind for a in self.db.alerts_since(T0 + timedelta(hours=1))], ["high"])
        newest = self.db.recent_alerts(1)
        self.assertEqual([(a.kind, a.percent) for a in newest], [("high", 90)])

    def test_settings_round_trip(self):
        self.assertIsNone(self.db.get_setting("hint_shown"))
        self.db.set_setting("hint_shown", "1")
        self.assertEqual(self.db.get_setting("hint_shown"), "1")
        self.db.set_setting("hint_shown", "2")
        self.assertEqual(self.db.get_setting("hint_shown"), "2")

    def test_data_survives_reopening(self):
        self.db.add_reading(reading(55))
        self.db.close()
        self.db = Database(self.path)
        self.assertEqual(self.db.count_readings(), 1)
        self.assertEqual(self.db.latest_reading().percent, 55)


if __name__ == "__main__":
    unittest.main()
