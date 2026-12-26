"""The tool `mail` names every slot of the template. Observed in 5 of 36 real eval runs: without names a model left slots out, and the mail went to the owner."""

from __future__ import annotations

import pytest

from crew import Models, office, use
from gatehouse.agents.job import Job
from gatehouse.agents.tools import SPECS, Desk
from gatehouse.simhours.crew import WorldDesk
from market import SLOTS


@pytest.fixture
async def market(tmp_path):
    made = await office(tmp_path, Models(outreach=[use("mail", slots=SLOTS[1])]))
    yield made
    await made.close()


def tool(market, step=1, desk=Desk):
    task = {"step": step, "what": "x", "product": "delivery-harness"}
    job = Job("job:outreach:task:hanna:1:1", "outreach", "task", person="hanna", team="fennel-labs", task=task)
    return next(one for one in desk(market.crew.files, job, market.run.live.get("agent", "outreach")).shown() if one["name"] == "mail")


async def test_every_slot_of_the_template_has_a_name_and_is_needed(market):
    template = market.run.live.get("template", "first-mail")
    slots = tool(market)["parameters"]["properties"]["slots"]
    assert {name: field["description"] for name, field in slots["properties"].items()} == template["slots"]
    assert sorted(slots["required"]) == sorted(template["slots"]) and all(field["type"] == "string" for field in slots["properties"].values())


async def test_a_template_without_slots_has_no_names(market):
    assert market.run.live.get("template", "follow-up-2")["slots"] == {}
    shown = tool(market, step=3)
    assert shown["description"] == SPECS["mail"]["description"] and shown["parameters"]["properties"] == {"slots": SPECS["mail"]["parameters"]["properties"]["slots"]}


async def test_with_two_templates_only_what_both_have_is_needed(market):
    first = market.run.live.get("template", "first-mail")
    market.run.live.files.entries["template"]["another"] = {**first, "id": "another", "slots": {"topic": "The work.", "number": "How many."}}
    try:
        slots = tool(market)["parameters"]["properties"]["slots"]
        assert set(slots["properties"]) == {"topic", "observation", "number"} and slots["required"] == ["topic"]
    finally:
        del market.run.live.files.entries["template"]["another"]


async def test_the_model_sees_the_names_in_a_real_job(market):
    market.crew.add("outreach", "task", "hanna:1:1", person="hanna", team="fennel-labs", task={"step": 1, "what": "x", "product": "delivery-harness"})
    await market.later(minutes=1)
    [request] = [request for agent, _, request in market.models.asked if agent == "outreach"]
    shown = next(one for one in request.tools if one["name"] == "mail")
    assert set(shown["parameters"]["properties"]["slots"]["properties"]) == {"topic", "observation"} and len(market.sent()) == 1


async def test_the_graded_runs_see_the_same_tool_as_before(market):
    """Sim Hours has its own copy of this step. Both together give what one gives."""
    assert tool(market, desk=WorldDesk) == tool(market)
