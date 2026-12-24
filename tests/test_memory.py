"""B5: what we remember, replace and forget, and what we promised."""

from __future__ import annotations

import pytest

from market import mail, reply


def values(market, *where):
    return [entry["value"] for entry in market.run.memory.read(*where)]


async def test_remember_and_read(market):
    memory = market.run.memory
    memory.remember("prospect", "hanna", "wish", "Fewer open requests", source="in-1", source_time="2026-12-28T08:00:00Z")
    memory.remember("prospect", "tomas", "wish", "Proof", source="in-2")
    memory.remember("business", "gatehouse", "slots", "Tuesday", source="in-3")
    [entry] = memory.read("prospect", "hanna")
    assert {k: entry[k] for k in ("scope", "subject", "key", "value", "source")} == {"scope": "prospect", "subject": "hanna", "key": "wish", "value": "Fewer open requests", "source": "in-1"}
    assert entry["source_time"].startswith("2026-12-28T08:00") and entry["recorded_at"].startswith("2026-12-28T09:00")
    assert entry["replaced_by"] is None and entry["forgotten_at"] is None
    assert values(market, "business", "gatehouse") == ["Tuesday"] and values(market, "work", "hanna") == []
    with pytest.raises(ValueError):
        memory.remember("gossip", "hanna", "x", "y", source="in-1")


async def test_the_same_fact_from_the_same_source_is_kept_once(market):
    ids = {market.run.memory.remember("prospect", "hanna", "wish", "Fewer requests", source="in-1") for _ in range(3)}
    assert len(ids) == 1 and values(market, "prospect", "hanna") == ["Fewer requests"]


async def test_replace_keeps_the_old_entry_and_points_to_the_new_one(market):
    memory = market.run.memory
    old = memory.remember("prospect", "hanna", "budget", "small", source="in-1")
    new = memory.replace(old, "larger", source="in-2")
    assert values(market, "prospect", "hanna") == ["larger"]
    row = market.run.store.one("SELECT value, replaced_by FROM memory WHERE id = ?", old)
    assert tuple(row) == ("small", new)
    with pytest.raises(ValueError):
        memory.replace(old, "again", source="in-3")


async def test_forget_deletes_the_value_and_every_older_version(market):
    memory = market.run.memory
    first = memory.remember("prospect", "hanna", "phone", "secret-number-one", source="in-1")
    second = memory.replace(first, "secret-number-two", source="in-2")
    third = memory.replace(second, "secret-number-three", source="in-3")
    other = memory.remember("prospect", "hanna", "wish", "stays here", source="in-1")
    memory.forget(third)
    assert values(market, "prospect", "hanna") == ["stays here"]
    rows = market.run.store.every("SELECT * FROM memory ORDER BY id")
    assert [row["value"] for row in rows] == [None, None, None, "stays here"]
    assert all(row["forgotten_at"] and row["recorded_at"] for row in rows[:3]) and rows[3]["id"] == other
    raw = b"".join(p.read_bytes() for p in market.run.store.path.parent.iterdir())
    assert b"secret-number" not in raw and b"stays here" in raw, "the value is gone from the files too"


async def test_forget_works_as_a_part_of_a_larger_step(market):
    memory, store = market.run.memory, market.run.store
    entry = memory.remember("prospect", "hanna", "phone", "secret-number", source="in-1")
    with store.transaction():
        memory.forget(entry)
        memory.remember("prospect", "hanna", "wish", "stays here", source="in-2")
    assert values(market, "prospect", "hanna") == ["stays here"]
    raw = b"".join(p.read_bytes() for p in store.path.parent.iterdir())
    assert b"secret-number" not in raw and b"stays here" in raw, "the value is gone from the files when the step is over"


async def test_forgetting_an_old_version_leaves_the_current_one(market):
    memory = market.run.memory
    first = memory.remember("prospect", "hanna", "phone", "one", source="in-1")
    memory.replace(first, "two", source="in-2")
    memory.forget(first)
    assert values(market, "prospect", "hanna") == ["two"]


async def test_an_opt_out_survives_that_everything_about_a_person_is_forgotten(market):
    market.run.memory.remember("prospect", "derek", "mood", "curt", source="in-1")
    market.run.leave_alone(person="derek", because="in-1")
    market.run.memory.forget_subject("derek")
    assert values(market, "prospect", "derek") == []
    assert (await market.write(mail("derek"))).rule == 1
    assert market.sent() == []


async def test_a_promise_is_saved_when_its_message_is_done_and_only_once(market):
    event = await market.hears("hanna")
    market.doors["mail"].down = True
    answer = reply(event, "I will send you an example.", promises=[{"text": "Send an example of a failed build", "due": "2026-12-30"}, {"text": "Call back"}])
    assert (await market.write(answer)).status == "later"
    assert market.run.store.every("SELECT * FROM commitments") == [], "nothing was promised yet"
    market.doors["mail"].down = False
    await market.later(hours=1)
    await market.write(answer)
    rows = [dict(row) for row in market.run.store.every("SELECT * FROM commitments ORDER BY n")]
    assert [(r["person"], r["team"], r["text"], r["due"]) for r in rows] == [
        ("hanna", "fennel-labs", "Send an example of a failed build", "2026-12-30"), ("hanna", "fennel-labs", "Call back", None)]
    assert all(r["made_at"] and r["kept_at"] is None for r in rows)
