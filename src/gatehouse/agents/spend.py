"""What models really cost us, all runs together, and which models have used up their day. Real time, not virtual time."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

_PACIFIC = ZoneInfo("America/Los_Angeles")  # Google counts a day there


class Spend:
    def __init__(self, path: Path, cap_usd: float, wall: Callable[[], float]):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.cap_usd, self._wall = cap_usd, wall
        self._db = sqlite3.connect(path, timeout=10, isolation_level=None)
        self._db.executescript(
            "PRAGMA journal_mode = WAL;"
            "CREATE TABLE IF NOT EXISTS paid (n INTEGER PRIMARY KEY, at REAL NOT NULL, run TEXT NOT NULL, model TEXT NOT NULL, usd REAL NOT NULL);"
            "CREATE TABLE IF NOT EXISTS used_up (model TEXT PRIMARY KEY, until REAL NOT NULL);"
        )

    @property
    def paid_usd(self) -> float:
        return self._db.execute("SELECT coalesce(sum(usd), 0) FROM paid").fetchone()[0]

    def reserve(self, run: str, model: str, usd: float) -> int | None:
        """Set aside what a call may cost at most. None if the cap does not allow it. If we never hear back, it counts as spent."""
        self._db.execute("BEGIN IMMEDIATE")
        try:
            n = self._db.execute("INSERT INTO paid (at, run, model, usd) VALUES (?, ?, ?, ?)", (self._wall(), run, model, usd)).lastrowid if self.paid_usd + usd <= self.cap_usd else None
        finally:
            self._db.execute("COMMIT")
        return n

    def settle(self, n: int, usd: float) -> None:
        self._db.execute("UPDATE paid SET usd = ? WHERE n = ?", (usd, n))

    def used_up(self, model: str) -> bool:
        row = self._db.execute("SELECT until FROM used_up WHERE model = ?", (model,)).fetchone()
        return row is not None and self._wall() < row[0]

    def mark_used_up(self, model: str, wait_s: float | None) -> None:
        """Until the time that the provider names, else until midnight in Pacific time."""
        now = datetime.fromtimestamp(self._wall(), UTC).astimezone(_PACIFIC)
        midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        until = self._wall() + wait_s if wait_s and wait_s > 600 else midnight.timestamp()
        self._db.execute("INSERT INTO used_up (model, until) VALUES (?, ?) ON CONFLICT (model) DO UPDATE SET until = excluded.until", (model, until))

    def close(self) -> None:
        self._db.close()
