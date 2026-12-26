"""One run of the agent. It hears events, keeps what they say, and lets the agents' proposals out through one exit."""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import sqlite3
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any
from weakref import WeakValueDictionary

from gatehouse import registry
from gatehouse.config import CORE, CoreTiming
from gatehouse.core.approvals import OWN_WORDS
from gatehouse.core.clock import Clock, parse, stamp
from gatehouse.core.contacts import Contacts
from gatehouse.core.locks import hold
from gatehouse.core.memory import EDITS, STAYS, Memory
from gatehouse.core.office import Office
from gatehouse.core.optout import asks_to_stop
from gatehouse.core.perform import Exit
from gatehouse.core.proposals import FIRST_CAMPAIGN, Origin, Result, slot_time
from gatehouse.core.store import Store, as_json, hash_of, run_file
from gatehouse.core.trace import Trace

_INNER_ID = {"mail.received": "mail_id", "chat.message": "message_id", "approval.decided": "approval_id", "owner.changed": "change_id", "delivery.updated": "delivery_id", "call.updated": "call_id"}
_OWNER_FACTS = {"away": bool, "approval_mode": bool, "campaign": str, "lift_hold": str}


def _sentences(text: str) -> list[str]:
    return [one.strip() for one in re.split(r"(?<=[.!?])\s+|\n+", text) if one.strip()]


class AlreadyRunning(RuntimeError):
    """Another copy of the agent works on this run."""


@dataclass
class Work:
    """What the agents want after an event. It is all they can do: code decides what becomes of it."""

    origin: Origin  # which agent, from what. It has no default: without it an agent would count as code
    opt_outs: list[dict] = field(default_factory=list)  # {"person": id} or {"team": id}
    memory: list[dict] = field(default_factory=list)  # {"scope", "subject", "key", "value"}
    proposals: list[dict] = field(default_factory=list)


