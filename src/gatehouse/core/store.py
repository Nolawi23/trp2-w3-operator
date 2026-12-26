"""One SQLite file per run: what was heard, decided, approved, sent, remembered and promised."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from gatehouse.transport.captures import safe_name

_SCHEMA = """
CREATE TABLE IF NOT EXISTS control (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS entries (
    kind TEXT NOT NULL, id TEXT NOT NULL, version INTEGER NOT NULL, data TEXT NOT NULL, PRIMARY KEY (kind, id, version)
);
CREATE TABLE IF NOT EXISTS contacts (
    kind TEXT NOT NULL CHECK (kind IN ('person', 'team')), id TEXT NOT NULL, team TEXT, name TEXT NOT NULL, address TEXT,
    fields TEXT NOT NULL DEFAULT '{}', left_alone_since TEXT, left_alone_because TEXT, PRIMARY KEY (kind, id)
);
CREATE TABLE IF NOT EXISTS events (
    n INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, inner_id TEXT, content TEXT NOT NULL, payload TEXT NOT NULL,
    person TEXT, team TEXT, campaign TEXT, at TEXT NOT NULL, same_as TEXT, handled_at TEXT, answer TEXT, tries INTEGER NOT NULL DEFAULT 0, next_try TEXT
);
CREATE TABLE IF NOT EXISTS actions (
    id INTEGER PRIMARY KEY, key TEXT NOT NULL, kind TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('saved', 'waiting', 'approved', 'sending', 'done', 'refused', 'replaced', 'unknown')),
    proposal TEXT NOT NULL, origin TEXT NOT NULL, recipient TEXT NOT NULL, person TEXT, team TEXT, campaign TEXT, product TEXT,
    text TEXT, owner_text TEXT, fingerprint TEXT, cents INTEGER, discount TEXT, tier TEXT, rule INTEGER, reason TEXT, versions TEXT, approval TEXT,
    worker TEXT, tries INTEGER NOT NULL DEFAULT 0, next_try TEXT, fault TEXT, ref TEXT,
    saved_at TEXT NOT NULL, done_at TEXT, finished_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS one_action_per_key ON actions (key) WHERE state NOT IN ('refused', 'replaced');
CREATE TABLE IF NOT EXISTS handed (  -- every text that a service may have taken, and the equal messages it had before
    key TEXT NOT NULL, text TEXT NOT NULL, times INTEGER NOT NULL, proposal TEXT NOT NULL, had TEXT NOT NULL, PRIMARY KEY (key, text)
);
CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY, action_key TEXT NOT NULL, fingerprint TEXT NOT NULL, kind TEXT NOT NULL, team TEXT, cents INTEGER, currency TEXT,
    item TEXT NOT NULL, state TEXT NOT NULL CHECK (state IN ('open', 'yes', 'no', 'void')), door_ref TEXT,
    by TEXT, role TEXT, while_away INTEGER, decided_at TEXT, event TEXT
);
CREATE TABLE IF NOT EXISTS memory (
    id INTEGER PRIMARY KEY, scope TEXT NOT NULL CHECK (scope IN ('prospect', 'work', 'business')), subject TEXT NOT NULL, key TEXT NOT NULL,
    value TEXT, source TEXT NOT NULL, source_time TEXT, recorded_at TEXT NOT NULL, replaced_by INTEGER REFERENCES memory (id), forgotten_at TEXT
);
CREATE TABLE IF NOT EXISTS commitments (
    action_key TEXT NOT NULL, n INTEGER NOT NULL, person TEXT, team TEXT, text TEXT NOT NULL, due TEXT, made_at TEXT NOT NULL, kept_at TEXT,
    PRIMARY KEY (action_key, n)
);
CREATE TABLE IF NOT EXISTS marks (  -- why we do not write to somebody on our own: on hold, said no, or with the owner
    n INTEGER PRIMARY KEY, what TEXT NOT NULL CHECK (what IN ('hold', 'declined', 'handed')), kind TEXT NOT NULL CHECK (kind IN ('person', 'team')),
    id TEXT NOT NULL, because TEXT NOT NULL, source TEXT NOT NULL, at TEXT NOT NULL, lifted_at TEXT
);
CREATE TABLE IF NOT EXISTS verdicts (id TEXT PRIMARY KEY, problems TEXT NOT NULL, model TEXT, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobs (
    n INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, agent TEXT NOT NULL, kind TEXT NOT NULL, event TEXT, person TEXT, team TEXT, task TEXT NOT NULL DEFAULT '{}',
    rank INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'result', 'done')), attempt INTEGER NOT NULL DEFAULT 1, moves INTEGER NOT NULL DEFAULT 0,
    result TEXT, outcome TEXT, tries INTEGER NOT NULL DEFAULT 0, next_try TEXT, saved_at TEXT NOT NULL, done_at TEXT
);
CREATE TABLE IF NOT EXISTS model_calls (
    n INTEGER PRIMARY KEY, job TEXT, agent TEXT NOT NULL, agent_version INTEGER, class TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL, tokens_in INTEGER NOT NULL DEFAULT 0,
    tokens_out INTEGER NOT NULL DEFAULT 0, paid_cents REAL NOT NULL DEFAULT 0, list_cents REAL NOT NULL DEFAULT 0, day TEXT NOT NULL, at TEXT NOT NULL, seconds REAL, outcome TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS summaries (person TEXT NOT NULL, covers TEXT NOT NULL, text TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY (person, covers));
CREATE TABLE IF NOT EXISTS stages (person TEXT PRIMARY KEY, stage TEXT NOT NULL, follows TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS orders (team TEXT NOT NULL, number INTEGER NOT NULL, status TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY (team, number));
CREATE TABLE IF NOT EXISTS forecasts (id TEXT PRIMARY KEY, what TEXT NOT NULL, number REAL NOT NULL, until TEXT NOT NULL, campaign TEXT, job TEXT, at TEXT NOT NULL, came_true REAL, scored_at TEXT);
CREATE TABLE IF NOT EXISTS lessons (
    n INTEGER PRIMARY KEY, job TEXT NOT NULL UNIQUE, agent TEXT NOT NULL, instruction TEXT NOT NULL, why TEXT NOT NULL, wrong TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('proposed', 'failed', 'asked', 'approved', 'refused')), trial TEXT, comment TEXT, at TEXT NOT NULL, decided_at TEXT
);
CREATE TABLE IF NOT EXISTS owner_notes (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK (kind IN ('told', 'item')), about TEXT, text TEXT NOT NULL, at TEXT NOT NULL
);
"""


def as_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def hash_of(value: Any) -> str:
    return hashlib.sha256(as_json(value).encode()).hexdigest()


def same_event(one: str, other: str) -> str:
    """SQL: two rows of `events` tell the same thing. One is an exact repeat of the other, or they are copies of one mail."""
    return (
        f"(coalesce({one}.same_as, {one}.id) = coalesce({other}.same_as, {other}.id) "
        f"OR {one}.kind = 'mail.received' AND {other}.kind = 'mail.received' AND {one}.inner_id = {other}.inner_id)"
    )


def _plain(values: tuple) -> Any:
    """Values come one by one or, for :name parameters, as one dict."""
    return values[0] if len(values) == 1 and isinstance(values[0], dict) else values


def run_file(folder: Path, run_id: str) -> Path:
    """The database of a run. Two run ids never share one, also on a disk that ignores upper and lower case."""
    name = safe_name(run_id)
    if name != run_id or name != name.lower() or name == "probe":  # state/probe.db belongs to the contract probe
        name = f"{name}-{hashlib.sha256(run_id.encode()).hexdigest()[:8]}"
    return Path(folder) / f"{name}.db"


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._log_to_empty = False
        self.db = sqlite3.connect(path, timeout=10, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        for setting in ("journal_mode = WAL", "synchronous = FULL", "secure_delete = ON"):
            self.db.execute(f"PRAGMA {setting}")
        self.db.executescript(_SCHEMA)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """All or nothing, also as a part of a larger step.

        No other program can write in between, so what we read inside is still true when we write.
        """
        begin, end, undo = ("SAVEPOINT part", "RELEASE part", "ROLLBACK TO part; RELEASE part") if self.db.in_transaction else ("BEGIN IMMEDIATE", "COMMIT", "ROLLBACK")
        self.db.execute(begin)
        try:
            yield
        except BaseException:
            for statement in undo.split("; "):
                self.db.execute(statement)
            raise
        self.db.execute(end)
        if self._log_to_empty and not self.db.in_transaction:
            self.empty_log()

    def one(self, sql: str, *values: Any) -> sqlite3.Row | None:
        return self.db.execute(sql, _plain(values)).fetchone()

    def every(self, sql: str, *values: Any) -> list[sqlite3.Row]:
        return self.db.execute(sql, _plain(values)).fetchall()

    def run(self, sql: str, *values: Any) -> int:
        """One change. Gives the number of rows it touched."""
        return self.db.execute(sql, _plain(values)).rowcount

    def add(self, table: str, **values: Any) -> int:
        """One new row. The names come from our code only."""
        marks = ", ".join("?" * len(values))
        return self.db.execute(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({marks})", tuple(values.values())).lastrowid

    def get(self, key: str, default: Any = None) -> Any:
        """A value of the run itself, such as the kill switch or whether the owner is away."""
        row = self.one("SELECT value FROM control WHERE key = ?", key)
        return json.loads(row["value"]) if row else default

    def set(self, key: str, value: Any) -> None:
        self.run("INSERT INTO control (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value", key, as_json(value))

    def empty_log(self) -> None:
        """Bring the write-ahead log into the main file and cut it, so that a deleted value is in neither.

        SQLite cannot do that inside a transaction. As a part of a larger step it is done when that step is over.
        """
        self._log_to_empty = self.db.in_transaction
        if not self._log_to_empty:
            self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def close(self) -> None:
        self.db.close()
