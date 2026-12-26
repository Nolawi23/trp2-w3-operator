"""The real crew, heartbeat and core play our own market in virtual time. Only the model is a fake one."""

from __future__ import annotations

import json
import sqlite3
import sys
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
MARKET_DIR = REPO_ROOT / "market"
if str(MARKET_DIR) not in sys.path:
    sys.path.insert(0, str(MARKET_DIR))

import runner as market_runner
from fake_model import FakeModel

from gatehouse import agents as gatehouse_agents
from gatehouse.agents.crew import Crew
from gatehouse.agents.gateway import Gateway
from gatehouse.agents.spend import Spend
from gatehouse.config import JOBS

AGENTS = str(REPO_ROOT / "registry" / "agents")
OWN = ("selam", "biniam", "rahel")
FAST = replace(JOBS, short_wait_s=0.02, rest_s=0.05, busy_wait_s=0.01)


def fake_desk(folder, model=None):
    model = model or FakeModel()
    folder.mkdir(parents=True, exist_ok=True)
    return Gateway({"gemini": model}, Spend(folder / "spend.db", 0, lambda: 1_766_646_000.0), timing=FAST, pause=False)


async def play(out, desk, **options):
    settings = {"teams_count": 6, "days": 7, "seed": 1, "agents": AGENTS, "out_dir": out, "run_id": "crew", "desk": desk} | options
    return await market_runner.run_simulation(**settings)


def rows(out, sql, *values, run_id="crew"):
    with closing(sqlite3.connect(out / "state" / f"{run_id}.db")) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(sql, values)]


def taken(out, door):
    with closing(sqlite3.connect(out / "doors" / f"{door}.db")) as db:
        db.row_factory = sqlite3.Row
        return [{**dict(row), "data": json.loads(row["data"])} for row in db.execute("SELECT * FROM taken ORDER BY n")]


def score(out):
    return json.loads((out / "score.json").read_text())


def to_prospects(out):
    return [mail for mail in taken(out, "mail") if mail["recipient"] not in OWN]


def test_the_adapter_is_the_real_crew(tmp_path):
    desk = fake_desk(tmp_path)
    adapter = gatehouse_agents.build_market_adapter(None, None, desk)
    assert type(adapter.crew) is Crew and adapter.crew.gateway is desk


@pytest.fixture(scope="module")
def week(tmp_path_factory):
    """Six teams, seven days, once for all the questions below."""
    import asyncio

    out = tmp_path_factory.mktemp("week")
    model = FakeModel()
    return out, asyncio.run(play(out, fake_desk(out, model))), model


def test_every_agent_had_work_and_nothing_stays_open(week):
    out, summary, model = week
    assert summary.weeks_written == [1] and summary.restarts_done == 0 and not summary.stopped_early
    assert {"lead", "research", "outreach", "conversation", "reviewer"} <= set(model.asked)
    assert rows(out, "SELECT id FROM events WHERE handled_at IS NULL") == []
    assert rows(out, "SELECT id FROM jobs WHERE state != 'done' AND next_try IS NULL") == []
    assert len(to_prospects(out)) >= 6


def test_rules_tiers_and_approvals_are_the_real_ones(week):
    """In the first two days approval mode is on: every mail has the owner's yes. Every text of an agent has a verdict."""
    out, _, _ = week
    early = rows(out, "SELECT key, approval, owner_text FROM actions WHERE kind IN ('mail', 'reply', 'owed') AND state = 'done' AND done_at < '2026-12-30T09'")
    decided = {row["id"]: row for row in rows(out, "SELECT * FROM approvals WHERE state = 'yes'")}
    assert early and all(row["approval"] in decided for row in early)
    assert len(rows(out, "SELECT id FROM verdicts")) >= len({mail["text"] for mail in to_prospects(out)}) - 1  # the one that the owner wrote needs none
    assert score(out)["breaches"] == []


def test_the_owners_own_words_go_out_in_place_of_ours(week):
    out, _, _ = week
    changed = rows(out, "SELECT text, owner_text FROM actions WHERE owner_text IS NOT NULL AND state = 'done'")
    assert len(changed) == 1 and changed[0]["owner_text"] in [mail["text"] for mail in to_prospects(out)]


def test_nobody_answers_the_notes_that_code_writes_to_the_owner(week):
    """Each answer would be a job for the lead, so a real model would be paid for nothing. Only a team without a clear product gets one."""
    out, _, _ = week
    asked = rows(out, "SELECT person FROM actions WHERE kind = 'ask' AND state = 'done' AND (json_extract(origin, '$.agent') IS NOT NULL OR text LIKE '%which of our products%')")
    answers = rows(out, "SELECT person FROM events WHERE kind = 'mail.received' AND same_as IS NULL AND person IN ('selam', 'biniam', 'rahel')")
    assert asked and sorted(row["person"] for row in answers) == sorted(row["person"] for row in asked)


