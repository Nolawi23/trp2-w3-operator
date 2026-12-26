"""A booked call is a fact from our own records, and the second check sees it. "Booked" without such a call still goes back.

Observed on 2026-12-26 in the big run, on day 1: code had accepted a call in the same job, and the reviewer called the sentence
"the call is booked" a made-up fact three times, for two teams.
"""

from __future__ import annotations

import json
import re

import pytest

from crew import Models, office, use

AT_TWO, AT_THREE = "2026-12-29T14:00Z", "2026-12-29T15:00Z"


def booked(day="December 29", hour="14:00"):
    return use("reply", text=f"I have booked the call for {day} at {hour} UTC. {{{{business}}}}", claims=[])


def book(slot=AT_TWO, quote="tomorrow at two"):
    return use("call", slot=slot, quote=quote)


PLAIN = use("reply", text="Thank you. We look at the time again and write to you. {{business}}", claims=[])
NAMED = use("reply", text="Then we talk on December 29 at 14:00 UTC. {{business}}", claims=[])  # nobody books a call and leaves out when it is


def strict(request):
    """Believes "booked" only if a call with this day and time stands as booked in what it sees. Like the real one, but it never guesses."""
    known, text = (request.system + request.messages[0]["text"]).split("## The text to check")
    calls = {(f"{month} {int(day)}", hour) for day, month, hour in re.findall(r"^- .*?(\d+) (\w+) \d{4}, (\d\d:\d\d) UTC\. State: booked$", known, re.MULTILINE)}
    wrong = [found[0] for found in re.finditer(r"booked the call for (\w+ \d+) at (\d\d:\d\d) UTC", text) if (found[1], found[2]) not in calls]
    return json.dumps({"problems": [{"quote": quote, "kind": "made-up fact", "why": "No record confirms it."} for quote in wrong]})


@pytest.fixture
async def make(tmp_path):
    made = []

    async def new(*answers, **options):
        made.append(market := await office(tmp_path / str(len(made)), Models(conversation=[*answers], reviewer=strict), **options))
        return market

    yield new
    for market in made:
        await market.close()


def objections(market):
    return [line["reason"] for line in market.trace() if line["step"] == "second check" and line["reason"] != "fine"]


# --- what the writer had to say twice ---


@pytest.mark.parametrize("order", [(book(), booked()), (booked(), book())], ids=["call first", "answer first"])
async def test_a_call_booked_in_the_same_job_is_no_made_up_fact(make, order):
    market = await make([*order])
    await market.hears("hanna", "Yes, tomorrow at two.")
    assert objections(market) == [] and market.models.count("conversation") == 1, "nobody has to write it twice"
    assert len(market.sent("calendar")) == 1 and "booked the call for December 29 at 14:00" in market.sent()[0]
    assert market.models.count("reviewer") == 1, "the saved call is what the check has seen, so it is not asked again"


async def test_the_call_is_booked_before_anybody_reads_of_it(make):
    market = await make([booked(), book()])
    await market.hears("hanna", "Yes, tomorrow at two.")
    done = [line["action"].split(":")[0] for line in market.trace() if line["step"] == "done" and line["action"].startswith(("call:", "reply:"))]
    assert done == ["call", "reply"]


async def test_a_later_answer_may_name_the_call_too(make):
    market = await make([book(), NAMED], [booked()])
    await market.hears("hanna", "Yes, tomorrow at two.")
    await market.hears("hanna", "Is it booked now?")
    assert objections(market) == [] and "I have booked" in market.sent()[1]


async def test_the_reviewer_reads_day_time_and_state_and_no_word_of_the_prospect(make):
    market = await make([book(), booked()])
    await market.hears("hanna", "Yes, tomorrow at two. KENNWORT")
    seen = market.models.seen("reviewer")
    assert "- With Hanna Lindqvist: Tuesday, 29 December 2026, 14:00 UTC. State: booked\n" in seen and "KENNWORT" not in seen


