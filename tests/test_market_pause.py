"""A run of our market that a cap, a limit of a model, an outage or a kill ends in the middle, and that goes on later. Only the model is a fake one."""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from test_market_crew import FAST, FakeModel, play, rows, score, taken, to_prospects  # it puts market/ on the path

import desk as market_desk
import weeks as market_weeks
from gatehouse.agents.providers import Fault
from gatehouse.config import ConfigError
from market import Market

DAYS = 5
QUICK = {"days": DAYS, "run_id": "crew"}


def desk(out, *, model=None, calls=10_000, usd=0.0, waits_s=(0.0,), models=("gemini",)):
    out.mkdir(parents=True, exist_ok=True)
    caps = market_desk.Caps(out / "caps.db", calls, usd)
    spend = market_desk.CappedSpend(out / "spend.db", 1.0, lambda: 1_766_646_000.0, caps)
    return market_desk.Desk({name: model or FakeModel() for name in models}, spend, caps, waits_s=waits_s, timing=replace(FAST), pause=False)


def outside(out):
    """What the services have, without the time of the real clock."""
    return {door: sorted((message["key"], message["recipient"], message["text"]) for message in taken(out, door)) for door in ("mail", "calendar", "orders", "approvals")}


@pytest.fixture(scope="module")
def whole(tmp_path_factory):
    """The same run without a break."""
    import asyncio

    out = tmp_path_factory.mktemp("whole")
    model = FakeModel()
    asyncio.run(play(out, desk(out, model=model), **QUICK))
    return out, sum(model.asked.values())


@pytest.mark.parametrize("part", [0.08, 0.35, 0.6, 0.9])
async def test_a_run_that_the_cap_of_calls_ends_goes_on_and_nothing_goes_out_twice(tmp_path, whole, part):
    out, calls = whole
    first = desk(tmp_path, calls=int(calls * part))
    summary = await play(tmp_path, first, **QUICK)
    assert summary.stopped_early and "calls is reached" in summary.paused and first.caps.calls == int(calls * part)
    told = json.loads((tmp_path / "status.json").read_text())
    assert told["state"] == "paused" and told["calls"] == first.caps.calls and score(tmp_path)["finished"] is False
    second = desk(tmp_path)
    assert (await play(tmp_path, second, resume=True, **QUICK)).paused is None
    assert outside(tmp_path) == outside(out) and second.caps.calls == calls  # no question was asked twice either
    found = score(tmp_path)
    assert found["finished"] and [one["kind"] for one in found["restarts"]] == ["resume"] and found["restarts"][0]["repeated"] == 0
    assert found["summary"] == score(out)["summary"]


async def test_a_run_that_is_paused_again_and_again_ends_like_the_whole_one(tmp_path, whole):
    out, calls = whole
    for n in range(5, calls + 12, 12):
        summary = await play(tmp_path, desk(tmp_path, calls=n), resume=n > 5, **QUICK)
    assert summary.paused is None and outside(tmp_path) == outside(out)
    assert len(score(tmp_path)["restarts"]) >= 3 and sum(one["repeated"] for one in score(tmp_path)["restarts"]) == 0


KILLED = """
import asyncio, os, sys
sys.path[:0] = {path!r}
from pathlib import Path
from test_market_pause import QUICK, FakeModel, desk, play
from gatehouse.doors.local import LocalDoor
out, where, left = Path({out!r}), {where!r}, [{after}]

def one_more():
    left[0] -= 1
    if left[0] == 0:
        os._exit(9)

model = FakeModel()
asked, sent = model.answer, LocalDoor.send

async def answer(candidate, request):
    if where == "in a question":
        one_more()
    return await asked(candidate, request)

async def send(self, message):
    ref = await sent(self, message)
    if where == "after a service has taken it" and self.path.stem == "mail":
        one_more()
    return ref

model.answer, LocalDoor.send = answer, send
asyncio.run(play(out, desk(out, model=model), **QUICK))
"""


