"""B4: after a crash or a service fault everything goes out exactly once, or the owner hears that it is unclear."""

from __future__ import annotations

import asyncio
from collections import Counter

import pytest

import lab
from gatehouse.core.run import AlreadyRunning
from gatehouse.doors.base import NotTaken
from gatehouse.doors.local import MODES
from market import MONDAY, Market, mail, pilot, reply
from test_rules import changed_registry

ROUNDS = 5
CASES = {"mail": ("a_mail", "mail:", "mail"), "pilot": ("a_pilot", "pilot:", "orders"), "approval request": ("a_request", "approval:pilot:", "approvals")}
FIRST = {"mail": "mail:delivery-harness-1:hanna:1", "pilot": "pilot:fennel-labs:1"}


def looks_like(kind, message):
    """Leaves out what the owner's own people got through the same mail service."""
    return kind != "mail" or message["recipient"] == "hanna"


# --- 1: crash test --------------------------------------------------------------------------------


@pytest.mark.parametrize("point", ["saved", "sending", "sent", "done"])
@pytest.mark.parametrize("kind", CASES)
@pytest.mark.parametrize("mode", MODES)
def test_after_a_crash_everything_goes_out_once(tmp_path, crash_table, mode, kind, point):
    """Rounds 1 and 2 crash once. Round 3 crashes twice at the same point, round 4 again just before the send, round 5 restarts a day later."""
    script, key, door = CASES[kind]
    places = [tmp_path / str(n) for n in range(ROUNDS)]
    assert lab.children([(p, mode, script, (point, key), MONDAY) for p in places]) == [lab.KILLED] * ROUNDS
    second = {2: (point, key), 3: ("sending", key)}
    lab.children([(places[n], mode, script, crash, MONDAY) for n, crash in second.items()])
    assert lab.children([(p, mode, script, None, lab.TUESDAY if n == 4 else MONDAY) for n, p in enumerate(places)]) == [0] * ROUNDS

    counts = []
    for place in places:
        market = Market(place, mode=mode, files=lab.FILES)
        counts.append(sum(looks_like(kind, m) for m in market.doors[door].taken()))
        [action] = market.run.store.every("SELECT * FROM actions WHERE substr(key, 1, ?) = ?", len(key), key)
        notes, told = market.notes("item"), market.sent(to="selam")
        if mode == "neither" and action["state"] == "unknown":
            assert counts[-1] <= 1 and len(notes) == 1 and told == notes, "the owner knows that it is unclear"
        else:
            assert (counts[-1], action["state"], notes) == (1, "done", []), action["key"]
        if mode == "neither" and point in ("sending", "sent"):
            assert action["state"] == "unknown"
        await_nothing = market.run.store.one("SELECT count(*) AS n FROM actions WHERE state IN ('saved', 'approved', 'sending')")["n"]
        assert await_nothing == 0
        market.run.close()
    crash_table.append((kind, point, mode, ROUNDS, counts))


@pytest.mark.parametrize("kind", ["mail", "approval request"])
@pytest.mark.parametrize("mode", MODES)
def test_the_start_alone_finishes_what_was_saved(tmp_path, mode, kind):
    script, key, door = CASES[kind]
    lab.children([(tmp_path, mode, script, ("saved", key), MONDAY)])
    assert lab.children([(tmp_path, mode, None, None, MONDAY)]) == [0]
    market = Market(tmp_path, mode=mode, files=lab.FILES)
    assert sum(looks_like(kind, m) for m in market.doors[door].taken()) == 1
    market.run.close()


# --- 2: crash while an event is handled -----------------------------------------------------------


