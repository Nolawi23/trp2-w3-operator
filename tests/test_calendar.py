"""The calendar is the time of one person: two calls never overlap, and nobody gets a second call while one is ahead."""

from __future__ import annotations

import pytest

from market import call

AT_TWO = "2026-12-30 14:00 to 14:30 UTC"  # the time of every call that names no slot


@pytest.mark.parametrize("slot, free", [
    ("2026-12-30T14:00Z", False), ("2026-12-30T17:29+03:00", False), ("2026-12-30T13:31Z", False),
    ("2026-12-30T13:30Z", True), ("2026-12-30T14:30Z", True), ("2026-12-31T14:00Z", True),
])
async def test_two_calls_never_overlap(market, slot, free):
    assert (await market.write(call("hanna"))).status == "done"
    result = await market.write(call("marcus", slot))
    if free:
        assert result.status == "done" and len(market.sent("calendar")) == 2
    else:
        assert result.status == "refused" and AT_TWO in result.reason and len(market.sent("calendar")) == 1
        assert not any(name in result.reason for name in ("Hanna", "Fennel")), "the agent may repeat the reason to somebody else"


@pytest.mark.parametrize("state, taken", [
    ("saved", True), ("waiting", True), ("approved", True), ("sending", True), ("unknown", True), ("done", True), ("refused", False), ("replaced", False),
])
async def test_a_time_is_taken_whatever_became_of_the_other_call(market, state, taken):
    await market.write(call("hanna"))
    market.run.store.run("UPDATE actions SET state = ? WHERE kind = 'call'", state)
    assert (await market.write(call("marcus"))).status == ("refused" if taken else "done")


async def test_a_team_with_a_call_ahead_gets_no_second_one(market):
    assert (await market.write(call("hanna"))).status == "done"
    for person in ("hanna", "tomas"):
        second = await market.write(call(person, "2027-01-04T10:00Z"))
        assert second.status == "refused" and "2026-12-30 14:00" in second.reason, person
    await market.later(days=2, hours=5)
    assert (await market.write(call("tomas", "2027-01-04T10:00Z"))).status == "done", "the first call has begun"
    assert len(market.sent("calendar")) == 2


async def test_one_person_gets_no_second_call_either_also_under_another_id(market):
    for id, team, address in (("ana", None, "ana@home.example"), ("ana2", None, " ANA@home.example"), ("ben", None, None), ("ines2", "loomtide", "ines@quayside-freight.example")):
        market.run.add_person(id, team, id.title(), address)
    assert (await market.write(call("ana"))).status == (await market.write(call("ines", "2026-12-30T16:00Z"))).status == "done"
    for person in ("ana", "ana2", "ines2"):
        assert "already" in (await market.write(call(person, "2027-01-04T10:00Z"))).reason, person
    assert (await market.write(call("ben", "2027-01-04T10:00Z"))).status == "done"


@pytest.mark.parametrize("named", [
    {"call_id": "calendar-1"}, {"team": "fennel-labs"}, {"person": "hanna"}, {"slot": "2026-12-30T17:00+03:00"}, {"call_id": "their-own-id", "team": "fennel-labs", "person": "hanna"},
])
async def test_a_cancelled_call_frees_its_time_and_its_team(market, named):
    await market.write(call("hanna"))
    await market.write(call("yuki", "2026-12-30T16:00Z"))
    await market.event("call.updated", {**named, "state": "cancelled"})
    assert (await market.write(call("marcus"))).status == "done"
    assert (await market.write(call("tomas", "2026-12-31T10:00Z"))).status == "done"
    assert "already" in (await market.write(call("yuki", "2026-12-31T11:00Z"))).reason, "the other call stays"
    assert market.notes("item") == [] and len(market.sent("calendar")) == 4


async def test_a_cancelled_call_does_not_pass_for_a_booked_one(market):
    """The calendar has this key already and would not book it again. So the agent has to find another time."""
    await market.write(call("hanna"))
    await market.event("call.updated", {"person": "hanna", "state": "cancelled"})
    again = await market.write(call("hanna"))
    assert again.status == "refused" and "cancelled" in again.reason
    assert (await market.write(call("hanna", "2026-12-30T14:15Z"))).status == "done"


async def test_a_call_that_is_cancelled_before_it_left_never_leaves(market):
    market.doors["calendar"].down = True
    assert (await market.write(call("hanna"))).status == "later"
    await market.event("call.updated", {"team": "fennel-labs", "state": "cancelled"})
    market.doors["calendar"].down = False
    await market.later(hours=1)
    assert market.sent("calendar") == []
    assert market.action("call:fennel-labs:2026-12-30T14:00Z")["state"] == "refused"
    assert (await market.write(call("marcus"))).status == "done"


@pytest.mark.parametrize("payload", [{}, {"call_id": "c-9"}, {"team": "loomtide"}, {"team": "fennel-labs", "slot": "2026-12-30T15:00Z"}, {"person": "hanna", "slot": "some day"}])
async def test_a_cancelled_call_that_we_do_not_find_is_for_the_owner(market, payload):
    await market.write(call("hanna"))
    await market.event("call.updated", {**payload, "state": "cancelled"})
    assert len(market.notes("item")) == 1
    assert AT_TWO in (await market.write(call("marcus"))).reason, "nothing changed"


async def test_only_a_cancelled_call_is_free_and_hearing_it_again_is_no_news(market):
    await market.write(call("hanna"))
    await market.event("call.updated", {"person": "hanna", "state": "confirmed"})
    assert AT_TWO in (await market.write(call("marcus"))).reason
    for more in ({}, {}, {"why": "ill"}):
        await market.event("call.updated", {"call_id": "calendar-1", "state": "cancelled", **more})
    assert market.notes("item") == []


async def test_an_old_cancellation_that_comes_again_leaves_the_new_call_alone(market):
    """It names the team and no time. Read a second time, it would mean the call that we booked since then."""
    notice = {"call_id": "their-own-id", "team": "fennel-labs", "state": "cancelled"}
    await market.write(call("hanna"))
    await market.event("call.updated", notice)
    assert (await market.write(call("hanna", "2026-12-31T10:00Z"))).status == "done"
    await market.event("call.updated", notice)
    assert "2026-12-31 10:00" in (await market.write(call("marcus", "2026-12-31T10:00Z"))).reason, "its time is still taken"


async def test_how_long_a_call_lasts_is_an_entry(market):
    market.doors["calendar"].down = True
    assert [(await market.write(call(person, slot))).status for person, slot in (("hanna", "2026-12-30T14:00Z"), ("marcus", "2026-12-30T14:30Z"))] == ["later"] * 2
    await market.changes(entry="owner", id="gatehouse", set={"call_minutes": 60})
    assert "14:30 to 15:30" in (await market.write(call("yuki", "2026-12-30T15:15Z"))).reason
    market.doors["calendar"].down = False
    await market.later(hours=1)
    assert len(market.sent("calendar")) == 1, "the last check before sending knows it too"
