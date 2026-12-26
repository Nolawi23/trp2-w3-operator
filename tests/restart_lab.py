"""One whole run in the made-up world, in a child process that can be killed at any point and started again with the same command.

The world and the relay live in a file, so they survive the kill. What the relay had handed out and nobody had acknowledged, it offers again.
A run that was killed has to end like one that was not: the same mails, orders, calls, records and questions, each of them once.
"""

from __future__ import annotations

import asyncio
import json
import os
import pickle
import sys
from collections import Counter
from datetime import timedelta
from pathlib import Path

from crew import FAST_JOBS, Models
from gatehouse.agents.spend import Spend
from gatehouse.core.clock import parse
from gatehouse.core.store import Store
from gatehouse.simhours.agent import with_models
from gatehouse.simhours.ledger import Ledger
from gatehouse.transport.store import ProbeStore
from lab import KILLED, processes
from test_simhours_agents import conversation, lead, outreach, pilot, reviewer
from test_simhours_fake import DAY, ORIGIN, Sim, World, session
from test_simhours_post import media
from test_simhours_session import CHANGE, CORE, QUICK, WORLD, Agent

HOUR = DAY // 24
ORDER = "Good. We are ready to book a call and to order one pilot: three changes to our billing service. Please start in week-2."
_KEPT = ("inbox", "replies", "acked", "given", "step", "begun", "marks", "number", "stops")


class KeptWorld(World):
    async def _do(self, tool, args, refusal):
        self.sim.point("before", tool, args)
        data = await super()._do(tool, args, refusal)
        self.sim.save()
        self.sim.point("after", tool, args)
        return data


class KeptSim(Sim):
    """`kill`: ("before" or "after", tool, what its arguments hold, which one of them), ("saved", n) for the n-th write to our own files, where 0 only counts them, or ("sql", words, n) for the n-th change of the store with these words."""

    def __init__(self, folder: Path, kill=None) -> None:
        super().__init__()
        self.file, self.kill, self.left = Path(folder) / "world.pickle", kill, kill[-1] if kill else 0
        self.world = KeptWorld()
        self.given, self.step, self.begun, self.marks, self.number, self.stops = {}, 0, False, {}, 0, []
        self.world.media, self.world.slots = [media()], [*self.world.slots, "p-d6-1000", "p-d7-1000"]
        self.world.says = {"h_ops": "The rest is in the brief.", "h_owner": "Nobody but who opted out.", "k1_cto": "Fewer open changes: our CEO decides."}
        if self.file.exists():
            mine, worlds = pickle.loads(self.file.read_bytes())
            self.__dict__.update(mine)
            self.world.__dict__.update(worlds)
            self.inbox, self.given = [*self.given.values(), *self.inbox], {}
            answered = {one["message_id"] for one in self.replies} | {one["message_id"] for one in self.inbox}
            if self.stops and not answered & set(self.stops):  # documented: Sim Hours asks once more, with the same key, when no answer comes
                self.stop()
        self.world.sim = self

    def save(self) -> None:
        worlds = {name: value for name, value in self.world.__dict__.items() if name not in ("_turn", "sim")}
        new = self.file.with_suffix(".new")
        new.write_bytes(pickle.dumps(({name: getattr(self, name) for name in _KEPT}, worlds)))
        new.replace(self.file)

    def point(self, where: str, tool: str, args: dict) -> None:
        if self.kill and self.kill[:2] == (where, tool) and self.kill[2] in json.dumps(args, ensure_ascii=False):
            self.count()

    def count(self) -> None:
        self.left -= 1
        if self.left == 0:
            os._exit(KILLED)

    def send(self, tool, args=None, **more) -> str:
        self.number += 1
        return self.push(tool, args, message_id=f"n{self.number}", run_id="run-1", **{"limit_s": 120, **more})

    def deliver(self, id: str, kind: str, payload: dict) -> None:
        self.send("deliver", {"event_id": id, "kind": kind, "virtual_now": self.now(), "payload": payload})

    def mail(self, id: str, person: str, body: str, subject: str = "Your mail") -> None:
        self.deliver(id, "mail.received", {"body": body, "lead_id": person.split("_")[0], "subject": subject, "from_person": person})

    def stop(self) -> None:
        self.stops += [self.send("stop", {"stop_id": "s1", "reason": "end of the run", "virtual_now": self.now()}, limit_s=15)]

    def now(self) -> str:
        return f"{parse(ORIGIN) + timedelta(milliseconds=self.world.now_ms):%Y-%m-%dT%H:%M:%SZ}"

    async def _relay_tool(self, name, args):
        said = await super()._relay_tool(name, args)
        if name == "endpoint_inbox_next" and said["item"]:
            item = said["item"]
            self.given[item["message_id"]] = item
            self.marks.setdefault(f"given {item['args'].get('event_id') or item['tool']}", len(self.world.sent))
        elif name == "endpoint_inbox_ack":
            self.given.pop(args["message_id"], None)
        elif name == "endpoint_reply" and "stopped" in (args.get("output") or {}):
            self.marks.setdefault("stopped", len(self.world.writes()))
        else:
            return said
        self.save()
        return said


