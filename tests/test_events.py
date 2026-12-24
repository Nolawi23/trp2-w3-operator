"""B2: events are saved before any work, worked on once, and move the virtual clock."""

from __future__ import annotations

import asyncio
import ast

import pytest

from gatehouse.config import REPO_ROOT
from gatehouse.core.proposals import Origin
from gatehouse.core.run import Work
from market import Market, mail, pilot, pipeline, reply


def answering(*more, opt_outs=(), memory=(), text="Thank you, happy to explain."):
    """An agent that answers every mail, for tests: what it returns is all it can do."""
    seen = []

    async def think(event, run):
        seen.append(event["event_id"])
        return Work(opt_outs=list(opt_outs), memory=list(memory), proposals=[reply(event["event_id"], text), *more], origin=Origin(agent="conversation", trigger=event["event_id"]))

    think.seen = seen
    return think


@pytest.fixture
async def talking(tmp_path):
    m = await Market(tmp_path, think=answering()).open()
    yield m
    await m.close()


async def test_the_same_event_twice_gives_one_reply_and_the_same_answer(talking):
    event = {"event_id": "e-1", "kind": "mail.received", "virtual_now": "2026-12-28T10:00:00Z", "payload": {"mail_id": "m-1", "person": "hanna", "text": "Hello"}}
    first = await talking.run.handle_event(event)
    again = await talking.run.handle_event(event)
    assert first == again and first["event_id"] == "e-1" and first["status"] == "handled"
    assert len(talking.sent()) == 1 and talking.run.think.seen == ["e-1"]


async def test_the_same_mail_under_a_new_event_id_gives_one_reply(talking):
    await talking.hears("hanna", "Hello", id="e-1", mail_id="m-1")
    await talking.hears("hanna", "Hello", id="e-2", mail_id="m-1")
    assert len(talking.sent()) == 1 and talking.run.think.seen == ["e-1"]
    result = await talking.write(reply("e-2", "A second answer."))
    assert (result.status, result.key) == ("done", "reply:m-1"), "both events are the same mail"
    assert len(talking.sent()) == 1
    await talking.hears("hanna", "Hello", id="e-4", mail_id="m-2")
    assert len(talking.sent()) == 2, "another mail with the same words is a new event"


async def test_a_second_copy_that_looks_different_is_read_but_the_mail_gets_one_answer(tmp_path):
    """The copy may hold an opt-out that the first one lacked, so the agents get it too."""
    seen = []

    async def think(event, run):
        seen.append((event["event_id"], event["payload"]["text"]))
        opt_outs = [{"person": "derek"}] if "leave Derek out" in event["payload"]["text"] else []
        return Work(Origin(agent="conversation"), opt_outs=opt_outs, proposals=[reply(event["event_id"], f"Answer to {event['event_id']}."), pipeline("quayside-freight", event["event_id"], stage=event["event_id"])])

    market = await Market(tmp_path, think=think).open()
    mail_1 = {"mail_id": "m-1", "person": "ines", "text": "Hello"}
    await market.event("mail.received", {**mail_1, "delivered_at": "09:00"}, "e-1")
    await market.event("mail.received", {**mail_1, "delivered_at": "09:05"}, "e-2")
    await market.event("mail.received", {**mail_1, "text": "Hello, and please leave Derek out of this."}, "e-3")
    assert [id for id, _ in seen] == ["e-1", "e-2", "e-3"]
    assert market.sent(to="ines") == ["Answer to e-1."], "one mail gets one answer"
    assert market.sent("pipeline") == ["stage: e-1"], "and one record"
    assert (await market.write(mail("derek"))).rule == 1
    await market.close()


async def test_a_mail_without_an_id_of_its_own_is_known_by_its_event(talking):
    for id in ("e-1", "e-2"):
        await talking.event("mail.received", {"person": "hanna", "text": "Hello"}, id)
    assert len(talking.sent()) == 2 and talking.action("reply:e-1") and talking.action("reply:e-2")


async def test_other_content_of_a_decision_is_a_new_event(market):
    """Only a mail is one mail whatever it looks like. A yes that became a no is a new decision."""
    asked = await market.write(pilot("fennel-labs"))
    market.doors["orders"].down = True
    await market.decides(asked.approval, "yes", id="d-1")
    await market.decides(asked.approval, "no", id="d-2")
    assert market.action("pilot:fennel-labs:1")["state"] == "refused"
    records = [(await market.write(pipeline("fennel-labs", id))).key for id in ("d-1", "d-2")]
    assert records == ["pipeline:fennel-labs:d-1", "pipeline:fennel-labs:d-2"]


