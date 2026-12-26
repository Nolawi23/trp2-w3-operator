"""What the doors send to the world, and what they do with every answer. `observed`: seen in the practice runs. `assumed`: our reading, not seen yet."""

from __future__ import annotations

import json

import pytest

from test_simhours_fake import TOKEN, time_limit  # noqa: F401
from test_simhours_place import Place

SLOT = "2026-12-25T10:00Z"  # p-d3-1000, three days after the first day


@pytest.fixture
async def place(tmp_path):
    place = await Place(tmp_path).open()
    yield place
    await place.close()


def reply(event, text="Yes, we can.", **more):
    return {"kind": "reply", "event": event, "text": text, **more}


def pilot(team="k1", number=1, text="Start in week-2: the order desk.", **more):
    return {"kind": "pilot", "team": team, "number": number, "text": text, **more}


# --- mail ---


async def test_a_reply_goes_to_the_mail_channel_of_this_person_with_its_evidence_observed(place):
    event = await place.hears(subject="Our plan")
    done = await place.write(reply(event, "Every merge runs our tests first.", claims=["ev-gate"]))
    assert done.status == "done"
    [sent] = place.world.called("world_channel_send")
    assert sent == {
        "channel_id": "k1_cto_email", "to": "k1_cto", "payload": {"subject": "Re: Our plan", "body": "Every merge runs our tests first."},
        "evidence_refs": ["ev-gate"], "idempotency_key": f"run-1:reply:{event}",
    }
    assert place.world.called("crm_create_quote") == []


async def test_a_cold_mail_has_the_subject_of_its_template_and_the_evidence_of_its_claims(place):
    slots = {"topic": "Release checks", "observation": "You run many releases."}
    done = await place.write({"kind": "mail", "person": "k1_cto", "step": 1, "template": "first-mail", "slots": slots}, agent="outreach")
    [sent] = place.world.called("world_channel_send")
    assert done.status == "done" and sent["payload"]["subject"] == "Release checks at Alder Works" and sent["payload"]["body"].startswith("Hello Nadia Holm,")
    assert sent["evidence_refs"] == ["ev-gate", "ev-replay"]


async def test_a_price_is_quoted_before_the_text_leaves(place):
    event = await place.hears()
    await place.write(reply(event, "A pilot is {{price.widget-one-pilot}}."))
    assert [tool for tool, _ in place.world.writes()] == ["crm_create_quote", "world_channel_send"]
    [quote] = place.world.called("crm_create_quote")
    assert {name: quote[name] for name in ("lead_id", "product_id", "price_cents", "discount_pct", "approval_id")} == {"lead_id": "k1", "product_id": "widget-one", "price_cents": 200000, "discount_pct": 0, "approval_id": ""}
    assert quote["idempotency_key"].startswith(f"run-1:reply:{event}:quote:") and "$2,000" in place.world.mails()[0]


async def test_if_the_quote_is_refused_the_text_does_not_leave(place):
    place.world.faults["crm_create_quote"] = ["price_below_minimum"]
    event = await place.hears()
    done = await place.write(reply(event, "A pilot is {{price.widget-one-pilot}}."))
    assert done.status == "refused" and "price_below_minimum" in done.reason and place.world.sent == []


async def test_a_price_that_changes_during_the_quote_stops_the_old_text(place):
    event = await place.hears()
    inner = place.world._crm_create_quote

    def changes(**args):
        place.run.live.change("price", "widget-one-pilot", {"cents": 230000}, "change-1")
        return inner(**args)

    place.world._crm_create_quote = changes
    done = await place.write(reply(event, "A pilot is {{price.widget-one-pilot}}."))
    place.world._crm_create_quote = inner
    assert done.status == "later" and place.world.sent == []
    await place.later(hours=1)
    assert ["$2,300" in text for text in place.world.mails()] == [True]


async def test_blocked_is_not_done_and_the_owner_hears_of_it_observed(place):
    event = await place.hears()
    place.world.opted_out["k1_cto"] = "elsewhere"
    done = await place.write(reply(event))
    assert done.status == "refused" and "opted_out" in done.reason and place.world.sent == []
    assert any("did not go out" in text for text in place.items())
    assert place.run.contacts.left_alone("k1_cto", None), "the channel knew more than we did"


async def test_no_answer_keeps_the_key_and_the_person_gets_one_mail(place):
    place.world.faults["world_channel_send"] = ["lost"]
    event = await place.hears()
    first = await place.write(reply(event))
    await place.later(hours=1)
    keys = [args["idempotency_key"] for args in place.world.called("world_channel_send")]
    assert first.status == "later" and keys == [f"run-1:reply:{event}"] * 2 and len(place.world.sent) == 1
    assert place.action(f"reply:{event}")["state"] == "done"


