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
