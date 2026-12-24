"""Three made-up firms with nine people (from the interim world), a run, and its five local doors in one folder."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from gatehouse import registry
from gatehouse.config import REGISTRY_DIR, CoreTiming
from gatehouse.core.proposals import Origin
from gatehouse.core.run import Run
from gatehouse.doors.local import local_doors

MONDAY = "2026-12-28T09:00:00Z"
FAST = CoreTiming(door_gives_up_s=0.25, stop_waits_s=0.4)
TEAMS = {
    "fennel-labs": ("Fennel Labs", {"employees": 14, "country": "SE"}, {"hanna": "Hanna Lindqvist", "tomas": "Tomas Brandl", "priya": "Priya Nair"}),
    "quayside-freight": ("Quayside Freight", {"employees": 38, "country": "GB"}, {"marcus": "Marcus Oyelaran", "ines": "Ines Carvalho", "derek": "Derek Shaw"}),
    "loomtide": ("Loomtide", {"employees": 9}, {"yuki": "Yuki Arakawa", "sofia": "Sofia Rinaldi", "owen": "Owen Pryce"}),
}
TEMPLATES = {1: "first-mail", 2: "follow-up-1", 3: "follow-up-2"}
SLOTS = {1: {"topic": "Open requests", "observation": "You told us about the requests that wait."}, 2: {"why_it_matters": "A wrong answer costs your team a day."}, 3: {}}
OWN_PEOPLE = ("selam", "biniam", "rahel")
AUTHORS = {"mail": "outreach", "ask": "lead"}  # every other kind comes from the conversation agent


def mail(person, step=1, **more):
    return {"kind": "mail", "person": person, "step": step, "template": TEMPLATES[step], "slots": SLOTS[step], **more}


def reply(event, text="Thank you, happy to explain.", **more):
    return {"kind": "reply", "event": event, "text": text, **more}


def call(person, slot="2026-12-30T14:00Z", **more):
    return {"kind": "call", "person": person, "slot": slot, **more}


def pilot(team, number=1, text="Three changes to the claims desk.", **more):
    return {"kind": "pilot", "team": team, "number": number, "text": text, **more}


def discount(team, cents=15000, number=1, reason="They asked for it and sign today.", **more):
    return {"kind": "discount_request", "team": team, "number": number, "amount_cents": cents, "reason": reason, **more}


def pipeline(team, follows, **slots):
    return {"kind": "pipeline", "team": team, "follows": follows, "slots": slots or {"stage": "replied"}}


def ask(person="rahel", text="Which day suits the owner for calls?"):
    return {"kind": "ask", "person": person, "text": text}


class Market:
    def __init__(self, folder: Path, *, mode="key", run_id="week-1", files=None, doors=None, timing=FAST, **options):
        self.folder, self.run_id = Path(folder), run_id
        self.doors = doors or local_doors(self.folder / "outside", mode)
        self.run = Run(
            run_id, files or registry.load(REGISTRY_DIR), self.doors,
            state_dir=self.folder / "state", traces_dir=self.folder / "traces", timing=timing, **options,
        )
        self._events = 0

    async def open(self, now=MONDAY):
        await self.run.start(now)
        for team, (name, fields, people) in TEAMS.items():
            self.run.add_team(team, name, fields)
            for person, full_name in people.items():
                self.run.add_person(person, team, full_name, f"{person}@{team}.example")
        return self

    async def close(self):
        self.run.close()

    # --- what happens ---

    async def write(self, proposal, agent=None):
        return await self.run.perform(proposal, Origin(agent=agent or AUTHORS.get(proposal["kind"], "conversation"), trigger="test"))

    async def event(self, kind, payload, id=None):
        self._events += 1
        now = self.run.clock.now().isoformat()
        return await self.run.handle_event({"event_id": id or f"e-{self._events}", "kind": kind, "virtual_now": now, "payload": payload})

    async def hears(self, person, text="Thank you for your mail.", id=None, mail_id=None):
        """A prospect writes. Gives the event id."""
        id = id or f"in-{self._events + 1}"
        await self.event("mail.received", {"mail_id": mail_id or f"m-{id}", "person": person, "text": text}, id)
        return id

    async def decides(self, approval, decision="yes", by="selam", id=None):
        return await self.event("approval.decided", {"approval_id": approval, "decision": decision, "by": by}, id)

    async def changes(self, id_=None, **payload):
        return await self.event("owner.changed", payload, id_)

    async def later(self, **time):
        self.run.clock.move_to(self.run.clock.now() + timedelta(**time))
        await self.run.work_due()

    # --- what we can see ---

    def sent(self, door="mail", to=None):
        """The texts that the service outside has. Without `to` for mail: those to prospects, not those to the owner's own people."""
        return [m["text"] for m in self.doors[door].taken() if (m["recipient"] == to if to else door != "mail" or m["recipient"] not in OWN_PEOPLE)]

    def everything_sent(self):
        return [m["text"] for door in self.doors.values() for m in door.taken()]

    def action(self, key):
        row = self.run.store.one("SELECT * FROM actions WHERE key = ? ORDER BY id DESC", key)
        return dict(row) if row else None

    def open_items(self):
        """Approval items that wait for a decision, oldest first."""
        return [{**dict(row), "item": json.loads(row["item"])} for row in self.run.store.every("SELECT * FROM approvals WHERE state = 'open' ORDER BY rowid")]

    def notes(self, kind):
        return [row["text"] for row in self.run.store.every("SELECT text FROM owner_notes WHERE kind = ? ORDER BY rowid", kind)]

    def trace(self):
        path = self.folder / "traces" / f"{self.run_id}.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