@pytest.mark.parametrize("point, key", [("event_saved", "in-1"), ("sent", "reply:m-1"), ("done", "reply:m-1")])
@pytest.mark.parametrize("mode", MODES)
def test_an_event_is_finished_after_a_crash(tmp_path, mode, point, key):
    assert lab.children([(tmp_path, mode, "an_event", (point, key), MONDAY)]) == [lab.KILLED]
    assert lab.children([(tmp_path, mode, None, None, MONDAY)]) == [0]  # only a start, nobody sends the event again

    async def check(repeated):
        market = Market(tmp_path, mode=mode, files=lab.FILES, think=lab.thinks)
        store = market.run.store
        assert market.sent(to="marcus") == ["Of course. I will send you an example."]
        assert len(market.sent("pipeline")) == 1
        [event] = store.every("SELECT * FROM events")
        assert event["handled_at"], "the event is finished"
        assert market.run.contacts.left_alone("derek", None), "the opt-out in it is recorded"
        promises = [row["text"] for row in store.every("SELECT text FROM commitments")]
        if (mode, point) == ("neither", "sent"):
            assert promises == [] and "Send an example" in market.notes("item")[0], "the owner hears what it would have promised"
        else:
            assert promises == ["Send an example"], "a promise is saved once, also after a crash"
        if not repeated:
            await market.open()
            await lab.an_event(market)
            assert (await market.write(mail("derek"))).rule == 1
        await market.close()

    asyncio.run(check(False))
    asyncio.run(check(True))


# --- 3: service faults ----------------------------------------------------------------------------


@pytest.fixture(params=MODES)
async def anywhere(request, tmp_path):
    """The market with each kind of door."""
    m = await Market(tmp_path, mode=request.param).open()
    m.mode = request.param
    yield m
    await m.close()


async def test_a_door_that_is_down_for_a_while(anywhere):
    market = anywhere
    for door in market.doors.values():
        door.down = True
    assert (await market.write(mail("hanna"))).status == "later"
    assert (await market.write(pilot("fennel-labs"))).status == "waiting"
    assert market.everything_sent() == []
    for door in market.doors.values():
        door.down = False
    await market.later(minutes=14)
    assert market.everything_sent() == [], "it is not tried again before its time"
    await market.later(minutes=1)
    assert len(market.sent()) == 1 and len(market.sent("approvals")) == 1
    await market.later(days=2)
    assert len(market.sent()) == 1 and len(market.sent("approvals")) == 1
    assert market.notes("item") == []


async def test_the_waits_grow_and_after_five_tries_the_owner_gets_one_item_and_we_go_on(anywhere):
    """In the final run the five tries are over in two real minutes. A short break of a service must not lose the message for good."""
    market, tries = anywhere, []
    door = market.doors["calendar"]
    real = door.send

    async def refuses(message):
        tries.append(market.run.clock.now())
        raise NotTaken("the calendar is closed")

    door.send = refuses
    from market import call
    assert (await market.write(call("hanna", "2027-02-01T10:00Z"))).status == "later"
    for _ in range(24 * 4 * 3):
        await market.later(minutes=15)
    waits = [(b - a).total_seconds() / 60 for a, b in zip(tries, tries[1:])]
    assert waits == [15, 60, 240] + [720] * 5, "three days are 4320 minutes"
    [note] = market.notes("item")
    assert "5 tries" in note and "Hanna Lindqvist" in note and "the calendar is closed" in note
    assert market.sent(to="selam") == [note]
    key = "call:fennel-labs:2027-02-01T10:00Z"
    assert market.action(key)["state"] == "saved", "it stays open"
    door.send = real
    await market.later(hours=12)
    assert market.action(key)["state"] == "done" and len(market.sent("calendar")) == 1, "nobody has to propose it again"


async def test_the_owner_hears_of_a_service_that_always_breaks_and_then_says_that_it_has_nothing(tmp_path):
    """Not a refusal, but a fault, and the look-up works: found by the builder on 2026-12-25."""
    market = await Market(tmp_path).open()

    async def breaks(message):
        raise RuntimeError("the calendar fell over")

    market.doors["calendar"].send = breaks
    from market import call
    assert (await market.write(call("hanna", "2027-02-01T10:00Z"))).status == "later"
    for _ in range(24 * 4 * 4):
        await market.later(minutes=15)
    [note] = market.notes("item")
    assert "5 tries" in note and "Hanna Lindqvist" in note and "fell over" in note and market.sent(to="selam") == [note]
    await market.close()


