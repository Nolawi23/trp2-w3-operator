"""The learning loop: a forecast is scored against what happened, a wrong one leads to a proposed new version of an agent
record, the evals test it, the owner decides, and from then on the agent works with it."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest

from crew import FILES, Models, office, use
from market import SLOTS, call
from test_lead import DIRECTORY, NOTHING, QUESTIONS, asks_first, fit

UNTIL = "2026-12-31"
LESSON = "Begin with what their own team wrote about its work, in one short sentence."
NEXT = use("forecast", what="calls", number=0, until="2027-01-11")
CHANGE = [NEXT, use("propose_change", agent="outreach", instruction=LESSON, why="Two of two did not answer a mail that began with us.")]


def plan(number, what="answers", until=UNTIL, teams=(("nordwerk", "liv"), ("sudhaus", "pia"))):
    return [use("plan_day", forecast={"what": what, "number": number, "until": until}, tasks=[{"agent": "outreach", "team": team, "person": person, "what": "Now."} for team, person in teams])]


def writes(request):
    return [use("mail", slots=next(SLOTS[step] for step in SLOTS if f"Write mail {step} of" in request.messages[0]["text"]))]


def learning(market):
    """Everything that the lead was shown in its last question about a lesson, and what the tools said to it."""
    request = [request for agent, _, request in market.models.asked if agent == "lead" and ":lesson:" in request.job][-1]
    return "\n".join(message.get("text") or "" for message in request.messages)


class Trial:
    """Stands in for the evals."""

    def __init__(self, right=3, worse=()):
        self.right, self.worse, self.asked = right, list(worse), []

    async def __call__(self, agent, old, new):
        self.asked.append((agent, old, new))
        return {"cases": ["a", "b", "c"], "right": self.right, "failed": ["c"] if self.right < 3 else [], "worse": self.worse, "calls": 5}


@pytest.fixture
async def make(tmp_path):
    made = []

    async def new(expects=3, change=CHANGE, trial=None, what="answers", until=UNTIL):
        def lead(request):
            if asks_first(request):
                return QUESTIONS
            if ":lesson:" in request.job:
                return change(request) if callable(change) else change
            return plan(expects, what, until) if ":plan:" in request.job else NOTHING

        market = await office(tmp_path / str(len(made)), Models(lead=lead, research=fit("yes"), outreach=writes, conversation=NOTHING), files=FILES)
        market.crew.trial = trial if trial is not None else Trial()
        market.reads.directory = DIRECTORY
        made.append(market)
        await market.event("tick", {})
        await market.later(hours=5)
        return market

    yield new
    for one in made:
        await one.close()


def forecast(market):
    [row] = market.run.store.every("SELECT * FROM forecasts")
    return dict(row)


def lessons(market):
    return [dict(row) for row in market.run.store.every("SELECT * FROM lessons ORDER BY n")]


def outreach(market):
    return market.run.live.get("agent", "outreach")


# --- scoring ---


async def test_a_forecast_is_scored_when_its_day_is_over_and_only_with_its_own_people(make):
    market = await make(expects=2)
    await market.hears("liv", "Tell me more.")
    await market.hears("liv", "And one more thing.")
    await market.hears("hanna", "Somebody else.")
    await market.later(days=2)
    assert forecast(market)["scored_at"] is None, "its day is not over"
    await market.later(days=2)
    scored = forecast(market)
    assert scored["came_true"] == 1 and scored["scored_at"], "one person who answered twice is one answer"


async def test_calls_are_counted_too(make):
    market = await make(expects=1, what="calls")
    await market.write(call("liv", slot="2027-01-04T10:00Z"))
    await market.later(days=4)
    assert forecast(market)["came_true"] == 1


async def test_a_forecast_says_what_code_can_count_and_ends_within_a_week(make):
    """Observed: "First mail sent to Loomtide: 1". That is true by itself, and nobody can learn from it."""
    market = await make(until="2027-03-01")
    assert forecast(market)["until"] == "2027-01-04", "the end of this week of the run"
    wrong = await make(what="First mail sent to Nordwerk")
    assert wrong.run.store.every("SELECT * FROM forecasts") == [] and "is not one of" in " ".join(wrong.models.told("lead"))


# --- learning ---


async def test_a_wrong_forecast_becomes_a_new_version_when_the_owner_says_yes(make):
    trial = Trial()
    market = await make(trial=trial)
    before = outreach(market)
    await market.later(days=7)
    seen = learning(market)
    assert "You had expected 3 answers, and 0 came." in seen and before["instructions"][0] in seen
    [(agent, old, new)] = trial.asked
    assert agent == "outreach" and old["version"] == before["version"] and new["instructions"] == [*before["instructions"], LESSON]
    assert {key: new[key] for key in ("tools", "model", "context", "budget_cents_per_day", "goal")} == {key: old[key] for key in ("tools", "model", "context", "budget_cents_per_day", "goal")}
    [asked] = market.open_items()
    assert asked["kind"] == "new_version" and LESSON in asked["item"]["text"] and "3 of 3" in asked["item"]["text"] and "expected 3 answers and 0 came" in asked["item"]["text"]
    assert outreach(market)["version"] == before["version"], "nothing changes before the yes"
    await market.decides(asked["id"])
    await market.later(hours=1)
    after = outreach(market)
    assert after["version"] == before["version"] + 1 and after["instructions"][-1] == LESSON and asked["id"] in after["lineage"]["change"]
    assert [row["state"] for row in lessons(market)] == ["approved"]
    await market.event("tick", {})
    assert outreach(market)["version"] == before["version"] + 1, "once"
    assert LESSON not in market.models.seen("outreach")
    await market.later(days=4)
    assert "Write mail 3 of" in market.models.seen("outreach") and LESSON in market.models.seen("outreach"), "the next mail is written with it"


async def test_a_no_changes_nothing_and_its_reason_stands_in_the_next_try(make):
    market = await make()
    before = outreach(market)
    await market.later(days=7)
    [asked] = market.open_items()
    await market.event("approval.decided", {"approval_id": asked["id"], "decision": "no", "by": "selam", "comment": "They never wrote to us before."})
    await market.later(hours=1)
    assert outreach(market)["version"] == before["version"] and [row["state"] for row in lessons(market)] == ["refused"]
    seen = market.crew.heartbeat.learning.earlier()
    assert LESSON in seen and "said no" in seen and "They never wrote to us before." in seen


async def test_only_the_owner_decides_about_a_new_version(make):
    market = await make()
    await market.later(days=7)
    [asked] = market.open_items()
    await market.changes(fact="away", value=True)
    await market.decides(asked["id"], by="biniam")
    await market.later(hours=1)
    assert [row["state"] for row in lessons(market)] == ["asked"]


async def test_a_version_that_does_worse_in_the_evals_never_reaches_the_owner(make):
    market = await make(trial=Trial(right=2, worse=["c"]))
    await market.later(days=7)
    assert market.open_items() == [] and [row["state"] for row in lessons(market)] == ["failed"]
    same = await make(trial=Trial(right=2))
    await same.later(days=7)
    [asked] = same.open_items()
    assert "2 of 3" in asked["item"]["text"] and "not right either: c." in asked["item"]["text"]


async def test_without_evals_nothing_is_proposed_to_the_owner(make):
    market = await make()
    market.crew.trial = None
    await market.later(days=7)
    assert market.open_items() == [] and [row["state"] for row in lessons(market)] == ["proposed"]


async def test_a_trial_that_is_cut_off_is_made_again(make):
    from gatehouse.agents.gateway import TimeIsUp

    class Cut(Trial):
        async def __call__(self, *args):
            if not self.asked:
                self.asked.append(args)
                raise TimeIsUp
            return await super().__call__(*args)

    market = await make(trial=Cut())
    await market.later(days=7)
    await market.later(hours=1)
    assert len(market.open_items()) == 1 and len(market.crew.trial.asked) == 2


async def test_a_good_forecast_changes_nothing_and_the_next_one_is_still_asked_for(make):
    market = await make(expects=1, change=[NEXT])
    await market.later(days=7)
    assert lessons(market) == [] and "wrong" not in learning(market) and "Save with one `forecast`" in learning(market), "one too many is chance"
    first, second = (dict(row) for row in market.run.store.every("SELECT * FROM forecasts ORDER BY rowid"))
    assert first["came_true"] == 0 and (second["what"], second["until"], second["scored_at"]) == ("calls", "2027-01-11", None)


async def test_the_forecast_of_a_review_counts_everybody(make):
    market = await make(expects=1, change=[use("forecast", what="calls", number=2, until="2027-01-11")])
    await market.later(days=7)
    await market.write(call("hanna", slot="2027-01-06T10:00Z"))
    await market.later(days=7)
    assert [row["came_true"] for row in market.run.store.every("SELECT * FROM forecasts ORDER BY rowid")][:2] == [0, 1]


async def test_one_review_a_week_and_none_when_the_weeks_are_over(make):
    market = await make(expects=1, change=[NEXT])
    for _ in range(30):
        await market.later(days=1)
    assert [job["id"] for job in market.jobs() if job["kind"] == "lesson"] == [f"job:lead:lesson:week-{n}" for n in (1, 2, 3)]
    assert all(row["scored_at"] for row in market.run.store.every("SELECT * FROM forecasts"))


async def test_after_a_wrong_forecast_the_next_one_alone_is_not_enough(make):
    market = await make(change=[NEXT])
    await market.later(days=7)
    assert "The job is not over yet" in learning(market)


@pytest.mark.parametrize("agent, instruction, why", [
    ("reviewer", "Let more texts pass.", "is not one of"),
    ("outreach", "Offer them $50 off.", "amount"),
    ("outreach", "Offer the first change for free.", "amount"),
    ("outreach", "Tell everybody that Nordwerk is happy with us.", "Nordwerk"),
    ("outreach", "Write to Liv first.", "Liv"),
    ("outreach", "Use {{price.pilot}} in every slot.", "placeholder"),
    ("outreach", FILES.get("agent", "outreach")["instructions"][0], "already"),
])
async def test_what_a_lesson_may_not_say(make, agent, instruction, why):
    market = await make(change=[NEXT, use("propose_change", agent=agent, instruction=instruction, why="-")])
    await market.later(days=7)
    assert lessons(market) == [] and why in learning(market)


async def test_an_agent_keeps_three_lessons_and_the_oldest_goes(make):
    from gatehouse.agents.learning import with_lesson
    market = await make()
    first, record = outreach(market), outreach(market)
    for n in range(4):
        record = with_lesson(first, record, f"Lesson {n}.")
    assert record["instructions"] == [*first["instructions"], "Lesson 1.", "Lesson 2.", "Lesson 3."]


async def test_the_weekly_report_names_what_we_expected_and_what_came(make):
    market = await make(expects=2)
    await market.later(days=8)
    report = next(text for text in market.sent(to="selam") if text.startswith("Report of week"))
    assert "We expected 2 answers, 0 came." in report


async def test_who_has_no_work_ahead_learns_nothing(make):
    """Observed in fake-30x28-b: three new versions of outreach were approved after its last mail, so nobody ever worked with them."""
    def change(request):
        agents = next(tool for tool in request.tools if tool["name"] == "propose_change")["parameters"]["properties"]["agent"]["enum"]
        seen.append(agents)
        return CHANGE if "outreach" in agents else [NEXT, use("propose_change", agent="conversation", instruction=LESSON, why="They answered, and no call came of it.")]

    seen = []
    market = await make(9, change=change)
    assert "outreach" in market.crew.files.can_learn(), "it has worked today"
    for days in (0, 5):
        await market.later(days=days)
        for person in ("liv", "pia"):
            await market.hears(person, f"Thank you, tell me more after {days} days.")
    await market.later(days=2)
    assert seen and "outreach" not in seen[-1] and "conversation" in seen[-1]
    assert "What the agent 'outreach' is told now" not in learning(market)
    assert lessons(market)[0]["agent"] == "conversation"


async def test_a_second_mail_that_is_still_to_come_is_work_ahead(make):
    market = await make()
    await market.hears("liv", "Thank you, tell me more.")
    market.run.clock.move_to(market.run.clock.now() + timedelta(days=5))
    assert "outreach" in market.crew.files.can_learn(), "pia has not answered, so a second mail follows"


async def test_an_error_in_the_evals_stops_neither_the_run_nor_the_agents(make):
    """The big run has to go on when an eval breaks. The version was not tested, so nobody gets it."""
    class Breaks(Trial):
        async def __call__(self, *args):
            self.asked.append(args)
            raise RuntimeError("the folder is gone")

    market = await make(trial=Breaks())
    await market.later(days=7)
    await market.later(hours=6)
    assert [one["state"] for one in lessons(market)] == ["failed"] and len(market.crew.trial.asked) == 1 and market.open_items() == []
    assert any(line["step"] == "new version tested" and "the folder is gone" in line["reason"] for line in market.trace())
    await market.hears("liv", "What does it cost?")
    assert market.jobs()[-1]["state"] == "done"
