"""Runs the core in child processes: they can be killed at any point, and two of them can start at the same moment.

Children are forked from a small server that has everything loaded, so that hundreds of rounds take seconds.
"""

from __future__ import annotations

import asyncio
import json
import multiprocessing
import os
import shutil
from pathlib import Path

from gatehouse import registry
from gatehouse.config import REGISTRY_DIR
from gatehouse.core.proposals import Origin
from gatehouse.core.run import AlreadyRunning, Work
from market import MONDAY, Market, mail, pilot, pipeline, reply

FILES = registry.load(REGISTRY_DIR)
KILLED, REFUSED_TO_START = 9, 5  # exit codes
TUESDAY, THURSDAY = "2026-12-29T09:00:00Z", "2026-12-31T10:00:00Z"
FOLLOW_UPS = ("hanna", "tomas", "marcus", "ines", "yuki", "sofia")  # the first three are saved already, both copies propose the others

# The server of Python 3.11 finds this folder only through the environment. Without it every child loads everything anew.
os.environ["PYTHONPATH"] = os.pathsep.join(filter(None, [str(Path(__file__).parent), os.environ.get("PYTHONPATH")]))
processes = multiprocessing.get_context("forkserver")
processes.set_forkserver_preload(["lab"])


# --- what a child does ---


async def a_mail(market):
    await market.write(mail("hanna"))


async def a_pilot(market):
    waiting = await market.write(pilot("fennel-labs"))
    if waiting.approval:
        await market.decides(waiting.approval, "yes")


async def a_request(market):
    await market.write(pilot("fennel-labs"))


async def an_event(market):
    await market.hears("marcus", "Please leave Derek out of this. Can we talk?", id="in-1", mail_id="m-1")


async def thinks(event, run):
    promise = {"text": "Send an example", "due": "2026-12-30"}
    proposals = [reply(event["event_id"], "Of course. I will send you an example.", promises=[promise]), pipeline("quayside-freight", event["event_id"])]
    return Work(opt_outs=[{"person": "derek"}], proposals=proposals, origin=Origin(agent="conversation", trigger=event["event_id"]))


def _killer(point, key):
    """Ends the process at once, as a crash does: no cleanup, nothing more is written."""

    def at(where, which):
        if where == point and which.startswith(key):
            os._exit(KILLED)

    return at


def _child(folder, mode, script, crash, now):
    async def work():
        market = Market(folder, mode=mode, files=FILES, think=thinks, **({"at": _killer(*crash)} if crash else {}))
        await market.open(now)
        (Path(folder) / "after-start.json").write_text(json.dumps({name: len(door.taken()) for name, door in market.doors.items()}))
        if script:
            await globals()[script](market)
            await market.later(hours=1)
        await market.close()

    asyncio.run(work())


def _copy(folder, mode, start_lock, ready, tried):
    async def work():
        market = Market(folder, mode=mode, files=FILES, start_lock=start_lock, think=thinks)
        market.doors["mail"].slow_s = 0.005  # so that the two really overlap
        ready.wait(20)
        try:
            await market.run.start(THURSDAY)
        except AlreadyRunning:
            tried.wait(20)
            os._exit(REFUSED_TO_START)
        await market.hears("nora", "Hello, is this still open?", id="in-1", mail_id="m-1")  # both hear the same mail
        for person in FOLLOW_UPS[3:]:
            await market.write(mail(person, 2))
        tried.wait(20)
        await market.close()

    asyncio.run(work())


# --- what the tests call ---


def together(target, calls):
    """Start one child per call at the same time. Gives their exit codes."""
    children = [processes.Process(target=target, args=args) for args in calls]
    for child in children:
        child.start()
    for child in children:
        child.join(60)
    return [child.exitcode for child in children]


def children(calls):
    """Each call: folder, mode, name of the script or None, (point, start of the key) to die at or None, virtual time."""
    return together(_child, calls)


async def _prepare(folder, mode):
    """Six first mails went out on Monday. On Thursday three follow-ups are saved and due, because the mail service was down."""
    market = await Market(folder, mode=mode, files=FILES).open(MONDAY)
    for person in FOLLOW_UPS:
        await market.write(mail(person))
    await market.later(days=3)
    market.doors["mail"].down = True
    for person in FOLLOW_UPS[:3]:
        assert (await market.write(mail(person, 2))).status == "later"
    await market.close()


def two_copies(folder, mode, start_lock, rounds):
    """Two copies start at the same moment on the same store. Gives the exit codes and the mails outside, round by round."""
    asyncio.run(_prepare(folder / "start", mode))
    places = [Path(shutil.copytree(folder / "start", folder / f"round-{n}")) for n in range(rounds)]
    results = []
    for place in places:
        ready, tried = processes.Barrier(2), processes.Barrier(2)
        codes = together(_copy, [(place, mode, start_lock, ready, tried)] * 2)
        market = Market(place, mode=mode, files=FILES, start_lock=False)
        mails = [(m["recipient"], m["text"].splitlines()[0]) for m in market.doors["mail"].taken()]
        promises = [row["text"] for row in market.run.store.every("SELECT text FROM commitments")]
        results.append((sorted(codes), mails, len(market.sent("pipeline")), promises, market.notes("item")))
        market.run.close()
    return results
