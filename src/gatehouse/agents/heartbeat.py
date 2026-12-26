"""Looks for work that no event brings: answers to open requests, news about orders, new teams, promises and follow-ups that are due.

All of it is code. When nothing is due there is one line in the trace and no question to a model.
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from gatehouse.agents.away import AWAY
from gatehouse.agents.context import Builder
from gatehouse.agents.job import Job
from gatehouse.agents.learning import Learning
from gatehouse.core.clock import parse, stamp
from gatehouse.core.proposals import CODE, FIRST_CAMPAIGN, behind, product_of
from gatehouse.core.store import hash_of

_MOST_LINES = 12  # of one list in a report


class Heartbeat:
    def __init__(self, crew: Any, run: Any):
        self._crew, self._run, self._store, self._office = crew, run, run.store, run._office
        self.learning = Learning(crew, run)

    async def beat(self) -> None:
        """One look at everything. What it finds becomes an event or a job with a fixed id, so looking twice does no harm."""
        if self._run._exit.stopped:
            return
        found = {
            "decisions": await self._decisions(), "news of orders": await self._orders(), "new teams": await self._teams(), "questions to our own people": self._ask_first(),
            "lessons": await self.learning.beat(), "promises": self._promises(), "follow-ups": self._follow_ups(), "reports": await self._reports(), "plan": self._plan(),
        }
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
        teams = await self._crew.files.read("teams", default=())
        for team in teams or ():
            if isinstance(team, dict) and team.get("id") and self._office.contacts.get("team", team["id"]) is None:
                known = await self._crew.files.read("team_directory", team["id"], default={})
                fields = known.get("fields") if isinstance(known.get("fields"), dict) else {}
                self._run.add_team(team["id"], known.get("name") or team.get("name") or team["id"], fields | ({"notes": known["notes"]} if known.get("notes") else {}))
                for person in known.get("people") or ():
                    if self._office.contacts.get("person", person["id"]) is None:
                        self._run.add_person(person["id"], team["id"], person.get("name") or person["id"], person.get("address"), person.get("role"))
                self._research(team["id"])
                found += 1
        if teams:
            self._store.set("teams_read_on", today)
        return found

    def _research(self, team: str) -> None:
        """Every new team is looked at once. That needs no judgement, so no model decides about it."""
        for id, trigger in self._crew.triggers():
            if trigger.get("task") and self._office.live.get("agent", id)["tools"].get("fit", "never") != "never":
                self._crew.add(id, "task", team, team=team, task={"what": "Find out whether our offer can fit this team, and end with `fit`."})

    # --- the lead ---

    def _ask_first(self) -> int:
        """Once per run: questions to the owner's own people about what the brief leaves out."""
        receiver = self._crew.receiver("ask_first")
        if receiver is None:
            return 0
        return self._crew.add(receiver[0], "ask_first", "start", task={"what": "Ask the owner's own people now what we have to know before the first mail. Use one `ask` for each person.", **_skill(receiver)})

    def may_write_first(self) -> bool:
        """First mails wait for the answers of everybody who was asked, or until the hours of the owner entry are over."""
        receiver, hours = self._crew.receiver("ask_first"), self._office.live.owner.get("ask_first_hours", 0)
        began = self._store.get("began_at")
        if receiver is None or began is None or self._office.clock.now() >= parse(began) + timedelta(hours=hours):
            return True
        job = f"job:{receiver[0]}:ask_first:start"
        if self._store.one("SELECT 1 FROM jobs WHERE id = ? AND state = 'done'", job) is None:
            return False
        return self._store.one(
            "SELECT 1 FROM actions asked WHERE kind = 'ask' AND json_extract(origin, '$.trigger') = ? AND state NOT IN ('refused', 'replaced') "
            "AND NOT EXISTS (SELECT 1 FROM events WHERE kind IN ('mail.received', 'chat.message') AND events.person = asked.person AND at >= asked.saved_at AND handled_at IS NOT NULL)", job,
        ) is None

    def _plan(self) -> int:
        """Once a day at most, and not while research is still at work. As long as teams without a first mail are left there is a plan every day, whatever else
        changed. Observed: 20 of 30 teams were left, nothing changed, and there was no plan for three weeks. Without them only when something changed or a plan failed."""
        receiver, today = self._crew.receiver("plan"), stamp(self._office.clock.now())[:10]
        if receiver is None or not self.may_write_first() or self._store.one("SELECT 1 FROM jobs WHERE id = ?", f"job:{receiver[0]}:plan:{today}"):
            return 0
        teams = [row["id"] for row in self._store.every("SELECT id FROM contacts WHERE kind = 'team' ORDER BY id")]
        if not teams or self._store.one("SELECT 1 FROM jobs WHERE kind = 'task' AND state != 'done' AND next_try IS NULL"):
            return 0
        tables = ("SELECT person, stage FROM stages ORDER BY person", "SELECT what, id, lifted_at FROM marks ORDER BY n", "SELECT id FROM memory WHERE key = 'fit' AND replaced_by IS NULL ORDER BY id")
        seen = hash_of([teams, self._store.get("campaign"), *([list(row) for row in self._store.every(sql)] for sql in tables)])
        ends = [row["end"] for row in self._store.every("SELECT json_extract(outcome, '$.end') AS end FROM jobs WHERE kind = 'plan' AND state = 'done' ORDER BY n DESC LIMIT 2")]
        failed = ends[0] if ends and ends[0] != "enough" else None  # nothing came of it, so what it saw is still to be planned
        twice, left = len(ends) == 2 and "enough" not in ends, self._crew.first_mails.left()
        if seen == self._store.get("plan_saw") and not left and (not failed or twice):
            return 0
        self._store.set("plan_saw", seen)
        if not self._crew.files.openings():
            return 0  # there is nobody to choose, so no model is asked
        if left:
            self._office.trace.write("teams left", reason=left)
        what = "Plan this day with one `plan_day`: what you expect, and a task for every team below that fits and that \"can get a first mail\". Only one call counts, so leave none for later. If nobody should get one today, use `nothing_to_do`."
        if again := self._crew.first_mails.passed_over():
            what += f" These teams were left out before: {', '.join(again)}. Whoever is left out once more goes to the owner."
        return self._crew.add(receiver[0], "plan", today, task={"what": what, **({"last_time": failed} if failed else {}), **_skill(receiver)})

    async def stages(self) -> None:
        """Where we are with every person, worked out from what happened. A change becomes one record in the pipeline."""
        store, contacts = self._store, self._office.contacts
        before = {row["person"]: row["stage"] for row in store.every("SELECT person, stage FROM stages")}
        pilots = {behind(store, row): row["key"] for row in store.every("SELECT * FROM actions WHERE kind = 'pilot' AND state = 'done' ORDER BY id")}
        calls = {row["person"]: row["key"] for row in store.every("SELECT person, key FROM actions WHERE kind = 'call' AND state = 'done' AND finished_at IS NULL ORDER BY id")}
        replies = {row["person"]: row["id"] for row in store.every("SELECT person, id FROM events WHERE kind = 'mail.received' ORDER BY n DESC")}
        mails = {row["person"]: row["key"] for row in store.every("SELECT person, key FROM actions WHERE kind IN ('mail', 'reply', 'owed') AND state = 'done' ORDER BY id DESC")}
        for row in store.every("SELECT id, team, left_alone_because FROM contacts WHERE kind = 'person' ORDER BY rowid"):
            person, note = row["id"], ""
            handed, declined = (contacts.marked(what, person, row["team"]) for what in ("handed", "declined"))
            if contacts.left_alone(person, row["team"]):
                stage, cause = "opted_out", row["left_alone_because"] or (contacts.get("team", row["team"]) or {}).get("left_alone_because")
            elif person in pilots or person in calls:
                stage, cause = ("pilot_ordered", pilots[person]) if person in pilots else ("call_booked", calls[person])
            elif handed or declined:
                mark = handed or declined
                stage, cause, note = "handed_to_owner" if handed else "declined", mark["source"], mark["because"]
            elif person in replies or person in mails:
                stage, cause = ("replied", replies[person]) if person in replies else ("contacted", mails[person])
            else:
                continue
            if before.get(person) == stage:
                continue
            cause = self._known(cause)
            if row["team"] and cause:
                record = {"kind": "pipeline", "team": row["team"], "person": person, "follows": cause, "slots": {"stage": stage, "person": self._office.name(person)}}
                if not note or (await self._run.perform({**record, "slots": {**record["slots"], "note": note}}, CODE)).status in ("rewrite", "refused"):
                    await self._run.perform(record, CODE)  # their own words may hold an amount, and then they stay out
            store.run(  # after the record: a crash in between finds the change again, and the record has a fixed key
                "INSERT INTO stages (person, stage, follows, at) VALUES (?, ?, ?, ?) ON CONFLICT (person) DO UPDATE SET stage = excluded.stage, follows = excluded.follows, at = excluded.at", person, stage, cause or "", stamp(self._office.clock.now()),
            )

    def _known(self, cause: str | None) -> str | None:
        """What a record can follow. An opt-out may have come by another way, and then it follows the last event."""
        if cause and self._store.one("SELECT 1 FROM events WHERE id = ? UNION SELECT 1 FROM actions WHERE key = ? UNION SELECT 1 FROM jobs WHERE id = ?", cause, cause, cause):
            return cause
        last = self._store.one("SELECT id FROM events ORDER BY n DESC LIMIT 1") or self._store.one("SELECT key AS id FROM actions ORDER BY id DESC LIMIT 1")
        return last["id"] if last else None

    async def _reports(self) -> int:
        """Text and numbers by code: once a week, and once when the goal comes into danger."""
        numbers = Builder.numbers(self._crew.files)
        at_risk, week = numbers["gone"] >= 0.25 and numbers["pace"] < numbers["target"], int(numbers["gone"] * numbers["days"] // 7)
        new_risk = at_risk and not self._store.get("goal_at_risk", False)
        weekly = week >= 1 and self._store.one("SELECT 1 FROM actions WHERE key = ?", f"report:week-{week}") is None
        self._store.set("goal_at_risk", at_risk)
        if not weekly and not new_risk:
            return 0
        waiting = self._store.every("SELECT id, item FROM approvals WHERE state = 'open' ORDER BY rowid")
        stages = self._store.every("SELECT stage, count(*) AS n FROM stages GROUP BY stage ORDER BY n DESC")
        learned = [f"We expected {one['expected']:g} {one['what']}, {one['came']:g} came." for one in self.learning.summary()]
        learned += [f"New for the agent '{row['agent']}' since {row['decided_at'][:10]}: {row['instruction']}" for row in self._store.every("SELECT * FROM lessons WHERE state = 'approved' ORDER BY n")]
        lines = [
            f"Report of week {week}" if weekly else "The goal is at risk", "", f"{self._office.live.owner['goal']['text']}: {numbers['calls']} of {numbers['target']} so far. Day {numbers['day']} of {numbers['days']}.",
            f"At this pace we end with {numbers['pace']:g}." + (" The goal is at risk." if at_risk and weekly else ""), *(["", "People: " + ", ".join(f"{row['n']} {row['stage'].replace('_', ' ')}" for row in stages)] if stages else []), *(["", *learned] if learned else []),
            *self._closed(), "", *(["Waits for you:", *(f"- {json.loads(row['item'])['action']} ({row['id']})" for row in waiting)] if waiting else ["Nothing waits for you."]),
        ]
        await self._run.perform({"kind": "report", "about": f"week-{week}" if weekly else f"risk-{stamp(self._office.clock.now())[:10]}", "text": "\n".join(lines)}, CODE)
        return 1

    def _closed(self) -> list[str]:
        """The teams that nobody writes to, and why. The owner can say that it is wrong."""
        names = {row["id"]: row["name"] for row in self._store.every("SELECT id, name FROM contacts WHERE kind = 'team' ORDER BY rowid")}
        lines = [f"- {names[id]}: {why.partition('. ')[2][:180] or why}" for id in names if (why := self._crew.files.closed(id))]
        more = [f"- and {len(lines) - _MOST_LINES} more"] if len(lines) > _MOST_LINES else []
        return ["", "Closed without a mail. Name the team and a product if one of them should get mail all the same:", *lines[:_MOST_LINES], *more] if lines else []

    def _promises(self) -> int:
        """Promises whose day has come. One without a date is due a day after it was made."""
        receiver, now = self._crew.receiver("owed"), self._office.clock.now()
        if receiver is None:
            return 0
        found, busy = 0, {row["person"] for row in self._store.every("SELECT person FROM jobs WHERE kind = 'owed' AND state != 'done'")}
        rows = [(row["due"] and _day(row["due"]) or parse(row["made_at"]) + timedelta(days=1), row) for row in self._store.every("SELECT * FROM commitments WHERE kept_at IS NULL AND person IS NOT NULL ORDER BY made_at")]
        for due, row in sorted(rows, key=lambda one: one[0], reverse=True):  # the last one that is due takes the others along
            if row["action_key"].startswith(f"{AWAY}:") and any(self._office.contacts.marked(mark, row["person"], row["team"]) for mark in ("hold", "declined", "handed")):
                continue  # nobody of ours has said that we write, so whatever keeps us silent wins
            if now >= due and row["person"] not in busy and row["person"] not in self._office.live.own_people and not self._office.contacts.left_alone(row["person"], row["team"]):
                answers = f"promise:{row['n']}:{row['action_key']}"
                if self._crew.add(receiver[0], "owed", answers, person=row["person"], team=row["team"], task={"answers": answers, **_skill(receiver)}):
                    busy.add(row["person"])
                    found += 1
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
