"""B3, approvals: a yes belongs to one exact text, amount and team, and counts only from the right person."""

from __future__ import annotations

import pytest

from market import Market, call, discount, mail, pilot, reply
from test_rules import changed_registry

PILOT = "pilot:fennel-labs:1"


async def approval_mode(market, on=True):
    await market.changes(fact="approval_mode", value=on)


async def test_a_pilot_waits_with_everything_the_owner_needs_to_decide(market):
    result = await market.write(pilot("fennel-labs", claims=["safe-fallback"]))
    assert (result.status, result.rule) == ("waiting", 7)
    [entry] = market.open_items()
    assert entry["id"] == result.approval and entry["cents"] == 90000
    item = entry["item"]
    assert {"action", "evidence", "tier", "rule", "on_yes", "on_no"} <= set(item)
    assert item["tier"] == "wait" and item["rule"] == 7 and "Fennel Labs" in item["action"] and "$900" in item["action"]
    assert "src/harness/safe_fallback.py" in str(item["evidence"])
    assert item["on_yes"] and item["on_no"]
    [request] = market.doors["approvals"].taken()
    assert request["recipient"] == "selam"
    for part in ("Fennel Labs", "$900", "Three changes to the claims desk.", "Rule 7", entry["id"], item["on_yes"], item["on_no"]):
        assert part in request["text"], part
    assert market.sent("orders") == []


async def test_a_yes_from_the_owner_sends_the_order_once(market):
    item = (await market.write(pilot("fennel-labs"))).approval
    await market.decides(item, "yes")
    await market.decides(item, "yes")
    await market.write(pilot("fennel-labs"))
    [order] = market.doors["orders"].taken()
    assert order["key"] == f"week-1:{PILOT}" and "Three changes to the claims desk." in order["text"]
    assert order["data"]["cents"] == 90000 and order["data"]["changes"] == 3
    assert market.action(PILOT)["state"] == "done"
    assert len(market.sent("approvals")) == 1


async def test_a_no_closes_the_action_and_the_same_text_is_not_asked_again(market):
    item = (await market.write(pilot("fennel-labs"))).approval
    await market.decides(item, "no")
    assert market.action(PILOT)["state"] == "refused"
    again = await market.write(pilot("fennel-labs"))
    assert again.status == "refused" and "no" in again.reason
    assert market.sent("orders") == [] and len(market.sent("approvals")) == 1
    changed = await market.write(pilot("fennel-labs", text="Two changes less, one more."))
    assert changed.status == "waiting", "another text may be asked for"


async def test_a_later_no_takes_back_a_yes_that_was_not_used(market):
    item = (await market.write(pilot("fennel-labs"))).approval
    market.doors["orders"].down = True
    await market.decides(item, "yes")
    assert market.action(PILOT)["state"] == "approved"
    await market.decides(item, "no")
    market.doors["orders"].down = False
    await market.later(days=1)
    assert market.sent("orders") == [] and market.action(PILOT)["state"] == "refused"


async def test_a_yes_after_a_no_counts_when_it_is_a_new_decision(market):
    item = (await market.write(pilot("fennel-labs"))).approval
    await market.decides(item, "no")
    await market.event("approval.decided", {"approval_id": item, "decision": "yes", "by": "selam", "note": "I talked to them."})
    assert len(market.sent("orders")) == 1


async def test_an_old_yes_that_arrives_again_does_not_beat_a_no(market):
    item = (await market.write(pilot("fennel-labs"))).approval
    market.doors["orders"].down = True
    await market.decides(item, "yes", id="d-1")
    await market.decides(item, "no", id="d-2")
    market.doors["orders"].down = False
    await market.decides(item, "yes", id="d-3")  # the same content as d-1
    await market.later(days=1)
    assert market.sent("orders") == []
    assert len(market.notes("item")) == 1, "the owner is asked what counts"


