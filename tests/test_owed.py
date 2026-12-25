"""G9, step 4: one message that we owe somebody, and the marks that keep our own mail away."""

from __future__ import annotations

import pytest

from market import call, discount, mail, pilot, reply

PROMISE = {"text": "Send an example", "due": "2026-12-30"}


async def promised(market, person="hanna"):
    event = await market.hears(person)
    key = (await market.write(reply(event, "I will send you an example.", promises=[PROMISE]))).key
    return {"kind": "owed", "answers": f"promise:1:{key}", "text": "Here is the example that I promised."}


async def test_a_promise_is_kept_with_one_message(market):
    owed = await promised(market)
    first, again = await market.write(owed), await market.write({**owed, "text": "Here it is again."})
    assert first.status == "done" and first.key == again.key and first.key.startswith("owed:promise%3A1%3Areply")
    assert market.sent(to="hanna")[-1] == "Here is the example that I promised." and len(market.sent(to="hanna")) == 2
    assert market.run.store.one("SELECT kept_at FROM commitments")["kept_at"], "the promise is marked as kept"


async def test_a_decision_is_told_to_the_person_who_asked(market):
    asked = await market.write(discount("fennel-labs"))
    await market.decides(asked.approval, "no", id="d-1")
    owed = {"kind": "owed", "answers": f"decision:{asked.approval}", "text": "{{owner.name}} said no to that. The price stays {{price.per_change}}."}
    assert (await market.write(owed)).status == "refused", "nobody of this team ever wrote, so nobody is owed an answer"
    await market.hears("tomas", "Can you do it for less?")
    assert (await market.write(owed)).status == "done"
    assert market.sent(to="tomas") == ["Selam Tesfaye said no to that. The price stays $300."]


async def test_an_update_of_an_order_goes_to_the_person_behind_the_order(market):
    event = await market.hears("priya", "Yes, please start.")
    from gatehouse.core.proposals import Origin
    waiting = await market.run.perform(pilot("fennel-labs"), Origin(agent="conversation", trigger=event))
    await market.decides(waiting.approval)
    await market.hears("hanna", "I am new here.")
    await market.event("delivery.updated", {"team": "fennel-labs", "number": 1, "state": "working"}, "del-1")
    assert (await market.write({"kind": "owed", "answers": "delivery:del-1", "text": "The first change is in work."}, agent="pilot")).status == "done"
    assert market.sent(to="priya") == ["The first change is in work."]


async def test_every_rule_about_contacts_holds_for_it(market):
    owed = await promised(market)
    await market.changes(fact="approval_mode", value=True)
    waiting = await market.write(owed)
    assert (waiting.status, waiting.rule) == ("waiting", 9)
    market.run.leave_alone(team="fennel-labs", because="in-9")
    await market.decides(waiting.approval)
    assert market.action(waiting.key)["state"] == "refused" and len(market.sent(to="hanna")) == 1


@pytest.mark.parametrize("answers", ["promise:7:reply:x", "decision:ap-0", "delivery:none", "birthday:hanna"])
async def test_nothing_is_owed_without_a_reason_that_we_know(market, answers):
    assert (await market.write({"kind": "owed", "answers": answers, "text": "Hello again."})).status == "refused"
    assert market.sent() == []


async def test_a_hold_makes_everything_wait_for_the_owner_until_the_owner_lifts_it(market):
    market.run.contacts.mark("hold", team="fennel-labs", because="Rahel says that they are a customer", source="in-1")
    event = await market.hears("hanna")
    for proposal in (mail("tomas"), reply(event), call("priya")):
        result = await market.write(proposal)
        assert result.status == "waiting" and "customer" in result.reason, proposal
    assert (await market.write(mail("ines"))).status == "done", "other teams are not held"
    assert (await market.changes(fact="lift_hold", value="fennel-labs", by="biniam"))["status"] == "handled"
    assert (await market.write(reply(await market.hears("tomas")))).status == "waiting", "only the owner lifts it"
    await market.changes(fact="lift_hold", value="fennel-labs")
    assert (await market.write(reply(await market.hears("priya")))).status == "done"


@pytest.mark.parametrize("what", ["declined", "handed"])
async def test_who_said_no_or_is_with_the_owner_gets_no_mail_of_a_sequence_but_an_answer(market, what):
    await market.write(mail("hanna"))
    market.run.contacts.mark(what, person="hanna", because="not for us", source="in-1")
    await market.later(days=4)
    assert (await market.write(mail("hanna", 2))).status == "refused"
    assert (await market.write(reply(await market.hears("hanna", "One question after all.")))).status == "done"