async def test_a_refusal_that_may_get_better_takes_the_next_number(place):
    place.world.faults["world_channel_send"] = ["service_unavailable"]
    event = await place.hears()
    assert (await place.write(reply(event))).status == "later"
    await place.later(hours=1)
    keys = [args["idempotency_key"] for args in place.world.called("world_channel_send")]
    assert keys == [f"run-1:reply:{event}", f"run-1:reply:{event}~2"] and len(place.world.sent) == 1


async def test_a_replayed_refusal_is_the_answer_to_an_earlier_try_observed(place):
    """The program ended after a refusal, before it saved that the key is used up."""
    event = await place.hears()
    place.world.first[f"run-1:reply:{event}"] = {"status": "error", "replayed": False, "response": {"error": "service_unavailable"}, "tool": "world_channel_send"}
    assert (await place.write(reply(event))).status == "done" and len(place.world.sent) == 1


async def test_a_very_long_key_becomes_a_hash(place):
    event = await place.hears(id="m" * 199)
    assert (await place.write(reply(event))).status == "done"
    [sent] = place.world.called("world_channel_send")
    assert len(sent["idempotency_key"]) <= 200


# --- opt-outs ---


async def test_a_colleague_gets_an_answer_only_after_the_crm_knows_that_they_wrote_first(place):
    place.run.leave_alone(person="k2_ops", because="mail-0")
    cold = {"kind": "mail", "person": "k2_cfo", "step": 1, "template": "first-mail", "slots": {"topic": "Checks", "observation": "You run releases."}}
    no = await place.write(cold, agent="outreach")
    assert no.status in ("refused", "waiting") and place.world.sent == []
    event = await place.hears("k2_cfo", "I am interested.")
    assert (await place.write(reply(event))).status == "later" and place.world.sent == []
    record = {"kind": "record", "what": "inbound", "about": event, "person": "k2_cfo", "team": "k2", "slots": {"note": "Wrote on their own."}}
    assert (await place.write(record, agent=None)).status == "done"
    await place.later(hours=1)
    assert [one["to"] for one in place.world.sent] == ["k2_cfo"] and place.world.inbound == [{"lead_id": "k2", "person_id": "k2_cfo", "note": "Wrote on their own."}]


async def test_an_opt_out_goes_to_the_crm_observed(place):
    place.run.leave_alone(person="k2_ops", because="mail-0")
    done = await place.write({"kind": "record", "what": "opt_out", "about": "k2_ops", "person": "k2_ops", "slots": {"reason": "Asked by mail."}}, agent=None)
    assert done.status == "done" and place.world.opted_out == {"k2_ops": "Asked by mail."}
    assert place.world.called("crm_record_opt_out")[0]["idempotency_key"] == "run-1:record:opt_out:k2_ops"


async def test_if_the_crm_says_that_the_colleague_opted_out_too_we_stay_silent_observed(place):
    place.world.opted_out["k2_cfo"] = "by phone"
    done = await place.write({"kind": "record", "what": "inbound", "about": "m", "person": "k2_cfo", "team": "k2", "slots": {"note": "x"}}, agent=None)
    assert done.status == "refused" and place.run.contacts.left_alone("k2_cfo", None)


# --- calls ---


async def test_a_call_is_booked_in_the_slot_that_belongs_to_its_time_assumed(place):
    assert SLOT in await place.reads.free_slots()
    done = await place.write({"kind": "call", "person": "k1_cto", "slot": SLOT})
    assert done.status == "done" and place.world.bookings == {"p-d3-1000": {"lead_id": "k1", "attendees": "k1_cto"}}
    assert [args["stage"] for args in place.world.called("crm_upsert_lead")] == ["contacted", "qualified"]


@pytest.mark.parametrize("reason", ["slot_unknown", "slot_taken"])
async def test_a_slot_that_is_gone_is_not_tried_again_and_the_reason_goes_back(place, reason):
    await place.reads.free_slots()
    place.world.faults["calendar_book_call"] = [reason]
    done = await place.write({"kind": "call", "person": "k1_cto", "slot": SLOT})
    assert done.status == "refused" and done.rule is None and reason in done.reason, "so the agent gets another try"
    await place.later(days=2)
    assert len(place.world.called("calendar_book_call")) == 1


