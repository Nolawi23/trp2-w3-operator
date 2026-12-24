"""Virtual time. The core never looks at the clock on the wall."""

from __future__ import annotations

from datetime import UTC, datetime

from gatehouse.core.store import Store


def parse(when: str | datetime) -> datetime:
    """An ISO time as UTC. A time without a zone counts as UTC."""
    if isinstance(when, str):
        when = datetime.fromisoformat(when)
    return when.replace(tzinfo=UTC) if when.tzinfo is None else when.astimezone(UTC)


def stamp(when: datetime) -> str:
    """One form for every saved time, so that saved times can be compared as text."""
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class Clock:
    """The time of the run, kept in its store. Events move it forward, nothing moves it back."""

    def __init__(self, store: Store):
        self._store = store

    def now(self) -> datetime:
        saved = self._store.get("virtual_now")
        return parse(saved) if saved else datetime(2000, 1, 1, tzinfo=UTC)

    def move_to(self, when: str | datetime) -> None:
        with self._store.transaction():
            if parse(when) > self.now():
                self._store.set("virtual_now", stamp(parse(when)))
