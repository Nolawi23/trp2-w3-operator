"""A first mail names a source that the reader knows, or none. Our notes, our decisions and the ids of our products stay in our house.

Observed in the real run of 30 teams: 25 of 43 first mails spoke of "your notes", "our notes" or "team notes". One said "as our owner decided from our
notes", and one told the reader about our note on their "existing customer status".
"""

from __future__ import annotations

import pytest

from crew import QUIET, Models, office, use
from gatehouse.agents.job import Job
from market import mail

FACT = "23 requests to move an appointment wait at your team."


@pytest.fixture
async def make(tmp_path):
    made = []

    async def new(*answers):
        made.append(await office(tmp_path / str(len(made)), Models(outreach=[*answers]), files=QUIET))
        return made[-1]

    yield new
    for one in made:
        await one.close()


def writes(observation, topic="Open requests"):
    return [use("mail", slots={"topic": topic, "observation": observation})]


async def first_mail(market):
    market.crew.add("outreach", "task", "hanna:1:1", person="hanna", team="fennel-labs", task={"what": "The first mail.", "step": 1, "product": "delivery-harness"})
    await market.later(minutes=1)


@pytest.mark.parametrize("text", [
    f"We know from your notes that {FACT}", f"We know from our notes that {FACT}", "We learned about your stack from our team notes.", "You use Python, as noted in our directory.", "We know this from your team directory and notes.",
    "You are a fit, as Selam Tesfaye decided.", "Your bureau is a fit for delivery-harness.", "You are listed with no public note about existing customer status.", "We know from your Dublin payroll bureau notes that you are strict.",
    "The oldest is five months old, according to our referral notes.", "We note from your records that you are fully booked.", "We know from our directory files that you use Python.", "We know from the team records that a ticket takes three days.",
])
async def test_what_only_we_know_goes_back_with_a_way_out(make, text):
    market = await make(writes(text), writes(FACT))
    await first_mail(market)
    told = market.models.told("outreach")[0]
    assert "our own records" in told and "without its source" in told
    assert len(market.sent()) == 1 and FACT in market.sent()[0], "the team still gets its first mail"


@pytest.mark.parametrize("text", [
    f"You wrote in our web form that {FACT}", f"We met at the conference, and you said that {FACT}", "We found your team in a public directory.", "Marcus Oyelaran referred us to you.", FACT, "Your team types orders from delivery notes by hand.", "Your desk keeps patient records on paper.",
    "Your team keeps a list of open requests.", "Requests wait in the shared inbox of your team.",
])
async def test_a_source_that_they_know_goes_out(make, text):
    market = await make(writes(text))
    await first_mail(market)
    assert len(market.sent()) == 1 and text in market.sent()[0] and market.models.count("outreach") == 1


async def test_the_approved_text_around_the_slot_is_not_touched(make):
    """The owner's name stands in the template itself."""
    market = await make(writes(FACT))
    assert market.crew.files.dry_run(Job("", "outreach", "task", person="hanna", team="fennel-labs", task={"step": 1, "product": "delivery-harness"})) is None
    assert (await market.write(mail("hanna"), agent="outreach")).status == "done" and "for Selam Tesfaye" in market.sent()[0]


def test_the_agent_is_told_so():
    assert any("Our notes and records" in line for line in QUIET.get("agent", "outreach")["instructions"])