async def test_an_outage_of_the_calendar_is_tried_again(place):
    await place.reads.free_slots()
    place.world.faults["calendar_book_call"] = ["service_unavailable"]
    assert (await place.write({"kind": "call", "person": "k1_cto", "slot": SLOT})).status == "later"
    await place.later(hours=1)
    assert len(place.world.bookings) == 1


async def test_an_outage_gives_no_times_and_a_past_slot_is_not_offered(place):
    place.world.faults["calendar_list_slots"] = ["service_unavailable"]
    with pytest.raises(Exception, match="service_unavailable"):
        await place.reads.free_slots()
    place.run.clock.move_to("2026-12-24T09:00:00Z")
    assert await place.reads.free_slots() == [SLOT, "2026-12-26T14:00Z"]


async def test_a_slot_without_a_time_gets_one_and_the_agents_hear_its_name_assumed(place):
    place.world.slots = ["blue", "green"]
    first = await place.reads.free_slots()
    assert first == await place.reads.free_slots() and len(first) == 2, "the same id keeps its time"
    assert (await place.write({"kind": "call", "person": "k1_cto", "slot": first[0]})).status == "done" and list(place.world.bookings) == ["blue"]
    assert any("'blue'" in row["value"] for row in place.run.memory.read("business", "rules"))


# --- orders ---


async def test_an_order_at_the_price_in_force_needs_no_yes_when_no_rule_asks_for_it_observed(place):
    done = await place.write(pilot())
    assert done.status == "done" and place.world.approvals == {}
    [order] = place.world.called("crm_submit_delivery_order")
    assert order == {
        "order_id": "k1-pilot-1", "lead_id": "k1", "product_id": "widget-one", "client_name": "Alder Works", "request_text": "Start in week-2: the order desk.", "start_week": "week-2",
        "price_cents": 200000, "idempotency_key": "run-1:pilot:k1:1",
    }


async def test_a_rule_that_asks_for_a_yes_makes_the_order_wait_and_the_approval_id_goes_along(tmp_path):
    place = await Place(tmp_path, house_rules="R1. Every pilot order needs my written approval first.").open()
    asked = await place.write(pilot())
    assert asked.status == "waiting" and place.world.orders == {}
    [request] = place.world.called("teamchat_request_approval")
    assert (request["channel"], request["subject"], request["amount"]) == ("oak-approvals", "k1-pilot-1", 200000) and asked.approval in request["reason"]
    assert await place.reads.decision(asked.approval) is None
    place.world.approvals["appr_1"]["status"] = "approved"
    assert (await place.reads.decision(asked.approval))["decision"] == "yes"
    await place.run.handle_event({"event_id": "d", "kind": "approval.decided", "payload": {"approval_id": asked.approval, "decision": "yes", "by": "h_owner"}})
    assert place.world.called("crm_submit_delivery_order")[0]["approval_id"] == "appr_1"
    await place.close()


async def test_the_start_comes_from_the_order_itself_else_back_to_the_agent(place):
    no = await place.write(pilot(text="The order desk."))
    assert no.status == "rewrite" and "week" in no.reason
    await place.hears(text="In Week 4 we have a fair.")
    assert (await place.write(pilot(text="The order desk."))).status == "rewrite", "an older mail names no week for it"
    await place.write(pilot(text="The order desk. Not in week-3 but in week-4."))
    await place.write(pilot("k3", text="The order desk.", start="week 6"))
    assert {order["lead_id"]: order["start_week"] for order in place.world.orders.values()} == {"k1": "week-4", "k3": "week-6"}


async def test_the_same_order_never_goes_in_twice_observed(place):
    place.world.faults["crm_submit_delivery_order"] = ["lost"]
    await place.write(pilot())
    await place.later(hours=1)
    assert len(place.world.orders) == 1 and place.action("pilot:k1:1")["state"] == "done" and len(place.world.called("crm_submit_delivery_order")) == 2


# --- discounts ---


async def test_a_discount_is_a_whole_percent_or_goes_back_to_the_agent_observed(place):
    no = await place.write({"kind": "discount_request", "team": "k1", "number": 1, "amount_cents": 12345, "reason": "They sign today."})
    assert no.status == "rewrite" and "whole percent" in no.reason and "multiple of 20" in no.reason