class Run:
    def __init__(
        self, run_id: str, files: registry.Registry, doors: dict[str, Any], *, state_dir: Path, traces_dir: Path,
        think: Callable[[dict, Run], Awaitable[Work]] | None = None, timing: CoreTiming = CORE, sim_hours: bool = False,
        start_lock: bool = True, at: Callable[[str, str], None] = lambda point, key: None, crew: Any = None,
    ):
        """`crew` are the agents. `think` takes their place in tests. `at` is called at the points where a crash hurts most, for the crash tests."""
        self.id, self.think, self._sim_hours, self._at = run_id, think, sim_hours, at
        self._file = run_file(state_dir, run_id)
        self.store = Store(self._file)
        self.clock = Clock(self.store)
        self.live = registry.Live(files, self.store)
        self.contacts = Contacts(self.store, self.clock)
        self.memory = Memory(self.store, self.clock)
        self.trace = Trace(Path(traces_dir) / f"{self._file.stem}.jsonl", run_id, self.clock)
        self._worker = f"{os.getpid()}-{secrets.token_hex(4)}"
        self._alive = hold(self._worker_file(self._worker))  # shows other copies that this one still runs
        self._start_lock, self._only_copy = start_lock, None
        self._events: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._office = Office(run_id, self.store, self.clock, self.live, self.contacts, self.trace)
        self._exit = Exit(self._office, doors, timing, worker=self._worker, is_gone=self._is_gone, at=at)
        self.verdicts, self.try_out = self._exit.verdicts, self._exit.try_out
        self.crew = crew
        if crew:
            crew.join(self)

    async def start(self, now: str | datetime | None = None) -> None:
        """Take the lock of this run, then finish what an earlier start left open."""
        if self._start_lock and self._only_copy is None:
            self._only_copy = hold(self._file.with_suffix(".lock"))
            if self._only_copy is None:
                raise AlreadyRunning(f"another copy of the agent already works on run '{self.id}'")
        if now:
            self.clock.move_to(now)
            self.store.set("began_at", self.store.get("began_at") or stamp(self.clock.now()))
        self.trace.write("start", worker=self._worker, stopped=self._exit.stopped)
        if self.crew:
            await self.crew.start()
        await self._catch_up(starting=True)

    def close(self) -> None:
        if self.crew:
            self.crew.close()
        self.store.close()
        self._worker_file(self._worker).unlink(missing_ok=True)
        for file in (self._alive, self._only_copy):
            if file:
                file.close()

    # --- people ---

    def add_team(self, id: str, name: str, fields: dict | None = None) -> None:
        self.contacts.add_team(id, name, fields)

    def add_person(self, id: str, team: str | None, name: str, address: str | None = None, role: str | None = None) -> None:
        """Somebody we may write to. The owner's own people are no prospects."""
        if id not in self.live.own_people:
            self.contacts.add_person(id, team, name, address, role)

    def leave_alone(self, *, person: str | None = None, team: str | None = None, because: str) -> None:
        if person in self.live.own_people:
            self._exit.item(because, f"{self._office.name(person)} asked to be left alone ('{because}'). The rule about that is for prospects, so nothing changed here. Please settle it with them.")
            person = None
        if person or team:
            self.contacts.leave_alone(person=person, team=team, because=because)
            self.trace.write("left alone", person=person, team=team, trigger=because)

    # --- actions ---

    async def perform(self, proposal: dict, origin: Origin) -> Result:
        return await self._exit.perform(proposal, origin)

    def second_check(self, ask: Callable[..., Awaitable[bool]]) -> None:
        """From now on no agent's own words leave without a verdict. `ask` gets one, or gives False when nobody can read them now."""
        self._exit.second_check = ask

    async def work_due(self, *, starting: bool = False) -> None:
        """What is due now: first the events that we could not work on, then the actions that wait, then the jobs of the agents and what comes out of them."""
        until = self.crew.deadline(starting=starting) if self.crew else None
        for row in self.store.every("SELECT id FROM events WHERE handled_at IS NULL ORDER BY n"):
            if self._is_due(row["id"]):
                with suppress(Exception):  # it has its next try, and the others must go on
                    await self._work_on(row["id"], again=True)
        await self._exit.work_due()
        if self.crew:
            await self.crew.go_on(until)

    async def stop(self, reason: str) -> int:
        """The kill switch. Gives the number of actions that are saved but not finished."""
        return await self._exit.stop(reason)

    async def resume(self, by: str) -> bool:
        """Only the owner lifts a stop, and only in our own market: a stopped Sim Hours run stays stopped."""
        lifted = not self._sim_hours and by == self.live.owner["owner"]["id"]
        self.trace.write("resume", by=by, lifted=lifted)
        if lifted:
            self.store.run("DELETE FROM control WHERE key = 'stopped'")
            await self._catch_up()
        return lifted

    # --- events ---

    async def handle_event(self, event: dict) -> dict:
        """Save an event before any work, work on it once, and give the same answer every time it comes."""
        with self.store.transaction():
            new = self._hear(event)
        if new:
            self._at("event_saved", event["event_id"])
        try:
            worked = await self._work_on(event["event_id"])
        except Exception:
            await self.work_due()  # the rest goes on, and the owner hears of it
            raise
        if worked:
            await self.work_due()
        self._answer(event["event_id"], "accepted")  # if there is no answer yet: its job goes on with the next event
        return json.loads(self.store.one("SELECT answer FROM events WHERE id = ?", event["event_id"])["answer"])

    async def found(self, event: dict) -> None:
        """An event that we found ourselves, when we asked for it. The caller goes on with what is due."""
        with self.store.transaction():
            self._hear(event)
        with suppress(Exception):  # it has its next try, and the owner has an item about it
            await self._work_on(event["event_id"])

    def event_done(self, id: str) -> None:
        """Everything that came out of this event is carried out."""
        with self.store.transaction():
            self._answer(id, "handled")
            self.store.run("UPDATE events SET handled_at = coalesce(handled_at, ?) WHERE id = ?", stamp(self.clock.now()), id)
            self.memory.empty_events(id)
        self.trace.write("event handled", trigger=id)

    def _answer(self, id: str, status: str) -> None:
        """The first answer to an event stays."""
        self.store.run("UPDATE events SET answer = coalesce(answer, ?) WHERE id = ?", as_json({"event_id": id, "status": status}), id)

    def _hear(self, event: dict) -> bool:
        """Save the event with everything that code can read from it itself. After this no crash can lose it."""
        id, kind, payload = event["event_id"], event["kind"], event.get("payload") or {}
        if self.store.one("SELECT 1 FROM events WHERE id = ?", id):
            return False
        if not isinstance(payload, dict):
            payload = {"payload": payload}
        if isinstance(event.get("virtual_now"), str):
            with suppress(ValueError):  # a time that we cannot read moves nothing
                self.clock.move_to(event["virtual_now"])
        inner, content = payload.get(_INNER_ID.get(kind)), hash_of(payload)
        inner = str(inner) if inner and isinstance(inner, (str, int)) else None
        same = self.store.one("SELECT coalesce(same_as, id) AS id FROM events WHERE kind = ? AND inner_id = ? AND content = ? ORDER BY n LIMIT 1", kind, inner, content)
        person, team = self._writer(payload) if kind == "mail.received" else (None, None)
        if kind == "chat.message" and payload.get("person") in self.live.own_people:
            person = payload["person"]
        self.store.add(
            "events", id=id, kind=kind, inner_id=inner, content=content, payload=as_json(payload), person=person, team=team,
            campaign=self.store.get("campaign", FIRST_CAMPAIGN), at=stamp(self.clock.now()), same_as=same["id"] if same else None,
        )
        self.trace.write("event", trigger=id, kind=kind, same_as=same["id"] if same else None)
        try:
            with self.store.transaction():
                problem = self._read(kind, payload, id, person, repeated=same is not None)
        except Exception as fault:  # what the world sends may look different from what we expect
            problem = f"The event '{id}' ({kind}) has values that we cannot read, so nothing changed: {type(fault).__name__}: {fault}"
        if problem:
            self._exit.item(id, problem)
        return True

    def _read(self, kind: str, payload: dict, id: str, person: str | None, *, repeated: bool) -> str | None:
        """What code can take from an event without any agent. Gives a line for the owner if something is wrong with it."""
        if kind == "mail.received" and payload and not person:
            return f"A mail came in ('{id}'), and we cannot tell who wrote it."
        if kind == "mail.received" and person and not repeated and person not in self.live.own_people:
            self._opted_out(payload, id, person)
        if kind == "approval.decided":
            problem = self._exit.decide(payload, id, repeated=repeated)
            if not problem:
                self._learn(payload, id)
            self.trace.write("decision", trigger=id, approval=payload.get("approval_id"), decision=payload.get("decision"), by=payload.get("by"), reason=problem)
            return problem
        if kind == "owner.changed" and not repeated:
            what = str(payload.get("fact") or f"{payload.get('entry')} '{payload.get('id')}'")
            problem = self._owner_changed(what, payload, id)
            self.trace.write("owner change", trigger=id, what=what, reason=problem)
            return problem
        if kind == "delivery.updated" and payload.get("state") == "finished":
            self.store.run(
                "UPDATE actions SET finished_at = ? WHERE kind = 'pilot' AND state IN ('done', 'unknown') AND finished_at IS NULL AND team = ? AND json_extract(proposal, '$.number') = ?",
                stamp(self.clock.now()), payload.get("team"), payload.get("number"),
            )
        if kind == "call.updated" and payload.get("state") == "cancelled" and not repeated:
            return self._call_cancelled(payload, id)
        return None

    def _learn(self, payload: dict, event: str) -> None:
        """What the owner refused with a comment or changed, for the next texts. Only messages, short and without names: other teams' mails are written with it."""
        row = self.store.one("SELECT * FROM approvals WHERE event = ?", event)
        comment, words = (value.strip() if isinstance(value := payload.get(name), str) else "" for name in ("comment", "text"))
        if row is None or row["kind"] not in OWN_WORDS or not (comment or words):
            return
        action = self.store.one("SELECT person, team FROM actions WHERE key = ? ORDER BY id DESC LIMIT 1", row["action_key"])
        before = json.loads(row["item"])["text"]
        changed = bool(words) and words != before.strip()
        if row["state"] == "yes" and not changed:
            return  # praise teaches nothing, and it would push the changes out
        out, put_in = (" ".join(part for part in _sentences(one) if part not in _sentences(other))[:300] for one, other in ((before, words), (words, before)))
        did = " and ".join(f"{what}: \"{part}\"" for what, part in (("took out", out), ("put in", put_in)) if part) if changed else f"said {row['state']}"
        lesson = f"We wrote: \"{before[:200]}\" The owner {did or 'changed the order of it'}" + (f" and added: \"{comment[:500]}\"" if comment else "")
        person, team = (self._office.name(action["person"]), self.contacts.name("team", action["team"])) if action else ("", "")
        for name, sign in ((person, "(name)"), (team, "(team)"), (person.split(" ")[0], "(name)"), (person.split(" ")[-1], "(name)")):
            lesson = lesson.replace(name, sign) if name else lesson
        self.memory.remember(*EDITS, f"edit {row['id']}", " ".join(lesson.split()), source=event)

    def forget_person(self, person: str, because: str) -> None:
        """Delete what we know about somebody, in one step: facts, mails, our texts to them, and what we noted about them.

        The name, the address and the opt-out stay, because we must still know not to write. Keys and times stay too, so nothing goes out twice.
        """
        gone, name = "[deleted]", self._office.name(person)
        ids = self.contacts.same_person(person) or [person]
        these = f"({', '.join('?' * len(ids))})"
        with self.store.transaction():
            self.leave_alone(person=person, because=because)
            mails = self.store.every(f"SELECT id, payload FROM events WHERE kind = 'mail.received' AND person IN {these}", *ids)
            jobs = self.store.every(f"SELECT id, event, state FROM jobs WHERE person IN {these}", *ids)
            actions = self.store.every(f"SELECT * FROM actions WHERE person IN {these} AND state != 'sending'", *ids)
            facts = [row["id"] for row in self.store.every("SELECT id, source, subject FROM memory WHERE scope != 'business' AND forgotten_at IS NULL") if row["subject"] in ids or row["source"] in {mail["id"] for mail in mails}]
            abouts = [*(row["id"] for row in mails), *(row["id"] for row in jobs), *(row["key"] for row in actions)]
            for action in actions:
                kept = {field: value for field, value in json.loads(action["proposal"]).items() if field not in ("text", "slots", "promises", "reason")}
                state = "refused" if action["state"] in ("saved", "waiting", "approved") else action["state"]
                self.store.run("UPDATE actions SET text = ?, owner_text = NULL, proposal = ?, state = ?, reason = NULL WHERE id = ?", gone, as_json(kept), state, action["id"])
                self.store.run("DELETE FROM handed WHERE key = ?", action["key"])
                self._exit.approvals.void(action["key"])
                for asked in self.store.every("SELECT id FROM approvals WHERE action_key IN (?, 'arrived:' || ?)", action["key"], action["key"]):
                    abouts.append(asked["id"])
                    self.store.run("UPDATE approvals SET item = json_set(item, '$.text', ?), state = CASE state WHEN 'open' THEN 'void' ELSE state END WHERE id = ?", gone, asked["id"])
                    self.store.run("UPDATE actions SET text = ?, proposal = json_set(proposal, '$.text', ?) WHERE kind = 'approval_request' AND json_extract(proposal, '$.approval') = ?", gone, gone, asked["id"])
                    facts += [row["id"] for row in self.store.every("SELECT id FROM memory WHERE key = ? AND forgotten_at IS NULL", f"edit {asked['id']}")]
            for about in abouts:
                for note in self.store.every("SELECT id, text FROM owner_notes WHERE about = ?", about):
                    self.store.run("UPDATE owner_notes SET text = ? WHERE id = ?", gone, note["id"])
                    self.store.run("UPDATE actions SET text = ?, proposal = json_set(proposal, '$.text', ?) WHERE kind = 'ask' AND text = ? AND state = 'done'", gone, gone, note["text"])
            for mail in mails:
                self.store.run("UPDATE events SET payload = ? WHERE id = ?", as_json({field: value for field, value in json.loads(mail["payload"]).items() if field in STAYS}), mail["id"])
            for sql in (
                "DELETE FROM summaries WHERE person IN {}", "UPDATE commitments SET text = '[deleted]', kept_at = coalesce(kept_at, 'never') WHERE person IN {}", "UPDATE contacts SET fields = '{{}}' WHERE kind = 'person' AND id IN {}",
                "UPDATE marks SET because = '[deleted]' WHERE kind = 'person' AND id IN {}", "UPDATE jobs SET state = 'done', task = '{{}}', result = NULL WHERE person IN {}",
            ):
                self.store.run(sql.format(these), *ids)
            self.store.run("DELETE FROM verdicts WHERE problems != '[]'")  # they quote our texts. Without a verdict a text is only read once more
            for job in jobs:
                if job["state"] != "done" and job["event"]:
                    self.event_done(job["event"])
            self.memory.forget(*facts)
            self._exit.item(f"forget {person}", f"{name} asked us to delete what we know about them. It is deleted. We keep the name and the address, only so that we never write there again. What went out before is still with the services.")
        self.store.empty_log()
        self.trace.write("forgotten", trigger=because)

    def _opted_out(self, payload: dict, event: str, person: str) -> None:
        """A clear phrase counts at once, also when no model answers. An agent still reads the mail: it may be about the whole team."""
        subject, text = (value if isinstance(value := payload.get(name), str) else "" for name in ("subject", "text"))
        ours = [row["text"] for row in self.store.every("SELECT text FROM actions WHERE person = ? AND kind IN ('mail', 'reply', 'owed') AND text IS NOT NULL AND state IN ('sending', 'done', 'unknown')", person)]
        for _, rule in sorted(self.live.all("rule").items()):
            if rule.get("type") == "never_contact" and (sentence := asks_to_stop(subject, text, rule.get("values", {}), ours)):
                self.leave_alone(person=person, because=event)
                self._exit.item(event, f"{self._office.name(person)} asked us to stop: \"{sentence}\" We do not write to them any more.")
                return

    def _call_cancelled(self, payload: dict, event: str) -> str | None:
        """Its time and its team are free again. Gives a line for the owner if we do not find the call."""
        named = {name: payload[name] for name in ("person", "team") if payload.get(name)}
        at = slot_time(payload["slot"]) if payload.get("slot") else None
        calls = self.store.every("SELECT *, json_extract(proposal, '$.slot') AS slot FROM actions WHERE kind = 'call' AND state NOT IN ('refused', 'replaced')")
        found = [call for call in calls if call["ref"] and call["ref"] == payload.get("call_id")] or [
            call for call in calls if (named or at) and all(call[name] == value for name, value in named.items())
            and (slot_time(call["slot"]) == at if at else slot_time(call["slot"]) > self.clock.now())
        ]
        for call in found:
            self.store.run("UPDATE actions SET finished_at = coalesce(finished_at, ?) WHERE id = ?", stamp(self.clock.now()), call["id"])
            self.trace.write("call cancelled", trigger=event, action=call["key"])
        return None if found else f"A call was cancelled ('{event}'), and we do not find it in what we sent. Nothing changed."

    def _writer(self, payload: dict) -> tuple[str | None, str | None]:
        """Who wrote. Somebody we do not know yet is added, so that we can answer. The owner's own people never are."""
        id, team, name, address = (value if isinstance(value := payload.get(field), str) and value.strip() else None for field in ("person", "team", "name", "address"))
        if id is None or id in self.live.own_people:
            return id, None
        if known := self.contacts.get("person", id):
            return id, known["team"]
        if team and self.contacts.get("team", team) is None:
            self.contacts.add_team(team, team)
        self.contacts.add_person(id, team, name or id, address)
        return id, team

    def _owner_changed(self, what: str, payload: dict, event: str) -> str | None:
        """A change by the owner counts from now on, and is itself the approval of the new version. Gives what went wrong."""
        owner = self.live.owner["owner"]["id"]
        if payload.get("by", owner) != owner:
            return f"'{payload['by']}' wanted to change {what}. Only the owner can, so nothing changed."
        if fact := payload.get("fact"):
            wanted, value = _OWNER_FACTS.get(fact), payload.get("value")
            if wanted is None or not isinstance(value, wanted) or value == "":
                return f"The change of {what} was not saved: " + (f"'{value}' is no value for it." if wanted else "there is no such fact.")
            if fact == "lift_hold":
                return None if self.contacts.lift("hold", value) else f"'{value}' is not on hold, so nothing changed."
            self.store.set(fact, value)
            return None
        entry, id, changes = payload.get("entry"), payload.get("id"), payload.get("set")
        if entry not in registry.KINDS or not isinstance(changes, dict) or not isinstance(id, (str, int)):
            return "A change came that names no entry that we know, so nothing changed."
        if faults := self.live.change(entry, id, changes, event):
            return f"The change of {what} was not saved: {'; '.join(faults)}"
        if entry == "owner" and "approval_mode" in changes:  # the last word counts, whichever way it came
            self.store.set("approval_mode", changes["approval_mode"])
        return None

    async def _work_on(self, id: str, *, again: bool = False) -> bool:
        """Work on a saved event, once. A repeat waits for the first. Gives whether there was something to do.

        What is due goes out after this, not in here: a mail that is still open holds back its own team.
        `again`: we try it on our own. When the event comes again or the program starts, its waits begin anew.
        """
        lock = self._events.get(id) or self._events.setdefault(id, asyncio.Lock())
        async with lock:
            row = self.store.one("SELECT * FROM events WHERE id = ?", id)
            if row["handled_at"] is not None:
                return False
            if self._exit.stopped:
                self._answer(id, "ignored")
                self.trace.write("event ignored", trigger=id)
                return True
            if row["same_as"] is None:
                try:
                    if await self._think(row):
                        return True  # it is over when its job is carried out
                except Exception as fault:
                    self._failed(row, row["tries"] + 1 if again else 1, f"{type(fault).__name__}: {fault}")
                    fault.args = tuple(self._exit.without_tokens(str(part)) for part in fault.args)  # whoever catches it may send it on
                    raise
            self.event_done(id)
            return True

    def _is_due(self, id: str) -> bool:
        """Whether we may try an open event again now: nobody works on it at this moment, and its wait is over."""
        row, lock = self.store.one("SELECT * FROM events WHERE id = ?", id), self._events.get(id)
        if self.crew and self.crew.is_open(id):
            return False  # its job has its own waits
        return not self._exit.stopped and row["handled_at"] is None and not (lock and lock.locked()) and self._exit.is_due(row)

    def _failed(self, row: sqlite3.Row, tries: int, why: str) -> None:
        """The event stays open and is tried again. The owner hears of the first failure, and once more after the fifth try."""
        id, next_try, why = row["id"], self._exit.next_try(tries), self._exit.without_tokens(why)
        self.store.run("UPDATE events SET tries = ?, next_try = ? WHERE id = ?", tries, next_try, id)
        self.trace.write("event failed", trigger=id, reason=why, tries=tries, next_try=next_try)
        who = self._office.name(row["person"])
        what = f"We could not work on the event '{id}' ({row['kind']}{f' from {who}' if who else ''})"
        silent = f" Until it is read, we do not write to {self.contacts.name('team', row['team']) or who}." if who and row["person"] not in self.live.own_people else ""
        if self._exit.often_enough(tries):
            self._exit.item(id, f"{what} in {tries} tries, the last one on {self.clock.now():%Y-%m-%d %H:%M} UTC: {why}. {self._exit.goes_on}{silent}", once="tries")
        elif row["tries"] == 0:
            self._exit.item(id, f"{what}: {why}. We try it again on our own, first on {parse(next_try):%Y-%m-%d %H:%M} UTC.{silent}")

    async def _think(self, row: sqlite3.Row) -> bool:
        """Give the event to the agents. Gives whether they have a job now that is not over.

        `think` answers at once, and we carry out what it returns: opt-outs first, then memory, then proposals.
        """
        id, payload = row["id"], json.loads(row["payload"])
        asked_here = (self.contacts.get("person", row["person"]) or {}).get("left_alone_because") == id
        if (because := self.contacts.left_alone(row["person"], row["team"])) and not asked_here:
            words = " ".join(str(payload.get("text", "")).split())[:200]
            self._exit.item(id, f"{self.contacts.name('person', row['person'])} wrote again: \"{words}\" But {because}, so we stay silent. An answer has to come from you.")
            return False
        if self.crew:
            return self.crew.route(row)
        if self.think is None:
            return False
        work = await self.think({"event_id": id, "kind": row["kind"], "virtual_now": row["at"], "payload": payload}, self)
        for opt_out in work.opt_outs:  # saved one by one: nothing that goes wrong after it takes an opt-out back
            self.leave_alone(**opt_out, because=id)
        with self.store.transaction():
            for entry in work.memory:
                self.memory.remember(**entry, source=id, source_time=row["at"])
        for proposal in work.proposals:
            await self.perform(proposal, replace(work.origin, trigger=id))
        return False

    async def _catch_up(self, *, starting: bool = False) -> None:
        """First every event that was not finished, then every open action. The fixed keys keep anything from going out twice."""
        if self._exit.stopped:
            return
        for row in self.store.every("SELECT id FROM events WHERE handled_at IS NULL ORDER BY n"):
            with suppress(Exception):  # the owner has an item about it, and the others must go on
                await self._work_on(row["id"])
        await self.work_due(starting=starting)

    # --- other copies of this program ---

    def _worker_file(self, worker: str) -> Path:
        return self._file.with_name(f"{self._file.stem}.{worker}.worker")

    def _is_gone(self, worker: str) -> bool:
        """Whether the copy that took an action has ended. The system frees its lock when it dies, and only then."""
        path = self._worker_file(worker)
        held = hold(path)
        if held is None:
            return False
        path.unlink(missing_ok=True)
        held.close()
        return True
