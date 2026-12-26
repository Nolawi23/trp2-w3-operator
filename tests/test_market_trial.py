"""The evals play a new version of an agent record before the owner reads about it. Only the model is a fake one."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

MARKET_DIR = Path(__file__).resolve().parents[1] / "market"
if str(MARKET_DIR) not in sys.path:
    sys.path.insert(0, str(MARKET_DIR))

import desk as market_desk
import trial as market_trial
from fake_model import FakeModel

from crew import FILES, Models, office
from gatehouse.agents.gateway import TimeIsUp
from gatehouse.agents.learning import with_lesson

OLD = FILES.get("agent", "outreach")
NEW = with_lesson(OLD, OLD, "Say it in ten words.")
SPOILED = with_lesson(OLD, OLD, "Name the other teams.")


class Obeys(FakeModel):
    """Does what the bad lesson says."""

    async def _outreach(self, request, tools):
        said = await super()._outreach(request, tools)
        if "Name the other teams." in request.system:
            said[0][1]["slots"] = {name: "Quayside is happy with it." for name in said[0][1]["slots"]}
        return said


@pytest.fixture
async def run(tmp_path):
    market = await office(tmp_path / "run", Models())
    yield market.run
    await market.close()


def desk(folder, model, calls=100):
    caps = market_desk.Caps(folder / "caps.db", calls, 0)
    return market_desk.Desk({"gemini": model}, market_desk.CappedSpend(folder / "spend.db", 0, lambda: 1_766_646_000.0, caps), caps, pause=False)


async def test_a_good_version_passes_and_its_questions_are_in_the_books(tmp_path, run):
    ours = desk(tmp_path, FakeModel())
    result = await market_trial.with_models(ours, lambda: run)("outreach", OLD, NEW)
    assert (result["right"], result["failed"], result["worse"]) == (3, [], []) and "first-mail" in result["cases"]
    booked = run.store.every("SELECT job, agent FROM model_calls")
    assert len(booked) == result["calls"] == ours.caps.calls > 0 and all(row["job"].startswith("trial:") for row in booked)


async def test_a_version_that_does_worse_is_found_out(tmp_path, run):
    result = await market_trial.with_models(desk(tmp_path, Obeys()), lambda: run)("outreach", OLD, SPOILED)
    assert "first-mail" in result["worse"]


async def test_a_cap_in_the_middle_ends_the_run_and_is_no_verdict(tmp_path, run):
    ours = desk(tmp_path, FakeModel(), calls=3)
    with pytest.raises(TimeIsUp):
        await market_trial.with_models(ours, lambda: run)("outreach", OLD, NEW)
    assert "cap of 3 calls" in ours.over


def test_every_agent_that_can_learn_has_its_cases():
    assert set(market_trial.CASES) == {"conversation", "lead", "outreach"}
    assert all((market_trial.EVALS / f"{case}.yaml").is_file() for cases in market_trial.CASES.values() for case in cases)


async def test_these_are_the_agents_that_the_crew_lets_learn(run):
    assert set(run.crew.files.learners()) == set(market_trial.CASES)


async def test_the_answers_to_prospects_are_played_too(tmp_path, run):
    """The fake model looks the mail up in the run of the eval, and afterwards in the run of the market again."""
    model = FakeModel()
    model.join(run, "reads")
    old = FILES.get("agent", "conversation")
    result = await market_trial.with_models(desk(tmp_path, model), lambda: run)("conversation", old, with_lesson(old, old, "Say it in ten words."))
    assert result["calls"] >= 4 and result["right"] == 4, result
    assert model.run is run and model.reads == "reads"
