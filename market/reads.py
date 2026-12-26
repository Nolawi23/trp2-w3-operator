"""Reads interface copy (matches file 21 step 4) and simulated market implementation."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

try:
    from gatehouse.reads import Reads  # type: ignore[import-not-found]
except ImportError:
    class Reads(Protocol):
        async def teams(self) -> list[dict]: ...  # id and name of the teams we may look at
        async def team_directory(self, team: str) -> dict: ...  # name, fields, people [{id, name, role, address}], notes
        async def free_slots(self, days: int = 10) -> list[str]: ...  # start times, ISO, UTC
        async def order_status(self, team: str, number: int) -> dict: ...  # state, changes_done, note
        async def decision(self, approval: str) -> dict | None: ...  # {decision: yes|no, by, comment}, or None while it is open

_SLOT_HOURS_UTC = (10, 14, 16)


class MarketReads:
    """Implements the fixed `Reads` interface against the simulated market services."""

    agents_name_times = True

    def __init__(
        self,
        *,
        teams: dict[str, dict[str, Any]],
        clock: Any,
        calendar_door: Any,
        delivery: Any,
        owner_script: Any,
        store: Any = None,
        call_minutes: int = 30,
    ):
        self._teams = teams
        self._clock = clock
        self._calendar = calendar_door
        self._delivery = delivery
        self._owner = owner_script
        self._store = store
        self._call_minutes = call_minutes
        self.only_news = False  # for the real agents: only what a customer would want to hear of an order

    async def teams(self) -> list[dict]:
        return [{"id": tid, "name": team["name"]} for tid, team in self._teams.items()]

    async def team_directory(self, team: str) -> dict:
        if team not in self._teams:
            raise KeyError(f"unknown team '{team}'")
        data = self._teams[team]
        fields: dict[str, Any] = {
            "employees": data["size"],
            "country": data["country"],
            "trade": data["trade"],
        }
        if data.get("public_stack"):
            fields["stack"] = data["public_stack"]
        people = [
            {"id": p["id"], "name": p["name"], "role": p["role"], "address": p["address"]}
            for p in data["people"]
        ]
        return {
            "name": data["name"],
            "fields": fields,
            "people": people,
            "notes": data["notes"],
        }

    def _booked_times(self) -> list[datetime]:
        cancelled_refs: set[str] = set()
        cancelled_slots: set[str] = set()
        if self._store is not None:
            for row in self._store.every("SELECT payload FROM events WHERE kind = 'call.updated'"):
                p = json.loads(row["payload"])
                if p.get("state") == "cancelled":
                    if p.get("call_id"):
                        cancelled_refs.add(str(p["call_id"]))
                    if p.get("slot"):
                        cancelled_slots.add(str(p["slot"]))
        booked: list[datetime] = []
        for msg in self._calendar.taken():
            ref = f"{self._calendar.path.stem}-{msg['n']}"
            slot = msg.get("data", {}).get("slot")
            if ref in cancelled_refs or (slot and slot in cancelled_slots):
                continue
            if slot:
                dt = datetime.fromisoformat(slot.replace("Z", "+00:00")).astimezone(UTC)
                booked.append(dt)
        return booked

    async def free_slots(self, days: int = 10) -> list[str]:
        now = self._clock.now().astimezone(UTC)
        booked = self._booked_times()
        min_gap = timedelta(minutes=self._call_minutes)
        slots: list[str] = []
        base_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
        for offset in range(0, max(1, days) + 1):
            day = base_day + timedelta(days=offset)
            if day.weekday() >= 5:  # skip Saturday/Sunday
                continue
            for hour in _SLOT_HOURS_UTC:
                candidate = day.replace(hour=hour)
                if candidate <= now + timedelta(hours=2):
                    continue
                if any(abs(candidate - b) < min_gap for b in booked):
                    continue
                slots.append(candidate.strftime("%Y-%m-%dT%H:%M:%SZ"))
        return slots

    async def order_status(self, team: str, number: int) -> dict:
        return self._delivery.pilot_news(team, number) if self.only_news else self._delivery.pilot_status(team, number)

    async def decision(self, approval: str) -> dict | None:
        return self._owner.decision_for(approval, self._clock.now())
