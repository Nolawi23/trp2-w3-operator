"""G9, step 11: when nobody knows whether something arrived, the owner says so with one yes or no."""

from __future__ import annotations

import pytest

from market import Market, mail, reply


@pytest.fixture
async def lost(tmp_path):
    """A mail went to a service that takes no keys and cannot look anything up, and it never answered."""
    market = await Market(tmp_path, mode="neither").open()
    market.doors["mail"].silent = 1
    result = await market.write(mail("hanna"))
    assert result.status == "unknown"
    market.key = result.key
    yield market
    await market.close()


def question(market):
    [asked] = [item for item in market.open_items() if item["kind"] == "arrived"]
    return asked


async def test_the_question_says_in_full_what_a_yes_and_a_no_do(lost):
    [text] = lost.sent("approvals")
    assert "Did this arrive? Mail 1 to Hanna Lindqvist (Fennel Labs)" in text and "On yes: It arrived. We count it as sent." in text and "On no: It did not arrive. We send it once more, if the rules still allow it." in text
    assert "> Hello Hanna Lindqvist," in text


async def test_yes_means_that_it_arrived(lost):
    await lost.decides(question(lost)["id"], "yes")
    assert lost.action(lost.key)["state"] == "done" and len(lost.sent()) == 1
    await lost.later(days=4)
    assert (await lost.write(mail("hanna", 2))).status == "done", "the sequence goes on"


async def test_no_means_send_it_once_more(lost):
    await lost.decides(question(lost)["id"], "no")
    assert lost.action(lost.key)["state"] == "done" and len(lost.sent()) == 2
    await lost.later(days=1)
    assert len(lost.sent()) == 2


async def test_when_it_is_lost_again_the_owner_is_asked_again(lost):
    lost.doors["mail"].silent = 1
    first = question(lost)["id"]
    await lost.decides(first, "no")
    assert lost.action(lost.key)["state"] == "unknown" and question(lost)["id"] != first


async def test_only_the_owner_decides(lost):
    await lost.changes(fact="away", value=True)
    asked = question(lost)["id"]
    await lost.decides(asked, "no", by="biniam")
    assert lost.action(lost.key)["state"] == "unknown" and len(lost.sent()) == 1 and question(lost)["id"] == asked


async def test_after_an_opt_out_a_no_sends_nothing(lost):
    asked = question(lost)["id"]
    lost.run.leave_alone(person="hanna", because="phone")
    await lost.decides(asked, "no")
    assert len(lost.sent()) == 1 and lost.action(lost.key)["state"] == "refused"


async def test_an_answer_can_be_settled_too_and_then_its_promise_counts(tmp_path):
    market = await Market(tmp_path, mode="neither").open()
    event = await market.hears("hanna")
    market.doors["mail"].silent = 1
    await market.write(reply(event, "I will send it.", promises=[{"text": "Send the example"}]))
    assert market.run.store.one("SELECT count(*) AS n FROM commitments")["n"] == 0
    await market.decides(question(market)["id"], "yes")
    assert [row["text"] for row in market.run.store.every("SELECT text FROM commitments")] == ["Send the example"]
    await market.close()
