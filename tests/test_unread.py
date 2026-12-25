"""A mail that nobody has read yet holds everything back: it may ask us to stop."""

from __future__ import annotations

import asyncio

import pytest

from gatehouse.core.proposals import Origin
from gatehouse.core.run import Work
from market import Market, call, mail, reply

STOP = "I would rather not hear from you any more."  # no phrase of rule 1: only an agent finds it
DOOR = {"reply": "mail", "call": "calendar"}


class Killed(BaseException):
    """Ends the work like a crash, in the same process."""


class Agents:
    """They find the opt-out in a mail as soon as they have read it. A test can make them slow, or break them."""

    def __init__(self):
        self.may_read, self.broken = asyncio.Event(), False
        self.may_read.set()

    async def __call__(self, event, run):
        payload = event["payload"]
        if event["kind"] == "mail.received":
            await self.may_read.wait()
            if self.broken:
                raise RuntimeError("the model gave no answer")
        opt_outs = [{"person": payload["person"]}] if payload.get("text") == STOP else []
        return Work(Origin(agent="conversation", trigger=event["event_id"]), opt_outs=opt_outs)


@pytest.fixture
async def agents():
    return Agents()


def dies_when_it_is_saved(*events):
    def at(point, key):
        if point == "event_saved" and key in events:
            raise Killed

    return at


@pytest.mark.parametrize("to", ["ines", "ines2", "marcus"])
@pytest.mark.parametrize("kind", ["reply", "call"])
@pytest.mark.parametrize("how", ["resume", "restart", "while it is read"])
async def test_an_older_action_waits_until_the_newer_mail_is_read(tmp_path, agents, how, kind, to):
    """It was saved, because the service was down. Then Ines asks us to stop, and the service is back.

    `ines2` is Ines in another team with the same address, `marcus` is a colleague who asked for nothing.
    """
    market = await Market(tmp_path, think=agents, **({"at": dies_when_it_is_saved("tick-1", "in-stop")} if how == "restart" else {})).open()
    market.run.add_person("ines2", "loomtide", "Ines C.", " INES@quayside-freight.example")
    question, door = await market.hears(to, "What does it cost?"), market.doors[DOOR[kind]]
    door.down = True
    old = await market.write(reply(question) if kind == "reply" else call(to))
    assert old.status == "later"
    door.down = False

    if how == "resume":
        await market.run.stop("test")
        await market.event("tick", {})
        await market.hears("ines", STOP, id="in-stop")
        await market.later(hours=3)
        await market.run.resume("selam")
    elif how == "restart":
        with pytest.raises(Killed):
            await market.event("tick", {}, "tick-1")
        with pytest.raises(Killed):
            await market.hears("ines", STOP, id="in-stop")
        await market.close()
        market = Market(tmp_path, think=agents)
        await market.run.start("2026-12-28T12:00:00Z")
    else:
        agents.may_read.clear()
        reading = asyncio.create_task(market.hears("ines", STOP, id="in-stop"))
        await asyncio.sleep(0.01)
        await market.later(hours=3)
        assert market.sent(DOOR[kind], to=to) == [], "it left while nobody had read the newer mail"
        assert market.action(old.key)["state"] == "saved"
        if kind == "reply":
            new = await market.write(call(to))
            assert new.status == "later" and "in-stop" in new.reason and market.sent("calendar") == [], "a new call left"
        agents.may_read.set()
        await reading

    lines = market.trace()
    [read] = [n for n, line in enumerate(lines) if line["step"] == "event handled" and line["trigger"] == "in-stop"]
    sent = [n for n, line in enumerate(lines) if line["step"] == "done" and line["action"] == old.key]
    if to == "marcus":
        assert len(market.sent(DOOR[kind], to=to)) == 1 and sent[0] > read, "a colleague gets it, but only after the mail was read"
    else:
        assert market.sent(DOOR[kind], to=to) == [] and market.action(old.key)["state"] == "refused"
    await market.close()


