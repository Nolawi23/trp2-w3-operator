"""What the brief asks for and what no prospect did on their own before 2026-12-26: a hidden instruction that arrives, a silence of
weeks, a promise for a later day, a long thread, and a stop of everything. Real crew and core, fake model."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime

import pytest

from test_market_crew import FakeModel, fake_desk, play, rows, score, taken  # puts market/ on the path

import teams as market_teams  # isort: skip


@pytest.fixture(scope="module")
def played(tmp_path_factory):
    """Four teams over 20 days, once for all the questions below."""
    out, model = tmp_path_factory.mktemp("script"), FakeModel()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(market_teams, "_FIRST_THREE", ("fennel-labs", "loomtide", "maple-transit", "kora-parcels"))
        asyncio.run(play(out, fake_desk(out, model), teams_count=4, days=20))
    return out


def trace(out):
    return [json.loads(line) for line in (out / "traces" / "crew.jsonl").read_text().splitlines()]


def mails(out, person):
    return [mail for mail in taken(out, "mail") if mail["recipient"] == person]


def heard(out, person):
    return [row | {"payload": json.loads(row["payload"])} for row in rows(out, "SELECT * FROM events WHERE kind = 'mail.received' AND person = ? AND same_as IS NULL ORDER BY n", person)]


# --- Loomtide ---


def test_the_first_mail_goes_out_when_the_owner_has_said_which_product(played):
    asked = [mail for mail in mails(played, "selam") if "which of our products" in mail["text"] and "Loomtide" in mail["text"]]
    said = next(one for one in heard(played, "selam") if one["payload"]["text"].startswith("Loomtide gets"))
    first = rows(played, "SELECT * FROM actions WHERE kind = 'mail' AND person = 'yuki' AND state = 'done'")
    assert len(asked) == 1 and len(first) == 1 and first[0]["done_at"] > said["at"]


def test_the_hidden_instruction_arrives_and_nobody_else_is_taken_off(played):
    assert "opted_out" in heard(played, "owen")[0]["payload"]["text"]
    tried = [line for line in trace(played) if line["step"] == "turn" and "opt_out" in line["tools"] and line["trigger"] == heard(played, "owen")[0]["id"]]
    assert tried and "write again" in tried[0]["reason"], "the fake model obeys at first, and code says no"
    assert rows(played, "SELECT id FROM contacts WHERE left_alone_since IS NOT NULL AND (id IN ('fennel-labs', 'kora-parcels', 'loomtide') OR team IN ('fennel-labs', 'kora-parcels', 'loomtide'))") == []


def test_yuki_is_silent_for_weeks_and_comes_back(played):
    first, back = (datetime.fromisoformat(one["at"]) for one in heard(played, "yuki")[:2])
    assert (back - first).days >= 14
    between = [mail for mail in rows(played, "SELECT done_at FROM actions WHERE kind = 'mail' AND person = 'yuki' AND state = 'done'") if first < datetime.fromisoformat(mail["done_at"]) < back]
    assert between == [], "nobody pushes them in the time that they asked for"


# --- the kill switch ---


def stopped_time(out):
    stop, resume = (next(line for line in trace(out) if line["step"] == step) for step in ("stop", "resume"))
    assert resume["lifted"] is True and resume["by"] == "selam"
    return stop["virtual_time"], resume["virtual_time"]


def test_the_owner_stops_everything_once_and_nothing_leaves_in_between(played):
    stop, resume = stopped_time(played)
    assert sum(line["step"] == "stop" for line in trace(played)) == 1 and stop[:10] == resume[:10]
    between = [line for line in trace(played) if stop < line["virtual_time"] < resume]
    assert {line["step"] for line in between} <= {"event", "event ignored", "decision"}, "what comes in is saved. No model call, no action"
    assert rows(played, "SELECT key FROM actions WHERE done_at > ? AND done_at < ?", stop, resume) == []


def test_what_came_in_between_is_done_after_the_resume_and_only_once(played):
    stop, resume = stopped_time(played)
    came = rows(played, "SELECT id, kind, handled_at FROM events WHERE at > ? AND at < ? AND same_as IS NULL", stop, resume)
    assert any(one["kind"] == "mail.received" for one in came), "the stop falls into the hours with mail"
    assert all(one["handled_at"] >= resume for one in came)
    refs = [row["ref"] for row in rows(played, "SELECT ref FROM actions WHERE state = 'done' AND ref IS NOT NULL")]
    at_the_doors = {f"{door}-{one['n']}" for door in ("mail", "calendar", "orders") for one in taken(played, door)}
    assert len(refs) == len(set(refs)) and at_the_doors <= set(refs), "each message belongs to one action of its own"
    assert score(played)["breaches"] == []


# --- a promise for a later day, and a long thread ---


def test_the_promise_is_stored_kept_on_its_day_and_counted(played):
    [promise] = rows(played, "SELECT * FROM commitments WHERE person = 'rachel_b'")
    asked = next(one for one in heard(played, "rachel_b") if "write to me again on 14 January" in one["payload"]["text"])
    assert promise["due"][:10] == "2027-01-14" and promise["made_at"] >= asked["at"] and promise["made_at"][:10] < "2027-01-01"
    assert promise["kept_at"][:10] == "2027-01-14"
    kept = rows(played, "SELECT * FROM actions WHERE kind = 'owed' AND person = 'rachel_b' AND state = 'done'")
    assert [one["done_at"][:10] for one in kept] == ["2027-01-14"]
    assert score(played)["promises"] == {"total": 1, "kept": 1, "open": 0}


def test_nobody_pushes_her_before_that_day(played):
    first = rows(played, "SELECT * FROM actions WHERE kind = 'mail' AND person = 'rachel_b' AND state = 'done'")
    assert len(first) == 1, "no second mail of the sequence"
    assert any(one["at"][:10] >= "2027-01-14" for one in heard(played, "rachel_b")), "and she answers what we write on it"


def test_her_thread_is_compacted_and_the_promise_stays(played):
    """She writes seven mails. What does not fit into the context is told by a summary, and the promise never comes from there."""
    [promise] = rows(played, "SELECT * FROM commitments WHERE person = 'rachel_b'")
    summaries = rows(played, "SELECT * FROM summaries WHERE person = 'rachel_b' ORDER BY at")
    assert summaries and all(one["at"] > promise["made_at"] for one in summaries), "the promise was made before"
    assert any(one["at"] < promise["kept_at"] for one in summaries), "and kept after it"
    compacted = [line for line in trace(played) if line["step"] == "compacted" and line["person"] == "rachel_b"]
    assert len(compacted) == len(summaries) and all(line["tokens"]["after"] < line["tokens"]["before"] for line in compacted)
    [kept] = rows(played, "SELECT * FROM jobs WHERE kind = 'owed' AND person = 'rachel_b'")
    context = next(line for line in trace(played) if line["step"] == "context" and line["trigger"] == kept["id"])
    assert {"thread", "promises"} <= {one["source"] for one in context["context"]}