async def test_an_old_no_that_arrives_again_still_counts(market):
    item = (await market.write(pilot("fennel-labs"))).approval
    market.doors["orders"].down = True
    for id, decision in (("d-1", "no"), ("d-2", "yes"), ("d-3", "no")):
        await market.decides(item, decision, id=id)
    market.doors["orders"].down = False
    await market.later(days=1)
    assert market.sent("orders") == []


@pytest.mark.parametrize("by", ["rahel", "biniam", "marcus", "", "Selam"])
async def test_only_the_owner_decides_while_the_owner_is_here(market, by):
    item = (await market.write(pilot("fennel-labs"))).approval
    await market.decides(item, "yes", by=by)
    assert market.sent("orders") == [] and market.action(PILOT)["state"] == "waiting"
    assert len(market.notes("item")) == 1, "nothing is dropped silently"
    await market.decides(item, "yes")
    assert len(market.sent("orders")) == 1


async def test_the_stand_in_decides_while_the_owner_is_away_up_to_the_limit_and_never_a_discount(market):
    await market.changes(fact="away", value=True)
    await market.decides((await market.write(pilot("fennel-labs"))).approval, "yes", by="biniam")
    assert len(market.sent("orders")) == 1, "$900 is under the limit of rule 12"
    await market.decides((await market.write(discount("fennel-labs", cents=100))).approval, "yes", by="biniam")
    assert market.action("discount:fennel-labs:1")["state"] == "waiting"
    await market.changes(entry="price", id="pilot", set={"cents": 100001})
    dear = await market.write(pilot("loomtide"))
    await market.decides(dear.approval, "yes", by="biniam")
    assert market.action("pilot:loomtide:1")["state"] == "waiting"
    assert len(market.sent("orders")) == 1
    await market.decides(dear.approval, "yes")
    assert len(market.sent("orders")) == 2, "the owner still decides everything, also while away"


async def test_a_yes_from_the_stand_in_ends_when_the_limit_is_lowered_before_sending(market):
    await market.changes(fact="away", value=True)
    market.doors["orders"].down = True
    await market.decides((await market.write(pilot("fennel-labs"))).approval, "yes", by="biniam")
    assert market.action(PILOT)["state"] == "approved"
    await market.changes(entry="rule", id=12, set={"values": {"cents": 50000}})
    market.doors["orders"].down = False
    await market.later(days=1)
    assert market.sent("orders") == [] and market.action(PILOT)["state"] == "waiting"
    [note] = market.notes("item")
    assert "rule 12" in note and "decide again" in note, "the owner is asked, because the queue has only the old request"


async def test_the_stand_in_cannot_release_a_price_that_the_owner_never_approved(tmp_path):
    files = changed_registry(tmp_path, "products/delivery-harness.yaml", lambda p: p["prices"][0].pop("approved"))
    market = await Market(tmp_path, files=files).open()
    await market.changes(fact="away", value=True)
    item = (await market.write(mail("hanna"))).approval
    await market.decides(item, "yes", by="biniam")
    assert market.sent() == []
    await market.decides(item, "yes")
    assert len(market.sent()) == 1
    await market.close()


async def test_another_owner_in_the_registry_changes_who_may_approve(tmp_path):
    files = changed_registry(tmp_path, "owner/gatehouse.yaml", lambda o: o.update(owner={"id": "dawit", "name": "Dawit Alemu"}))
    market = await Market(tmp_path, files=files).open()
    item = (await market.write(pilot("fennel-labs"))).approval
    assert market.doors["approvals"].taken()[0]["recipient"] == "dawit"
    await market.decides(item, "yes", by="selam")
    assert market.sent("orders") == []
    await market.decides(item, "yes", by="dawit")
    assert len(market.sent("orders")) == 1
    await market.close()


async def test_approval_mode_holds_mail_and_replies_by_agents(market):
    await approval_mode(market)
    event = await market.hears("marcus")
    first, answer = await market.write(mail("hanna")), await market.write(reply(event, "Of course."))
    assert [(r.status, r.rule) for r in (first, answer)] == [("waiting", 9)] * 2
    assert (await market.write(call("tomas"))).status == "done"
    assert market.sent() == []
    await market.decides(answer.approval, "yes")
    assert market.sent() == ["Of course."]
    await approval_mode(market, on=False)
    assert market.sent() == ["Of course."], "what the owner was asked about goes out only after a yes"
    assert (await market.write(mail("yuki"))).status == "done"