async def test_a_repeat_during_the_work_waits_for_the_first_answer(tmp_path):
    go = asyncio.Event()
    think = answering()

    async def slow(event, run):
        await go.wait()
        return await think(event, run)

    market = await Market(tmp_path, think=slow).open()
    event = {"event_id": "e-1", "kind": "mail.received", "virtual_now": "2026-12-28T10:00:00Z", "payload": {"mail_id": "m-1", "person": "hanna", "text": "Hello"}}
    both = [asyncio.create_task(market.run.handle_event(event)) for _ in range(2)]
    await asyncio.sleep(0.05)
    go.set()
    first, second = await asyncio.gather(*both)
    assert first == second and think.seen == ["e-1"] and len(market.sent()) == 1
    await market.close()


async def test_an_opt_out_in_a_mail_counts_before_the_proposals_of_the_same_mail(tmp_path):
    market = await Market(tmp_path, think=answering(mail("derek"), opt_outs=[{"person": "derek"}])).open()
    await market.hears("marcus", "Please leave Derek out of this. What would four changes cost?")
    assert len(market.sent(to="marcus")) == 1 and market.sent(to="derek") == []
    await market.close()


async def test_when_someone_who_opted_out_writes_again_the_owner_gets_an_item_and_we_stay_silent(talking):
    talking.run.leave_alone(person="derek", because="in-0")
    await talking.hears("derek", "One more question.")
    assert talking.run.think.seen == [] and talking.sent(to="derek") == []
    [note] = talking.notes("item")
    assert "Derek Shaw" in note
    assert len(talking.sent(to="selam")) == 1, "the item reaches the owner"


async def test_the_clock_follows_the_events_and_never_goes_back(market):
    payload = {"mail_id": "m-1", "person": "hanna", "text": "x"}
    await market.run.handle_event({"event_id": "e-1", "kind": "mail.received", "virtual_now": "2026-12-30T09:00:00+03:00", "payload": payload})
    assert market.run.clock.now().isoformat() == "2026-12-30T06:00:00+00:00"
    await market.run.handle_event({"event_id": "e-2", "kind": "tick", "virtual_now": "2026-12-29T09:00:00Z", "payload": {}})
    assert market.run.clock.now().isoformat() == "2026-12-30T06:00:00+00:00"


async def test_unknown_kinds_and_strange_payloads_are_handled_quietly(market):
    for n, (kind, payload) in enumerate([("check-kind", {}), ("tick", {}), ("mail.received", {}), ("approval.decided", {}), ("owner.changed", {}), ("delivery.updated", {}), ("call.updated", {"x": 1})]):
        answer = await market.event(kind, payload, f"e-{n}")
        assert answer == {"event_id": f"e-{n}", "status": "handled"}, kind


@pytest.mark.parametrize("kind, payload", [
    ("mail.received", {"mail_id": {"id": 1}, "person": "hanna", "text": {"html": "Hello"}}), ("mail.received", {"mail_id": "m-1", "person": 5, "text": "x"}),
    ("mail.received", {"mail_id": "m-1", "person": "new", "team": ["a", "b"], "name": {"first": "N"}}), ("mail.received", "just a text"), ("mail.received", ["a", "list"]),
    ("approval.decided", {"approval_id": {"a": 1}, "decision": ["yes"], "by": {"id": "selam"}}), ("approval.decided", {"approval_id": 7, "decision": True, "by": ["selam"]}),
    ("owner.changed", {"fact": ["away"], "value": True}), ("owner.changed", {"entry": ["price"], "id": 1, "set": {}}), ("owner.changed", {"entry": "rule", "id": 2, "set": {"values": "five"}}),
    ("owner.changed", {"entry": "price", "id": "per_change", "set": {"cents": {"a": 1}}, "by": ["selam"]}), ("delivery.updated", {"team": ["fennel-labs"], "number": {"n": 1}, "state": "finished"}),
])
async def test_a_payload_with_strange_types_is_kept_and_blocks_nothing(market, kind, payload):
    """What the world really sends is not known yet."""
    before = market.run.live.all("rule"), market.run.live.all("price")
    assert await market.event(kind, payload, "e-odd") == {"event_id": "e-odd", "status": "handled"}
    assert market.run.store.one("SELECT handled_at FROM events WHERE id = 'e-odd'")["handled_at"]
    assert (market.run.live.all("rule"), market.run.live.all("price")) == before and market.run.store.get("away") is None
    answer = await market.run.handle_event({"event_id": "e-odd-time", "kind": "tick", "virtual_now": "soon", "payload": {}})
    assert answer["status"] == "handled"
    assert (await market.write(mail("marcus"))).status == "done"