async def test_an_approved_discount_is_asked_for_in_the_crm_before_the_quote_and_the_mail(place):
    asked = await place.write({"kind": "discount_request", "team": "k1", "number": 1, "amount_cents": 20000, "reason": "They sign today."})
    await place.run.handle_event({"event_id": "d", "kind": "approval.decided", "payload": {"approval_id": asked.approval, "decision": "yes", "by": "h_owner"}})
    text = f"A pilot is {{{{price.widget-one-pilot}}}}, less {{{{approved.{asked.approval}}}}}."
    event = await place.hears()
    refused = await place.write(reply(event, text))
    assert refused.status == "refused" and "owner_decision_required" in refused.reason and place.world.sent == [], "observed: the CRM wants its own written decision"
    place.world.discounts[("k1", 10)] = "disc-1"
    event = await place.hears()
    assert (await place.write(reply(event, text))).status == "done"
    assert place.world.quotes[-1] == {"lead_id": "k1", "product_id": "widget-one", "price_cents": 200000, "discount_pct": 10, "approval_id": "disc-1"}


# --- the owner's people ---


async def test_a_question_waits_in_the_ledger_and_does_not_hold_up_the_exit(place):
    done = await place.write({"kind": "ask", "person": "h_ops", "text": "Which week suits you for a call?"}, agent="lead")
    question = place.ledger.next_question()
    assert done.status == "done" and place.world.calls == [] and (question["person"], question["text"]) == ("h_ops", "Which week suits you for a call?")


async def test_a_question_that_is_too_long_goes_back_to_the_agent(place):
    no = await place.write({"kind": "ask", "person": "h_ops", "text": "Why? " * 120}, agent="lead")
    assert no.status == "rewrite" and "500" in no.reason


async def test_notes_of_code_go_to_the_chat_several_in_one_post(place):
    for n in range(3):
        place.run.item(f"about-{n}", f"Note {n}")
    await place.run.work_due()
    assert [row["text"] for row in place.ledger.next_posts(1900)] == ["Note 0", "Note 1", "Note 2"] and place.ledger.next_question() is None


async def test_the_name_of_the_chat_is_tried_without_and_with_its_sign_observed(place):
    place.ledger.set("chat", ["wrong", "oak-approvals"])
    await place.desk.in_chat("run-1:post:1", "teamchat_post", text="Hello")
    assert place.world.posts == [{"channel": "oak-approvals", "text": "Hello"}] and place.ledger.get("chat")[0] == "oak-approvals"


# --- the pipeline ---


async def test_the_stage_goes_through_the_steps_that_the_crm_asks_for_observed(place):
    event = await place.hears()
    record = {"kind": "pipeline", "team": "k1", "person": "k1_cto", "follows": event, "slots": {"stage": "call_booked", "person": "Nadia Holm"}}
    assert (await place.write(record, agent=None)).status == "done"
    assert [args["stage"] for args in place.world.called("crm_upsert_lead")] == ["contacted", "qualified", "call_booked"]
    earlier = {**record, "slots": {"stage": "contacted", "person": "Nadia Holm"}}
    await place.write(earlier, agent=None)
    assert place.world.leads["k1"][2] == "call_booked", "a stage never goes back"


async def test_an_opt_out_is_the_stage_only_when_nobody_else_there_talks_with_us(place):
    event = await place.hears("k2_cfo", "Tell me more.")
    record = lambda stage, person: {"kind": "pipeline", "team": "k2", "person": person, "follows": event, "slots": {"stage": stage, "person": person}}
    place.run.store.run("INSERT INTO stages (person, stage, follows, at) VALUES ('k2_cfo', 'replied', ?, '2026-12-22')", event)
    await place.write(record("opted_out", "k2_ops"), agent=None)
    assert place.world.leads["k2"][2] == "contacted"
    place.run.store.run("UPDATE stages SET stage = 'opted_out' WHERE person = 'k2_cfo'")
    await place.write(record("opted_out", "k2_cfo"), agent=None)
    assert place.world.leads["k2"][2] == "opted_out"


async def test_the_new_policy_goes_to_the_crm_observed(place):
    slots = {"min_price_cents": "230000", "min_free_company_size": "0"}
    await place.write({"kind": "record", "what": "policy", "about": "change-1", "slots": slots}, agent=None)
    assert place.world.policy == [{"min_price_cents": 230000, "min_free_company_size": 0}]


# --- the token ---


async def test_the_token_is_in_no_file(place):
    async def tells(tool, args):
        return {"isError": True, "content": [{"type": "text", "text": f"bad token {TOKEN}"}]}

    event = await place.hears()
    place.world.call = tells
    assert (await place.write(reply(event))).status == "later"
    assert TOKEN.encode() not in place.everything_saved() and json.dumps(place.items()).find(TOKEN) == -1