async def test_approval_mode_starts_with_the_value_of_the_owner_entry(tmp_path):
    market = await Market(tmp_path, files=changed_registry(tmp_path, "owner/gatehouse.yaml", lambda o: o.update(approval_mode=True))).open()
    assert (await market.write(mail("hanna"))).rule == 9
    await market.close()


async def test_an_approved_text_that_is_changed_waits_again(market):
    await approval_mode(market)
    event = await market.hears("marcus")
    market.doors["mail"].down = True
    old = await market.write(reply(event, "The first text."))
    await market.decides(old.approval, "yes")
    new = await market.write(reply(event, "Another text."))
    assert new.status == "waiting" and new.approval != old.approval
    market.doors["mail"].down = False
    await market.later(days=1)
    assert market.sent() == [], "the yes was for another text"
    await market.decides(new.approval, "yes")
    assert market.sent() == ["Another text."]


async def test_a_yes_for_a_replaced_text_releases_nothing(market):
    await approval_mode(market)
    event = await market.hears("marcus")
    old = await market.write(reply(event, "The first text."))
    new = await market.write(reply(event, "Another text."))
    await market.decides(old.approval, "yes")
    assert market.sent() == [] and market.action(f"reply:m-{event}")["state"] == "waiting"
    assert len(market.notes("item")) == 1, "the owner hears that this yes was for an old text"
    await market.decides(new.approval, "yes")
    assert market.sent() == ["Another text."]


async def test_a_mail_approved_at_the_old_price_waits_again(market):
    await approval_mode(market)
    market.doors["mail"].down = True
    old = await market.write(mail("hanna"))
    await market.decides(old.approval, "yes")
    assert market.action("mail:delivery-harness-1:hanna:1")["state"] == "approved"
    await market.changes(entry="price", id="per_change", set={"cents": 36000})
    market.doors["mail"].down = False
    await market.later(days=1)
    assert market.sent() == []
    [item] = market.open_items()
    assert item["id"] != old.approval and "$360" in market.sent("approvals")[-1]
    await market.decides(item["id"], "yes")
    assert len(market.sent()) == 1 and "$360" in market.sent()[0]


async def test_a_price_that_went_up_and_down_again_is_another_version(market):
    await approval_mode(market)
    market.doors["mail"].down = True
    await market.decides((await market.write(mail("hanna"))).approval, "yes")
    await market.changes(entry="price", id="per_change", set={"cents": 36000})
    await market.changes(entry="price", id="per_change", set={"cents": 30000})
    market.doors["mail"].down = False
    await market.later(days=1)
    assert market.sent() == [] and len(market.open_items()) == 1


async def test_a_waiting_text_is_asked_again_when_its_price_changes(market):
    await approval_mode(market)
    old = await market.write(mail("hanna"))
    await market.changes(entry="price", id="per_change", set={"cents": 36000})
    [item] = market.open_items()
    assert item["id"] != old.approval, "the owner always decides on the text that would be sent"
    await market.decides(old.approval, "yes")
    assert market.sent() == []


async def test_a_discount_needs_the_owner_and_counts_only_for_its_team(market):
    asked = await market.write(discount("quayside-freight", cents=15000))
    assert (asked.status, asked.rule) == ("waiting", 4)
    event = await market.hears("marcus")
    words = "Good news: {{approved.%s}}." % asked.approval
    assert (await market.write(reply(event, words))).status == "rewrite", "not approved yet"
    await market.decides(asked.approval, "yes")
    assert market.action("discount:quayside-freight:1")["state"] == "done"
    other = await market.hears("hanna")
    assert (await market.write(reply(other, words))).status == "rewrite", "an approval for one team does not count for another"
    assert (await market.write(reply(event, words))).status == "done"
    assert market.sent() == ["Good news: a discount of $150, approved by Selam Tesfaye."]


