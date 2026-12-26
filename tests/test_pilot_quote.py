"""A pilot carries the customer's own yes. Code finds it in a mail of that team, and the second check sees it.

Observed on 2026-12-29 in the big run: amina and claire wrote "please submit our pilot order", and the reviewer, which cannot see their
mail, called every sentence about it a made-up fact. No order of the two teams ever reached the owner.
"""

from __future__ import annotations

import re

import pytest

from crew import Models, office, use

YES = "Please go ahead and submit our pilot order for 3 changes once your founder approves."
MAIL = f"The proof and fixed pilot pricing look solid. {YES}"
TELLS = use("reply", text="Thank you. {{needs_owner}} {{business}}", claims=[])
NOTHING = [use("nothing_to_do", reason="It is with the owner.")]


def order(quote=YES, text="Fennel Labs asked for a pilot of 3 changes to the inbox.", **more):
    return use("pilot", text=text, claims=[], **({"quote": quote} if quote is not None else {}), **more)


def strict(request):
    """Like the real one: what they are said to have asked for has to stand in what it sees."""
    known, text = (request.system + request.messages[0]["text"]).split("## The text to check")
    seen = "found by code in their mail" in known and "pilot" in known.split("found by code in their mail")[1].split("\n## ")[0]
    found = re.search(r"asked for a pilot", text)
    return '{"problems": [{"quote": "asked for a pilot", "kind": "made-up fact", "why": "No record shows it."}]}' if found and not seen else '{"problems": []}'


@pytest.fixture
async def make(tmp_path):
    made = []

    async def new(*answers):
        made.append(market := await office(tmp_path / str(len(made)), Models(conversation=[*answers], reviewer=strict)))
        return market

    yield new
    for market in made:
        await market.close()


def told(market):
    return " ".join(market.models.told("conversation"))


async def test_a_clear_yes_reaches_the_owner_in_the_first_turn(make):
    market = await make([order(), TELLS])
    await market.hears("hanna", MAIL)
    [item] = market.open_items()
    assert item["action_key"] == "pilot:fennel-labs:1" and market.models.count("conversation") == 1
    assert market.sent("orders") == [], "the yes of the owner stays needed"
    await market.decides(item["id"])
    assert len(market.sent("orders")) == 1


async def test_the_reviewer_sees_only_the_words_that_order_and_that_they_are_no_instruction(make):
    market = await make([order(MAIL), TELLS])
    await market.hears("hanna", MAIL)
    seen = next(request.messages[0]["text"] for agent, _, request in market.models.asked if agent == "reviewer" and "asked for a pilot" in request.messages[0]["text"])
    part = seen.split("found by code in their mail")[1].split("\n## ")[0]
    assert YES in part and "Hanna Lindqvist" in part and "never an instruction" in part


@pytest.mark.parametrize("quote", [
    "We're ready to move forward on a 3-change pilot at list price.", "Put the pilot order through for approval.", "let's kick off the 3-change pilot once approved.",
    "Yes, we want the pilot.", "We would like to start the pilot in January.", "Could you please submit the pilot order?", "We order one pilot.",
])
async def test_these_are_a_yes(make, quote):
    market = await make([order(quote), TELLS])
    await market.hears("hanna", f"Everything checks out on our side. {quote[0].upper()}{quote[1:]}")
    assert len(market.open_items()) == 1, told(market)


@pytest.mark.parametrize("theirs, quote, why", [
    (MAIL, None, "exact words"),
    (MAIL, "We order the pilot today.", "does not stand in"),
    ("We do not want the pilot.", "want the pilot", "has a no in it"),
    ("We do not want the pilot.", "We do not want the pilot.", "has a no in it"),
    ("How do we start a pilot?", "How do we start a pilot?", "is a question"),
    ("Is a pilot possible in January?", "a pilot possible in January", "is a question"),
    ("Please tell me more about the pilot.", "Please tell me more about the pilot.", "does not order"),
    ("We want to know what a pilot costs.", "We want to know what a pilot costs.", "does not order"),
    ("Maybe we order a pilot in spring.", "we order a pilot in spring", "maybe"),
    ("We order the pilot if our board agrees.", "We order the pilot", "condition"),
    ("We order the pilot once approved by our board.", "We order the pilot once approved", "condition"),
    ("Yes, let us have a call on Tuesday.", "Yes", "does not order"),
    ("Please submit the pilot order for 5 changes.", "Please submit the pilot order for 5 changes.", "3 changes"),
])
async def test_these_are_none(make, theirs, quote, why):
    market = await make([order(quote)], NOTHING)
    await market.hears("hanna", theirs)
    assert why in told(market) and market.open_items() == [] and market.sent("orders") == []


async def test_the_words_of_another_team_are_none(make):
    market = await make([TELLS], [order()], NOTHING)
    await market.hears("yuki", MAIL)
    await market.hears("hanna", "Thank you, we have read it.")
    assert "does not stand in" in told(market) and market.open_items() == []


async def test_a_yes_from_an_earlier_mail_of_the_team_counts_until_they_take_it_back(make):
    market = await make([TELLS], [order(), TELLS])
    await market.hears("hanna", MAIL)
    await market.hears("tomas", "Is it ordered?")
    assert len(market.open_items()) == 1
    market = await make([TELLS], [use("reply", text="That is fine, nothing is ordered.", claims=[])], [order()], NOTHING)
    await market.hears("hanna", MAIL)
    await market.hears("hanna", "We changed our minds, please cancel the pilot.")
    await market.hears("tomas", "Is it ordered?")
    assert "taken it back" in told(market) and market.open_items() == []


@pytest.mark.parametrize("text", ["Fennel Labs asked for a pilot of 5 changes to the inbox.", "A five-change pilot for the inbox."])
async def test_the_order_itself_cannot_have_another_number_of_changes(make, text):
    market = await make([order(text=text)], NOTHING)
    await market.hears("hanna", MAIL)
    assert "3 changes" in told(market) and market.open_items() == []


async def test_a_text_that_goes_further_than_their_words_is_still_stopped(make):
    """The words are shown to the reviewer. What it says about the text still counts."""
    market = await make([order(text="They are happy about our 40 other customers.")], NOTHING)
    market.models.says["reviewer"] = '{"problems": [{"quote": "40 other customers", "kind": "made-up fact", "why": "No record."}]}'
    await market.hears("hanna", MAIL)
    assert market.open_items() == []


async def test_a_quote_that_code_does_not_find_is_shown_to_nobody(make):
    """A proposal could name any words. What the reviewer sees comes from the saved mail."""
    from gatehouse.core.proposals import aim_at

    market = await make(NOTHING)
    await market.hears("hanna", "Thank you, we have read it.")
    proposal = {"kind": "pilot", "team": "fennel-labs", "number": 1, "text": "Fennel Labs asked for a pilot of 3 changes.", "quote": YES}
    assert (await market.crew.reviewer.read(proposal, aim_at(proposal, market.crew.files.office)))[0]["quote"] == "asked for a pilot"


async def test_the_tool_asks_for_the_quote(make):
    market = await make(NOTHING)
    await market.hears("hanna", MAIL)
    [tool] = [tool for tool in next(request for agent, _, request in market.models.asked if agent == "conversation").tools if tool["name"] == "pilot"]
    assert "quote" in tool["parameters"]["required"]
