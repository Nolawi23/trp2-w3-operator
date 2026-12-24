"""First replies, incoming items, the open run and the kill switches, in one SQLite file."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from gatehouse.transport.redaction import redact_data

_SCHEMA = """
CREATE TABLE IF NOT EXISTS replies (
    key TEXT PRIMARY KEY, reply TEXT, claimed_at TEXT NOT NULL, completed_at TEXT
);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY, at TEXT NOT NULL, message_id TEXT, kind TEXT, tool TEXT, item TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY, stopped_at TEXT
);
CREATE TABLE IF NOT EXISTS control (name TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def set_aside(path: Path) -> Path | None:
    """Move a closed store and its -wal and -shm files into old-<time>/ next to it. Deletes nothing."""
    files = [f for f in (path, Path(f"{path}-wal"), Path(f"{path}-shm")) if f.exists()]
    if not files:
        return None
    folder = path.parent / f"old-{datetime.now(timezone.utc):%Y%m%dT%H%M%S.%fZ}"
    folder.mkdir()
    for f in files:
        f.rename(folder / f.name)
    return folder


class ProbeStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        self._db.close()

    # What the relay worker needs.

    def claim(self, key: str) -> bool:
        """True for the first claim of a key. False if it was claimed before, finished or not."""
        cur = self._db.execute("INSERT OR IGNORE INTO replies (key, claimed_at) VALUES (?, ?)", (key, _now()))
        return cur.rowcount == 1

    def get(self, key: str) -> dict[str, Any] | None:
        """The first reply to this key, or None while there is none."""
        row = self._db.execute("SELECT reply FROM replies WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row and row[0] is not None else None

    def complete(self, key: str, reply: dict[str, Any]) -> None:
        self._db.execute(
            "UPDATE replies SET reply = ?, completed_at = ? WHERE key = ? AND reply IS NULL",
            (json.dumps(reply, ensure_ascii=False), _now(), key),
        )

    def log_item(self, item: dict[str, Any]) -> None:
        self._db.execute(
            "INSERT INTO items (at, message_id, kind, tool, item) VALUES (?, ?, ?, ?, ?)",
            (_now(), str(item.get("message_id")), str(item.get("kind")), str(item.get("tool")),
             json.dumps(redact_data(item), ensure_ascii=False, default=str)),
        )

    # What the five tools need.

    def open_run(self, run_id: str) -> None:
        """Make this the open run. An existing kill switch for it stays as it is."""
        self._db.execute("BEGIN IMMEDIATE")
        self._db.execute("INSERT OR IGNORE INTO runs (run_id) VALUES (?)", (run_id,))
        self._db.execute("INSERT OR REPLACE INTO control (name, value) VALUES ('open_run', ?)", (run_id,))
        self._db.execute("COMMIT")

    def current_run(self) -> str | None:
        row = self._db.execute("SELECT value FROM control WHERE name = 'open_run'").fetchone()
        return row[0] if row else None

    def stop_run(self, run_id: str) -> None:
        self._db.execute(
            "INSERT INTO runs (run_id, stopped_at) VALUES (?, ?) "
            "ON CONFLICT(run_id) DO UPDATE SET stopped_at = COALESCE(stopped_at, excluded.stopped_at)",
            (run_id, _now()),
        )

    def is_stopped(self, run_id: str) -> bool:
        row = self._db.execute("SELECT stopped_at FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        return bool(row and row[0])


class Once:
    """Runs work once per key. A repeat gets the first reply, also after a restart.

    A repeat that arrives while the first is running waits for it. If the first raised or was cut off by a
    crash there is no reply yet, so the next caller does the work.
    """

    def __init__(self, store: ProbeStore) -> None:
        self._store = store
        self._running: dict[str, asyncio.Event] = {}

    async def run(self, key: str, work: Callable[[], Awaitable[dict[str, Any]]]) -> tuple[dict[str, Any], bool]:
        """Return (reply, is_repeat)."""
        while True:
            first_reply = self._store.get(key)
            if first_reply is not None:
                return first_reply, True
            running = self._running.get(key)
            if running is None:
                break
            await running.wait()
        # No await between the check above and this line, so two callers cannot both get here.
        done = self._running[key] = asyncio.Event()
        try:
            self._store.claim(key)
            reply = await work()
            self._store.complete(key, reply)
            return self._store.get(key) or reply, False
        finally:
            del self._running[key]
            done.set()