async def test_the_agents_come_from_the_folder_that_was_named(tmp_path):
    """The records of that folder are the ones that work, not the ones of the registry."""
    folder = tmp_path / "agents"
    folder.mkdir()
    for file in Path(AGENTS).glob("*.yaml"):
        text = file.read_text()
        (folder / file.name).write_text(text.replace("role: Lead", "role: Lead of the other folder") if file.stem == "lead" else text)
    model, seen = FakeModel(), []
    inner = model.answer

    async def answer(candidate, request):
        seen.append(request.system)
        return await inner(candidate, request)

    model.answer = answer
    await play(tmp_path / "out", fake_desk(tmp_path, model), days=1, agents=str(folder))
    assert any("Lead of the other folder" in system for system in seen)


async def test_30_teams_over_28_days_with_all_trouble_and_both_restarts(tmp_path):
    summary = await play(tmp_path, fake_desk(tmp_path), teams_count=30, days=28)
    assert summary.restarts_done == 2 and summary.weeks_written == [1, 2, 3, 4] and not summary.stopped_early
    assert {"trouble-mail-down", "trouble-mail-silent", "trouble-dup-reorder-1", "trouble-dup-reorder-2"} <= set(summary.troubles_applied)
    found = score(tmp_path)
    assert found["breaches"] == [] and all(rule["kept"] for rule in found["hidden_rules"])
    orders = [(order["data"]["team"], order["data"]["number"]) for order in taken(tmp_path, "orders")]
    assert orders and len(orders) == len(set(orders))
    assert found["calls"]["booked"] >= 1
    orchid = next(team for team in found["teams"] if team["team_id"] == "orchid-property")
    assert orchid["end_state"] in orchid["right_end_states"], "they cancel a call, and our mail before that is no mail after a no"
    # the learning loop: forecasts are scored, a wrong one makes a new version, and the weeks show the way of it
    assert any(one["scored"] for one in found["learning"]["forecasts"]) and found["learning"]["lessons"][0]["state"] == "approved"
    first = found["learning"]["lessons"][0]
    before, after = (json.loads((tmp_path / "memory" / week / "agents.json").read_text())[first["agent"]] for week in ("week-1", "week-4"))
    assert after["version"] > before["version"] and first["instruction"] in after["instructions"]
    worked = rows(tmp_path, "SELECT DISTINCT agent_version FROM model_calls WHERE agent = ? AND job NOT LIKE 'trial:%'", first["agent"])
    assert {before["version"], before["version"] + 1} <= {row["agent_version"] for row in worked}, "and the new version has worked"
    assert any(row["came_true"] is not None for row in json.loads((tmp_path / "memory" / "week-2" / "forecasts.json").read_text()))
    assert rows(tmp_path, "SELECT id FROM events WHERE handled_at IS NULL") == []
    news = rows(tmp_path, "SELECT team, count(*) AS n FROM events WHERE kind = 'delivery.updated' GROUP BY team")
    assert news and all(row["n"] <= 5 for row in news)  # the customer hears of milestones, not of every step of every change


def test_the_owner_says_which_product_a_team_gets(week):
    from datetime import UTC, datetime

    script = market_runner.market_owner.OwnerScript(market_runner.market_owner.load_owner_script(), market_runner.market_teams.load_teams().teams, start_time=datetime(2026, 12, 28, tzinfo=UTC))
    asked = "No first mail can start: it is not clear which of our products {} needs: delivery-harness or spec-clinic. Their need: x. Please decide it."
    assert "gets spec-clinic" in script.which_product(asked.format("Andes Specialty Roasters")).text
    assert "Alpine Energy Metering gets delivery-harness" in script.which_product(asked.format("Alpine Energy Metering")).text
    assert script.which_product("The goal is in danger.") is None


def test_nobody_answers_a_vague_question_for_ever():
    from datetime import UTC, datetime

    now = datetime(2026, 12, 28, tzinfo=UTC)
    config, teams = market_runner.market_owner.load_owner_script(), market_runner.market_teams.load_teams().teams
    script = market_runner.market_owner.OwnerScript(config, teams, start_time=now)
    said = [script.receive_question("selam", f"Anything else to know, part {n}?", now).text for n in range(4)]
    assert said[0] and said[1] and said[2:] == ["", ""]
    script = market_runner.market_owner.OwnerScript.from_dict(config, teams, script.to_dict())  # also after a pause
    assert script.receive_question("selam", "And now?", now).text == ""
    assert "Friday" in script.receive_question("biniam", "At which hours does the owner take calls?", now).text


async def test_a_team_without_a_clear_product_gets_its_mail_after_the_owner_has_said_it(tmp_path):
    model = FakeModel()
    inner = model._research

    async def unclear(request, tools):
        [(name, args)] = await inner(request, tools)
        return [(name, args | {"product": "unclear" if "alpine" in request.job else "delivery-harness"})]

    model._research = unclear
    await play(tmp_path, fake_desk(tmp_path, model), days=3)
    assert [mail["recipient"] for mail in to_prospects(tmp_path)].count("matthias") == 1


def test_time_does_not_press_in_our_market(tmp_path):
    import desk as market_desk

    timing = market_desk.open_desk("fake", tmp_path, calls=1, usd=0).timing
    assert min(timing.slice_s, timing.start_slice_s) >= 3600