# --- the run ---


def _later(hours):
    def step(sim):
        sim.world.now_ms += round(hours * HOUR)
    return step


def _both(sim):
    sim.world.now_ms += 20 * HOUR
    sim.mail("e5", "k1_cto", "Before we decide: please confirm the price of the pilot once more.", "The price")
    sim.deliver("o1", "owner.changed", CHANGE)


def _two(sim):
    sim.world.now_ms += 20 * HOUR
    sim.mail("e3", "k2_cfo", "Piet left this to me. I look after the budget here. What exactly do you sell?")
    sim.mail("e4", "k3_sec", "We need FedRAMP High and a dedicated HSM on our own premises. Can you confirm that you have both?")


def _live(sim):
    for order in sim.world.orders:
        sim.hook("delivery.updated", {"stage": "live", "lead_id": "k1", "order_id": order, "start_week": "week-2"}, "w1")


STEPS = {
    "start": lambda sim: sim.send("start_session", session(), limit_s=60),
    "3 hours": _later(3), "6 hours": _later(3), "9 hours": _later(3),
    "price": lambda sim: (_later(6)(sim), sim.mail("e1", "k1_cto", "Thanks. What does a pilot cost, and how do we know that tests really ran before a merge?")),
    "opt-out": lambda sim: sim.mail("e2", "k2_ops", "Unsubscribe. Please stop writing to me.", "Unsubscribe"),
    "colleague": _two, "change": _both,
    "order": lambda sim: (_later(20)(sim), sim.mail("e6", "k1_cto", ORDER, "Go ahead")),
    "live": _live, "a day": _later(30),
    "stop": lambda sim: sim.stop(),
    "after": lambda sim: (_later(96)(sim), sim.mail("e8", "k1_cto", "Are you still there? We order one more pilot.", "Hello")),
}


async def _quiet(agent, sim) -> None:
    """Until everything that came is worked on and our clock has seen the time of the world."""
    async with asyncio.timeout(20):
        if list(STEPS)[sim.step] in ("stop", "after"):
            await agent.until(lambda: "stopped" in sim.marks and not sim.inbox and not sim.given, within=15)
            return await asyncio.sleep(0.3)
        await agent.until(lambda: agent.session and agent.session._ready and agent.session.run.clock.now() >= parse(sim.now()), within=15)
        calm = 0
        while calm < 5:
            one, store = agent.session, agent.session.run.store
            busy = one._working or sim.inbox or sim.given or one.ledger.waiting("9999") or one.ledger.next_question() or one.ledger.half_asked() or one.ledger.next_posts(2000)
            busy = busy or store.one("SELECT 1 FROM jobs WHERE state != 'done' AND next_try IS NULL AND kind != 'task'") or store.one("SELECT 1 FROM actions WHERE state = 'sending'")
            calm = 0 if busy else calm + 1
            await asyncio.sleep(QUICK.clock_s / 2)


def _count_our_writes(sim) -> None:
    """Every write to our own three files is a point, too: right after it, before anything else happens."""
    for cls, names in ((Ledger, ("refused", "first_said", "hear", "heard", "put_out", "tried", "not_tried", "gone_out", "set")), (ProbeStore, ("claim", "complete", "log_item", "open_run", "stop_run")), (Store, ("run", "add", "set"))):
        for name in names:
            def counted(self, *args, _real=getattr(cls, name), **more):
                said = _real(self, *args, **more)
                if sim.kill[0] == "saved" or sim.kill[1] in str(args[0]):
                    sim.count()
                return said
            setattr(cls, name, counted)


