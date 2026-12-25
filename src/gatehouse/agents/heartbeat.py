"""Looks for work that no event brings: answers to open requests, news about orders, new teams, promises and follow-ups that are due.

All of it is code. When nothing is due there is one line in the trace and no question to a model.
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from gatehouse.agents.job import Job
from gatehouse.core.clock import parse, stamp
from gatehouse.core.proposals import FIRST_CAMPAIGN, product_of
from gatehouse.core.store import hash_of


class Heartbeat:
    def __init__(self, crew: Any, run: Any):
        self._crew, self._run, self._store, self._office = crew, run, run.store, run._office

    async def beat(self) -> None:
        """One look at everything. What it finds becomes an event or a job with a fixed id, so looking twice does no harm."""
        if self._run._exit.stopped:
            return
        found = {"decisions": await self._decisions(), "news of orders": await self._orders(), "new teams": await self._teams(), "promises": self._promises(), "follow-ups": self._follow_ups()}
        due = {name: n for name, n in found.items() if n}
        self._office.trace.write("heartbeat", reason=", ".join(f"{n} {name}" for name, n in due.items()) or "nothing is due")

    async def _decisions(self) -> int:
        """Ask for every request that the owner has not answered. An answer becomes the event that the core knows."""
        found = 0
        asked = self._store.every("SELECT id FROM approvals WHERE state = 'open' AND EXISTS (SELECT 1 FROM actions WHERE kind = 'approval_request' AND state = 'done' AND json_extract(proposal, '$.approval') = approvals.id)")
        for row in asked:
            said = await self._crew.files.read("decision", row["id"])
            if isinstance(said, dict) and said.get("decision") in ("yes", "no"):
                found += 1
                payload = {"approval_id": row["id"], "decision": said["decision"], "by": said.get("by") or self._office.live.owner["owner"]["id"]} | ({"comment": said["comment"]} if said.get("comment") else {})
                await self._event("approval.decided", f"{row['id']}:{said['decision']}", payload)
        return found

    async def _orders(self) -> int:
        """Ask how far every open order is. Only something new becomes an event."""
        found = 0
        for row in self._store.every("SELECT team, json_extract(proposal, '$.number') AS number FROM actions WHERE kind = 'pilot' AND state = 'done' AND finished_at IS NULL"):
            status = await self._crew.files.read("order_status", row["team"], row["number"])
            if not isinstance(status, dict) or status.get("state") in (None, "", "unknown"):
                continue
            news = {"state": status["state"], "changes_done": status.get("changes_done", 0)}
            if self.told_before(row["team"], row["number"], news):
                continue
            found += 1
            await self._event("delivery.updated", f"{row['team']}:{row['number']}:{hash_of(news)[:8]}", {"team": row["team"], "number": row["number"], **news, "note": status.get("note", "")})
        return found

    def told_before(self, team: str, number: int, news: dict) -> bool:
        """Whether an event told us the same already, however it came."""
        last = self._store.one("SELECT payload FROM events WHERE kind = 'delivery.updated' AND json_extract(payload, '$.team') = ? AND json_extract(payload, '$.number') = ? ORDER BY n DESC LIMIT 1", team, number)
        return last is not None and all(json.loads(last["payload"]).get(name) in (value, None) for name, value in news.items())

    async def _event(self, kind: str, about: str, payload: dict) -> None:
        await self._run.found({"event_id": f"found:{kind}:{about}", "kind": kind, "payload": payload})

    async def _teams(self) -> int:
        """Teams that we do not know yet, once per virtual day."""
        today, found = stamp(self._office.clock.now())[:10], 0
        if self._crew.files.reads is None or self._store.get("teams_read_on") == today:
            return 0
        teams = await self._crew.files.read("teams")
        for team in teams or ():
            if isinstance(team, dict) and team.get("id") and self._office.contacts.get("team", team["id"]) is None:
                known = await self._crew.files.read("team_directory", team["id"], default={})
                fields = known.get("fields") if isinstance(known.get("fields"), dict) else {}
                self._run.add_team(team["id"], known.get("name") or team.get("name") or team["id"], fields | ({"notes": known["notes"]} if known.get("notes") else {}))
                for person in known.get("people") or ():
                    if self._office.contacts.get("person", person["id"]) is None:
                        self._run.add_person(person["id"], team["id"], person.get("name") or person["id"], person.get("address"))
                found += 1
        if teams is not None:
            self._store.set("teams_read_on", today)
        return found

    def _promises(self) -> int:
        """Promises whose day has come. One without a date is due a day after it was made."""
        receiver, now = self._crew.receiver("owed"), self._office.clock.now()
        if receiver is None:
            return 0
        found = 0
        for row in self._store.every("SELECT * FROM commitments WHERE kept_at IS NULL AND person IS NOT NULL ORDER BY made_at"):
            due = _day(row["due"]) if row["due"] else None
            if now >= (due or parse(row["made_at"]) + timedelta(days=1)) and row["person"] not in self._office.live.own_people and not self._office.contacts.left_alone(row["person"], row["team"]):
                answers = f"promise:{row['n']}:{row['action_key']}"
                found += self._crew.add(receiver[0], "owed", answers, person=row["person"], team=row["team"], task={"answers": answers, **_skill(receiver)})
        return found

    def _follow_ups(self) -> int:
        """The next mail of a sequence, for everybody whom the rules let us write to now."""
        receiver, campaign, found = self._crew.receiver("follow_up"), self._store.get("campaign", FIRST_CAMPAIGN), 0
        if receiver is None:
            return 0
        rows = self._store.every(
            "SELECT person, team, max(json_extract(proposal, '$.step')) AS step FROM actions WHERE kind = 'mail' AND state = 'done' AND campaign = ? GROUP BY person ORDER BY min(id)", campaign,
        )
        for row in rows:
            about, task = f"{row['person']}:{campaign}:{row['step'] + 1}", {"step": row["step"] + 1, "product": product_of(self._store, self._office.live, row["team"]), **_skill(receiver)}
            if self._store.one("SELECT 1 FROM jobs WHERE id = ?", f"job:{receiver[0]}:follow_up:{about}"):
                continue
            if self._crew.files.dry_run(Job("", receiver[0], "follow_up", person=row["person"], team=row["team"], task=task)) is None:
                found += self._crew.add(receiver[0], "follow_up", about, person=row["person"], team=row["team"], task=task)
        return found


def _skill(receiver: tuple[str, dict]) -> dict:
    return {"skill": receiver[1]["skill"]} if "skill" in receiver[1] else {}


def _day(due: str):
    try:
        return parse(due)
    except ValueError:
        return None
