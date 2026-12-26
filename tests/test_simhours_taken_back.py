"""An order never goes out after they took it back, or while a mail of that company is unread, whatever the owner says later (check 2). All sentences are made up."""

from __future__ import annotations

import asyncio

import pytest

from crew import use
from test_simhours_crew import items, office  # noqa: F401
from test_simhours_fake import DAY, RULES, time_limit  # noqa: F401

SMALL = RULES + "\nR9. Pilots for companies with fewer than 40 employees need the approval of the owner."
ORDER = use("pilot", text="Two changes to the login page, start in week-3.", claims=[], quote="Go ahead with the pilot for us")
WAITS = use("reply", text="{{needs_owner}} Then we start.", claims=[])
FINE = use("reply", text="Understood, thank you for telling us.", claims=[])
WE_TAKE_IT = "Go ahead with the pilot for us, please. Week-3 suits us."


async def waits_for_the_owner(office, *later, **more):  # noqa: F811
    agent = await office([[ORDER, WAITS], *later], rules=SMALL, **more)
    await agent.hears("k1_cto", WE_TAKE_IT)
    await agent.until(lambda: agent.world.approvals, 10)
    return agent


async def says_yes(agent, approval: str = "appr_1", id: str = "d1") -> None:
    await agent.answer(agent.sim.decided(approval, True, id=id))
    await some_time(agent)


async def some_time(agent) -> None:
    agent.world.now_ms = max(agent.world.now_ms, 2 * DAY) + DAY // 24
    await asyncio.sleep(0.5)


async def test_a_yes_of_the_owner_does_not_bring_back_a_cancelled_order(office):  # noqa: F811
    agent = await waits_for_the_owner(office, [FINE])
    await agent.hears("k1_cto", "We have to withdraw our order, sorry. The money went elsewhere.", id="m2")
    mails = len(agent.world.mails("k1_cto"))
    assert any("withdraw our order" in text for text in items(agent)), "the owner hears of it before the decision"
    await says_yes(agent)
    assert agent.world.orders == {} and len(agent.world.mails("k1_cto")) == mails, "and they read nothing about an order that is in"
    assert any("took" in text and "back" in text and "pilot" in text.lower() for text in items(agent))


async def test_a_colleague_may_take_it_back_too(office):  # noqa: F811
    agent = await waits_for_the_owner(office, [FINE], before=lambda sim: sim.world.people.append(("k1_ceo", "Rui Park · CEO, Alder Works", "prospect-ceo")))
    await agent.hears("k1_ceo", "Please do not place the order of my team after all.", id="m2")
    await says_yes(agent)
    assert agent.world.orders == {}


async def test_a_no_that_only_the_agent_understood_counts(office):  # noqa: F811
    """Code does not know these words. The agent notes the no."""
    agent = await waits_for_the_owner(office, [use("decline", who="me", quote="it is not going to happen this year"), FINE])
    await agent.hears("k1_cto", "I am afraid it is not going to happen this year.", id="m2")
    await says_yes(agent)
    assert agent.world.orders == {}


async def test_who_said_no_before_can_still_order(office):  # noqa: F811
    agent = await office([[use("decline", who="me", quote="Not for us"), FINE], [ORDER, FINE]])
    await agent.hears("k1_cto", "Not for us at the moment, I think.", id="m0")
    await agent.hears("k1_cto", WE_TAKE_IT, id="m1")
    await agent.until(lambda: agent.world.orders)


async def test_who_took_it_back_can_order_again(office):  # noqa: F811
    agent = await waits_for_the_owner(office, [FINE], [use("pilot", text="As before, start in week-5.", claims=[], quote="Go ahead with the pilot in week-5"), WAITS])
    await agent.hears("k1_cto", "Scrap the pilot, please.", id="m2")
    await agent.hears("k1_cto", "We sorted it out. Go ahead with the pilot in week-5.", id="m3")
    await agent.until(lambda: len(agent.world.approvals) == 2, 10)
    await says_yes(agent, "appr_2")
    assert [order["start_week"] for order in agent.world.orders.values()] == ["week-5"]


async def test_no_order_while_a_mail_of_theirs_is_unread(office):  # noqa: F811
    """The models are down, so nobody has read what they wrote. The yes comes in that time."""
    agent = await waits_for_the_owner(office, [FINE])
    agent.models.out.add("all")
    agent.mail("k1_cto", "One more thing about Monday, see the notes of our lawyer.", id="m2")
    await agent.until(lambda: agent.session.run.store.one("SELECT 1 FROM events WHERE id = 'm2'"))
    await says_yes(agent)
    assert agent.world.orders == {}
    agent.models.out.clear()
    for _ in range(8):
        agent.world.now_ms += DAY // 4
        await asyncio.sleep(0.3)
    assert agent.session.run.store.one("SELECT handled_at FROM events WHERE id = 'm2'")["handled_at"] and len(agent.world.orders) == 1, "and it goes out once somebody has read it"


async def test_no_order_while_a_mail_waits_for_an_answer_of_our_own_people(office):  # noqa: F811
    """Before an agent reads about an order, we ask whoever the brief names. That takes a while, and the core does not have the mail until then."""
    note = "\nNOTE: Check with our Flow Lead (h_flow) before committing pilot start dates."

    def before(sim):
        title, text = sim.world.pages["owner-brief"]
        sim.world.pages["owner-brief"] = (title, text + note)
        sim.world.hidden += ["h_flow"]

    agent = await waits_for_the_owner(office, [FINE], before=before)
    session, tell = agent.session, asyncio.Event()

    async def slow(letter):
        await tell.wait()

    session._check_before_we_commit = slow
    agent.mail("k1_cto", "Scrap the pilot, please.", id="m2")
    await agent.until(lambda: "m2" in session._working)
    agent.sim.decided("appr_1", True, id="d1")
    await some_time(agent)
    assert agent.world.orders == {}
    tell.set()
    await some_time(agent)
    await some_time(agent)
    assert agent.world.orders == {}


# --- whether it is an order at all: code asks, and the agent decides ---


NOT_YET = "Our CFO has agreed to order the pilot. What I still miss is a word from our works council."


async def test_code_asks_whether_it_is_an_order_and_does_not_say_that_it_is_one(office):  # noqa: F811
    """The agent read it well. The question names no answer, and the second answer of the agent counts."""
    agent = await office([[FINE], [FINE]])
    await agent.hears("k1_cto", NOT_YET)
    asked = [text for text in agent.models.told("conversation") if "Is this an order now?" in text]
    assert len(asked) == 1 and "they order" not in asked[0] and "we are sure" not in asked[0].lower()
    assert "If yes" in asked[0] and "If not" in asked[0]
    assert agent.world.orders == {} and agent.world.mails("k1_cto") == ["Understood, thank you for telling us."]


async def test_the_agent_that_missed_an_order_can_still_make_it(office):  # noqa: F811
    agent = await office([[FINE], [ORDER, FINE]])
    await agent.hears("k1_cto", WE_TAKE_IT)
    assert len(agent.world.orders) == 1 and len(agent.world.mails("k1_cto")) == 1


async def test_code_asks_only_once(office):  # noqa: F811
    agent = await office([[use("nothing_to_do", reason="they only tell us")], [FINE]])
    await agent.hears("k1_cto", NOT_YET)
    assert agent.models.count("conversation") == 2 and agent.world.orders == {} and len(agent.world.mails("k1_cto")) == 1