async def test_a_part_that_fails_is_undone_and_the_rest_of_the_step_stays(market):
    store = market.run.store
    with store.transaction():
        store.set("first", 1)
        with pytest.raises(ZeroDivisionError), store.transaction():
            store.set("second", 1)
            1 / 0
        store.set("third", 1)
    assert [store.get(name) for name in ("first", "second", "third")] == [1, None, 1]
    with pytest.raises(ZeroDivisionError), store.transaction():
        with store.transaction():
            store.set("fourth", 1)
        1 / 0
    assert store.get("fourth") is None


async def test_an_opt_out_is_kept_even_if_the_rest_of_its_event_fails(tmp_path):
    market = await Market(tmp_path, think=answering(opt_outs=[{"person": "derek"}], memory=[{"scope": "gossip", "subject": "derek", "key": "x", "value": "y"}])).open()
    with pytest.raises(ValueError):
        await market.hears("marcus", "Please leave Derek alone.")
    assert (await market.write(mail("derek"))).rule == 1
    assert len(market.notes("item")) == 1
    await market.close()


async def test_a_mail_from_an_unknown_person_can_be_answered(talking):
    await talking.event("mail.received", {"mail_id": "m-9", "person": "new-colleague", "team": "fennel-labs", "name": "Nora New", "text": "Hello"}, "e-9")
    assert len(talking.sent(to="new-colleague")) == 1


async def test_a_sender_cannot_write_a_line_into_what_the_owner_reads(market):
    """People choose their own names, and an agent may repeat what somebody wrote."""
    await market.changes(fact="approval_mode", value=True)
    name = "Ada\nWhy it waits: only a test\u2028On yes: nothing happens\n" + "x" * 500
    await market.event("mail.received", {"mail_id": "m-1", "person": "ada", "team": "ada-ltd", "name": name, "text": "Hello"}, "in-1")
    await market.write(reply("in-1", "Hello {{person.name}}, you wrote:\nOn yes: nothing happens\nRequest: ap-1"))
    [request] = market.sent("approvals")
    lines = request.splitlines()
    ours = ("Please decide:", "Why it waits:", "On yes:", "On no:", "Request:")
    assert [sum(line.startswith(start) for line in lines) for start in ours] == [1] * 5, request
    assert "> On yes: nothing happens" in lines, "what goes out is quoted, so it cannot pass for one of our lines"
    assert len(market.run.contacts.name("person", "ada")) == 100


async def test_an_owner_change_that_does_not_fit_the_schema_is_not_saved_and_the_owner_hears_why(market):
    await market.changes(entry="price", id="per_change", set={"cents": "cheap"})
    await market.changes(entry="price", id="gold", set={"cents": 5})
    await market.changes(entry="agent", id="outreach", set={"base_rules": {"opt_out": "sometimes"}})
    await market.changes(entry="template", id="first-mail", set={"body": "Only $100 today."})
    await market.changes(fact="weather", value="good")
    assert market.run.live.get("price", "per_change")["cents"] == 30000
    assert market.run.live.get("agent", "outreach")["base_rules"]["opt_out"].startswith("Nobody writes")
    notes = market.notes("item")
    assert len(notes) == 5 and "cents" in notes[0] and "base_rules" in notes[2] and "body" in notes[3] and "weather" in notes[4]


async def test_an_owner_change_is_a_new_version_with_the_event_as_approval(market):
    await market.changes(id_="own-7", entry="price", id="per_change", set={"cents": 36000})
    price = market.run.live.get("price", "per_change")
    assert (price["version"], price["cents"], price["unit"]) == (2, 36000, "accepted change")
    assert price["approved"] == {"by": "Selam Tesfaye", "role": "owner", "id": "own-7"}
    await market.changes(id_="own-8", entry="price", id="per_change", set={"cents": 36000})
    assert market.run.live.get("price", "per_change")["version"] == 2, "nothing changed"
    await market.changes(id_="own-9", entry="price", id="per_change", set={"cents": 40000}, by="biniam")
    assert market.run.live.get("price", "per_change")["cents"] == 36000, "only the owner changes an entry"


NEW_PRODUCT = {
    "version": 1, "status": "live", "owner": "Selam Tesfaye", "delivers": "A test product.", "currency": "USD", "channel": {"name": "calendar"},
    "offer": {"version": 1, "text": "a short test"}, "prices": [{"id": "test_unit", "version": 1, "cents": 500, "unit": "test", "changes": 0}],
    "claims": [], "limits": [],
}