async def test_a_door_that_takes_the_message_and_does_not_answer(anywhere):
    market = anywhere
    market.doors["mail"].silent = 1
    result = await market.write(mail("hanna"))
    await market.later(days=2)
    await market.write(mail("hanna"))
    assert len(market.sent()) == 1
    if market.mode == "neither":
        assert result.status == "unknown" and len(market.notes("item")) == 1 and market.sent(to="selam") == market.notes("item")
    else:
        assert result.status == "done" and market.notes("item") == []


async def test_a_door_that_takes_the_message_and_then_goes_down(anywhere):
    """The look-up fails too. It is asked again later, and nothing is sent twice."""
    market, door = anywhere, anywhere.doors["mail"]
    real, door.silent = door.send, 1

    async def then_down(message):
        try:
            return await real(message)
        finally:
            door.down = True

    door.send = then_down
    result = await market.write(mail("hanna"))
    door.send, door.down = real, False
    if market.mode == "neither":
        assert result.status == "unknown"
    else:
        assert result.status == "later" and market.action(FIRST["mail"])["state"] == "sending"
        assert (await market.write(mail("hanna"))).status == "later"
        await market.later(days=1)
        assert market.action(FIRST["mail"])["state"] == "done"
    assert len(market.sent()) == 1


async def test_a_slow_door_that_took_nothing_gets_it_later(anywhere):
    market = anywhere
    market.doors["mail"].slow_s = 1
    result = await market.write(mail("hanna"))
    assert market.sent() == []
    market.doors["mail"].slow_s = 0
    await market.later(minutes=15)
    if market.mode == "neither":
        assert result.status == "unknown" and market.sent() == [], "we cannot know, so we do not send again"
    else:
        assert result.status == "later" and len(market.sent()) == 1


async def test_a_message_that_arrives_after_we_gave_up_is_not_sent_again(anywhere):
    """The service answers nothing, has nothing, and takes the message in the end."""
    market, door, late = anywhere, anywhere.doors["mail"], []
    real = door.send

    async def much_later(message):
        late.append(message)
        await asyncio.Event().wait()

    door.send = much_later
    await market.write(mail("hanna"))
    door.send = real
    await real(late[0])
    await market.changes(entry="price", id="per_change", set={"cents": 36000})  # the text would be another one now
    await market.later(days=1)
    [text] = market.sent()
    assert "$300" in text
    if market.mode != "neither":
        action = market.action(FIRST["mail"])
        assert action["state"] == "done" and action["text"] == text, "we know which text went out"


async def test_two_equal_texts_to_the_same_person_both_go_out_once(anywhere):
    market = anywhere
    events = [await market.hears("hanna", f"Mail {n}") for n in range(3)]
    market.doors["mail"].silent = 1
    results = [await market.write(reply(event, "Thank you.")) for event in events]
    await market.later(days=1)
    assert market.sent() == ["Thank you."] * 3
    assert [r.status for r in results] == (["unknown"] if market.mode == "neither" else ["done"]) + ["done"] * 2
    refs = [market.action(r.key)["ref"] for r in results if r.status == "done"]
    assert len(set(refs)) == len(refs), "each action knows its own message"


async def test_an_equal_message_from_somebody_else_is_not_taken_for_ours(tmp_path):
    market = await Market(tmp_path, mode="lookup").open()
    from gatehouse.doors.base import Message
    door, real = market.doors["mail"], market.doors["mail"].send
    await real(Message("", "hanna", "Thank you."))
    event = await market.hears("hanna")
    door.slow_s = 1  # takes nothing in time
    assert (await market.write(reply(event, "Thank you."))).status == "later"
    door.slow_s = 0
    await market.later(days=1)
    assert len(market.sent()) == 2
    await market.close()


class Killed(BaseException):
    """Ends the work like a crash, in the same process."""


def dies_before_sending(point, key):
    if point == "sending" and not key.startswith("ask:"):
        raise Killed


