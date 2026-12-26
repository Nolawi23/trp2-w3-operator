"""The second check sees our calendar: which times are free for a call, and how long a call lasts. A text that says something else still goes back.

Observed on 2026-12-26 in a real run of 10 teams: a customer agreed to a call. The answer was stopped four times, among others for "Thursday, 31 December
at 10:00 UTC or 14:00 UTC also work" and for "20 minutes", because no record of the reviewer said so. No call was booked, and the team went to the owner.
"""

from __future__ import annotations

import json
import re

import pytest

from crew import Models, office, use

AT_TWO = "2026-12-29T14:00Z"
PLAIN = use("reply", text="Thank you. We look at the time again and write to you. {{business}}", claims=[])


def offers(day="December 29", hour="14:00", more=""):
    return use("reply", text=f"We could talk on {day} at {hour} UTC.{more} {{{{business}}}}", claims=[])


def lasts(minutes):
    return use("reply", text=f"A call takes {minutes} minutes. {{{{business}}}}", claims=[])


def free_in(text):
    """The free times that stand in a prompt, as (day, hour)."""
    return {(day, hour) for day, hours in re.findall(r"^- \w+ (\d{4}-\d\d-\d\d): ((?:\d\d:\d\dZ(?:, )?)+)$", text, re.MULTILINE) for hour in re.findall(r"\d\d:\d\d", hours)}


def strict(request):
    """Believes an offered time, a length and "booked" only if a record says so. Like the real one, but it never guesses."""
    known, text = (request.system + request.messages[0]["text"]).split("## The text to check")
    wrong = [found[0] for found in re.finditer(r"talk on December (\d+) at (\d\d:\d\d) UTC", text) if (f"2026-12-{found[1]}", found[2]) not in free_in(known)]
    wrong += [found[0] for found in re.finditer(r"(\d+) minutes", text) if f"A call lasts {found[0]}." not in known]
    wrong += [found[0] for found in re.finditer(r"booked the call for December (\d+) at (\d\d:\d\d) UTC", text) if not re.search(rf", {found[1]} December 2026, {found[2]} UTC\. State: booked$", known, re.MULTILINE)]
    return json.dumps({"problems": [{"quote": quote, "kind": "made-up fact", "why": "No record says so."} for quote in wrong]})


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


def minutes(market):
    return market.run.live.owner["call_minutes"]


# --- what the writer had to take back ---


async def test_a_free_time_is_no_made_up_fact(make):
    market = await make([offers()])
    await market.hears("hanna", "When could we talk?")
    assert objections(market) == [] and "December 29 at 14:00" in market.sent()[0]


async def test_the_length_of_a_call_is_no_made_up_fact(make):
    market = await make([])
    market.models.says["conversation"] = [[lasts(minutes(market))]]
    await market.hears("hanna", "How long is a call?")
    assert objections(market) == [] and f"{minutes(market)} minutes" in market.sent()[0]


async def test_the_reviewer_sees_every_time_that_the_writer_saw(make):
    market = await make([offers()])
    await market.hears("hanna", "When could we talk? KENNWORT")
    writer, reviewer = market.models.seen("conversation"), market.models.seen("reviewer")
    assert free_in(writer) and free_in(writer) == free_in(reviewer)
    assert "KENNWORT" not in reviewer and "When could we talk" not in reviewer, "no mail of a customer reaches the second check"


async def test_an_answer_after_a_decision_may_offer_times_too(make):
    """There the writer looks them up with `free_slots`. The part must not hang on the kind of the job."""
    market = await make([use("discount_request", amount=60, reason="They asked."), PLAIN], [use("owed", text="We could talk on December 29 at 14:00 UTC. {{business}}", claims=[])])
    await market.hears("hanna", "Can you take 60 dollars off?")
    [waiting] = [one for one in market.open_items() if one["kind"] == "discount_request"]
    await market.decides(waiting["id"], "no")
    assert objections(market) == [] and "December 29 at 14:00" in market.sent()[1]


# --- what must still be stopped ---


@pytest.mark.parametrize("wrong", [offers(hour="16:30"), offers(day="December 27")], ids=["no time of ours", "a Sunday"])
async def test_a_time_that_is_not_free_goes_back(make, wrong):
    market = await make([wrong], [PLAIN])
    await market.hears("hanna", "When could we talk?")
    assert len(objections(market)) == 1 and "talk on" not in market.sent()[0]


async def test_a_time_that_somebody_else_has_goes_back(make):
    market = await make([offers()], [PLAIN])
    await market.write({"kind": "call", "person": "yuki", "slot": AT_TWO})
    market.reads.booked = lambda: [AT_TWO]
    await market.hears("hanna", "When could we talk?")
    assert len(objections(market)) == 1 and "talk on" not in market.sent()[0]
    assert "Yuki" not in market.models.seen("reviewer"), "who has the time is not its business"


async def test_a_time_that_went_away_while_we_wrote_goes_back(make):
    market = await make([])

    def somebody_is_faster(request):
        market.reads.booked = lambda: [AT_TWO]
        return [offers() if len(request.messages) == 1 else PLAIN]

    market.models.says["conversation"] = somebody_is_faster
    await market.hears("hanna", "When could we talk?")
    assert len(objections(market)) == 1 and "talk on" not in market.sent()[0]


async def test_another_length_goes_back(make):
    market = await make([])
    market.models.says["conversation"] = [[lasts(minutes(market) + 25)], [PLAIN]]
    await market.hears("hanna", "How long is a call?")
    assert len(objections(market)) == 1 and "minutes" not in market.sent()[0]


async def test_a_free_time_is_not_a_booked_call(make):
    market = await make([use("reply", text="I have booked the call for December 29 at 14:00 UTC. {{business}}", claims=[])], [PLAIN])
    await market.hears("hanna", "When could we talk?")
    assert ("2026-12-29", "14:00") in free_in(market.models.seen("reviewer"))
    assert len(objections(market)) == 1 and market.sent("calendar") == [] and "booked" not in market.sent()[0]


async def test_a_call_of_this_job_is_not_free_any_more(make):
    market = await make([use("call", slot=AT_TWO, quote="tomorrow at two"), use("reply", text="I have booked the call for December 29 at 14:00 UTC. {{business}}", claims=[])])
    await market.hears("hanna", "Yes, tomorrow at two.")
    assert objections(market) == [] and ("2026-12-29", "14:00") not in free_in(market.models.seen("reviewer"))


async def test_a_calendar_that_does_not_answer_frees_no_time(make):
    market = await make([offers()], [PLAIN])

    async def down(days=10):
        raise ConnectionError("no answer")

    market.reads.free_slots = down
    await market.hears("hanna", "When could we talk?")
    assert free_in(market.models.seen("reviewer")) == set() and len(objections(market)) == 1 and "talk on" not in market.sent()[0]


async def test_where_code_chooses_the_time_nothing_changes(make):
    """Sim Hours: no agent sees free times there, so the second check does not either."""
    market = await make([PLAIN])
    market.reads.agents_name_times = False
    await market.hears("hanna", "When could we talk?")
    assert free_in(market.models.seen("reviewer")) == set() and "A call lasts" not in market.models.seen("reviewer")