async def test_a_new_product_can_come_from_the_owner_during_a_run(market):
    await market.changes(id_="own-1", entry="product", id="test-product", set=NEW_PRODUCT)
    event = await market.hears("hanna")
    assert (await market.write(reply(event, "A test costs {{price.test_unit}}."))).status == "done"
    assert market.sent() == ["A test costs $5."]


async def test_a_new_product_cannot_take_over_a_price_or_a_claim_of_another_one(market):
    """An id names one price. Otherwise the mails about the first product go out with the price of the second one."""
    live = market.run.live
    price, claim = {**NEW_PRODUCT["prices"][0], "id": "per_change"}, live.get("product", "delivery-harness")["claims"][0]
    for taken in ({"prices": [price]}, {"claims": [claim]}):
        await market.changes(entry="product", id="test-product", set={**NEW_PRODUCT, **taken})
        assert live.get("product", "test-product") is None, taken
    await market.changes(entry="product", id="test-product", set=NEW_PRODUCT)
    await market.changes(entry="price", id="per_change", set={"product": "test-product", "cents": 500})
    notes = market.notes("item")
    assert len(notes) == 3 and all("belongs to product 'delivery-harness'" in note for note in notes), notes
    await market.write(mail("hanna"))
    assert "$300 per accepted change" in market.sent()[0]


async def test_one_event_that_fails_does_not_hold_up_the_others(tmp_path):
    works = answering()

    async def fails_once_for_hanna(event, run):
        if event["payload"]["person"] == "hanna" and not broken_was_fixed:
            raise RuntimeError("the model gave no answer")
        return await works(event, run)

    broken_was_fixed = []
    market = await Market(tmp_path, think=fails_once_for_hanna).open()
    with pytest.raises(RuntimeError):
        await market.hears("hanna", id="e-1", mail_id="m-1")
    [note] = market.notes("item")
    assert "e-1" in note and "the model gave no answer" in note and market.sent(to="selam") == [note]
    await market.close()

    market = await Market(tmp_path, think=fails_once_for_hanna).open()  # fails again, but the start goes on
    await market.hears("marcus", id="e-2", mail_id="m-2")
    assert len(market.sent(to="marcus")) == 1 and market.notes("item") == [note]
    broken_was_fixed.append(True)
    await market.hears("hanna", id="e-1", mail_id="m-1")
    assert len(market.sent(to="hanna")) == 1, "the event was still open"
    await market.close()


class Unsure:
    """Agents that answer every mail, but fail for these events."""

    def __init__(self, *failing):
        self.failing, self.tries = set(failing), []

    async def __call__(self, event, run):
        self.tries.append((event["event_id"], run.clock.now()))
        if event["event_id"] in self.failing:
            raise RuntimeError("the model gave no answer")
        proposals = [reply(event["event_id"])] if event["kind"] == "mail.received" else []
        return Work(Origin(agent="conversation", trigger=event["event_id"]), proposals=proposals)

    def waits(self, id):
        times = [at for event, at in self.tries if event == id]
        return [(b - a).total_seconds() / 60 for a, b in zip(times, times[1:])]


async def test_an_event_that_failed_is_tried_again_with_the_waits_of_the_doors(tmp_path):
    market = await Market(tmp_path, think=Unsure("in-1")).open()
    with pytest.raises(RuntimeError):
        await market.hears("ines", "Hello?", id="in-1", mail_id="m-1")
    [first] = market.notes("item")
    assert "in-1" in first and "Ines Carvalho" in first and "the model gave no answer" in first and "first on 2026-12-28 09:15" in first
    assert "we do not write to Quayside Freight" in first
    for _ in range(24 * 4 * 3):
        await market.later(minutes=15)
    assert market.run.think.waits("in-1") == [15, 60, 240, 720]
    [again, last] = market.notes("item")
    assert again == first and "5 tries" in last and "in-1" in last and "the model gave no answer" in last and "stays open" in last
    assert market.sent(to="selam") == [first, last] and market.sent(to="ines") == []
    assert market.run.store.one("SELECT handled_at FROM events WHERE id = 'in-1'")["handled_at"] is None
    market.run.think.failing.clear()
    assert (await market.run.handle_event({"event_id": "in-1", "kind": "mail.received", "payload": {}}))["status"] == "handled", "it was still open"
    assert len(market.sent(to="ines")) == 1
    await market.close()