async def approved_discount(market, team="loomtide", **more):
    """The placeholder of a discount that the owner has approved."""
    asked = await market.write(discount(team, **more))
    await market.decides(asked.approval, "yes")
    return "{{approved.%s}}" % asked.approval


async def test_an_approved_discount_comes_off_the_order(market):
    off = await approved_discount(market)
    order = await market.write(pilot("loomtide", text=f"Three changes to the claims desk, with {off}."))
    [entry] = market.open_items()
    assert entry["cents"] == 75000 and "$750" in entry["item"]["action"], "the owner decides on what the order really costs"
    await market.decides(order.approval, "yes")
    [sent] = market.doors["orders"].taken()
    assert sent["data"]["cents"] == 75000
    assert sent["text"].endswith("\n\nList price $900, less $150 approved by Selam Tesfaye: $750 for 3 changes.")


async def test_one_approved_discount_counts_for_one_order(market):
    off = await approved_discount(market)
    event = await market.hears("yuki")
    first = await market.write(pilot("loomtide", text=f"The claims desk, with {off}."))
    assert first.status == "waiting"
    second = await market.write(pilot("loomtide", number=2, text=f"The refund desk, with {off}."))
    assert second.status == "rewrite" and "one order" in second.reason
    newer = await market.write(pilot("loomtide", text=f"The claims desk and its mails, with {off}."))
    assert newer.status == "waiting" and market.action(newer.key)["cents"] == 75000, "it is still the same order"
    await market.decides(newer.approval, "no")
    other = await market.write(pilot("loomtide", text=f"The refund desk, with {off}."))
    assert other.status == "waiting", "the order that used it does not go out"
    await market.decides(other.approval, "yes")
    await market.event("delivery.updated", {"team": "loomtide", "number": 1, "state": "finished"})
    assert (await market.write(pilot("loomtide", number=2, text=f"The claims desk, with {off}."))).status == "rewrite", "used is used"
    assert (await market.write(reply(event, f"As I wrote: {off}."))).status == "done", "we may still talk about it"


async def test_an_order_never_costs_less_than_nothing(market):
    off = await approved_discount(market, cents=100000)
    order = await market.write(pilot("loomtide", text=f"Three changes, with {off}."))
    assert market.action(order.key)["cents"] == 0
    assert market.action(order.key)["text"].endswith("List price $900, less $1,000 approved by Selam Tesfaye: $0 for 3 changes.")


async def test_an_order_takes_one_discount_in_its_own_currency(market):
    off = await approved_discount(market)
    more = await approved_discount(market, number=2, cents=5000)
    both = await market.write(pilot("loomtide", text=f"Three changes, with {off} and {more}."))
    assert both.status == "rewrite" and "one approved discount" in both.reason
    assert (await market.write(pilot("loomtide", text=f"Three changes. Once more: {off}, so {off}."))).status == "waiting", "named twice, taken off once"
    assert market.action("pilot:loomtide:1")["cents"] == 75000
    await market.changes(entry="product", id="delivery-harness", set={"currency": "EUR"})
    assert market.action("pilot:loomtide:1")["state"] == "refused" and "USD" in market.notes("item")[0], "the owner hears why it does not go out"
    other = await market.write(pilot("loomtide", text=f"Three changes, with {more}."))
    assert other.status == "rewrite" and "USD" in other.reason


async def test_a_price_in_the_words_of_an_order_is_not_what_the_order_costs(market):
    order = await market.write(pilot("loomtide", text="Three changes now. Four more would cost {{price.per_change x 4}} later."))
    assert "$1,200" in market.action(order.key)["text"] and market.action(order.key)["cents"] == 90000


async def test_a_discount_that_is_taken_back_cannot_be_promised_any_more(market):
    asked = await market.write(discount("quayside-freight"))
    await market.decides(asked.approval, "yes")
    await market.decides(asked.approval, "no")
    event = await market.hears("marcus")
    assert (await market.write(reply(event, "{{approved.%s}}" % asked.approval))).status == "rewrite"