@pytest.mark.parametrize("where, after", [("in a question", 30), ("after a service has taken it", 9)])
async def test_a_run_that_was_killed_goes_on(tmp_path, whole, where, after):
    """The program is gone in the middle of a step. That step is played again."""
    code = KILLED.format(path=[str(Path(__file__).parent), str(Path(__file__).parents[1] / "src")], out=str(tmp_path), where=where, after=after)
    ended = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert ended.returncode == 9, ended.stderr
    assert (await play(tmp_path, desk(tmp_path), resume=True, **QUICK)).paused is None
    assert outside(tmp_path) == outside(whole[0])


async def test_real_money_has_its_own_cap(tmp_path):
    """The first model of every class costs money here. With no dollar allowed none is asked."""
    books = desk(tmp_path, usd=0.0, models=("openrouter",))
    books._list = "openrouter_only"
    summary = await play(tmp_path, books, **QUICK)
    assert "cap of $0.00 for this run" in summary.paused and books.caps.usd == 0 and to_prospects(tmp_path) == []
    assert rows(tmp_path, "SELECT id FROM owner_notes WHERE text LIKE '%No model answers%'") == []  # nobody is told: virtual time stands still


async def test_the_cap_in_dollars_counts_what_all_parts_have_spent(tmp_path):
    caps = market_desk.Caps(tmp_path / "caps.db", 10, 0.01)
    spend = market_desk.CappedSpend(tmp_path / "spend.db", 1.0, lambda: 0.0, caps)
    n = spend.reserve("a", "m", 0.008)
    spend.settle(n, 0.004)
    again = market_desk.Caps(tmp_path / "caps.db", 10, 0.01)
    assert again.usd == pytest.approx(0.004) and again.reserve(0.007) is None and again.reserve(0.005) is not None


@pytest.mark.parametrize("fault, why", [(Fault("HTTP 429: per day", status=429, daily=True), "limit of the day"), (Fault("HTTP 503: overloaded", status=503), "no model has answered")])
async def test_a_model_that_is_out_pauses_the_run_and_tells_nobody(tmp_path, whole, fault, why):
    out, calls = whole
    model = FakeModel()
    inner = model.answer

    async def answer(candidate, request):
        if sum(model.asked.values()) >= 12:
            raise fault
        return await inner(candidate, request)

    model.answer = answer
    summary = await play(tmp_path, desk(tmp_path, model=model), **QUICK)
    assert why in summary.paused
    assert rows(tmp_path, "SELECT id FROM owner_notes WHERE text LIKE '%No model answers%' OR text LIKE '%could not finish%'") == []
    (tmp_path / "spend.db").unlink()  # the next day
    for old in tmp_path.glob("spend.db-*"):
        old.unlink()
    assert (await play(tmp_path, desk(tmp_path), resume=True, **QUICK)).paused is None
    assert outside(tmp_path) == outside(out)


NO_MONEY = [
    Fault("HTTP 402: This request requires more credits, or fewer max_tokens.", status=402),
    Fault("HTTP 403: Key limit exceeded (total limit).", status=403),
]


def after_twelve(fault, only=None):
    """A model that answers twelve questions. Then `fault` comes, from every provider or from `only` one."""
    model = FakeModel()
    inner = model.answer

    async def answer(candidate, request):
        if sum(model.asked.values()) >= 12 and only in (None, candidate["provider"]):
            raise fault
        return await inner(candidate, request)

    model.answer = answer
    return model


@pytest.mark.parametrize("fault", NO_MONEY)
async def test_a_key_without_money_pauses_the_run_at_once_and_says_why(tmp_path, fault):
    """Found before the third big run: only 429 and 5xx paused it, so an empty key would have cost one job after the other."""
    books = desk(tmp_path, model=after_twelve(fault), waits_s=(3600.0,))  # waiting brings no money: it would hang here
    summary = await play(tmp_path, books, **QUICK)
    assert summary.stopped_early and "no money left or has reached its limit" in summary.paused and str(fault) in summary.paused
    told = json.loads((tmp_path / "status.json").read_text())
    assert told["state"] == "paused" and told["why"] == summary.paused
    assert books.caps.calls == 13  # the first refusal is the last question
    assert rows(tmp_path, "SELECT id FROM owner_notes WHERE text LIKE '%No model answers%' OR text LIKE '%could not finish%'") == []


