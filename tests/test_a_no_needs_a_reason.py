"""Research closes a team only for a reason that stands in its file. What kind of firm it is rules nobody out.

Observed in the big run: 13 of 30 teams got a "no", among them "is a dental group" and "is a payroll bureau". Nobody was told, and nobody wrote to them.
"""

from __future__ import annotations

import pytest

from crew import FILES, Models, office, use
from test_lead import NOTHING, QUESTIONS, asks_first, plan, task

TEAMS = {
    "zahnhaus": {"name": "Zahnhaus", "fields": {"trade": "dental group", "stack": "Python"}, "people": [{"id": "lea", "name": "Lea Kern", "address": "lea@zahnhaus.example"}], "notes": "Clinics in Graz. Patients ask for other appointments by mail."},
    "sudhaus": {"name": "Sudhaus", "fields": {"trade": "brewery"}, "people": [{"id": "pia", "name": "Pia Roth", "address": "pia@sudhaus.example"}], "notes": "Pia is looking for a mobile app. The board stopped all new vendors until summer."},
}
YES = use("fit", fits="yes", why="They have requests that wait.", product="delivery-harness")


def no(why="They do not fit.", **more):
    return use("fit", fits="no", why=why, product="unclear", **more)


@pytest.fixture
async def make(tmp_path):
    made = []

    async def new(says, lead=None):
        """`says[team]`: what research says there, one answer after the other."""
        def research(request):
            team = request.job.rpartition(":")[2]
            turn = sum(message["role"] == "agent" for message in request.messages)
            answers = says.get(team, [YES])
            return [answers[min(turn, len(answers) - 1)]]

        models = Models(lead=lead or (lambda request: QUESTIONS if asks_first(request) else NOTHING), research=research)
        market = await office(tmp_path / str(len(made)), models, files=FILES)
        market.reads.directory = TEAMS
        made.append(market)
        await market.event("tick", {})
        await market.later(hours=5)
        return market

    yield new
    for market in made:
        await market.close()


def fit(market, team):
    return next((row["value"] for row in market.run.memory.read("prospect", team, "fit")), None)


@pytest.mark.parametrize("more, why", [
    ({}, "`because`"),
    ({"because": "dental group"}, "what kind of firm"),
    ({"because": "Clinics in Graz"}, "what kind of firm"),
    ({"because": "Clinics in Graz", "limit": "limit_stacks"}, "what kind of firm"),
    ({"because": "They want a mobile app"}, "does not stand in their file"),
    ({"because": "Clinics in Graz", "limit": "limit_of_clinics"}, "limit_stacks"),
])
async def test_a_no_without_a_reason_goes_back(make, more, why):
    market = await make({"zahnhaus": [no("They are a dental group.", **more), YES]})
    assert why in " ".join(next(request for agent, _, request in reversed(market.models.asked) if agent == "research" and "zahnhaus" in request.job and len(request.messages) > 1).messages[-1]["text"].splitlines())
    assert fit(market, "zahnhaus").startswith("yes") and "zahnhaus" in market.crew.files.openings()


@pytest.mark.parametrize("more", [{"because": "looking for a mobile app", "limit": "limit_stacks"}, {"because": "The board stopped all new vendors until summer"}])
async def test_a_no_with_a_reason_closes_the_team_where_everybody_sees_it(make, more):
    plans = lambda request: QUESTIONS if asks_first(request) else plan(task("zahnhaus", "lea"), task("sudhaus", "pia")) if ":plan:" in request.job else NOTHING  # noqa: E731
    market = await make({"sudhaus": [no("We cannot do that.", **more)]}, lead=plans)
    assert fit(market, "sudhaus").startswith("no") and more["because"] in fit(market, "sudhaus")
    assert "sudhaus" not in market.crew.files.openings() and "zahnhaus" in market.crew.files.openings()
    [request] = [request for agent, _, request in market.models.asked if ":plan:" in request.job]
    assert f"Closed: {fit(market, 'sudhaus')}" in request.messages[0]["text"]
    [closed] = [line for line in market.trace() if line["step"] == "closed"]
    assert closed["team"] == "sudhaus" and more["because"] in closed["reason"]
    assert "sudhaus: Sudhaus is closed" in " ".join(line["reason"] for line in market.trace() if line["step"] == "left out of the plan")
    await market.later(days=7)
    await market.later(hours=3)
    [report] = [text for text in market.sent(to="selam") if text.startswith("Report")]
    assert "Closed without a mail" in report and "Sudhaus" in report.split("Closed without a mail")[1] and more["because"] in report


async def test_the_word_of_an_own_person_opens_it_again(make):
    says = [use("forecast", what="answers", number=1, until="2027-01-05"), use("assign_task", **task("sudhaus", "pia", product="delivery-harness"))]
    market = await make({"sudhaus": [no(because="looking for a mobile app", limit="limit_stacks")]}, lead=lambda request: QUESTIONS if asks_first(request) else says if ":mail.received:" in request.job else NOTHING)
    await market.hears("selam", "Sudhaus gets delivery-harness all the same.")
    assert fit(market, "sudhaus").startswith("yes, delivery-harness") and any(job["id"].startswith("job:outreach:task:pia") for job in market.jobs())
