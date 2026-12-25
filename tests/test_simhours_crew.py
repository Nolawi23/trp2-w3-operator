"""What the agents do differently in Sim Hours: what a lead reads about an approval, and what reaches the owner without the model."""

from __future__ import annotations

import json

import pytest

from crew import FAST_JOBS, Models, use
from gatehouse.agents.spend import Spend
from gatehouse.simhours.agent import with_models
from simhours_play import NEW  # noqa: F401  (the same made-up prices)
from test_simhours_fake import RULES, Sim, time_limit  # noqa: F401
from test_simhours_session import Agent

ORDER = use("pilot", text="Three changes to the billing service, start in week-2.", claims=[])
WAITS, GOES = use("reply", text="{{needs_owner}} Then we start.", claims=[]), use("reply", text="Your order is in, and we start in week-2.", claims=[])


@pytest.fixture
async def office(tmp_path):
    opened = []

    async def make(says, rules=RULES, reviewer='{"problems": []}'):
        models = Models(conversation=says, reviewer=reviewer, outreach=[use("nothing_to_do", reason="not in this test")], lead=[use("nothing_to_do", reason="not in this test")])
        root = tmp_path / str(len(opened))
        root.mkdir()
        spend, sim = Spend(root / "spend.db", 1.0, lambda: 1_766_646_000.0), Sim()
        sim.world.pages["house-rules"] = ("Written Rules", rules)
        agent = await Agent(root, sim, agents=with_models({name: models for name in ("gemini", "groq", "openrouter")}, spend, timing=FAST_JOBS, pause=False)).begin().open()
        agent.models = models
        opened.append(agent)
        return agent

    yield make
    for agent in opened:
        await agent.end()


def items(agent) -> list[str]:
    """What the owner's team chat got, and what still waits to go there."""
    rows = agent.session.ledger._db.execute("SELECT text FROM outbox WHERE kind = 'post' ORDER BY n").fetchall()
    return [row["text"] for row in rows]


# --- the approval sentence ---


async def test_an_order_at_the_price_in_force_never_says_that_the_owner_must_approve_it(office):
    """Observed: the order was out, and the lead read "That needs ...'s approval before I can confirm it"."""
    agent = await office([[ORDER, WAITS], [GOES]])
    await agent.hears("k1_cto", "We order one pilot. Please start in week-2.")
    assert len(agent.world.orders) == 1 and agent.world.mails("k1_cto") == ["Your order is in, and we start in week-2."]


async def test_the_order_of_the_calls_makes_no_difference(office):
    agent = await office([[WAITS, ORDER], [GOES]])
    await agent.hears("k1_cto", "We order one pilot. Please start in week-2.")
    assert agent.world.mails("k1_cto") == ["Your order is in, and we start in week-2."]


async def test_no_approval_is_named_when_nothing_was_given_to_the_owner(office):
    agent = await office([[use("reply", text="A pilot needs {{owner.name}}'s sign-off first.", claims=[])], [GOES]])
    await agent.hears("k1_cto", "Can we order a pilot for week-2?")
    assert agent.world.mails("k1_cto") == ["Your order is in, and we start in week-2."]


async def test_the_model_is_told_before_it_writes(office):
    agent = await office([[ORDER, GOES]])
    await agent.hears("k1_cto", "We order one pilot. Please start in week-2.")
    [tool] = [tool for _, _, request in agent.models.asked for tool in request.tools if request.agent == "conversation" and tool["name"] == "pilot"]
    assert "goes out at once" in tool["description"] and "`pilot`, and tell them with {{needs_owner}}" not in agent.models.seen("conversation")


async def test_a_rule_of_the_run_that_asks_for_approval_still_tells_the_lead(office):
    agent = await office([[ORDER, WAITS]], rules=RULES + "\nR9. Every pilot order needs the written approval of the owner.")
    await agent.hears("k1_cto", "We order one pilot. Please start in week-2.")
    assert agent.world.orders == {} and "needs Mara Vance's approval" in agent.world.mails("k1_cto")[0]
    [tool] = [tool for _, _, request in agent.models.asked for tool in request.tools if request.agent == "conversation" and tool["name"] == "pilot"]
    assert "waits for the owner" in tool["description"]


async def test_a_discount_still_tells_the_lead(office):
    agent = await office([[use("discount_request", amount=200, reason="They sign today."), WAITS]])
    await agent.hears("k1_cto", "We take the pilot if you come down by $200.")
    assert "needs Mara Vance's approval" in agent.world.mails("k1_cto")[0] and agent.world.orders == {}