async def test_an_action_that_ends_the_program_every_time_is_not_tried_for_ever(tmp_path):
    market = await Market(tmp_path, at=dies_before_sending).open()
    with pytest.raises(Killed):
        await market.write(mail("hanna"))
    await market.close()
    for _ in range(4):
        market = Market(tmp_path, at=dies_before_sending)
        with pytest.raises(Killed):
            await market.open()
        await market.close()
    market = await Market(tmp_path, at=dies_before_sending).open()
    [note] = market.notes("item")
    assert "5 tries" in note and "Hanna Lindqvist" in note and market.sent(to="selam") == [note]
    assert market.action(FIRST["mail"])["state"] == "saved" and market.sent() == []
    for _ in range(3):  # we go on, and the owner hears nothing new
        with pytest.raises(Killed):
            await market.later(days=1)
        await market.close()
        market = Market(tmp_path, at=dies_before_sending)
        await market.run.start()
    assert market.notes("item") == [note] and market.sent() == []
    await market.close()


async def test_after_a_crash_the_checks_run_again_before_it_is_sent(tmp_path):
    """The price rose while the program was down. The mail that never left goes out with the new one."""
    market = await Market(tmp_path / "run", mode="lookup", at=dies_before_sending).open()
    with pytest.raises(Killed):
        await market.write(mail("hanna"))
    market.run.leave_alone(person="tomas", because="in-0")
    await market.close()
    dearer = changed_registry(tmp_path, "products/delivery-harness.yaml", lambda p: p["prices"][0].update(version=2, cents=36000))
    market = await Market(tmp_path / "run", mode="lookup", files=dearer).open()
    [text] = market.sent()
    assert "$360" in text and "$300" not in text
    await market.close()


# --- 15: two copies at once -----------------------------------------------------------------------


@pytest.mark.parametrize("start_lock", [True, False], ids=["with the start lock", "without the start lock"])
@pytest.mark.parametrize("mode", MODES)
def test_two_copies_at_once_send_each_follow_up_once(tmp_path, copies_table, mode, start_lock):
    results = lab.two_copies(tmp_path, mode, start_lock, rounds=20)
    once = Counter({(person, "What happens when a build fails"): 1 for person in lab.FOLLOW_UPS} | {("nora", "Of course. I will send you an example."): 1})
    for codes, mails, records, promises, notes in results:
        assert codes == ([0, lab.REFUSED_TO_START] if start_lock else [0, 0])
        assert Counter(m for m in mails if not m[1].startswith("Open requests")) == once
        assert (records, promises, notes) == (1, ["Send an example"], [])
    copies_table.append((mode, start_lock, len(results), sorted({n for _, mails, *_ in results for n in Counter(mails).values()})))


async def test_a_second_copy_refuses_to_start_until_the_first_has_ended(tmp_path):
    first = await Market(tmp_path).open()
    second = Market(tmp_path)
    with pytest.raises(AlreadyRunning):
        await second.run.start()
    other = await Market(tmp_path, run_id="another-run").open()
    await first.close()
    await second.run.start()
    await second.close(), await other.close()


@pytest.mark.parametrize("mode", MODES)
async def test_a_copy_that_runs_keeps_its_action_and_one_that_died_does_not(tmp_path, mode):
    first = await Market(tmp_path, mode=mode, start_lock=False).open()
    second = await Market(tmp_path, mode=mode, start_lock=False).open()
    first.doors["mail"].slow_s = 0.15
    sending = asyncio.create_task(first.write(mail("hanna")))
    await asyncio.sleep(0.05)
    assert (await second.write(mail("hanna"))).status == "later"
    await second.run.work_due()
    assert (await sending).status == "done" and len(first.sent()) == 1

    first.doors["mail"].slow_s = 0
    sending = asyncio.create_task(first.write(mail("marcus")))
    first.run.store.run("UPDATE actions SET tries = tries")  # nothing: only keeps the two writes apart
    first.doors["mail"].slow_s = 5
    await asyncio.sleep(0.05)
    sending.cancel()
    first.run.close()
    await second.run.work_due()
    count = len(second.sent(to="marcus"))
    state = second.action("mail:delivery-harness-1:marcus:1")["state"]
    assert (count, state) == ((0, "unknown") if mode == "neither" else (1, "done"))
    await second.close()
