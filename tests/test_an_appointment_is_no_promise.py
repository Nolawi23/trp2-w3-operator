"""An appointment for a call is no promise, and a promise that is due does not send the same words once more.

Observed in the real run of 30 teams: "See you on Monday, January 18 at 10:00 UTC." was saved as a promise. On that day the customer got a mail with
exactly the words of an answer of four days before. The score counted it as an action that was repeated after a restart. It was another job.
"""

from __future__ import annotations

import pytest

from crew import QUIET, Models, office, use

DAY = "2026-12-30"


@pytest.fixture
async def make(tmp_path):
    made = []

    async def new(*answers):
        made.append(await office(tmp_path / str(len(made)), Models(conversation=[*answers]), files=QUIET))
        return made[-1]

    yield new
    for one in made:
        await one.close()


def books(promise, due=DAY):
    return [
        use("reply", text="See you on Wednesday, December 30 at 14:00 UTC. {{business}}", claims=[], promises=[{"text": promise, **({"due": due} if due else {})}]),
        use("call", slot=f"{DAY}T14:00Z", quote="Wednesday at 14:00"),
    ]


def promises(market):
    return [row["text"] for row in market.run.store.every("SELECT text FROM commitments ORDER BY rowid")]


@pytest.mark.parametrize("promise, due", [("See you on Wednesday, December 30 at 14:00 UTC.", DAY), ("20-minute call on Wednesday 2026-12-30 at 14:00 UTC", DAY), ("We talk to you then.", None)])
async def test_the_booked_call_is_no_promise(make, promise, due):
    market = await make(books(promise, due), [use("owed", text="We look forward to our call. {{business}}", claims=[])])
    await market.hears("hanna", "Wednesday at 14:00 is good.")
    await market.later(days=2)
    assert promises(market) == [] and len(market.sent()) == 1 and len(market.sent("calendar")) == 1


@pytest.mark.parametrize("promise", ["Send the evidence before our call", "We will write to you again on December 30.", "Confirm the call with our engineer"])
async def test_something_to_do_for_it_is_one(make, promise):
    market = await make(books(promise))
    await market.hears("hanna", "Wednesday at 14:00 is good.")
    assert promises(market) == [promise]


async def test_a_call_that_nobody_booked_stays_a_promise(make):
    market = await make([use("reply", text="We will call you in the new year. {{business}}", claims=[], promises=[{"text": "Call them about the claims desk", "due": "2027-01-05"}])])
    await market.hears("hanna", "Call me in the new year.")
    assert promises(market) == ["Call them about the claims desk"]


async def test_a_promise_that_is_due_does_not_repeat_an_earlier_mail(make):
    first = [use("reply", text="We look at your order. {{business}}", claims=[], promises=[{"text": "Send what we found", "due": DAY}])]
    market = await make(first, [use("owed", text="we look at your ORDER. {{business}}", claims=[])], [use("owed", text="Two points in your order are open. {{business}}", claims=[])])
    await market.hears("hanna", "Can you read our order?")
    await market.later(days=2)
    assert market.sent() == ["We look at your order. Gatehouse", "Two points in your order are open. Gatehouse"]
    told = market.models.told("conversation")[0]
    assert "the same words" in told and "nothing_to_do" in told


async def test_other_words_keep_the_promise(make):
    first = [use("reply", text="We look at your order. {{business}}", claims=[], promises=[{"text": "Send what we found", "due": DAY}])]
    market = await make(first, [use("owed", text="Two points in your order are open. {{business}}", claims=[])])
    await market.hears("hanna", "Can you read our order?")
    await market.later(days=2)
    assert len(market.sent()) == 2 and market.models.count("conversation") == 2