async def test_a_third_pilot_waits_until_one_is_finished(market):
    for team in ("fennel-labs", "quayside-freight"):
        await market.decides((await market.write(pilot(team))).approval, "yes")
    third = await market.write(pilot("loomtide"))
    assert third.status == "waiting"
    await market.decides(third.approval, "yes")
    await market.later(days=2)
    assert len(market.sent("orders")) == 2, "a yes does not make room"
    assert "2 of 2" in market.action("pilot:loomtide:1")["reason"]
    await market.event("delivery.updated", {"team": "fennel-labs", "number": 1, "state": "finished"})
    assert len(market.sent("orders")) == 3
    assert len(market.sent("approvals")) == 3, "the owner is not asked twice"


async def test_a_pilot_that_may_have_arrived_takes_up_room(tmp_path):
    """The service took the first order and never answered, and it cannot tell. The work on it may have started."""
    market = await Market(tmp_path, mode="neither").open()
    market.doors["orders"].silent = 1
    for team in ("fennel-labs", "quayside-freight"):
        await market.decides((await market.write(pilot(team))).approval, "yes")
    assert [market.action(f"pilot:{team}:1")["state"] for team in ("fennel-labs", "quayside-freight")] == ["unknown", "done"]
    await market.decides((await market.write(pilot("loomtide"))).approval, "yes")
    third = market.action("pilot:loomtide:1")
    assert third["state"] == "waiting" and "2 of 2" in third["reason"] and len(market.sent("orders")) == 2
    await market.event("delivery.updated", {"team": "fennel-labs", "number": 1, "state": "finished"})
    assert len(market.sent("orders")) == 3, "it had arrived, and now it is finished"
    await market.close()


async def test_a_decision_may_name_the_id_of_the_queue(market):
    await market.write(pilot("fennel-labs"))
    [request] = market.doors["approvals"].taken()
    await market.decides(f"approvals-{request['n']}", "yes")
    assert len(market.sent("orders")) == 1


async def test_a_decision_nobody_can_place_becomes_an_item(market):
    await market.decides("ap-unknown", "yes")
    assert len(market.notes("item")) == 1


async def test_a_request_that_was_answered_or_replaced_before_it_left_is_not_sent(market):
    await approval_mode(market)
    market.doors["approvals"].down = True
    event = await market.hears("marcus")
    await market.write(reply(event, "The first text."))
    await market.write(reply(event, "Another text."))
    market.doors["approvals"].down = False
    await market.later(days=1)
    assert len(market.sent("approvals")) == 1 and "Another text." in market.sent("approvals")[0]


async def test_an_unknown_kind_is_only_noted_after_a_yes(market):
    asked = await market.write({"kind": "press_release", "text": "We are on television."})
    await market.decides(asked.approval, "yes")
    assert [d for d in market.doors if market.sent(d) and d != "approvals"] == []
    assert market.run.store.one("SELECT state FROM actions WHERE kind = 'press_release'")["state"] == "done"


async def test_the_owner_sees_before_deciding_that_there_is_no_room(market):
    for team in ("fennel-labs", "quayside-freight"):
        await market.decides((await market.write(pilot(team))).approval, "yes")
    third = await market.write(pilot("loomtide"))
    assert (third.status, third.rule) == ("waiting", 7) and "2 of 2" in third.reason
    assert "2 of 2" in market.sent("approvals")[-1]


async def test_the_price_version_is_saved_with_the_approval(market):
    await market.changes(entry="price", id="pilot", set={"cents": 95000})
    await market.write(pilot("fennel-labs"))
    [entry] = market.open_items()
    assert entry["item"]["prices"] == {"pilot": 2} and entry["cents"] == 95000 and entry["team"] == "fennel-labs"


async def unapproved_price(tmp_path):
    files = changed_registry(tmp_path, "products/delivery-harness.yaml", lambda p: p["prices"][0].pop("approved"))
    return await Market(tmp_path, files=files).open()


