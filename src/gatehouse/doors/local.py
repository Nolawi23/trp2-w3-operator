"""Five local services for tests and for our own market. Nothing leaves the machine.

Each door keeps its messages in its own SQLite file and opens it for every call, so it acts like a service outside:
it goes on when our program is killed, and two programs see the same messages.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

from gatehouse.doors.base import Message, NotTaken

NAMES = ("mail", "calendar", "orders", "pipeline", "approvals")
MODES = ("key", "lookup", "neither")  # takes a key, can only look a message up, can do neither


class LocalDoor:
    def __init__(self, path: Path, mode: str = "key"):
        self.path = Path(path)
        self.takes_key, self.can_look_up = mode == "key", mode != "neither"
        self.tokens: tuple[str, ...] = ()  # a service on this machine asks for none
        self.down = False  # refuses every call
        self.silent = 0  # so many of the next messages are taken, but never answered
        self.slow_s = 0.0  # how long it thinks before it takes a message
        with self._open() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS taken (n INTEGER PRIMARY KEY, at REAL, key TEXT UNIQUE, recipient TEXT, text_hash TEXT, text TEXT, data TEXT)"
            )

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous = OFF")  # what a killed program wrote stays, and we do not test a power cut
            yield db

    async def send(self, message: Message) -> str:
        if self.down:
            raise NotTaken(f"{self.path.stem} is down")
        await asyncio.sleep(self.slow_s)
        key = message.key if self.takes_key else None
        with self._open() as db:
            db.execute(
                "INSERT INTO taken (at, key, recipient, text_hash, text, data) VALUES (?,?,?,?,?,?) ON CONFLICT (key) DO NOTHING",
                (time.time(), key, message.recipient, message.text_hash, message.text, json.dumps(message.data, ensure_ascii=False)),
            )
            n = db.execute("SELECT n FROM taken WHERE key = ?", (key,)).fetchone()["n"] if key else db.execute("SELECT last_insert_rowid()").fetchone()[0]
        if self.silent:
            self.silent -= 1
            await asyncio.Event().wait()
        return self._ref(n)

    async def look_up(self, message: Message) -> list[str]:
        if not self.can_look_up:
            raise NotImplementedError(f"{self.path.stem} cannot look a message up")
        if self.down:
            raise NotTaken(f"{self.path.stem} is down")
        where = ("key = ?", (message.key,)) if self.takes_key else ("recipient = ? AND text_hash = ?", (message.recipient, message.text_hash))
        with self._open() as db:
            return [self._ref(row["n"]) for row in db.execute(f"SELECT n FROM taken WHERE {where[0]} ORDER BY n", where[1])]

    def _ref(self, n: int) -> str:
        return f"{self.path.stem}-{n}"

    def taken(self) -> list[dict[str, Any]]:
        """Every message the service has, in the order it took them."""
        with self._open() as db:
            return [{**dict(row), "data": json.loads(row["data"])} for row in db.execute("SELECT * FROM taken ORDER BY n")]


def local_doors(folder: Path, mode: str = "key") -> dict[str, LocalDoor]:
    folder.mkdir(parents=True, exist_ok=True)
    return {name: LocalDoor(folder / f"{name}.db", mode) for name in NAMES}
