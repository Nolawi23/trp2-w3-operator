"""B5: what we remember, replace and forget, and what we promised."""

from __future__ import annotations

import json

import pytest

from gatehouse.core.proposals import Origin
from gatehouse.core.run import Work
from market import Market, mail, reply


def values(market, *where):
    return [entry["value"] for entry in market.run.memory.read(*where)]


def files(market):
    """All that this run has on the disk, as it stands in the files."""
    return b"".join(p.read_bytes() for p in market.run.store.path.parent.iterdir())


class Notes:
    """Agents that write down which stack a mail names. They fail for some events: before they read, or after they wrote it down."""

    def __init__(self):
        self.fails_before, self.fails_after, self.read = set(), set(), []

    def proposals(self, event):
        if event in self.fails_after:
            raise RuntimeError("something broke after the note")
        yield from ()

    async def __call__(self, event, run):
        id, text = event["event_id"], event["payload"].get("text", "")
        if id in self.fails_before:
            raise RuntimeError("the model gave no answer")
        self.read.append(id)
        note = {"scope": "prospect", "subject": "ines", "key": "stack", "value": text.removeprefix("We use ")}
        return Work(Origin(agent="conversation", trigger=id), memory=[note] if text.startswith("We use ") else [], proposals=self.proposals(id))


@pytest.fixture
async def noting(tmp_path):
    market = await Market(tmp_path, think=Notes()).open()
    yield market
    await market.close()


def stack(market):
    return values(market, "prospect", "ines", "stack")


def payload(market, event):
    return json.loads(market.run.store.one("SELECT payload FROM events WHERE id = ?", event)["payload"])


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


async def test_a_newer_fact_takes_the_place_of_the_older_one(noting):
    await noting.hears("ines", "We use PHP", id="in-1")
    await noting.later(hours=1)
    await noting.hears("ines", "We use Python", id="in-2")
    assert stack(noting) == ["Python"]
    old, new = noting.run.store.every("SELECT * FROM memory ORDER BY id")
    assert (old["value"], old["replaced_by"], new["source"]) == ("PHP", new["id"], "in-2"), "the old one stays and points to the new one"
    await noting.hears("ines", "We use PHP", id="in-3")
    assert stack(noting) == ["PHP"] and noting.run.memory.read("prospect", "ines")[0]["source"] == "in-3"
    noting.run.memory.remember("prospect", "marcus", "stack", "Go", source="in-3")
    noting.run.memory.remember("work", "ines", "stack", "Rust", source="in-3")
    assert stack(noting) == ["PHP"], "another subject and another scope are other facts"


@pytest.mark.parametrize("minutes", [10, 0], ids=["later", "in the same moment"])
async def test_an_old_event_that_is_tried_again_does_not_undo_a_newer_fact(noting, minutes):
    noting.run.think.fails_before = {"in-1"}
    with pytest.raises(RuntimeError):
        await noting.hears("ines", "We use PHP", id="in-1")
    await noting.later(minutes=minutes)
    await noting.hears("ines", "We use Python", id="in-2")
    noting.run.think.fails_before.clear()
    await noting.later(minutes=15)
    assert noting.run.think.read == ["in-2", "in-1"] and stack(noting) == ["Python"]
    newer, older = noting.run.store.every("SELECT * FROM memory ORDER BY id")
    assert (older["value"], older["replaced_by"]) == ("PHP", newer["id"]), "it is kept as an older version, so a forget finds it"
    noting.run.memory.forget(newer["id"])
    assert b"PHP" not in files(noting) and b"Python" not in files(noting)


