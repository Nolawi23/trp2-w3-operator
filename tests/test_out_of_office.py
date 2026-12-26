"""An automatic reply that asks us to write later becomes one message on the right day. An opt-out, a hold or a no still wins.

Observed in the real run of 30 teams: "Away at an industry event until day 5. Please follow up after I am back." Nobody wrote again.
"""

from __future__ import annotations

import pytest

from crew import QUIET, Models, office, use

BACK = [use("owed", text="Hello {{person.name}}, welcome back. Shall we talk? {{business}}", claims=[])]
ASKS = "Out of office: Away at an industry event until day 5. Please follow up after I am back."


@pytest.fixture
async def make(tmp_path):
    made = []

    async def new():
        nothing = [use("nothing_to_do", reason="An automatic reply.")]
        made.append(await office(tmp_path / str(len(made)), Models(conversation=lambda request: BACK if ":owed:" in request.job else nothing), files=QUIET))
        return made[-1]

    yield new
    for one in made:
        await one.close()


def due(market):
    return [row["due"] for row in market.run.store.every("SELECT due FROM commitments ORDER BY rowid")]


async def test_without_a_date_it_waits_for_the_gap_of_rule_2(make):
    market = await make()
    await market.hears("hanna", ASKS)
    assert market.sent() == [] and due(market) == ["2026-12-31"], "three days after Monday, 28 December"
    await market.later(days=2)
    assert market.sent() == []
    await market.later(days=1)
    assert market.sent() == ["Hello Hanna Lindqvist, welcome back. Shall we talk? Gatehouse"]
    await market.later(days=10)
    assert len(market.sent()) == 1, "one message, and not one every day"


async def test_with_a_date_it_waits_until_the_day_after(make):
    market = await make()
    await market.hears("hanna", "Automatic reply: I am away until January 5. Please write again when I am back.")
    assert due(market) == ["2027-01-06"]


async def test_two_automatic_replies_are_one_message(make):
    market = await make()
    await market.hears("hanna", ASKS)
    await market.later(days=1)
    await market.hears("hanna", "Automatic reply: back on 4 January 2027. Please contact me again then.")
    assert due(market) == ["2027-01-05"]
    await market.later(days=12)
    assert len(market.sent()) == 1


@pytest.mark.parametrize("text", [
    "Automatic reply: I am out of the office until day 5 with limited email access. I will review messages once I return.", "Out of office. For urgent matters contact my colleague on Monday.", "Automatic reply: do not write again before March.",
    "I am busy. Could you write again after the holidays?",
])
async def test_who_does_not_ask_for_it_or_is_no_machine_starts_nothing(make, text):
    market = await make()
    await market.hears("hanna", text)
    assert due(market) == []


@pytest.mark.parametrize("quiet", ["opt_out", "hold", "declined", "handed"])
async def test_whatever_keeps_us_silent_wins(make, quiet):
    market = await make()
    await market.hears("hanna", ASKS)
    if quiet == "opt_out":
        market.run.leave_alone(person="hanna", because="in-9")
    else:
        market.run.contacts.mark(quiet, team="fennel-labs", because="they said so", source="t")
    await market.later(days=8)
    assert market.sent() == [] and market.models.count("conversation") == 1