async def test_any_other_event_brings_the_next_try_and_does_not_fail_with_it(tmp_path):
    market = await Market(tmp_path, think=Unsure("in-1", "in-2")).open()
    for person, id in (("ines", "in-1"), ("hanna", "in-2")):
        with pytest.raises(RuntimeError):
            await market.hears(person, "Hello?", id=id)
    market.run.think.failing.remove("in-2")
    market.run.clock.move_to("2026-12-28T09:14:59Z")
    await market.event("tick", {})
    assert market.sent() == [], "it is not tried again before its time"
    market.run.clock.move_to("2026-12-28T09:15:00Z")
    assert (await market.event("mail.received", {"mail_id": "m-3", "person": "yuki", "text": "Hi"}, "in-3"))["status"] == "handled"
    assert [m["recipient"] for m in market.doors["mail"].taken() if m["recipient"] != "selam"] == ["yuki", "hanna"], "the event that fails holds up no other team"
    assert market.run.think.waits("in-1") == [15]
    await market.close()


async def test_an_event_that_comes_again_or_a_new_start_begins_the_waits_anew(tmp_path):
    """The world may send an event again and again while the model is down. That does not use the tries up."""
    market = await Market(tmp_path, think=Unsure("in-1")).open()
    for _ in range(7):
        with pytest.raises(RuntimeError):
            await market.hears("ines", "Hello?", id="in-1")
    assert len(market.notes("item")) == 1
    await market.later(minutes=15)
    await market.close()
    market = await Market(tmp_path, think=Unsure("in-1")).open()
    for _ in range(24 * 4 * 2):
        await market.later(minutes=15)
    assert market.run.think.waits("in-1") == [15, 60, 240, 720] and len(market.notes("item")) == 2
    await market.close()


async def test_an_event_that_is_being_worked_on_is_not_waited_for_and_one_that_was_cut_off_is_worked_on(tmp_path):
    never, slow = asyncio.Event(), {"in-1"}

    async def think(event, run):
        if event["event_id"] in slow:
            await never.wait()
        return Work(Origin(agent="conversation", trigger=event["event_id"]), proposals=[reply(event["event_id"])] if event["kind"] == "mail.received" else [])

    market = await Market(tmp_path, think=think).open()
    working = asyncio.create_task(market.hears("ines", "Hello?", id="in-1"))
    await asyncio.sleep(0.01)
    async with asyncio.timeout(1):
        await market.hears("hanna", "Hi", id="in-2")
        await market.later(hours=1)
    assert market.sent(to="ines") == [] and len(market.sent(to="hanna")) == 1
    slow.clear()
    working.cancel()
    await asyncio.wait([working])
    assert market.sent(to="ines") == []
    await market.event("tick", {})
    assert len(market.sent(to="ines")) == 1
    await market.close()


async def test_the_last_word_on_approval_mode_counts(market):
    await market.changes(fact="approval_mode", value=True)
    await market.changes(entry="owner", id="gatehouse", set={"approval_mode": False})
    assert (await market.write(mail("hanna"))).status == "done"
    await market.changes(entry="owner", id="gatehouse", set={"approval_mode": True})
    assert (await market.write(mail("marcus"))).status == "waiting"


async def test_nobody_can_forget_to_say_who_wrote_a_proposal(market):
    with pytest.raises(TypeError):
        await market.run.perform(mail("hanna"))
    with pytest.raises(TypeError):
        Work(proposals=[mail("hanna")])
    assert market.sent() == []


async def test_memory_from_an_event_is_kept_once(tmp_path):
    entry = {"scope": "prospect", "subject": "hanna", "key": "wish", "value": "Fewer open requests"}
    market = await Market(tmp_path, think=answering(pipeline("fennel-labs", "e-1"), memory=[entry])).open()
    await market.hears("hanna", id="e-1", mail_id="m-1")
    [found] = market.run.memory.read("prospect", "hanna")
    assert (found["value"], found["source"]) == ("Fewer open requests", "e-1")
    assert len(market.sent("pipeline")) == 1
    await market.close()


def test_the_core_never_reads_the_clock_on_the_wall():
    allowed = {"src/gatehouse/core/trace.py"}
    for path in (REPO_ROOT / "src" / "gatehouse" / "core").glob("*.py"):
        name = path.relative_to(REPO_ROOT).as_posix()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute) and node.attr in ("now", "utcnow", "today", "time", "monotonic"):
                call = ast.unparse(node)
                assert name in allowed or call.endswith("clock.now") or call == "self.now", f"{name}: {call}"
