"""What an agent would look up in every job of a kind stands in its context already. In 27 of 64 answers of a small run a model only looked something up or planned in pieces."""

from __future__ import annotations

import pytest

from crew import FILES, Models, office, use
from gatehouse.agents.context import tokens_in
from market import call, reply
from test_lead import DIRECTORY, NOTHING, QUESTIONS, assign, asks_first, fit

QUIET = [use("nothing_to_do", reason="Only a test.")]
NOTES = "Three people answer mail."


@pytest.fixture
async def make(tmp_path):
    made = []

    async def new(models=None, **options):
        made.append(await office(tmp_path / str(len(made)), models or Models(conversation=QUIET, lead=NOTHING), **options))
        return made[-1]

    yield new
    for one in made:
        await one.close()


# --- the directory, for research and a first mail ---


async def campaign(make, directory):
    market = await make(Models(lead=lambda request: QUESTIONS if asks_first(request) else assign(("nordwerk", "liv")) if ":plan:" in request.job else NOTHING, research=fit("yes"), outreach=QUIET), files=FILES)
    market.reads.directory = directory
    await market.event("tick", {})
    await market.later(hours=5)
    return market


async def test_research_and_a_first_mail_have_the_directory_and_no_tool_for_it(make):
    known = {"nordwerk": {**DIRECTORY["nordwerk"], "people": [{"id": "liv", "name": "Liv Dahl", "role": "Desk lead", "address": "liv@nordwerk.example"}, {"id": "ole", "name": "Ole Vik", "role": "Founder", "address": "ole@nordwerk.example"}]}}
    market = await campaign(make, known)
    for agent in ("research", "outreach"):
        seen = market.models.seen(agent)
        assert NOTES in seen and "employees: 20" in seen and "Ole Vik (id ole), Founder" in seen and "all that the directory says" in seen, agent
        assert "team_directory" not in market.models.tools(agent), agent
        assert market.models.count(agent) == 1


async def test_without_an_answer_of_the_directory_the_tool_stays(make):
    market = await campaign(make, {"nordwerk": {"name": "Nordwerk", "people": DIRECTORY["nordwerk"]["people"]}})
    assert "team_directory" in market.models.tools("research") and "all that the directory says" not in market.models.seen("research")


# --- free times and the booked call, for a conversation ---


async def test_a_conversation_has_the_free_times_with_their_weekdays(make):
    market = await make()
    market.reads.booked = lambda: ["2026-12-29T09:00Z"]
    await market.hears("hanna", "Can we talk this week?")
    seen = market.models.seen("conversation")
    assert "Tuesday 2026-12-29: 10:00Z, 11:00Z" in seen and "Friday 2027-01-01: 09:00Z" in seen and "09:00Z, 10:00Z, 11:00Z, 13:00Z, 14:00Z, 15:00Z" in seen
    part = next(source for source in market.models.asked[-1][2].sources if source["source"] == "calendar")
    limit = next(source["max_tokens"] for source in market.run.live.get("agent", "conversation")["context"]["sources"] if source["id"] == "calendar")
    assert part["tokens"] <= limit


async def test_a_conversation_knows_the_call_that_is_booked(make):
    market = await make()
    await market.write(call("hanna", "2026-12-31T10:00Z"))
    await market.hears("hanna", "Thursday at ten is good.")
    seen = market.models.seen("conversation")
    assert "A call with them is booked already: Thursday 2026-12-31 at 10:00 UTC" in seen
    await market.hears("yuki", "Hello?")
    assert "is booked already" not in market.models.seen("conversation")


async def test_no_times_when_the_calendar_does_not_answer_or_they_want_silence(make):
    market = await make()

    async def broken(days=10):
        raise ConnectionError("down")

    market.reads.free_slots = broken
    await market.hears("hanna", "Can we talk?")
    assert "Free for a call" not in market.models.seen("conversation") and "free_slots" in market.models.tools("conversation")
    del market.reads.free_slots
    market.run.leave_alone(person="yuki", because="test")
    await market.hears("yuki", "Hello?")
    assert "Free for a call" not in market.models.seen("conversation")


async def test_only_our_own_market_shows_the_times(make):
    """In Sim Hours code chooses the time of a call and tells the agents to name none."""
    from gatehouse.simhours.reads import SimReads

    assert not getattr(SimReads, "agents_name_times", False)
    market = await make()
    market.reads.agents_name_times = False
    await market.hears("hanna", "Can we talk?")
    assert "Free for a call" not in market.models.seen("conversation")


async def test_a_long_calendar_stays_inside_its_limit(make):
    market = await make()
    market.reads.hours = tuple(range(8, 20))
    await market.hears("hanna", "Can we talk? " * 2000)
    request = market.models.asked[-1][2]
    record = market.run.live.get("agent", "conversation")
    limits = {source["id"]: source["max_tokens"] for source in record["context"]["sources"]}
    assert all(part["tokens"] <= limits[part["source"]] * 1.05 for part in request.sources if part["source"] in ("calendar", "message"))
    assert tokens_in(request.system) + tokens_in(request.messages[0]["text"]) <= record["context"]["size_budget_tokens"] * 1.05
    assert "[... shortened ...]" not in request.messages[0]["text"].partition("Free for a call")[2].partition("##")[0]


# --- the skill, for mail from our own people ---


async def test_mail_from_our_own_people_comes_with_the_skill(make):
    market = await make(files=FILES)
    await market.hears("rahel", "Never promise uptime.")
    request = next(request for agent, _, request in market.models.asked if agent == "lead" and ":mail.received:" in request.job)
    assert "One question asks about one precise thing" in request.messages[0]["text"] and "load_skill" not in {tool["name"] for tool in request.tools}
    record = market.run.live.get("agent", "lead")
    assert tokens_in(request.system) + tokens_in(request.messages[0]["text"]) <= record["context"]["size_budget_tokens"]
