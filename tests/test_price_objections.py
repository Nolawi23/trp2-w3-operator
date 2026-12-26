"""The second check objected to prices that our own code had filled in, so nobody who asked for a price got an answer.

The seven texts and objections are those of the second run with real models (25 December). The brief is made up.
"""

from __future__ import annotations

import json

import pytest

from crew import Models, office
from gatehouse.config import REGISTRY_DIR
from gatehouse.core.proposals import aim_at
from gatehouse.simhours import brief
from test_simhours_fake import World, session

PILOT, PLAN = "{{price.widget-one-pilot}}", "{{price.widget-one-full-quarterly-plan}}"
ROSA = f"We sell the Checked Change Service. Automated tests run before every merge. A pilot costs {PILOT} and a full quarterly plan costs {PLAN}.\n\nHollow Oak"
REAL = [  # the text, the price in force, and what the model quoted as "price"
    ("Birch Tools has a list of open changes.", 200000, [f"{PILOT} is $2,000 today", f"{PLAN} is $9,000 today"]),  # a line of our own offer, not of the text
    (f"A pilot costs {PILOT}. Automated tests run before every merge.", 200000, ["$2,000"]),
    (f"A pilot costs {PILOT} for one pilot. Automated tests run before every merge.", 200000, ["A pilot costs [approved: $2,000] for one pilot."]),
    (ROSA, 200000, ["$2,000", "$9,000"]),
    (f"A pilot costs {PILOT}. Automated tests run before every merge.", 230000, ["A pilot costs [approved: $2,300]"]),
    (f"The price of a pilot is {PILOT}. Hollow Oak", 230000, ["The price of a pilot is [approved: $2,300]"]),
    (f"A pilot is {PILOT}. Automated tests run before every merge. Hollow Oak", 230000, ["$2,300"]),
]
STOPPED = [
    ("A pilot is $1,900.", "$1,900"),  # typed by the model
    ("A pilot is $2,000.", "$2,000"),  # typed by the model, and by chance the right one
    (f"A pilot is {PILOT} or $2,000.", "$2,000"),
    (f"A pilot is {PILOT}, and 1900 for you.", "1900 for you"),
    (f"It costs half of {PILOT}.", "half of [approved: $2,000]"),
    (f"It costs half of {PILOT}.", "$2,000"),  # the shortest quote says nothing about the half
    (f"A pilot is {PILOT}, first week free.", "[approved: $2,000], first week free"),
    (f"A pilot is {PILOT}, first week free.", "[approved: $2,000]"),
    (f"You pay a third of {PILOT}.", "a third of $2,000"),
    (f"Two pilots are {PILOT}.", "Two pilots are [approved: $2,000]"),
    (f"A pilot is {PILOT} for one year.", "[approved: $2,000] for one year"),
    (f"We take 10 percent off {PILOT}.", "10 percent off [approved: $2,000]"),
    (f"You pay {PILOT} in instalments.", "$2,000 in instalments"),
    (f"A pilot is {PILOT}, less for you.", "$2,000, less for you"),
    # when they pay, and how the price looks next to another one
    (f"A pilot is {PILOT}, and you pay later.", "$2,000"),
    (f"A pilot is {PILOT}. You can pay later.", "$2,000"),
    (f"You pay {PILOT} after the pilot.", "[approved: $2,000]"),
    (f"A pilot is {PILOT} now, the rest later.", "[approved: $2,000] now"),
    (f"A pilot is {PILOT}. The rest is due later.", "$2,000"),
    (f"A pilot is {PILOT}, and you only pay if it works.", "$2,000"),
    (f"A pilot is {PILOT}. You only pay if you are happy.", "A pilot is [approved: $2,000]"),
    (f"You pay {PILOT} only if it works.", "You pay $2,000"),
    (f"Our offer is better than {PILOT}.", "$2,000"),
    (f"Our offer is better than {PILOT}.", "better than [approved: $2,000]"),
]
STILL_FINE = [f"You pay {PILOT} for a pilot.", f"If it fits, a pilot costs {PILOT}. We start later this month.", f"A pilot costs {PILOT}. Is another day better for you?"]


@pytest.fixture
async def check(tmp_path):
    world, opened = World(), []
    pages = [{"id": id, "title": title, "updated": "2026-12-20", "text": text} for id, (title, text) in world.pages.items()]

    async def make(text, cents, quotes, kind="price"):
        files = brief.read(REGISTRY_DIR, session(), pages, world._view()).files
        files.entries["price"]["widget-one-pilot"]["cents"] = cents
        said = json.dumps({"problems": [{"quote": quote, "kind": kind, "why": "Use the placeholder"} for quote in quotes]})
        market = await office(tmp_path / str(len(opened)), Models(reviewer=said), files=files)
        opened.append(market)
        proposal = {"kind": "reply", "event": await market.hears("hanna", "What does a pilot cost?"), "text": text, "claims": []}
        return await market.crew.reviewer.read(proposal, aim_at(proposal, market.run._office)), market

    yield make
    for market in opened:
        await market.close()


@pytest.mark.parametrize("text, cents, quotes", REAL)
async def test_the_seven_real_objections_to_our_own_prices_are_dropped(check, text, cents, quotes):
    problems, market = await check(text, cents, quotes)
    assert problems == []
    assert any(line["step"] == "objection dropped" for line in market.trace()), "the trace says that code dropped it"


@pytest.mark.parametrize("text, quote", STOPPED)
async def test_a_price_of_its_own_a_share_and_free_work_are_still_stopped(check, text, quote):
    problems, _ = await check(text, 200000, [quote])
    assert len(problems) == 1


@pytest.mark.parametrize("text", STILL_FINE)
async def test_a_price_without_such_words_still_goes_out(check, text):
    assert (await check(text, 200000, ["$2,000"]))[0] == []


async def test_only_objections_of_the_kind_price_are_dropped(check):
    for kind in ("discount", "free work", "breaks a rule"):
        problems, _ = await check(f"A pilot costs {PILOT}.", 200000, ["A pilot costs [approved: $2,000]"], kind)
        assert len(problems) == 1, kind


async def test_the_reviewer_reads_the_same_rule(check):
    _, market = await check(f"A pilot costs {PILOT}.", 200000, ["$2,000"])
    assert "Never report an amount that stands in [approved: ...]" in market.models.seen("reviewer")