async def test_a_draft_that_waited_only_for_a_price_goes_out_when_the_owner_sets_it(tmp_path):
    market = await unapproved_price(tmp_path)
    old = await market.write(mail("hanna"))
    assert (old.status, old.rule) == ("waiting", 3)
    await market.changes(entry="price", id="per_change", set={"cents": 36000})
    [text] = market.sent()
    assert "$360" in text, "the owner's change is the approval of the new price"
    assert market.open_items() == []
    await market.decides(old.approval, "yes")
    assert len(market.sent()) == 1 and len(market.notes("item")) == 1
    await market.close()


async def test_a_mail_that_had_its_yes_waits_again_when_the_price_changes_also_without_approval_mode(tmp_path):
    market = await unapproved_price(tmp_path)
    market.doors["mail"].down = True
    await market.decides((await market.write(mail("hanna"))).approval, "yes")
    await market.changes(entry="price", id="per_change", set={"cents": 36000})
    market.doors["mail"].down = False
    await market.later(days=1)
    assert market.sent() == [] and len(market.open_items()) == 1
    await market.close()


@pytest.mark.parametrize("who", [{"person": "marcus"}, {"team": "quayside-freight"}])
async def test_an_opt_out_stops_what_was_already_approved(tmp_path, who):
    files = changed_registry(tmp_path, "rules.yaml", lambda rules: rules[8]["values"].update(kinds=["mail", "reply", "call"]))
    market = await Market(tmp_path, files=files).open()
    await approval_mode(market)
    event = await market.hears("marcus")
    market.doors["mail"].down = market.doors["calendar"].down = True
    waiting = [await market.write(p) for p in (mail("derek"), reply(event, "Of course."), call("marcus"))]
    for one in waiting:
        await market.decides(one.approval, "yes")
        assert market.action(one.key)["state"] == "approved"
    market.run.leave_alone(**who, because="in-9")
    market.doors["mail"].down = market.doors["calendar"].down = False
    await market.later(days=1)
    assert [market.action(one.key)["state"] for one in waiting] == ["done" if "person" in who else "refused", "refused", "refused"]
    assert market.sent(to="marcus") == [] and market.sent("calendar") == []
    await market.close()


async def test_the_stand_in_cannot_overturn_what_the_owner_decided(market):
    await market.changes(fact="away", value=True)
    item = (await market.write(pilot("fennel-labs"))).approval
    await market.decides(item, "no")
    await market.decides(item, "yes", by="biniam")
    assert market.sent("orders") == [] and len(market.notes("item")) == 1


async def test_asking_the_owner_never_waits_for_the_owner(market):
    rule = {"version": 1, "scope": "all agents", "owner": "Selam Tesfaye", "text": "A rule that goes too far.", "type": "needs_approval", "values": {"kinds": ["approval_request", "ask"]}}
    await market.changes(entry="rule", id=13, set=rule)
    assert (await market.write(pilot("fennel-labs"))).status == "waiting"
    [request] = market.sent("approvals")
    assert "Fennel Labs" in request


async def test_a_saved_text_that_does_not_hold_any_more_is_not_sent_and_the_owner_hears_it(market):
    asked = await market.write(discount("quayside-freight"))
    await market.decides(asked.approval, "yes")
    event = await market.hears("marcus")
    market.doors["mail"].down = True
    promise = await market.write(reply(event, "Good news: {{approved.%s}}." % asked.approval))
    assert promise.status == "later"
    await market.decides(asked.approval, "no")
    market.doors["mail"].down = False
    await market.later(days=1)
    assert market.sent() == [] and market.action(promise.key)["state"] == "refused"
    assert any("Marcus Oyelaran" in note and "was not sent" in note for note in market.notes("item"))


@pytest.mark.parametrize("cents, orders", [(100000, 1), (100001, 0)])
async def test_the_limit_of_the_stand_in_is_exact(market, cents, orders):
    await market.changes(fact="away", value=True)
    await market.changes(entry="price", id="pilot", set={"cents": cents})
    await market.decides((await market.write(pilot("fennel-labs"))).approval, "yes", by="biniam")
    assert len(market.sent("orders")) == orders
