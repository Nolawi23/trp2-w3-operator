"""Kills a run in the middle of a job, in a child process, and counts what a model was asked over all processes."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from crew import Models, Office, use
from lab import KILLED, _killer, together
from market import MONDAY, SLOTS, mail, reply

THURSDAY = "2026-12-31T10:00:00Z"
PROMISE = {"text": "Send an example", "due": "2027-01-20"}
SAYS = {
    "conversation": lambda request: [use("owed", text="Hello {{person.name}}, here is the example. {{business}}", claims=[])] if "is due" in request.messages[0]["text"] else [use("reply", text="Hello {{person.name}}, one change costs {{price.per_change}}. {{business}}", claims=[], promises=[PROMISE])]
    + ([use("pilot", text="Three changes to the inbox.", quote="want the pilot")] if "want the pilot" in request.messages[0]["text"] else []),
    "outreach": [use("mail", slots=SLOTS[2])],
    "pilot": [use("owed", text="Hello {{person.name}}, it is ordered. {{business}}", claims=[])],
}


class Logged(Models):
    """Writes down every question in a file that survives the kill."""

    def __init__(self, path):
        super().__init__(**SAYS)
        self.path = Path(path)

    async def answer(self, candidate, request):
        with self.path.open("a") as file:
            file.write(json.dumps([request.agent, request.job]) + "\n")
        return await super().answer(candidate, request)


async def a_reply(market):
    await market.hears("hanna", "What does it cost?", id="in-1", mail_id="m-1")


async def a_follow_up(market):
    await market.later(minutes=1)


async def a_pilot(market):
    await market.hears("hanna", "Yes, we want the pilot.", id="in-1", mail_id="m-1")


SCRIPTS = {"reply": a_reply, "follow-up": a_follow_up, "pilot": a_pilot, "promise": a_follow_up}
JOBS = {"promise": "job:conversation:owed", "reply": "job:conversation:mail.received", "follow-up": "job:outreach:follow_up", "pilot": "job:conversation:mail.received"}


def _child(folder, script, crash):
    async def work():
        market = Office(folder, Logged(Path(folder) / "asked.jsonl"), **({"at": _killer(*crash)} if crash else {}))
        await market.open(THURSDAY)
        if crash:
            await SCRIPTS[script](market)
            os._exit(1)  # the point never came
        await market.later(hours=1)
        for item in market.open_items():
            await market.decides(item["id"], "yes", id="d-1")
        await market.later(hours=1)
        (Path(folder) / "seen.json").write_text(json.dumps({
            "mail": len(market.sent()), "orders": len(market.sent("orders")), "requests": len(market.sent("approvals")), "open": len(market.jobs("open") + market.jobs("result")),
            "unhandled": market.run.store.one("SELECT count(*) AS n FROM events WHERE handled_at IS NULL")["n"], "promises": market.run.store.one("SELECT count(*) AS n FROM commitments")["n"],
            "threads": len(await market.crew.loop.threads()), "items": market.notes("item"),
        }))
        await market.close()

    asyncio.run(work())


async def _prepare(folder, script):
    """A first mail went out on Monday, so on Thursday a follow-up is due. Or a promise was made that is due by then."""
    market = await Office(folder, Models()).open(MONDAY)
    if script == "promise":
        await market.write(reply(await market.hears("yuki", id="in-0", mail_id="m-0"), "I will send it.", promises=[{"text": "Send the example", "due": "2026-12-30"}]))
    else:
        await market.write(mail("yuki"))
    await market.close()


def rounds(folder, script, point, n):
    """Kill `n` runs at this point, start each again, and give what is outside and how often each agent's model was asked."""
    places = [Path(folder) / str(i) for i in range(n)]
    for place in places if script in ("follow-up", "promise") else ():
        asyncio.run(_prepare(place, script))
    for place in places:
        place.mkdir(parents=True, exist_ok=True)
    assert together(_child, [(place, script, (point, JOBS[script])) for place in places]) == [KILLED] * n, "each one was killed at this point"
    assert together(_child, [(place, script, None) for place in places]) == [0] * n
    results = []
    for place in places:
        asked = [json.loads(line) for line in (place / "asked.jsonl").read_text().splitlines()]
        writer = sum(agent != "reviewer" and (job or "").startswith(JOBS[script]) for agent, job in asked)
        results.append((json.loads((place / "seen.json").read_text()), writer))
    return results
