"""A free time is no price. What is really given away is still found.

Observed in the real run of 30 teams: "These times are free" was sent back as a discount word until the agent gave up.
"""

from __future__ import annotations

import pytest

from crew import QUIET, Models, office, use
from gatehouse.core.words import typed_money


@pytest.fixture
async def make(tmp_path):
    made = []

    async def new(*answers, **says):
        made.append(await office(tmp_path / str(len(made)), Models(conversation=[*answers], **says), files=QUIET))
        return made[-1]

    yield new
    for one in made:
        await one.close()


def says(text, tool="reply"):
    return [use(tool, text=text, claims=[])]


# --- a time that is free ---


@pytest.mark.parametrize("text", [
    "These times are free, all in UTC:", "The times below are free", "Tuesday at 14:00 is free", "Both times are free, so pick one", "We are free then", "any time that is free for you", "The build is free of errors",
    "Tuesday 2026-12-29 at 14:00 UTC and Wednesday 2026-12-30 at 10:00 UTC are free.", "December 30 at 10:00 UTC is still free.", "Is this time free? This slot is free.", "We're free on Monday.",
])
def test_a_free_time_is_no_price(text):
    assert typed_money(text, outside=True) == []


@pytest.mark.parametrize("text", [
    "The first change is free", "The pilot is free", "You get the pilot for free", "Tuesday at 14:00 is free of charge", "The first time is free.", "The first two times are free.", "Support on Monday is free.", "Our time is free.",
    "We are free for the first month.", "They are free.", "The changes below are free.", "The build is free.", "The build is free of cost.", "Both changes are free, so pick one.", "The call at 14:00 is free.", "We are free.",
])
def test_what_is_given_away_is_still_found(text):
    assert typed_money(text, outside=True)


async def test_an_answer_with_free_times_goes_out(make):
    market = await make(says("Hello {{person.name}},\n\nThese times are free, all in UTC:\n\nTuesday 2026-12-29 at 14:00\nWednesday 2026-12-30 at 10:00\n\n{{business}}"))
    await market.hears("hanna", "Send over a free slot.")
    assert len(market.sent()) == 1 and "These times are free" in market.sent()[0] and market.models.count("conversation") == 1
