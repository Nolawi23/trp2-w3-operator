"""The week in which a pilot starts comes from the mail that orders, and from nowhere else (check 2). All sentences are made up."""

from __future__ import annotations

import pytest

from crew import use
from test_simhours_crew import office  # noqa: F401
from test_simhours_fake import time_limit  # noqa: F401

YES = "Go ahead with the pilot for us"
THANKS = use("reply", text="Thank you for your trust.", claims=[])
WHICH = use("reply", text="Gladly. In which week shall it start?", claims=[])


def order(text="Two changes to the login page.", quote=YES):
    return use("pilot", text=text, claims=[], quote=quote)


def weeks(agent) -> list[str]:
    return [one["start_week"] for one in agent.world.orders.values()]


async def test_the_week_that_they_ruled_out_is_never_taken(office):  # noqa: F811
    agent = await office([[order(), THANKS]])
    await agent.hears("k1_cto", f"{YES}. Week-1 is full for us, take week-3.")
    assert weeks(agent) == ["week-3"] and "it starts in week-3" in agent.world.mails("k1_cto")[0]


async def test_a_text_that_names_both_weeks_keeps_the_right_one(office):  # noqa: F811
    agent = await office([[order("Two changes. Not in week-1, they are full. Start in week-3."), THANKS]])
    await agent.hears("k1_cto", f"{YES}. Week-1 is full for us, take week-3.")
    assert weeks(agent) == ["week-3"]


async def test_the_model_cannot_name_another_week(office):  # noqa: F811
    agent = await office([[order("Two changes, start in week-2.")], [order("Two changes, start in week-3."), THANKS]])
    await agent.hears("k1_cto", f"{YES}, start in week-3.")
    assert weeks(agent) == ["week-3"] and any("week-3" in text and "week-2" in text for text in agent.models.told("conversation"))


@pytest.mark.parametrize("rest", ["Start whenever you can.", "Week-2 or week-3, as you like.", "We cannot do week-2."])
async def test_without_one_clear_week_we_ask(office, rest):  # noqa: F811
    """Also when the model writes a week of its own, and also when it forgets to ask."""
    agent = await office([[order("Two changes, start in week-2.")], [THANKS], [WHICH]])
    await agent.hears("k1_cto", f"{YES}. {rest}")
    assert agent.world.orders == {} and agent.world.mails("k1_cto") == ["Gladly. In which week shall it start?"]


async def test_an_older_mail_names_no_week_for_this_order(office):  # noqa: F811
    agent = await office([[THANKS], [order()], [WHICH]])
    await agent.hears("k1_cto", "In week-1 we moved to a new office. Which languages do you know?", id="m0")
    await agent.hears("k1_cto", f"{YES}, as soon as you can.")
    assert agent.world.orders == {} and agent.world.mails("k1_cto")[-1] == "Gladly. In which week shall it start?"


async def test_their_answer_to_our_question_is_the_mail_that_orders(office):  # noqa: F811
    agent = await office([[order()], [WHICH], [order(quote="Week-4 suits everybody"), THANKS]])
    await agent.hears("k1_cto", f"{YES}, as soon as you can.")
    await agent.hears("k1_cto", "Week-4 suits everybody.", id="m2")
    assert weeks(agent) == ["week-4"]


async def test_the_owner_and_the_crm_read_the_same_week(office):  # noqa: F811
    agent = await office([[order(), THANKS]])
    await agent.hears("k1_cto", f"{YES}. Week-1 is full for us, take week-3.")
    [one] = agent.world.orders.values()
    assert "week-3" in one["request_text"] and "week-1" not in one["request_text"].lower()
