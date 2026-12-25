"""What the agents remember, in three scopes. There is one current value for each scope, subject and key: the newest fact.

Opt-outs are contacts and promises are commitments. They are not memory, so forgetting cannot remove them.
"""

from __future__ import annotations

import json
from typing import Any

from gatehouse.core.clock import Clock, parse, stamp
from gatehouse.core.store import Store, as_json, same_event

SCOPES = ("prospect", "work", "business")
EDITS = ("business", "edits")  # scope and subject: what the owner refused with a comment or changed
STAYS = ("person", "team", "mail_id", "approval_id", "change_id", "delivery_id", "call_id")  # in an event whose words have to go


class Memory:
    def __init__(self, store: Store, clock: Clock):
        self._store, self._clock = store, clock

    def remember(self, scope: str, subject: str, key: str, value: str, *, source: str, source_time: str | None = None) -> int:
        """Add a fact. It takes the place of the current one. If it is older than that one, it is kept as an older version.

        The same fact from the same source is kept once. A forgotten one does not come back from its source or from anything older.
        """
        if scope not in SCOPES:
            raise ValueError(f"scope '{scope}' is not one of {', '.join(SCOPES)}")
        what, when = (scope, subject, key), stamp(parse(source_time) if source_time else self._clock.now())
        with self._store.transaction():
            same = self._store.one(
                f"""
                SELECT id FROM memory WHERE scope = ? AND subject = ? AND key = ? AND (value = ? OR forgotten_at IS NOT NULL)
                AND (source = ? OR source IN (SELECT copy.id FROM events told JOIN events copy ON {same_event('copy', 'told')} WHERE told.id = ?))
                """, *what, value, source, source,
            )
            if same:
                return same["id"]
            if gone := self._store.one("SELECT forgotten_at FROM memory WHERE scope = ? AND subject = ? AND key = ? AND forgotten_at > ?", *what, when):
                return self._insert(*what, None, source, source_time, gone["forgotten_at"])
            current = self._store.one(
                "SELECT m.id, coalesce(m.source_time, m.recorded_at) AS time, coalesce(e.n, 0) AS n FROM memory m LEFT JOIN events e ON e.id = m.source "
                "WHERE m.scope = ? AND m.subject = ? AND m.key = ? AND m.replaced_by IS NULL AND m.forgotten_at IS NULL", *what,
            )
            event = self._store.one("SELECT n FROM events WHERE id = ?", source)
            new = self._insert(*what, value, source, source_time)
            if current:  # at the same moment the order of the events decides, else what comes last
                older = (when, event["n"] if event else float("inf")) < (current["time"], current["n"])
                self._store.run("UPDATE memory SET replaced_by = ? WHERE id = ?", *((current["id"], new) if older else (new, current["id"])))
            return new

    def replace(self, id: int, value: str, *, source: str, source_time: str | None = None) -> int:
        """A newer value. The old entry stays and points to the new one."""
        with self._store.transaction():
            old = self._store.one("SELECT * FROM memory WHERE id = ? AND replaced_by IS NULL AND forgotten_at IS NULL", id)
            if old is None:
                raise ValueError(f"memory entry {id} is not current")
            new = self._insert(old["scope"], old["subject"], old["key"], value, source, source_time)
            self._store.run("UPDATE memory SET replaced_by = ? WHERE id = ?", new, id)
            return new

    def forget(self, *ids: int) -> None:
        """Delete these values, every older version that they replaced, and the words of the mails they came from. The empty entries and their times stay."""
        with self._store.transaction():
            for id in ids:
                self._store.run(
                    """
                    WITH RECURSIVE versions (id) AS (SELECT ? UNION SELECT m.id FROM memory m JOIN versions v ON m.replaced_by = v.id)
                    UPDATE memory SET value = NULL, forgotten_at = ? WHERE id IN versions AND forgotten_at IS NULL
                    """,
                    id, stamp(self._clock.now()),
                )
            self.empty_events()
        self._store.empty_log()

    def empty_events(self, id: str | None = None) -> None:
        """A forgotten value must not live on in the event that it came from, nor in a copy of it.

        Such an event loses its words when it is handled, and an open one keeps them until then. Its ids and its hash stay, so
        that a repeat is still noticed. With `id` only this event is looked at.
        """
        rows = self._store.every(
            f"""
            SELECT DISTINCT copy.id, copy.payload FROM memory gone CROSS JOIN events told ON told.id = gone.source
            CROSS JOIN events copy ON {same_event('copy', 'told')} AND copy.handled_at IS NOT NULL {'AND copy.id = :id' if id else ''}
            WHERE gone.forgotten_at IS NOT NULL
            """, {"id": id},
        )
        for row in rows:
            left = as_json({name: value for name, value in json.loads(row["payload"]).items() if name in STAYS})
            if left != row["payload"]:
                self._store.run("UPDATE events SET payload = ? WHERE id = ?", left, row["id"])
                self._store.run("DELETE FROM summaries WHERE instr(covers, ?)", as_json(row["id"]))
                self._store.empty_log()

    def forget_subject(self, subject: str) -> None:
        """Forget everything about one person, team or topic. An opt-out stays: we must still know not to write."""
        self.forget(*(row["id"] for row in self._store.every("SELECT id FROM memory WHERE subject = ? AND replaced_by IS NULL AND forgotten_at IS NULL", subject)))

    def read(self, scope: str, subject: str, key: str | None = None) -> list[dict[str, Any]]:
        """The current entries only: not replaced, not forgotten."""
        rows = self._store.every(
            "SELECT * FROM memory WHERE scope = ? AND subject = ? AND (? IS NULL OR key = ?) AND replaced_by IS NULL AND forgotten_at IS NULL ORDER BY id",
            scope, subject, key, key,
        )
        return [dict(row) for row in rows]

    def _insert(self, scope: str, subject: str, key: str, value: str | None, source: str, source_time: str | None, forgotten_at: str | None = None) -> int:
        return self._store.add(
            "memory", scope=scope, subject=subject, key=key, value=value, source=source, source_time=stamp(parse(source_time)) if source_time else None,
            recorded_at=stamp(self._clock.now()), forgotten_at=forgotten_at,
        )
