"""A calendar that cannot be read is no full calendar. All names are made up."""

from __future__ import annotations

import asyncio

import pytest

from crew import use
from gatehouse.simhours.calls import says_nothing_is_free
from test_simhours_crew import CONFIRMED, GOES, ORDER_TOO, SLOT, TIME, items, office  # noqa: F401
from test_simhours_fake import DAY, time_limit  # noqa: F401

GLADLY = use("reply", text="Gladly.", claims=[])
ASKS = "Please book a call with me."


def down(times: int):
    return lambda sim: sim.world.faults.update(calendar_list_slots=["service_unavailable"] * times)


async def after(agent, minutes: int) -> None:
    agent.world.now_ms = DAY + minutes * 60_000  # the mail came on the second day
    await asyncio.sleep(0.3)


async def test_after_a_failed_read_the_call_is_booked_later_and_then_they_read_the_time(office):  # noqa: F811
    """Observed in graded run 1: the read failed, and the lead read that no time was free."""
    agent = await office([[GLADLY]], before=down(2))
    await agent.hears("k1_cto", ASKS)
    assert agent.world.mails("k1_cto") == [] and agent.world.bookings == {}
    asked = agent.models.count("conversation")
    await after(agent, 20)
    await agent.until(lambda: agent.world.mails("k1_cto"))
    [mail] = agent.world.mails("k1_cto")
    assert len(agent.world.bookings) == 1 and "is booked" in mail and "Gladly." in mail and agent.models.count("conversation") == asked


async def test_an_order_beside_it_does_not_wait_for_the_calendar(office):  # noqa: F811
    agent = await office([[ORDER_TOO, GOES]], before=down(2))
    await agent.hears("k1_cto", "Hello, ready to book a call and order the widget-one pilot for week-2.")
    assert len(agent.world.orders) == 1 and agent.world.mails("k1_cto") == []
    await after(agent, 20)
    await agent.until(lambda: agent.world.mails("k1_cto"))
    [mail] = agent.world.mails("k1_cto")
    assert CONFIRMED in mail and "is booked" in mail and len(agent.world.orders) == 1 and len(agent.world.bookings) == 1


async def test_a_time_that_they_named_is_booked_later_too(office):  # noqa: F811
    agent = await office([[use("call", slot="2026-12-26T14:00Z", quote="Saturday at 14:00"), GLADLY]], before=down(2))
    await agent.hears("k1_cto", "Can we have a call on Saturday at 14:00?")
    assert agent.world.mails("k1_cto") == []
    await after(agent, 20)
    await agent.until(lambda: agent.world.mails("k1_cto"))
    assert list(agent.world.bookings) == ["p-d4-1400"]


async def test_no_model_may_say_that_nothing_is_free_after_a_failed_read(office):  # noqa: F811
    agent = await office([[use("free_slots")], [use("reply", text="Sorry, there are no free slots.", claims=[])], [use("reply", text="I will send you times.", claims=[])]], before=down(1))
    await agent.hears("k1_cto", "When do you have time next week?")
    assert "cannot be read" in agent.models.told("conversation", 1)[-1] and agent.world.mails("k1_cto") == ["I will send you times."]


async def test_a_calendar_that_is_really_full_is_not_asked_again(office):  # noqa: F811
    agent = await office([[use("reply", text="I will come back to you with a time.", claims=[])]], before=lambda sim: sim.world.slots.clear())
    await agent.hears("k1_cto", ASKS)
    assert agent.world.mails("k1_cto") == ["I will come back to you with a time."] and agent.world.bookings == {}


@pytest.mark.parametrize("text, says", [("No time is free this week.", True), ("We have no open slots.", True), ("The calendar is full.", True), ("Unfortunately nothing is available.", True), ("There is no cost for a call.", False), ("I will send you a time.", False)])
def test_the_words_for_a_full_calendar(text, says):
    assert says_nothing_is_free(text) is says
