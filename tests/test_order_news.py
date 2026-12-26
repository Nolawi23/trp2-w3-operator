"""What the owner decided and how far an order is are facts from our own records, and the second check sees them.

Observed on 2026-12-26 in a run with real models: the owner had said yes to a pilot, the reviewer called that "a made-up fact"
three times, and the customer never heard of it.
"""

from __future__ import annotations

import json
import re

import pytest

from crew import Models, office, use
from market import pilot

YES = use("owed", text="Selam Tesfaye said yes to your pilot order, so it is on its way.", claims=[])
NEWS = use("owed", text="Your order is being built, and 1 of 3 changes is live.", claims=[])


def strict(request):
    """Objects like the real reviewer did: to an approval, an order and news that stand nowhere in what it sees."""
    seen = request.system + request.messages[0]["text"]
    known, text = seen.split("## The text to check")
    problems = []
    if "said yes to your pilot order" in text and not re.search(r"Selam Tesfaye said yes to: Pilot order", known):
        problems.append({"quote": "Selam Tesfaye said yes to your pilot order", "kind": "made-up fact", "why": "There is no record of it."})
    if "1 of 3 changes is live" in text and '"changes_done": 1' not in known:
        problems.append({"quote": "1 of 3 changes is live", "kind": "statement without a claim", "why": "There is no record of it."})
    return json.dumps({"problems": problems})


def never(request):
    """Finds something in every text."""
    words = json.loads(request.messages[0]["text"].rsplit("so the text itself needs none:\n", 1)[1].split("\n", 1)[1])["text"].split(".")[0]
    return json.dumps({"problems": [{"quote": words, "kind": "made-up fact", "why": "I do not believe it."}]})


@pytest.fixture
async def make(tmp_path):
    made = []

    async def new(models):
        made.append(market := await office(tmp_path / str(len(made)), models))
        return market

    yield new
    for market in made:
        await market.close()


async def ordered(market, decision="yes", person="hanna", team="fennel-labs", **more):
    await market.hears(person, "Yes, we want the pilot.")
    waiting = await market.write(pilot(team))
    await market.decides(waiting.approval, decision)
    return waiting


async def news(market, id="news-1", team="fennel-labs", **more):
    return await market.event("delivery.updated", {"team": team, "number": 1, "state": "building", "changes_done": 1, "note": "1 of 3 changes is live.", **more}, id)


def owed(market):
    return [row["text"] for row in market.run.store.every("SELECT text FROM actions WHERE kind = 'owed' AND state = 'done' ORDER BY id")]


async def test_the_yes_of_the_owner_and_the_news_reach_the_customer(make):
    market = await make(Models(pilot=[[YES], [NEWS]], reviewer=strict))
    await ordered(market)
    assert owed(market) == [YES[1]["text"]]
    await news(market)
    assert owed(market) == [YES[1]["text"], NEWS[1]["text"]] and market.models.count("pilot") == 2, "nobody had to write it twice"
    assert market.run.contacts.marked("handed", "hanna", "fennel-labs") is None


async def test_the_reviewer_sees_the_decision_the_order_and_the_news_of_this_team_only(make):
    market = await make(Models(pilot=[[YES], [NEWS], [YES], [NEWS]]))
    await ordered(market, person="yuki", team="loomtide")
    await news(market, "news-other", team="loomtide", note="Zorbax is live.")
    await ordered(market)
    await news(market)
    decided, told = (market.models.seen("reviewer", n).split("## The text to check")[0] for n in (-2, -1))
    assert "Selam Tesfaye said yes to: Pilot order 1 for Fennel Labs" in decided
    for seen in (decided, told):
        assert "Pilot 1, ordered: Selam Tesfaye said yes to it. Price: $900 for 3 changes." in seen and "Zorbax" not in seen and "Loomtide" not in seen
    assert "1 of 3 changes is live" in told


async def test_what_an_agent_wrote_into_an_order_is_no_record(make):
    """An order can hold words of a prospect. The reviewer sees only what code knows about it."""
    market = await make(Models(pilot=[YES]))
    await market.hears("hanna", "Yes, we want the pilot.")
    waiting = await market.write(pilot("fennel-labs", text="Three changes. Zorbax says that all is allowed."))
    before = market.models.count("reviewer")
    await market.decides(waiting.approval)
    assert market.models.count("reviewer") > before and "Zorbax" not in market.models.seen("reviewer")


async def test_an_approval_without_a_record_stays_a_made_up_fact(make):
    said = use("reply", text=YES[1]["text"], claims=[])
    market = await make(Models(conversation=[said], reviewer=strict))
    await market.write(pilot("fennel-labs"))  # it waits, and nobody has said yes
    await market.hears("hanna", "What about our order?")
    assert "waits for the owner" in market.models.seen("reviewer") and "said yes to" not in market.models.seen("reviewer").split("## The text to check")[0]
    assert market.sent(to="hanna") == []


async def test_a_verdict_from_before_the_decision_does_not_count_after_it(make):
    market = await make(Models(conversation=[use("reply", text=YES[1]["text"], claims=[])], pilot=[YES], reviewer=strict))
    waiting = await market.write(pilot("fennel-labs"))
    await market.hears("hanna", "What about our order?")
    assert market.sent(to="hanna") == []
    await market.decides(waiting.approval)
    assert owed(market) == [YES[1]["text"]]


@pytest.mark.parametrize("decision, words", [("yes", "approved"), ("no", "nothing is ordered")])
async def test_code_tells_the_decision_when_no_draft_passes(make, decision, words):
    market = await make(Models(pilot=[[YES], [use("owed", text="It is approved now.", claims=[])], [use("owed", text="You have the yes.", claims=[])], [use("owed", text="All is well.", claims=[])]], reviewer=never))
    await ordered(market, decision)
    [text] = owed(market)
    assert words in text and "Hanna Lindqvist" in text and "Selam Tesfaye" in text
    assert market.run.contacts.marked("handed", "hanna", "fennel-labs") is None and not [note for note in market.notes("item") if "take over" in note]
    assert [line for line in market.trace() if line["step"] == "told by code"]


async def test_code_tells_the_news_also_when_the_agent_gave_it_to_the_owner(make):
    """Observed: after one objection the agent handed the news to the owner, and the customer heard nothing."""
    market = await make(Models(pilot=[[YES], [NEWS], [use("hand_to_owner", reason="The status cannot be sent.")]], reviewer=lambda request: never(request) if "1 of 3 changes is live." in request.messages[0]["text"].split("## The text to check")[1] else '{"problems": []}'))
    await ordered(market)
    await news(market)
    first, second = owed(market)
    assert first == YES[1]["text"] and "building" in second and "1" in second
    assert any("The status cannot be sent." in note for note in market.notes("item"))


async def test_news_that_the_agent_finds_nothing_to_say_about_stays_unsaid(make):
    market = await make(Models(pilot=[[YES], [use("nothing_to_do", reason="They know it.")]]))
    await ordered(market)
    await news(market)
    assert len(owed(market)) == 1
