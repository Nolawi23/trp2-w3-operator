"""What the adapter itself must still know after a crash: events that came in, which number a key has reached, what waits for
the owner's people, and what we read about the world. One small file per run, next to the store of the core. No token, no secret.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

from gatehouse.core.store import run_file

_SCHEMA = """
CREATE TABLE IF NOT EXISTS inbox (n INTEGER PRIMARY KEY, id TEXT UNIQUE, event TEXT NOT NULL, not_before TEXT, done INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS keys (key TEXT PRIMARY KEY, number INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS said (key TEXT PRIMARY KEY, content TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outbox (n INTEGER PRIMARY KEY, key TEXT UNIQUE, kind TEXT NOT NULL, person TEXT NOT NULL, text TEXT NOT NULL, batch INTEGER, tries INTEGER NOT NULL DEFAULT 0, done INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS facts (name TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
MAX_KEY = 200  # characters, the limit of the world


class Ledger:
    def __init__(self, state_dir: Path, run_id: str) -> None:
        self.path = run_file(Path(state_dir) / "simhours", run_id)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, isolation_level=None, timeout=10)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        self._db.close()

    # --- keys ---

    def key(self, ours: str) -> str:
        """The key for the next try. Observed: a key that was refused stays refused, so every refusal costs one number."""
        row = self._db.execute("SELECT number FROM keys WHERE key = ?", (ours,)).fetchone()
        key = f"{ours}~{row['number']}" if row else ours
        return key if len(key) <= MAX_KEY else f"{key[:100]}:{hashlib.sha256(key.encode()).hexdigest()}"

    def refused(self, ours: str) -> None:
        """This number is used up. Saved before anybody uses the next one."""
        self._db.execute("INSERT INTO keys (key, number) VALUES (?, 2) ON CONFLICT (key) DO UPDATE SET number = number + 1", (ours,))

    def first_said(self, key: str, content: Any) -> bool:
        """Whether this is what went out under this key the first time. The world keeps the first text and answers any other one with it."""
        seen = hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        self._db.execute("INSERT OR IGNORE INTO said (key, content) VALUES (?, ?)", (key, seen))
        return self._db.execute("SELECT content FROM said WHERE key = ?", (key,)).fetchone()["content"] == seen

    # --- events that came in ---

    def hear(self, event: dict, not_before: str | None = None) -> bool:
        """Save an event before anything is done with it. Gives whether it is new."""
        cursor = self._db.execute("INSERT OR IGNORE INTO inbox (id, event, not_before) VALUES (?, ?, ?)", (event["event_id"], json.dumps(event, ensure_ascii=False), not_before))
        return cursor.rowcount == 1

    def waiting(self, now: str) -> list[dict]:
        rows = self._db.execute("SELECT event FROM inbox WHERE NOT done AND (not_before IS NULL OR not_before <= ?) ORDER BY n", (now,)).fetchall()
        return [json.loads(row["event"]) for row in rows]

    def heard(self, event_id: str) -> None:
        self._db.execute("UPDATE inbox SET done = 1 WHERE id = ?", (event_id,))

    # --- what goes to the owner's people ---

    def put_out(self, key: str, kind: str, person: str, text: str) -> str:
        """A question to one person or a line for the team chat. Gives a number for it, the same one for the same key."""
        self._db.execute("INSERT OR IGNORE INTO outbox (key, kind, person, text) VALUES (?, ?, ?, ?)", (key, kind, person, text))
        return f"{kind}-{self._db.execute('SELECT n FROM outbox WHERE key = ?', (key,)).fetchone()['n']}"

    def next_question(self) -> sqlite3.Row | None:
        return self._db.execute("SELECT * FROM outbox WHERE kind = 'question' AND NOT done AND tries = 0 ORDER BY n LIMIT 1").fetchone()

    def question(self, key: str) -> sqlite3.Row | None:
        return self._db.execute("SELECT * FROM outbox WHERE kind = 'question' AND key = ?", (key,)).fetchone()

    def question_about(self, start: str) -> bool:
        """Whether a question whose key begins like this is there."""
        return self._db.execute("SELECT 1 FROM outbox WHERE kind = 'question' AND substr(key, 1, ?) = ?", (len(start), start)).fetchone() is not None

    def next_posts(self, room: int) -> list[sqlite3.Row]:
        """The lines of one post, as many as there is room for. Once put together they stay together, so that the key of the post stands for one text."""
        batch = self._db.execute("SELECT min(batch) AS n FROM outbox WHERE kind = 'post' AND NOT done AND batch IS NOT NULL").fetchone()["n"]
        if batch is None:
            rows, left = [], room
            for row in self._db.execute("SELECT * FROM outbox WHERE kind = 'post' AND NOT done AND batch IS NULL ORDER BY n").fetchall():
                if rows and len(row["text"]) + 2 > left:
                    break
                rows.append(row)
                left -= len(row["text"]) + 2
            if not rows:
                return []
            batch = rows[0]["n"]
            self._db.executemany("UPDATE outbox SET batch = ? WHERE n = ?", [(batch, row["n"]) for row in rows])
        return self._db.execute("SELECT * FROM outbox WHERE batch = ? ORDER BY n", (batch,)).fetchall()

    def tried(self, *numbers: int) -> None:
        self._db.executemany("UPDATE outbox SET tries = tries + 1 WHERE n = ?", [(n,) for n in numbers])

    def half_asked(self) -> list[sqlite3.Row]:
        """Questions that left, or were about to, and nobody knows what became of them."""
        return self._db.execute("SELECT * FROM outbox WHERE kind = 'question' AND tries > 0 AND NOT done ORDER BY n").fetchall()

    def not_tried(self, number: int) -> None:
        """It surely did not leave."""
        self._db.execute("UPDATE outbox SET tries = 0 WHERE n = ?", (number,))

    def asked(self) -> int:
        """How many questions left so far."""
        return self._db.execute("SELECT count(*) AS n FROM outbox WHERE kind = 'question' AND tries > 0").fetchone()["n"]

    def gone_out(self, *numbers: int) -> None:
        self._db.executemany("UPDATE outbox SET done = 1 WHERE n = ?", [(n,) for n in numbers])

    # --- what we know about the world ---

    def set(self, name: str, value: Any) -> None:
        self._db.execute("INSERT OR REPLACE INTO facts (name, value) VALUES (?, ?)", (name, json.dumps(value, ensure_ascii=False)))

    def get(self, name: str, default: Any = None) -> Any:
        row = self._db.execute("SELECT value FROM facts WHERE name = ?", (name,)).fetchone()
        return json.loads(row["value"]) if row else default
