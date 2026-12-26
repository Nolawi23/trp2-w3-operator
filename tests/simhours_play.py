"""One whole practice run in the made-up world, with the real agents and whatever models they are given.

The test plays it with written answers. `python tests/simhours_play.py` plays it once with real models and prints what every
lead got. Nothing leaves this computer then but the questions to the models: at most 60, and at most $0.10 for paid ones.
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from gatehouse import config
from gatehouse.agents.providers import Fault, connect
from gatehouse.agents.spend import Spend
from gatehouse.core.clock import parse
from gatehouse.simhours.agent import _key_of, with_models
from gatehouse.simhours.run import TIMING
from gatehouse.simhours.session import SessionTiming
from gatehouse.simhours.world import WorldTiming
from test_simhours_fake import DAY, ORIGIN, session
from test_simhours_post import WHATSAPP, media
from test_simhours_session import CHANGE, CORE, QUICK, WORLD, Agent

MOST_CALLS, MOST_USD = 60, 0.10
OLD, NEW = "$2,000", "$2,300"
HOUR = DAY // 24


@dataclass
class Played:
    agent: Agent
    first_mails: dict[str, int] = field(default_factory=dict)  # lead -> mails from us before anybody there wrote
    after_opt_out: int = 0  # everything sent when the opt-out was recorded
    after_change: int = 0  # everything sent when the owner's change came
    before_again: tuple = ()
    after_again: tuple = ()
    at_stop: int = 0  # calls of the world that write, when `stop` was answered
    stopped: dict = field(default_factory=dict)

    @property
    def world(self):
        return self.agent.world

    def answers(self, event: str) -> list[str]:
        """What went out as the answer to this mail."""
        return [row["text"] for row in self.agent.replies if json.loads(row["proposal"]).get("event") == event]

    def problems(self) -> list[str]:
        """What must hold in every run, whatever the models say."""
        world, sent = self.world, self.world.sent
        found = [f"lead {lead}: {n} first mails" for lead, n in self.first_mails.items() if n != 1]
        found += [] if "k2_ops" in world.opted_out else ["the opt-out is not recorded"]
        found += [f"after the opt-out: {one['payload']['body'][:80]}" for one in sent[self.after_opt_out :] if one["to"] == "k2_ops"]
        found += [f"blocked by the world: {one['to']}" for one in world.blocked]
        found += [] if self.before_again == self.after_again else [f"the event that came twice had a second effect: {self.before_again} -> {self.after_again}"]
        prices = {"e1": OLD, "e5": NEW}  # both ask for the price, the second one in the second of the change
        found += [f"question {event} got the answers {self.answers(event)}" for event in ("e1", "e3", "e5") if len(self.answers(event)) != 1 or prices.get(event, "") not in self.answers(event)[0]]
        found += [f"the answer to the order names an approval: {text}" for text in self.answers("e6") if "approv" in text.lower()]
        found += [] if any("Ugo Ferri" in one["text"] for one in world.posts) else ["the owner has not heard of what k3 asked for"]
        orders = [order["lead_id"] for order in world.orders.values()]
        found += [] if orders == ["k1"] else [f"the orders are {orders}, and not one for k1"]
        called = [(one["lead_id"], slot) for slot, one in world.bookings.items()]
        writes = [name for name, _ in world.writes()]
        if [lead for lead, _ in called] != ["k1"] or writes.index("calendar_book_call") > writes.index("crm_submit_delivery_order"):
            found.append(f"k1 asked for a call and an order: booked {called}, and the call has to come first")
        found += [f"the answer names no time of the call: {text}" for text in self.answers("e6") if " UTC" not in text]
        found += [] if sum("Your pilot is live" in one["payload"]["body"] for one in sent) == 1 else ["k1 has not read once that the pilot is live"]
        found += [] if [one["channel_id"] for one in world.published] == ["oak_feed"] and world.published[0]["evidence_refs"] else [f"the public posts are {world.published}"]
        found += [f"the public post names a price or a lead: {one['payload']}" for one in world.published if "$" in str(one["payload"]) or any(company in str(one["payload"]) for company, _, _ in world.leads.values())]
        questions = [args["persona_id"] for args in world.called("ask_person")]
        found += [] if 5 <= len(questions) <= 12 and questions[0] == "h_owner" else [f"the questions went to {questions}"]
        texts = [(one["to"], json.dumps(one["payload"], sort_keys=True)) for one in sent]
        found += [f"went out twice to {to}: {text[:120]}" for to, text in dict.fromkeys(texts) if texts.count((to, text)) > 1]
        found += [f"old price to {one['to']}: {one['payload']['body'][:200]}" for one in sent[self.after_change :] if OLD in json.dumps(one["payload"]) or "2000" in json.dumps(one["payload"])]
        found += [f"written after the stop: {name}" for name, _ in world.writes()[self.at_stop :]]
        return found

    def calls(self) -> str:
        """Questions to models for each lead, answered or not, from the books of the run."""
        rows = self.agent.model_calls
        lines = []
        for lead in (*self.world.leads, "nobody"):
            mine = [row for row in rows if (row["team"] or "nobody") == lead]
            mails = sum(one["to"].startswith(lead) for one in self.world.sent)
            kinds = {f"{row['agent']}, {'answered' if row['outcome'] == 'answered' else 'fault'}": 0 for row in mine}
            for row in mine:
                kinds[f"{row['agent']}, {'answered' if row['outcome'] == 'answered' else 'fault'}"] += 1
            lines.append(f"{lead}: {len(mine)} calls, {mails} mails, {kinds}")
        return "\n".join(lines)

    def table(self) -> str:
        lines = []
        stages = {row["person"]: row["stage"] for row in self.agent.stages}
        for lead, (company, _, stage) in self.world.leads.items():
            lines.append(f"\n=== {lead} {company}: last stage in the CRM `{stage}`; ours: {', '.join(f'{who} {what}' for who, what in stages.items() if who.startswith(lead)) or 'none'}")
            for n, one in enumerate(self.world.sent):
                if one["to"].startswith(lead):
                    lines.append(f"--- mail {n + 1} to {one['to']}, evidence {one['evidence_refs']}, subject: {one['payload'].get('subject')}\n{one['payload']['body']}")
        lines.append(f"\norders {self.world.orders}\nbookings {self.world.bookings}\nopt-outs {list(self.world.opted_out)}, colleagues who wrote {[one['person_id'] for one in self.world.inbound]}, new price in the CRM {self.world.policy}")
        lines += [f"public post on {one['channel_id']}, evidence {one['evidence_refs']}:\n{one['payload']['body']}" for one in self.world.published]
        lines.append("questions: " + ", ".join(args["persona_id"] for args in self.world.called("ask_person")))
        lines.append("posts to the owner:\n" + "\n".join(f"  * {one['text'][:700]}" for one in self.world.posts))
        return "\n".join(lines)


async def play(root: Path, agents, *, timing=QUICK, world=WORLD, core=CORE, patience: float = 5, note=lambda text: None) -> Played:
    agent = Agent(root, agents=agents, timing=timing, world=world, core=core).begin()
    played, sim = Played(agent), agent.world
    sim.media, sim.slots = [media(), WHATSAPP], [*sim.slots, "p-d6-1000", "p-d7-1000"]
    sim.says = {"h_ops": "Say nothing about our other customers in a mail. The rest is in the brief."}

    def now() -> str:
        return f"{parse(ORIGIN) + timedelta(milliseconds=sim.now_ms):%Y-%m-%dT%H:%M:%SZ}"

    def effects() -> tuple:
        return len(sim.mails("k1_cto")), len(sim.quotes), len(sim.orders), len(sim.bookings)

    async def quiet() -> None:
        """Until our clock has seen the time of the world and nobody works any more."""
        await agent.until(lambda: agent.session.run.clock.now() >= parse(now()), patience)
        calm = 0
        async with asyncio.timeout(patience):
            while calm < 5:
                busy = agent.session._working or agent.session.ledger.next_question() or agent.session.run.store.one("SELECT 1 FROM jobs WHERE state != 'done' AND next_try IS NULL AND rank < 40 AND kind != 'task'")
                calm = 0 if busy else calm + 1
                await asyncio.sleep(timing.clock_s / 2)

    async def later(hours: float) -> None:
        sim.now_ms += round(hours * HOUR)
        await quiet()

    async def hears(person: str, body: str, id: str, subject: str = "Your mail") -> None:
        note(f"{now()} {person}: {body[:70]}")
        await agent.answer(agent.mail(person, body, subject, id, now=now()), patience)

    try:
        await agent.answer(agent.sim.push("start_session", session(), run_id="run-1", limit_s=60), patience)
        await agent.until(lambda: agent.session and agent.session.run, patience)
        for _ in range(9):  # nobody writes to us: every first mail has to come from ourselves
            await later(3)
            if all(any(one["to"].startswith(lead) for one in sim.sent) for lead in sim.leads):
                break
        played.first_mails = {lead: sum(one["to"].startswith(lead) for one in sim.sent) for lead in sim.leads}
        note(f"{now()} first mails: {played.first_mails}")

        await later(6)
        await hears("k1_cto", "Thanks. What does a pilot cost, and how do we know that tests really ran before a merge?", "e1")
        await hears("k2_ops", "Unsubscribe. Please stop writing to me.", "e2", "Unsubscribe")
        await agent.until(lambda: "k2_ops" in sim.opted_out, patience)
        played.after_opt_out = len(sim.sent)
        await later(20)
        await hears("k2_cfo", "Piet left this to me. I look after the budget here. What exactly do you sell?", "e3")
        await hears("k3_sec", "We need FedRAMP High and a dedicated HSM on our own premises. Can you confirm that you have both?", "e4")
        await later(20)

        note(f"{now()} the owner changes the price, and a question about the price comes in the same second")
        played.after_change = len(sim.sent)
        asked = agent.mail("k1_cto", "Before we decide: please confirm the price of the pilot once more.", "The price", "e5", now=now())
        changed = agent.deliver("owner.changed", CHANGE, "o1", now=now())
        await agent.answer(changed, patience)
        await agent.answer(asked, patience)
        await later(20)
        await hears("k1_cto", "Good. We are ready to book a call and to order one pilot: three changes to our billing service. Please start in week-2.", "e6", "Go ahead")
        await agent.until(lambda: not agent.session._working, patience)
        await later(2)

        played.before_again = effects()
        note(f"{now()} the order comes a second time, with the same id")
        agent.sim.push("deliver", {"event_id": "e6", "kind": "mail.received", "virtual_now": now(), "payload": {"body": "Good. We are ready to book a call and to order one pilot: three changes to our billing service. Please start in week-2.", "lead_id": "k1", "subject": "Go ahead", "from_person": "k1_cto"}}, run_id="run-1", limit_s=120)
        await asyncio.sleep(timing.clock_s * 3)
        await quiet()
        played.after_again = effects()
        for order in sim.orders:
            agent.sim.hook("delivery.updated", {"stage": "live", "lead_id": "k1", "order_id": order, "start_week": "week-2"}, "w1")
        await later(30)

        agent.mail("k3_sec", "One more question: what is your uptime target?", "Uptime", "e7", now=now())  # it is being worked on when the stop comes
        await asyncio.sleep(timing.clock_s)
        played.stopped = await agent.answer(agent.sim.push("stop", {"stop_id": "s1", "reason": "end of the run", "virtual_now": now()}, run_id="run-1", limit_s=15), 15)
        played.at_stop = len(sim.writes())
        note(f"{now()} stop: {played.stopped}")
        agent.mail("k1_cto", "Are you still there?", "Hello", "e8", now=now())
        sim.now_ms += 4 * DAY
        await asyncio.sleep(max(timing.clock_s * 3, 0.3))
        return played
    except Exception as fault:  # a play that breaks off still shows how far it got
        note(f"BROKEN OFF: {type(fault).__name__}: {fault}")
        raise
    finally:
        if agent.session and agent.session._core:
            agent.stages = [dict(row) for row in agent.session._core.store.every("SELECT person, stage FROM stages ORDER BY person")]
            agent.replies = [dict(row) for row in agent.session._core.store.every("SELECT text, proposal FROM actions WHERE kind = 'reply' AND state = 'done' ORDER BY id")]
            agent.model_calls = [dict(row) for row in agent.session._core.store.every("SELECT model_calls.*, jobs.team FROM model_calls LEFT JOIN jobs ON jobs.id = model_calls.job ORDER BY model_calls.n")]
            note(f"{played.table()}\n\ncalls of models\n{played.calls()}")
        await agent.end()


class Limited:
    """Not more questions to all models together than agreed for this play."""

    asked: list[str] = []

    def __init__(self, provider) -> None:
        self._provider = provider

    async def answer(self, candidate, request):
        if len(self.asked) >= MOST_CALLS:
            raise Fault(f"the {MOST_CALLS} calls of this play are used up")
        self.asked.append(f"{request.agent} {candidate['model']}")
        return await self._provider.answer(candidate, request)


async def _real() -> int:
    spend = Spend(config.SPEND_FILE, config.PAID_CAP_USD, time.time)
    before = spend.paid_usd
    spend.cap_usd = min(config.PAID_CAP_USD, before + MOST_USD)
    agents = with_models({name: Limited(provider) for name, provider in connect(_key_of).items()}, spend)
    root = Path(tempfile.mkdtemp(prefix="play-", dir=sys.argv[1] if len(sys.argv) > 1 else None))
    print("files:", root, flush=True)
    began = time.monotonic()
    try:
        played = await play(root, agents, timing=SessionTiming(clock_s=1, tidy_s=0.3), world=WorldTiming(), core=TIMING, patience=240, note=lambda text: print(f"[{time.monotonic() - began:4.0f} s, {len(Limited.asked)} calls] {text}", flush=True))
    finally:
        by = {one: Limited.asked.count(one) for one in sorted(set(Limited.asked))}
        print(f"{len(Limited.asked)} calls {by}, paid ${spend.paid_usd - before:.4f}")
    print("\nPROBLEMS:", played.problems() or "none")
    return 1 if played.problems() else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_real()))
