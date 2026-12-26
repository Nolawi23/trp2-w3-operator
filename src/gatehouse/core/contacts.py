"""People and teams, and who asked to be left alone."""

from __future__ import annotations

import json
from typing import Any

from gatehouse.core import words
from gatehouse.core.clock import Clock, stamp
from gatehouse.core.store import Store, as_json

MAX_NAME = 100  # characters


def same_address(one: str, other: str) -> str:
    """SQL: two rows of `contacts` have the same address. An empty address is like none."""
    return f"nullif(lower(trim({one}.address)), '') = lower(trim({other}.address))"


def one_line(name: str) -> str:
    """People choose their own names, and names stand in our mails and in what the owner reads. So a name is one short line."""
    return "".join(c for c in " ".join(words.clean(name).split()) if c.isprintable())[:MAX_NAME].strip()


class Contacts:
    def __init__(self, store: Store, clock: Clock):
        self._store, self._clock = store, clock

    def add_team(self, id: str, name: str, fields: dict | None = None) -> None:
        self._add("team", id, None, name, None, fields)

    def add_person(self, id: str, team: str | None, name: str, address: str | None = None, role: str | None = None) -> None:
        self._add("person", id, team, name, address, {"role": one_line(role)} if role else None)

    def _add(self, kind: str, id: str, team: str | None, name: str, address: str | None, fields: dict | None) -> None:
        """Adding someone again brings their data up to date. It never touches an opt-out."""
        self._store.run(
            "INSERT INTO contacts (kind, id, team, name, address, fields) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (kind, id) DO UPDATE SET team = excluded.team, name = excluded.name, address = excluded.address, fields = excluded.fields",
            kind, id, team, one_line(name) or id, address, as_json(fields or {}),
        )

    def get(self, kind: str, id: str | None) -> dict[str, Any] | None:
        row = self._store.one("SELECT * FROM contacts WHERE kind = ? AND id = ?", kind, id)
        return {**dict(row), "fields": json.loads(row["fields"])} if row else None

    def name(self, kind: str, id: str | None) -> str:
        found = self.get(kind, id)
        return found["name"] if found else str(id or "")

    def same_person(self, id: str | None) -> list[str]:
        """Everybody with the same address is one person. All their ids, the one that we knew first at the front."""
        rows = self._store.every(
            "SELECT one.id FROM contacts one JOIN contacts me ON me.kind = 'person' AND me.id = ? "
            f"WHERE one.kind = 'person' AND (one.id = me.id OR {same_address('one', 'me')}) ORDER BY one.rowid", id,
        )
        return [row["id"] for row in rows]

    def leave_alone(self, *, person: str | None = None, team: str | None = None, because: str) -> None:
        """One person or a whole team asked for silence. Nothing in this program takes that back."""
        for kind, id in (("person", person), ("team", team)):
            if id:
                self._store.run(
                    "INSERT INTO contacts (kind, id, name, left_alone_since, left_alone_because) VALUES (?, ?, ?, ?, ?) ON CONFLICT (kind, id) DO UPDATE SET "
                    "left_alone_since = coalesce(left_alone_since, excluded.left_alone_since), left_alone_because = coalesce(left_alone_because, excluded.left_alone_because)",
                    kind, id, one_line(id), stamp(self._clock.now()), because,
                )

    def mark(self, what: str, *, person: str | None = None, team: str | None = None, because: str, source: str) -> None:
        """On hold, said no, or with the owner. One mark of a kind is enough until it is lifted."""
        kind, id = ("person", person) if person else ("team", team)
        with self._store.transaction():
            if id and not self._store.one("SELECT 1 FROM marks WHERE what = ? AND kind = ? AND id = ? AND (lifted_at IS NULL OR source = ?)", what, kind, id, source):
                self._store.add("marks", what=what, kind=kind, id=id, because=one_line(because), source=source, at=stamp(self._clock.now()))

    def lift(self, what: str, id: str) -> int:
        """Take a mark off a person or a team. Gives how many there were."""
        return self._store.run("UPDATE marks SET lifted_at = ? WHERE what = ? AND id = ? AND lifted_at IS NULL", stamp(self._clock.now()), what, id)

    def marked(self, what: str, person: str | None, team: str | None) -> dict[str, Any] | None:
        """The mark that counts for this person: their own, one of the same address, or one of the whole team."""
        ids = self.same_person(person)
        row = self._store.one(
            f"SELECT * FROM marks WHERE what = ? AND lifted_at IS NULL AND (kind = 'team' AND id = ? OR kind = 'person' AND id IN ({', '.join('?' * len(ids))})) ORDER BY n LIMIT 1",
            what, team, *ids,
        )
        return dict(row) if row else None

    def left_alone(self, person: str | None, team: str | None) -> str | None:
        """Why nobody may write to this person or team, or None. The same address under another name counts too."""
        row = self._store.one(
            f"""
            SELECT asked.kind, asked.name, asked.left_alone_since AS since FROM contacts asked
            LEFT JOIN contacts me ON me.kind = 'person' AND me.id = :person
            WHERE asked.left_alone_since IS NOT NULL AND (
                (asked.kind = 'person' AND (asked.id = :person OR {same_address('asked', 'me')}))
                OR (asked.kind = 'team' AND asked.id IN (:team, me.team))
            ) ORDER BY asked.left_alone_since LIMIT 1
            """,
            {"person": person, "team": team},
        )
        return f"{'the whole team ' if row['kind'] == 'team' else ''}{row['name']} asked to be left alone on {row['since'][:10]}" if row else None
