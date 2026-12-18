"""SQLite storage for battery readings, alerts and a few settings."""
from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .battery import Reading

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    taken_at  TEXT    NOT NULL,                 -- ISO-8601, UTC
    percent   INTEGER NOT NULL CHECK (percent BETWEEN 0 AND 100),
    ac_online INTEGER NOT NULL CHECK (ac_online IN (0, 1)),
    charging  INTEGER NOT NULL CHECK (charging IN (0, 1)),
    time_left INTEGER                            -- seconds of charge left, NULL if unknown
);
CREATE INDEX IF NOT EXISTS idx_readings_taken_at ON readings (taken_at);

CREATE TABLE IF NOT EXISTS alerts (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    sent_at TEXT    NOT NULL,                   -- ISO-8601, UTC
    kind    TEXT    NOT NULL CHECK (kind IN ('low', 'high')),
    percent INTEGER NOT NULL CHECK (percent BETWEEN 0 AND 100)
);
CREATE INDEX IF NOT EXISTS idx_alerts_sent_at ON alerts (sent_at);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

_READING_COLUMNS = "id, taken_at, percent, ac_online, charging, time_left"


@dataclass(frozen=True)
class ReadingRecord:
    id: int
    taken_at: datetime
    percent: int
    ac_online: bool
    charging: bool
    time_left: int | None


@dataclass(frozen=True)
class AlertRecord:
    id: int
    sent_at: datetime
    kind: str          # "low" or "high"
    percent: int


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def _to_reading(row: sqlite3.Row) -> ReadingRecord:
    return ReadingRecord(
        id=row["id"],
        taken_at=datetime.fromisoformat(row["taken_at"]),
        percent=row["percent"],
        ac_online=bool(row["ac_online"]),
        charging=bool(row["charging"]),
        time_left=row["time_left"],
    )


def _to_alert(row: sqlite3.Row) -> AlertRecord:
    return AlertRecord(
        id=row["id"],
        sent_at=datetime.fromisoformat(row["sent_at"]),
        kind=row["kind"],
        percent=row["percent"],
    )


class Database:
    """A small thread-safe SQLite store.

    All callers share one connection guarded by a lock; the traffic (one insert
    every few minutes plus a handful of reads) never contends.
    """

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- writes -----------------------------------------------------------------

    def add_reading(self, reading: Reading) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO readings (taken_at, percent, ac_online, charging, time_left)"
                " VALUES (?, ?, ?, ?, ?)",
                (_iso(reading.taken_at), reading.percent, int(reading.ac_online),
                 int(reading.charging), reading.time_left),
            )
            self._conn.commit()
            return cur.lastrowid

    def add_alert(self, kind: str, percent: int, sent_at: datetime) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO alerts (sent_at, kind, percent) VALUES (?, ?, ?)",
                (_iso(sent_at), kind, percent),
            )
            self._conn.commit()
            return cur.lastrowid

    def set_setting(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            self._conn.commit()

    # -- reads ------------------------------------------------------------------

    def latest_reading(self) -> ReadingRecord | None:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {_READING_COLUMNS} FROM readings ORDER BY taken_at DESC, id DESC LIMIT 1"
            ).fetchone()
        return _to_reading(row) if row else None

    def count_readings(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM readings").fetchone()[0]

    def readings_since(self, since: datetime | None) -> list[ReadingRecord]:
        """Readings from ``since`` onwards in chronological order (everything if ``None``)."""
        sql = f"SELECT {_READING_COLUMNS} FROM readings"
        params: list = []
        if since is not None:
            sql += " WHERE taken_at >= ?"
            params.append(_iso(since))
        sql += " ORDER BY taken_at, id"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [_to_reading(row) for row in rows]

    def alerts_since(self, since: datetime | None) -> list[AlertRecord]:
        """Alerts from ``since`` onwards in chronological order (everything if ``None``)."""
        sql = "SELECT id, sent_at, kind, percent FROM alerts"
        params: list = []
        if since is not None:
            sql += " WHERE sent_at >= ?"
            params.append(_iso(since))
        sql += " ORDER BY sent_at, id"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [_to_alert(row) for row in rows]

    def recent_alerts(self, limit: int) -> list[AlertRecord]:
        """The newest ``limit`` alerts, newest first."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, sent_at, kind, percent FROM alerts ORDER BY sent_at DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [_to_alert(row) for row in rows]

    def get_setting(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None