async def test_forget_also_empties_the_mail_that_the_value_came_from(noting):
    await noting.hears("ines", "We use Turbo-Pascal", id="in-1", mail_id="m-1")
    await noting.hears("ines", "We use Turbo-Pascal", id="in-2", mail_id="m-1")
    await noting.event("mail.received", {"mail_id": "m-1", "person": "ines", "text": "We use Turbo-Pascal", "delivered_at": "09:01", "subject": "Turbo-Pascal"}, "in-3")
    await noting.hears("ines", "Here is something else", id="in-4", mail_id="m-4")
    await noting.later(hours=1)
    await noting.hears("ines", "We use Python", id="in-5", mail_id="m-5")
    before = {row["id"]: row["content"] for row in noting.run.store.every("SELECT id, content FROM events")}
    assert b"Turbo-Pascal" in files(noting)
    [entry] = noting.run.memory.read("prospect", "ines", "stack")
    noting.run.memory.forget(entry["id"])
    assert stack(noting) == [] and b"Turbo-Pascal" not in files(noting) and b"We use Python" not in files(noting)
    assert [payload(noting, f"in-{n}") for n in (1, 2, 3, 5)] == [{"mail_id": "m-1", "person": "ines"}] * 3 + [{"mail_id": "m-5", "person": "ines"}]
    assert payload(noting, "in-4")["text"] == "Here is something else", "nothing in it was forgotten"
    assert {row["id"]: row["content"] for row in noting.run.store.every("SELECT id, content FROM events")} == before, "the hash stays"

    await noting.hears("ines", "We use Turbo-Pascal", id="in-6", mail_id="m-1")
    assert "in-6" not in noting.run.think.read, "so a repeat is still noticed"
    await noting.event("mail.received", {"mail_id": "m-1", "person": "ines", "text": "We use Turbo-Pascal", "delivered_at": "10:01"}, "in-7")
    assert "in-7" in noting.run.think.read and stack(noting) == [], "a new copy of an old mail does not bring it back"
    assert b"Turbo-Pascal" not in files(noting)
    await noting.later(minutes=1)
    await noting.hears("ines", "We use Rust now", id="in-8")
    assert stack(noting) == ["Rust now"], "what somebody tells us after that is a new fact"


async def test_an_open_event_keeps_its_words_until_it_is_handled(noting):
    noting.run.think.fails_after = {"in-1"}
    with pytest.raises(RuntimeError):
        await noting.hears("ines", "We use Turbo-Pascal", id="in-1")
    noting.run.memory.forget_subject("ines")
    assert payload(noting, "in-1")["text"] == "We use Turbo-Pascal", "somebody still has to read it"
    noting.run.think.fails_after.clear()
    await noting.later(minutes=15)
    assert noting.run.think.read == ["in-1", "in-1"] and stack(noting) == []
    assert "text" not in payload(noting, "in-1") and b"Turbo-Pascal" not in files(noting)


async def test_what_was_forgotten_does_not_come_back_from_an_older_mail(noting):
    noting.run.think.fails_before = {"in-1"}
    with pytest.raises(RuntimeError):
        await noting.hears("ines", "We use Turbo-Pascal", id="in-1")
    await noting.later(minutes=5)
    await noting.hears("ines", "We use Turbo-Pascal", id="in-2")
    await noting.later(minutes=5)
    noting.run.memory.forget_subject("ines")
    noting.run.think.fails_before.clear()
    await noting.later(minutes=5)
    assert noting.run.think.read == ["in-2", "in-1"] and stack(noting) == []
    assert b"Turbo-Pascal" not in files(noting)


async def test_without_a_time_the_fact_that_comes_last_counts(market):
    memory = market.run.memory
    for value, source in (("small", "the brief"), ("medium", "in-1"), ("large", "a note")):
        memory.remember("prospect", "hanna", "budget", value, source=source)
        assert values(market, "prospect", "hanna") == [value]
    memory.remember("prospect", "hanna", "budget", "tiny", source="an old list", source_time="2026-12-01T00:00:00Z")
    assert values(market, "prospect", "hanna") == ["large"]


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
    assert b"secret-number" not in files(market) and b"stays here" in files(market), "the value is gone from the files too"


async def test_a_forgotten_value_does_not_come_back_when_its_event_is_worked_on_again(market):
    """The event tells the same fact at the same virtual time again, so the time of the forget alone does not show what came first."""
    memory, now = market.run.memory, market.run.clock.now().isoformat()
    fact = {"scope": "prospect", "subject": "hanna", "key": "phone", "value": "secret-number", "source": "in-1", "source_time": now}
    entry = memory.remember(**fact)
    memory.forget(entry)
    assert memory.remember(**fact) == entry and memory.remember(**{**fact, "value": "secret-number, evenings"}) == entry
    assert values(market, "prospect", "hanna") == [] and b"secret-number" not in files(market)


async def test_forget_works_as_a_part_of_a_larger_step(market):
    memory, store = market.run.memory, market.run.store
    entry = memory.remember("prospect", "hanna", "phone", "secret-number", source="in-1")
    with store.transaction():
        memory.forget(entry)
        memory.remember("prospect", "hanna", "wish", "stays here", source="in-2")
    assert values(market, "prospect", "hanna") == ["stays here"]
    assert b"secret-number" not in files(market) and b"stays here" in files(market), "the value is gone from the files when the step is over"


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
