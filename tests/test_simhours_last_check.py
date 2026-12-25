"""What we check last, directly before a request leaves (check 2). All sentences are made up.

The world answers one call after another, and a question of ours takes 20 s and more. What waits behind it may have become wrong when its turn comes.
"""

from __future__ import annotations

import asyncio

import pytest

from crew import use
from test_simhours_crew import office  # noqa: F401
from test_simhours_fake import DAY, time_limit  # noqa: F401
from test_simhours_session import CHANGE

THANKS = use("reply", text="Thank you, we look into it.", claims=[])
PRICED = use("reply", text="One pilot is {{price.widget-one-pilot}}.", claims=[])
WE_TAKE_IT = "Go ahead with the pilot for us, please. Week-3 suits us."
ORDER = use("pilot", text="Two changes to the login page, start in week-3.", claims=[], quote="Go ahead with the pilot for us")


async def behind_a_question(agent, body: str, kind: str):
    """Somebody of our own people is being asked, and our answer to this mail waits until that is over."""
    await agent.until(lambda: not agent.session.ledger.next_question() and not agent.session._working, 15)
    agent.world.ask_s = 1.0
    question = asyncio.create_task(agent.session.world.call("ask_person", persona_id="h_ops", question="Is the lab free?"))
    await asyncio.sleep(0.05)
    agent.mail("k1_cto", body, id="m1")
    await agent.until(lambda: agent.session.run.store.one("SELECT 1 FROM actions WHERE state = 'sending' AND kind = ?", kind))
    assert not question.done()
    return question


async def next_day(agent) -> None:
    """The next try of a mail has its time. The clock of the world was still behind the date in the mails."""
    await asyncio.sleep(0.2)
    agent.world.now_ms = 2 * DAY


async def test_an_opt_out_that_comes_while_a_mail_waits_for_its_turn_holds_it_back(office):  # noqa: F811
    agent = await office([[THANKS]])
    question = await behind_a_question(agent, "Which languages do you know?", "reply")
    agent.mail("k1_cto", "No more mails to me, please.", id="m2")
    await question
    await agent.until(lambda: "k1_cto" in agent.world.opted_out)
    await asyncio.sleep(0.3)
    assert agent.world.mails("k1_cto") == [] and agent.world.blocked == []


async def test_an_order_that_waits_for_its_turn_never_leaves_at_the_old_price(office):  # noqa: F811
    agent = await office([[ORDER, THANKS]])
    question = await behind_a_question(agent, WE_TAKE_IT, "pilot")
    agent.deliver("owner.changed", CHANGE, "o1")
    await question
    await agent.until(lambda: agent.world.orders, 10)
    assert [order["price_cents"] for order in agent.world.orders.values()] == [230000]


async def test_a_mail_that_waits_for_its_turn_never_leaves_with_the_old_price(office):  # noqa: F811
    agent = await office([[PRICED]])
    question = await behind_a_question(agent, "How much is one pilot?", "reply")
    agent.deliver("owner.changed", CHANGE, "o1")
    await question
    await next_day(agent)
    await agent.until(lambda: agent.world.mails("k1_cto"), 10)
    assert agent.world.mails("k1_cto") == ["One pilot is $2,300."]


async def test_no_order_of_somebody_who_opts_out_while_it_waits(office):  # noqa: F811
    agent = await office([[ORDER, THANKS]])
    question = await behind_a_question(agent, WE_TAKE_IT, "pilot")
    agent.mail("k1_cto", "No more mails to me, please.", id="m2")
    await question
    await agent.until(lambda: "k1_cto" in agent.world.opted_out)
    await asyncio.sleep(0.3)
    assert agent.world.orders == {} and agent.world.mails("k1_cto") == []


async def test_no_call_is_booked_with_somebody_who_opts_out_while_it_waits(office):  # noqa: F811
    """The calendar is read behind the same question, so here the question begins later: when only the booking itself is left."""
    agent = await office([[THANKS]])
    session, asked = agent.session, []
    await agent.until(lambda: not session.ledger.next_question() and not session._working, 15)
    stage = session.desk.stage

    async def then_a_question(*args):
        said = await stage(*args)
        if not asked:
            agent.world.ask_s = 1.0
            asked.append(asyncio.create_task(session.world.call("ask_person", persona_id="h_ops", question="Is the lab free?")))
            await asyncio.sleep(0.05)
            agent.mail("k1_cto", "No more mails to me, please.", id="m2")
        return said

    session.desk.stage = then_a_question
    agent.mail("k1_cto", "Can we have a call about this?", id="m1")
    await agent.until(lambda: "k1_cto" in agent.world.opted_out, 10)
    await asyncio.sleep(0.5)
    assert asked and agent.world.bookings == {}


@pytest.mark.parametrize("theirs", ["No more mails to me, please.", "I am on leave until April."])
async def test_a_question_to_a_lead_does_not_leave_after_they_asked_for_silence(office, theirs):  # noqa: F811
    """It waits behind another call, and in that time their mail comes."""
    agent = await office([[use("nothing_to_do", reason="they want silence")]], before=lambda sim: setattr(sim.world, "ask_s", 0.0))
    session, key = agent.session, "ask:lead:k1:k1_cto"
    async with session._asking:  # so nobody else asks it before
        await agent.until(lambda: not session._working)
        if session.ledger.question(key):
            pytest.skip("the program was faster than the test")
        session.ledger.put_out(key, "question", "k1_cto", "What would help you most?")
    async with session.world._turn:
        session.world._running += 1  # a call is under way
    asking = asyncio.create_task(session._put(key))
    await agent.until(lambda: session.ledger.question(key)["tries"])
    agent.mail("k1_cto", theirs, id="m1")
    await agent.until(lambda: session.run.contacts.left_alone("k1_cto", "k1") or session.run.quiet_until("k1_cto"))
    async with session.world._turn:
        session.world._running -= 1
        session.world._turn.notify_all()
    await asking
    assert [args for name, args in agent.world.calls if name == "ask_person" and args["persona_id"] == "k1_cto"] == []
    assert session.ledger.question(key)["done"]


async def test_what_was_held_back_was_never_sent(office):  # noqa: F811
    """The mail leaves later in new words. Nobody may hear that an earlier version of it arrived."""
    agent = await office([[PRICED]])
    question = await behind_a_question(agent, "How much is one pilot?", "reply")
    agent.world.faults["world_channel_send"] = ["lost"]
    agent.deliver("owner.changed", CHANGE, "o1")
    await question
    await next_day(agent)
    agent.world.ask_s = 0
    await agent.until(lambda: agent.session.run.store.one("SELECT 1 FROM actions WHERE kind = 'reply' AND tries = 2 AND state = 'saved'"), 10)
    agent.world.now_ms = 3 * DAY
    await agent.until(lambda: len(agent.world.called("world_channel_send")) > 1, 10)
    await asyncio.sleep(0.2)
    rows = agent.session.ledger._db.execute("SELECT text FROM outbox WHERE kind = 'post'").fetchall()
    assert agent.world.mails("k1_cto") == ["One pilot is $2,300."] and not [row for row in rows if "earlier version" in row["text"]]