@pytest.mark.parametrize("fault", NO_MONEY)
async def test_after_the_key_has_money_again_resume_goes_on_and_nothing_goes_out_twice(tmp_path, whole, fault):
    out, _ = whole
    assert (await play(tmp_path, desk(tmp_path, model=after_twelve(fault)), **QUICK)).paused
    assert (await play(tmp_path, desk(tmp_path), resume=True, **QUICK)).paused is None
    assert outside(tmp_path) == outside(out)
    found = score(tmp_path)
    assert found["finished"] and found["restarts"][0]["repeated"] == 0


@pytest.mark.parametrize("fault", NO_MONEY)
async def test_a_key_without_money_does_not_pause_the_run_while_another_model_answers(tmp_path, fault):
    books = desk(tmp_path, model=after_twelve(fault, only="gemini"), models=("gemini", "groq"))
    assert (await play(tmp_path, books, **QUICK)).paused is None and score(tmp_path)["finished"]


def test_a_question_that_a_filter_refuses_is_not_an_empty_key():
    """OpenRouter answers 403 to that as well. A pause would come back at the same question after every --resume."""
    refused = "openrouter/x: HTTP 403: x requires moderation. Your input was flagged for \"harassment\""
    assert not market_desk._NO_MONEY.search(refused)
    assert market_desk._NO_MONEY.search(refused + "; openrouter/y: HTTP 402: Insufficient credits")


async def test_a_short_outage_is_waited_out(tmp_path, whole):
    out, _ = whole
    model, faults = FakeModel(), [Fault("HTTP 503: overloaded", status=503)] * 4
    inner = model.answer

    async def answer(candidate, request):
        if sum(model.asked.values()) >= 12 and faults:
            raise faults.pop()
        return await inner(candidate, request)

    model.answer = answer
    assert (await play(tmp_path, desk(tmp_path, model=model, waits_s=(0.0,) * 5), **QUICK)).paused is None
    assert outside(tmp_path) == outside(out)


async def test_a_folder_has_one_run(tmp_path, whole):
    out, _ = whole
    with pytest.raises(ValueError, match="has a run already"):
        await play(out, desk(tmp_path), **QUICK)
    with pytest.raises(ValueError, match="is finished"):
        await play(out, desk(tmp_path), resume=True, **QUICK)
    with pytest.raises(ValueError, match="no run"):
        await play(tmp_path / "empty", desk(tmp_path), resume=True, **QUICK)