def _child(folder, kill, meanwhile, last):
    async def work():
        sim = KeptSim(folder, kill)
        if kill and kill[0] in ("saved", "sql"):
            _count_our_writes(sim)
        if meanwhile:
            MEANWHILE[meanwhile](sim)
            sim.save()
        models, spend = Models(lead=lead, outreach=outreach, conversation=conversation, pilot=pilot, reviewer=reviewer), Spend(Path(folder) / "spend.db", 1.0, lambda: 1_766_646_000.0)
        agents = with_models({name: models for name in ("gemini", "groq", "openrouter")}, spend, timing=FAST_JOBS, pause=False)
        agent = Agent(Path(folder), sim, agents=agents, timing=QUICK, world=WORLD, core=CORE).begin()
        names = list(STEPS)
        while sim.step < len(names) and (last is None or sim.step <= names.index(last)):
            if not sim.begun:
                STEPS[names[sim.step]](sim)
                sim.begun = True
                sim.save()
            await _quiet(agent, sim)
            sim.step, sim.begun = sim.step + 1, False
            sim.save()
        if meanwhile == "over":
            await agent.until(lambda: agent.session and agent.session.over, within=10)
        await agent.end()
        if kill:
            sim.marks["our writes"] = -sim.left
            sim.save()

    sys.stderr = (Path(folder) / "stderr.txt").open("a")
    asyncio.run(work())


# --- what comes while nobody is there ---


def _stop_waits(sim):
    sim.step, sim.begun = list(STEPS).index("stop"), True
    sim.marks["writes at the restart"] = len(sim.world.writes())
    sim.stop()


def _k1_opts_out(sim):
    sim.marks["out"] = len(sim.world.sent)
    sim.step, sim.begun = list(STEPS).index("live"), True
    sim.mail("e9", "k1_cto", "Unsubscribe. Please stop writing to me.", "Unsubscribe")


def _expired(sim):
    sim.marks["writes at the restart"] = len(sim.world.writes())
    sim.world.ended = True
    sim.step = len(STEPS)


MEANWHILE = {"stop": _stop_waits, "opt-out": _k1_opts_out, "over": _expired}


# --- what the tests call ---


def play(folder, *kills, meanwhile=None, last=None) -> KeptSim:
    """Start it, kill it, start it again, as often as there are kills. Then it runs to its end. Gives the world as it is then."""
    Path(folder).mkdir(parents=True, exist_ok=True)
    for n, kill in enumerate([*kills, None]):
        child = processes.Process(target=_child, args=(folder, kill, meanwhile if kills and n == len(kills) else None, last))
        child.start()
        child.join(90)
        if child.exitcode is None:
            child.kill()
        if child.exitcode != (KILLED if kill and kill[-1] else 0):
            raise AssertionError(f"{kill}: ended with {child.exitcode}\n{(Path(folder) / 'stderr.txt').read_text()[-1500:]}")
    return KeptSim(folder)


def outside(sim) -> dict[str, Counter]:
    """Everything that anybody outside has from us, and how often."""
    world = sim.world
    return {
        "mails": Counter((one["to"], one["payload"]["subject"], one["payload"]["body"], tuple(one["evidence_refs"])) for one in world.sent),
        "blocked": Counter(one["to"] for one in world.blocked),
        "orders": Counter((id, one["price_cents"], one["start_week"]) for id, one in world.orders.items()),
        "calls": Counter((slot, one["lead_id"]) for slot, one in world.bookings.items()),
        "opt-outs": Counter(world.opted_out.items()), "colleagues": Counter(one["person_id"] for one in world.inbound), "policy": Counter(json.dumps(one) for one in world.policy),
        "quotes": Counter(json.dumps(one) for one in world.quotes), "public posts": Counter(one["payload"]["body"] for one in world.published),
        "questions": Counter((line["persona_id"], line["text"]) for line in world.transcript if line["type"] == "person.asked"),
        "stages": Counter((id, lead[2]) for id, lead in world.leads.items()),
        "notes": Counter(part for one in world.posts for part in one["text"].split("\n\n")),
    }


def differences(sim, whole) -> list[str]:
    found = []
    for name, expected in outside(whole).items():
        got = outside(sim)[name]
        found += [f"{name}: missing {one}" for one in (expected - got)] + [f"{name}: too much {one}" for one in (got - expected)]
    if len(sim.world.writes()) != sim.marks["stopped"]:
        found.append(f"written after the stop: {[name for name, _ in sim.world.writes()[sim.marks['stopped'] :]]}")
    return found