# --- what must still be stopped ---


async def test_booked_without_a_call_goes_back(make):
    market = await make([booked()], [PLAIN])
    await market.hears("hanna", "Yes, tomorrow at two.")
    assert len(objections(market)) == 1 and market.sent("calendar") == [] and "booked" not in market.sent()[0]


@pytest.mark.parametrize("wrong", [booked(day="December 30"), booked(hour="15:00")], ids=["day", "time"])
async def test_a_wrong_day_or_time_goes_back(make, wrong):
    market = await make([book(), wrong], [booked()])
    await market.hears("hanna", "Yes, tomorrow at two.")
    assert len(objections(market)) == 1 and len(market.sent()) == 1 and "December 29 at 14:00" in market.sent()[0]


async def test_a_cancelled_call_is_not_booked(make):
    market = await make([book(), NAMED], [booked()], [PLAIN])
    await market.hears("hanna", "Yes, tomorrow at two.")
    await market.event("call.updated", {"person": "hanna", "slot": AT_TWO, "state": "cancelled"})
    await market.hears("hanna", "Is it still booked?")
    assert "14:00 UTC. State: cancelled" in market.models.seen("reviewer", 1)
    assert len(objections(market)) == 1 and not any("I have booked" in text for text in market.sent())


async def test_a_call_of_another_team_is_not_shown(make):
    market = await make([book(), NAMED], [booked()], [PLAIN])
    await market.hears("yuki", "Yes, tomorrow at two.")
    await market.hears("hanna", "Did you book something?")
    assert len(objections(market)) == 1 and "Yuki" not in market.models.seen("reviewer", 1)
    assert not any("I have booked" in text for text in market.sent())


# --- the check while writing is not the last word: at sending only the saved call counts ---


async def test_a_call_that_somebody_else_got_first_is_not_told_as_booked(make):
    market = await make([book(), booked()], [book(AT_THREE), booked(hour="15:00")])
    inner = market.run._exit.perform

    async def somebody_was_faster(proposal, origin):
        if proposal["kind"] == "call":
            market.run._exit.perform = inner
            await market.write({"kind": "call", "person": "yuki", "slot": AT_TWO})
        return await inner(proposal, origin)

    market.run._exit.perform = somebody_was_faster
    await market.hears("hanna", "Yes, tomorrow at two.")
    assert len(market.sent()) == 1 and "December 29 at 15:00" in market.sent()[0], market.sent()


async def test_while_the_calendar_is_down_nobody_reads_that_it_is_booked(make):
    market = await make([book(), booked()], [PLAIN])
    market.doors["calendar"].down = True
    await market.hears("hanna", "Yes, tomorrow at two.")
    assert market.sent("calendar") == [] and not any("I have booked" in text for text in market.sent())
    assert "14:00 UTC. State: not booked yet" in market.models.seen("reviewer", 1)


async def test_an_answer_that_waits_for_the_owner_is_read_again_when_the_call_is_cancelled(make):
    market = await make([book(), booked()])
    await market.changes(fact="approval_mode", value=True)
    await market.hears("hanna", "Yes, tomorrow at two.")
    [waiting] = [one for one in market.open_items() if one["kind"] == "reply"]
    await market.event("call.updated", {"person": "hanna", "slot": AT_TWO, "state": "cancelled"})
    await market.decides(waiting["id"])
    assert market.sent() == [] and len(objections(market)) == 1


async def test_an_answer_that_waits_for_the_owner_needs_no_second_reading_when_the_call_stands(make):
    market = await make([book(), booked()])
    await market.changes(fact="approval_mode", value=True)
    await market.hears("hanna", "Yes, tomorrow at two.")
    [waiting] = [one for one in market.open_items() if one["kind"] == "reply"]
    await market.decides(waiting["id"])
    assert len(market.sent()) == 1 and market.models.count("reviewer") == 1
