"""What we may look at outside. Reading is free: it changes nothing, so it needs no rule and no key.

Our own market and Sim Hours each have their own version of `Reads`. `LocalReads` is the one for tests.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol


class Reads(Protocol):
    """With `agents_name_times = True` a conversation sees the free times from the start. Without it code chooses the time of a call, as in Sim Hours."""

    async def teams(self) -> list[dict]:
        """Id and name of the teams that we may look at."""

    async def team_directory(self, team: str) -> dict:
        """name, fields, people [{id, name, role, address}], notes"""

    async def free_slots(self, days: int = 10) -> list[str]:
        """Start times that are free for a call, ISO, UTC."""

    async def order_status(self, team: str, number: int) -> dict:
        """state, changes_done, note"""

    async def decision(self, approval: str) -> dict | None:
        """{decision: yes|no, by, comment}, or None while it is open."""


@dataclass
class LocalReads:
    now: Callable[[], datetime]
    directory: dict[str, dict] = field(default_factory=dict)  # team id -> what `team_directory` gives
    booked: Callable[[], Iterable[str]] = tuple  # start times that are taken
    orders: dict[tuple[str, int], dict] = field(default_factory=dict)
    decisions: dict[str, dict] = field(default_factory=dict)
    hours: tuple[int, ...] = (9, 10, 11, 13, 14, 15)
    agents_name_times: bool = True

    async def teams(self) -> list[dict]:
        return [{"id": id, "name": team["name"]} for id, team in self.directory.items()]

    async def team_directory(self, team: str) -> dict:
        return self.directory.get(team, {})

    async def free_slots(self, days: int = 10) -> list[str]:
        today, taken = self.now().astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0), {datetime.fromisoformat(at).astimezone(UTC) for at in self.booked()}
        times = [today + timedelta(days=day, hours=hour) for day in range(1, days + 1) for hour in self.hours]
        return [f"{at:%Y-%m-%dT%H:%MZ}" for at in times if at.weekday() < 5 and at not in taken]

    async def order_status(self, team: str, number: int) -> dict:
        return self.orders.get((team, number), {"state": "unknown", "changes_done": 0, "note": ""})

    async def decision(self, approval: str) -> dict | None:
        return self.decisions.get(approval)