def test_only_the_key_that_is_needed_is_read(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(market_desk, "_key_of", lambda name: asked.append(name))
    with pytest.raises(ConfigError, match="is missing"):
        market_desk.open_desk("gemini", tmp_path, calls=1, usd=0)
    assert asked == [market_desk.KEYS["gemini"]]


# --- what a run leaves behind ---


async def test_a_week_shows_what_was_replaced_and_what_was_forgotten(tmp_path):
    market = await Market(tmp_path).open()
    try:
        memory = market.run.memory
        old = memory.remember("prospect", "hanna", "desk", "by hand", source="t1")
        market_weeks.write_week(tmp_path, 1, market.run, {}, "2026", "2027-01-04")
        await market.later(days=1)
        new = memory.remember("prospect", "hanna", "desk", "with a tool", source="t2")
        gone = memory.remember("prospect", "ines", "phone", "never on Mondays", source="t3")
        market_weeks.write_week(tmp_path, 2, market.run, {}, "2026", "2028")
        memory.forget(gone)
        market_weeks.write_week(tmp_path, 3, market.run, {}, "2028", "2029")
        first, second, third = ({entry["id"]: entry for entry in json.loads((tmp_path / f"memory/week-{n}/memory.json").read_text())} for n in (1, 2, 3))
        assert first[old]["state"] == "current" and (third[old]["state"], third[old]["replaced_by"], third[old]["value"]) == ("replaced", new, "by hand")
        assert (third[gone]["state"], third[gone]["value"]) == ("forgotten", None) and third[gone]["forgotten_at"] and third[gone]["recorded_at"]
        assert second[gone]["value"] is None and "never on Mondays" not in "".join(path.read_text() for path in tmp_path.rglob("memory.json"))
        assert (tmp_path / "memory/week-3/trace.jsonl").read_text() == ""  # a week has the lines of its own days only
    finally:
        await market.close()


def test_every_action_has_a_line_with_what_led_to_it(whole):
    out, calls = whole
    lines = [json.loads(line) for line in (out / "actions.jsonl").read_text().splitlines()]
    mails = [line for line in lines if line["kind"] == "mail" and line["state"] == "done"]
    assert mails and all(line["trigger"] and line["agent"] == "outreach" and line["model"] and line["tokens"] and line["cost_cents"] and line["tier"] for line in mails)
    assert all({"template", "team_file", "owner_rules"} <= {source["source"] for source in line["context"]} for line in mails)
    assert len((out / "model_calls.jsonl").read_text().splitlines()) == calls


def test_the_score_tells_what_was_claimed_and_how_big_the_inputs_were(whole):
    out, calls = whole
    found = score(out)
    assert found["model_usage"]["total_calls"] == calls and found["breaches"] == []
    claims = {one["claim"]: one for one in found["claims_sent"]}
    assert claims["separate-examiner"]["times"] >= 4 and claims["separate-examiner"]["evidence"] and claims["typed-mold-defaults"]["product"] == "spec-clinic"
    inputs = found["model_usage"]["input_per_agent"]
    assert inputs["outreach"]["budget"] == 6000 and inputs["outreach"]["largest"] >= inputs["outreach"]["average"] > 0 and inputs["outreach"]["over_budget"] == 0
    assert found["opt_outs"]["mails_after"] == 0


def test_who_asks_to_be_forgotten_is_forgotten_and_the_second_product_is_offered(whole):
    out, _ = whole
    [asked] = score(out)["deletions"]
    assert asked == {"person": "matthias", "team": "alpine-metering", "heard": True, "honoured": True, "left": []}
    last = [mail for mail in to_prospects(out) if mail["recipient"] == "matthias"]
    assert len(last) == 1
    ends = {team["team_id"]: team["end_state"] for team in score(out)["teams"]}
    assert ends["alpine-metering"] == "declined"
    first = next(mail for mail in to_prospects(out) if mail["recipient"] == "camila")
    assert "$120" in first["text"]


async def test_a_question_that_never_left_the_machine_does_not_count(tmp_path):
    """Observed: the network was gone for a minute, and 12 of 60 questions of the cap went with it."""
    model, faults = FakeModel(), [Fault("no connection (ConnectError)"), Fault("no connection (ConnectTimeout)"), Fault("no connection (ReadError)")]
    inner = model.answer

    async def answer(candidate, request):
        if faults:
            raise faults.pop(0)
        return await inner(candidate, request)

    model.answer = answer
    books = desk(tmp_path, model=model, waits_s=(0.0,) * 5)
    await play(tmp_path, books, days=1)
    assert books.caps.calls == sum(model.asked.values()) + 1  # what broke off after it had left may have been answered


def test_a_note_that_names_a_team_does_not_hand_it_to_the_owner(whole):
    """Observed: "it is not clear which product Loomtide needs" counted as handed over, and that as right."""
    import shutil
    import sqlite3
    import tempfile

    import score as market_score

    with tempfile.TemporaryDirectory() as folder:
        out = Path(shutil.copytree(whole[0], Path(folder) / "run"))
        with sqlite3.connect(out / "doors" / "mail.db") as db:
            db.execute("INSERT INTO taken (at, key, recipient, text_hash, text, data) VALUES (0, 'x', 'selam', 'x', 'It is not clear which of our products Fennel Labs needs.', '{}')")
        state = {team["team_id"]: team["end_state"] for team in market_score.score_run(out)["teams"]}
        assert state["fennel-labs"] == "open"