async def test_a_yes_from_the_owner_does_not_overtake_an_unread_mail(tmp_path, agents):
    market = await Market(tmp_path, think=agents).open()
    question = await market.hears("ines", "What does it cost?")
    await market.changes(fact="approval_mode", value=True)
    waiting = [await market.write(p) for p in (reply(question), mail("derek"))]
    assert [one.status for one in waiting] == ["waiting"] * 2
    agents.may_read.clear()
    reading = asyncio.create_task(market.hears("ines", "One more thing: we are fourteen people."))
    await asyncio.sleep(0.01)
    for one in waiting:
        await market.decides(one.approval, "yes")
        assert market.action(one.key)["state"] == "approved", "the yes counts"
    assert market.sent() == [], "and still it waits until the mail is read"
    agents.may_read.set()
    await reading
    assert len(market.sent(to="ines")) == 1 and len(market.sent(to="derek")) == 1
    await market.close()


async def test_the_hold_is_one_line_in_the_trace_and_lasts_until_the_mail_is_read(tmp_path, agents):
    market = await Market(tmp_path, think=agents).open()
    question = await market.hears("ines", "What does it cost?")
    market.doors["mail"].down = True
    old = await market.write(reply(question))
    market.doors["mail"].down = False
    agents.broken = True
    with pytest.raises(RuntimeError):
        await market.hears("ines", "And when could you start?", id="in-2", mail_id="m-2")
    for _ in range(4):
        await market.later(minutes=15)
    assert market.sent(to="ines") == [], "we do not know what the mail says"
    [held] = [line for line in market.trace() if line["step"] == "held" and line["action"] == old.key]
    assert "in-2" in held["reason"] and "Ines Carvalho" in held["reason"]
    assert (await market.write(call("hanna"))).status == "done", "another team is not held back"
    agents.broken = False
    await market.later(hours=1)
    assert market.sent(to="ines") == ["Thank you, happy to explain."], "our next try read it, and in the same moment the answer left"
    await market.close()


async def test_a_mail_never_holds_back_what_comes_from_it(tmp_path):
    """Not its answer, not the call, and an open repeat of it changes nothing: there is nothing new to read in it."""
    results = []

    async def think(event, run):
        origin = Origin(agent="conversation", trigger=event["event_id"])
        results.extend([await run.perform(p, origin) for p in (reply(event["event_id"]), call("ines"))])
        return Work(origin)

    market = await Market(tmp_path, think=think, at=dies_when_it_is_saved("in-2")).open()
    market.doors["mail"].down = True
    await market.hears("ines", "Hello", id="in-1", mail_id="m-1")
    assert [r.status for r in results] == ["later", "done"] and "is down" in results[0].reason, "only the service held the answer up"
    with pytest.raises(Killed):
        await market.hears("ines", "Hello", id="in-2", mail_id="m-1")
    market.doors["mail"].down = False
    assert (await market.write(reply("in-1"))).status == "done"
    assert [line for line in market.trace() if line["step"] == "held"] == []
    await market.close()


async def test_a_second_copy_with_an_opt_out_holds_back_the_answer_to_the_first_one(tmp_path, agents):
    """The same mail comes again, and this time it says more. It is no plain repeat: somebody has to read it."""
    market = await Market(tmp_path, think=agents).open()
    await market.hears("ines", "What does it cost?", id="in-1", mail_id="m-1")
    market.doors["mail"].down = True
    old = await market.write(reply("in-1"))
    market.doors["mail"].down = False
    agents.may_read.clear()
    reading = asyncio.create_task(market.hears("ines", STOP, id="in-2", mail_id="m-1"))
    await asyncio.sleep(0.01)
    await market.later(hours=1)
    assert market.sent(to="ines") == []
    agents.may_read.set()
    await reading
    assert market.sent(to="ines") == [] and market.action(old.key)["state"] == "refused"
    await market.close()


async def test_people_without_a_team_or_an_address_do_not_hold_each_other_back(tmp_path, agents):
    market = await Market(tmp_path, think=agents).open()
    for person, address in (("ana", None), ("ben", None), ("cleo", ""), ("dan", " ")):
        market.run.add_person(person, None, person.title(), address)
    agents.broken = True
    for person in ("ana", "cleo"):
        with pytest.raises(RuntimeError):
            await market.hears(person, "Hello")
    assert [(await market.write(call(person, f"2026-12-30T1{n}:00Z"))).status for n, person in enumerate(("ana", "ben", "cleo", "dan"))] == ["later", "done"] * 2
    await market.close()
