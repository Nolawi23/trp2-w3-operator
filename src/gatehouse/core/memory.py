"""What the agents remember, in three scopes.

Opt-outs are contacts and promises are commitments. They are not memory, so forgetting cannot remove them.
"""

from __future__ import annotations

from typing import Any

from gatehouse.core.clock import Clock, parse, stamp
from gatehouse.core.store import Store

SCOPES = ("prospect", "work", "business")


class Memory:
    def __init__(self, store: Store, clock: Clock):
        self._store, self._clock = store, clock

    def remember(self, scope: str, subject: str, key: str, value: str, *, source: str, source_time: str | None = None) -> int:
        """Add an entry. The same fact from the same source is kept once, and a forgotten one does not come back from it."""
        if scope not in SCOPES:
            raise ValueError(f"scope '{scope}' is not one of {', '.join(SCOPES)}")
        with self._store.transaction():
            same = self._store.one(
                "SELECT id FROM memory WHERE scope = ? AND subject = ? AND key = ? AND source = ? AND (value = ? OR forgotten_at IS NOT NULL)",
                scope, subject, key, source, value,
            )
            return same["id"] if same else self._insert(scope, subject, key, value, source, source_time)

    def replace(self, id: int, value: str, *, source: str, source_time: str | None = None) -> int:
        """A newer value. The old entry stays and points to the new one."""
        with self._store.transaction():
            old = self._store.one("SELECT * FROM memory WHERE id = ? AND replaced_by IS NULL AND forgotten_at IS NULL", id)
            if old is None:
                raise ValueError(f"memory entry {id} is not current")
            new = self._insert(old["scope"], old["subject"], old["key"], value, source, source_time)
            self._store.run("UPDATE memory SET replaced_by = ? WHERE id = ?", new, id)
            return new

    def forget(self, id: int) -> None:
        """Delete the value here and in every older version that this entry replaced. The empty entries and their times stay."""
        with self._store.transaction():
            self._store.run(
                """
                WITH RECURSIVE versions (id) AS (SELECT ? UNION SELECT m.id FROM memory m JOIN versions v ON m.replaced_by = v.id)
                UPDATE memory SET value = NULL, forgotten_at = ? WHERE id IN versions AND forgotten_at IS NULL
                """,
                id, stamp(self._clock.now()),
            )
        self._store.empty_log()

    def forget_subject(self, subject: str) -> None:
        """Forget everything about one person, team or topic. An opt-out stays: we must still know not to write."""
        for row in self._store.every("SELECT id FROM memory WHERE subject = ? AND replaced_by IS NULL AND forgotten_at IS NULL", subject):
            self.forget(row["id"])

    def read(self, scope: str, subject: str, key: str | None = None) -> list[dict[str, Any]]:
        """The current entries only: not replaced, not forgotten."""
        rows = self._store.every(
            "SELECT * FROM memory WHERE scope = ? AND subject = ? AND (? IS NULL OR key = ?) AND replaced_by IS NULL AND forgotten_at IS NULL ORDER BY id",
            scope, subject, key, key,
        )
        return [dict(row) for row in rows]

    def _insert(self, scope: str, subject: str, key: str, value: str, source: str, source_time: str | None) -> int:
        return self._store.db.execute(
            "INSERT INTO memory (scope, subject, key, value, source, source_time, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (scope, subject, key, value, source, stamp(parse(source_time)) if source_time else None, stamp(self._clock.now())),
        ).lastrowid
