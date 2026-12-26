"""Calls with one customer: no time that comes too soon, no second time while a call is ahead, nobody who does not know of their call, and no third one.

All of it observed in the real run of 30 teams: 16:00 was offered at 12:19 and taken at 19:13. A customer whose call stood in the calendar got
other times, or read that the time was not available. One call was booked and nobody told her. Then she had seven of them, one after the other.
"""

from __future__ import annotations

import re

import pytest

from crew import QUIET, Models, office, use
from gatehouse.core.clock import parse
from market import call

FREE = re.compile(r"\d{4}-\d\d-\d\d: [\d:Z, ]+")


def says(text):
    return use("reply", text=f"{text} {{{{business}}}}", claims=[])


def books(slot, quote):
    return use("call", slot=slot, quote=quote)


@pytest.fixture
async def make(tmp_path):
    made = []

    async def new(*answers, **options):
        made.append(await office(tmp_path / str(len(made)), Models(conversation=[*answers]), **{"files": QUIET, **options}))
        return made[-1]

    yield new
    for one in made:
        await one.close()


def calendar(market, agent="conversation"):
    return market.models.seen(agent, 0 if agent == "reviewer" else -1).partition("## The calendar" if agent != "reviewer" else "## Our calendar")[2].partition("\n## ")[0]


def booked(market):
    return [row["slot"] for row in market.run.store.every("SELECT json_extract(proposal, '$.slot') AS slot FROM actions WHERE kind = 'call' AND state = 'done' ORDER BY id")]


# --- a: not too soon ---


async def test_a_time_in_the_next_24_hours_is_not_offered_but_can_be_taken(make):
    market = await make([says("Which day suits you?")], [books("2026-12-29T09:00Z", "tomorrow at 09:00"), says("See you on 2026-12-29 at 09:00 UTC.")])
    await market.later(hours=4)  # 13:00 on Monday, so Tuesday at 09:00 is 20 hours away
    await market.hears("hanna", "When could we talk?")
    assert "2026-12-29: 13:00Z" in calendar(market) and "09:00Z, 10:00Z, 11:00Z, 13:00Z, 14:00Z, 15:00Z" in calendar(market)
    assert "2026-12-29: 09:00Z" in calendar(market, "reviewer"), "the second check still sees every free time"
    await market.hears("hanna", "Then tomorrow at 09:00 please.")
    assert booked(market) == ["2026-12-29T09:00Z"]


async def test_with_few_later_times_the_near_ones_stay():
    from gatehouse.agents.calls import without_the_near_ones

    near, later = [parse("2026-12-28T16:00Z")], [parse(f"2026-12-30T{hour}:00Z") for hour in (10, 11, 14)]
    now = parse("2026-12-28T12:19Z")
    assert without_the_near_ones(near + later, now) == later and without_the_near_ones(near + later[:2], now) == near + later[:2]


# --- b: one call is ahead ---


async def test_while_a_call_is_ahead_the_answer_confirms_it(make):
    market = await make([says("Would December 31 at 10:00 UTC suit you?")], [says("Our call is on Wednesday, December 30 at 14:00 UTC.")])
    await market.write(call("hanna"))
    await market.hears("hanna", "That answers my main concern. Let's book a call this week.")
    assert market.sent() == ["Our call is on Wednesday, December 30 at 14:00 UTC. Gatehouse"]
    assert "Confirm that time" in market.models.told("conversation")[0] and not FREE.search(calendar(market)) and "is booked already" in calendar(market)


async def test_the_time_of_their_own_call_is_not_taken(make):
    market = await make([books("2026-12-30T14:00Z", "at 2026-12-30T14:00:00Z")], [says("That time is not available.")], [says("Yes, December 30 at 14:00 UTC.")])
    await market.write(call("hanna"))
    await market.hears("hanna", "Let's book a 20-minute call at 2026-12-30T14:00:00Z.")
    assert "this is their call" in market.models.told("conversation")[0] and booked(market) == ["2026-12-30T14:00Z"]
    assert market.sent() == ["Yes, December 30 at 14:00 UTC. Gatehouse"]


@pytest.mark.parametrize("text", ["Can we move our call to another day?", "I cannot make it on Wednesday.", "Let's talk at 2026-12-31T10:00:00Z."])
async def test_who_wants_to_move_it_gets_other_times(make, text):
    market = await make([says("December 31 at 10:00 UTC is possible as well.")])
    await market.write(call("hanna"))
    await market.hears("hanna", text)
    assert FREE.search(calendar(market)) and len(market.sent()) == 1 and "December 31" in market.sent()[0]


# --- c: they hear of it ---


async def test_a_booked_call_needs_an_answer_that_names_the_time(make):
    quote = "Wednesday at 14:00"
    market = await make([books("2026-12-30T14:00Z", quote), use("nothing_to_do", reason="It is booked.")], [says("Thank you, it is booked.")], [says("See you on Wednesday, December 30 at 14:00 UTC.")])
    await market.hears("hanna", "Wednesday at 14:00 is good.")
    assert booked(market) == ["2026-12-30T14:00Z"] and market.sent() == ["See you on Wednesday, December 30 at 14:00 UTC. Gatehouse"]
    assert "they do not know it yet" in market.models.seen("conversation")


async def test_who_leaves_the_time_to_us_hears_which_one_it_is(make):
    """As in the run: a call was booked for somebody who had named no time, and the job ended without a word to them."""
    market = await make([books("2026-12-30T14:00Z", "let's book a 20-minute call"), use("nothing_to_do", reason="It is booked.")], [says("We talk on Wednesday, December 30 at 14:00 UTC.")])
    await market.hears("hanna", "Send over a free slot and let's book a 20-minute call.")
    assert booked(market) == ["2026-12-30T14:00Z"] and market.sent() == ["We talk on Wednesday, December 30 at 14:00 UTC. Gatehouse"]


# --- d: no third one ---


async def two_passed(make, *answers):
    market = await make(*answers)
    for slot in ("2026-12-29T10:00Z", "2026-12-30T10:00Z"):
        await market.write(call("hanna", slot))
        await market.later(days=1, hours=6)
    return market


async def test_after_two_calls_that_passed_the_owner_has_to_talk_to_them(make):
    market = await two_passed(make, [says("January 4 at 10:00 UTC?")])
    for day in (4, 5, 6):
        await market.hears("hanna", f"I'm good for a 20-minute call at 2027-01-0{day}T10:00:00Z.")
    assert market.sent() == [] and market.models.count("conversation") == 0 and len(booked(market)) == 2
    assert len([text for text in market.sent(to="selam") if "one more call" in text]) == 1 and market.run.contacts.marked("handed", "hanna", None)


async def test_a_question_among_it_still_gets_an_answer_without_a_time(make):
    market = await two_passed(make, [says("A separate examiner does. January 4 at 10:00 UTC?")], [says("A separate examiner does.")])
    await market.hears("hanna", "Who tests a build? And let's book a call.")
    assert market.sent() == ["A separate examiner does. Gatehouse"] and "Offer and book no further call" in calendar(market)


async def test_one_call_that_passed_does_not_end_it(make):
    market = await make([books("2027-01-04T10:00Z", "at 2027-01-04T10:00:00Z"), says("See you on Monday, January 4 at 10:00 UTC.")])
    await market.write(call("hanna", "2026-12-29T10:00Z"))
    await market.later(days=2)
    await market.hears("hanna", "I missed it. I'm good for a call at 2027-01-04T10:00:00Z.")
    assert booked(market)[-1] == "2027-01-04T10:00Z" and len(market.sent()) == 1
