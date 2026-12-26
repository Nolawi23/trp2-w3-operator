"""G9, step 1: agent records, skills and models as data that code can read."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from gatehouse import registry, vocabulary
from gatehouse.config import REGISTRY_DIR
from test_registry import edit


@pytest.fixture
def files(tmp_path):
    return Path(shutil.copytree(REGISTRY_DIR, tmp_path / "registry"))


def test_every_record_says_in_data_what_starts_it_and_what_it_sees():
    found = registry.load(REGISTRY_DIR)
    assert found.problems == []
    agents = found.all("agent")
    assert sorted(agents) == ["conversation", "lead", "outreach", "pilot", "research", "reviewer"]
    for id, agent in agents.items():
        assert all(isinstance(trigger, dict) for trigger in agent["triggers"]), id
        assert agent["context"]["sources"] and all(set(source) == {"id", "max_tokens"} for source in agent["context"]["sources"]), id
        assert {"class", "max_output_tokens", "max_turns"} == set(agent["model"]), id
        assert agent["lineage"].get("change"), id
    assert agents["reviewer"]["triggers"] == [] and agents["reviewer"]["model"]["class"] == "check"
    assert {"event": "mail.received", "from": "prospect"} in agents["conversation"]["triggers"]
    assert [id for id, agent in agents.items() if {"task": True} in agent["triggers"]] == ["outreach", "research"]


def test_only_the_lead_plans_and_only_the_lead_may_hold_or_note_a_rule():
    agents = registry.load(REGISTRY_DIR).all("agent")
    for tool in ("assign_task", "forecast", "plan_day", "hold", "note_rule"):
        assert [id for id, agent in agents.items() if agent["tools"].get(tool, "never") != "never"] == ["lead"], tool


UNKNOWN = {
    "a source": (lambda d: d["context"]["sources"].append({"id": "crystal_ball", "max_tokens": 10}), "context.sources", "crystal_ball"),
    "a source that is kept out": (lambda d: d["context"].update(kept_out=["crystal_ball"]), "context.kept_out", "crystal_ball"),
    "a tool": (lambda d: d["tools"].update(teleport="act"), "tools", "teleport"),
    "an event": (lambda d: d["triggers"].append({"event": "moon.rises"}), "triggers", "moon.rises"),
    "something that is due": (lambda d: d["triggers"].append({"due": "lunch"}), "triggers", "lunch"),
    "a class of models": (lambda d: d["model"].update({"class": "huge"}), "model.class", "huge"),
    "a skill": (lambda d: d["skills"].append("juggling"), "skills", "juggling"),
    "a skill of a trigger": (lambda d: d["triggers"].append({"event": "call.updated", "skill": "juggling"}), "triggers", "juggling"),
}


@pytest.mark.parametrize("name", UNKNOWN)
def test_a_name_that_code_does_not_know_is_named_and_the_record_is_not_loaded(files, name):
    change, field, word = UNKNOWN[name]
    edit(files / "agents" / "conversation.yaml", change)
    found = registry.load(files)
    assert found.get("agent", "conversation") is None and len(found.all("agent")) == 5
    assert any("agents/conversation.yaml" in p and field in p and word in p for p in found.problems), found.problems


def test_a_source_cannot_be_given_and_kept_out(files):
    edit(files / "agents" / "conversation.yaml", lambda d: d["context"].update(kept_out=["thread"]))
    found = registry.load(files)
    assert found.get("agent", "conversation") is None and any("kept_out" in p and "thread" in p for p in found.problems)


@pytest.mark.parametrize("trigger", [{"event": "mail.received", "from": "prospect"}, {"event": "mail.received"}, {"event": "approval.decided", "kinds": ["discount_request"], "decision": "no"}])
def test_two_agents_with_the_same_trigger_are_a_problem(files, trigger):
    """The second one is not loaded: an event has one receiver, and nobody has to guess which."""
    record = yaml.safe_load((files / "agents" / "conversation.yaml").read_text(encoding="utf-8"))
    (files / "agents" / "second.yaml").write_text(yaml.safe_dump({**record, "id": "second", "triggers": [trigger]}), encoding="utf-8")
    found = registry.load(files)
    assert found.get("agent", "conversation") and found.get("agent", "second") is None
    assert any("agents/second.yaml" in p and "triggers[0]" in p and "conversation" in p for p in found.problems), found.problems


def test_two_agents_may_both_take_tasks_and_different_events(files):
    record = yaml.safe_load((files / "agents" / "research.yaml").read_text(encoding="utf-8"))
    (files / "agents" / "second.yaml").write_text(yaml.safe_dump({**record, "id": "second", "triggers": [{"task": True}, {"event": "call.updated"}]}), encoding="utf-8")
    found = registry.load(files)
    assert found.problems == [] and found.get("agent", "second")


def test_a_skill_is_a_text_that_says_when_it_helps(files):
    found = registry.load(files)
    assert {"ask-first", "price-question", "limits-question"} <= set(found.all("skill"))
    for id, skill in found.all("skill").items():
        assert skill["when"] and "\n" not in skill["when"] and len(skill["text"]) > 100, id
    (files / "skills" / "odd.md").write_text("Just some words.\n", encoding="utf-8")
    (files / "skills" / "half.md").write_text("---\nid: half\nversion: 1\n---\nA text without the line that says when.\n", encoding="utf-8")
    found = registry.load(files)
    assert "half" not in found.all("skill") and len(found.problems) == 2, found.problems
    assert any(p.startswith("skills/odd.md") for p in found.problems) and any("skills/half.md" in p and "when" in p for p in found.problems)


def test_a_model_has_a_price_and_says_where_and_when_it_was_read(files):
    found = registry.load(files)
    assert sorted(found.all("model")) == sorted(vocabulary.CLASSES)
    for id, entry in found.all("model").items():
        assert entry["candidates"], id
        for one in [*entry["candidates"], *entry["openrouter_only"]]:
            assert one["usd_in"] > 0 and one["usd_out"] > 0 and one["price_from"] and one["price_read"], (id, one["model"])
    first = {id: (entry["candidates"][0]["provider"], entry["candidates"][0]["model"]) for id, entry in found.all("model").items()}
    assert first["writer"] != first["check"], "the second check starts with another model than the writer"
    alone = {id: [one["model"] for one in entry["openrouter_only"]] for id, entry in found.all("model").items()}
    assert all(len(models) == 2 for models in alone.values()) and not set(alone["writer"]) & set(alone["check"]), alone
    assert all(one["provider"] == "openrouter" and one["paid"] for entry in found.all("model").values() for one in entry["openrouter_only"])
    edit(files / "models" / "writer.yaml", lambda d: d["candidates"][0].pop("price_read"))
    found = registry.load(files)
    assert found.get("model", "writer") is None and any("candidates[0].price_read" in p for p in found.problems)


def test_a_file_in_a_folder_that_nobody_knows_is_no_rule(files):
    (files / "recipes").mkdir()
    (files / "recipes" / "soup.yaml").write_text("id: 14\nversion: 1\nscope: x\nowner: x\ntext: Add salt.\n", encoding="utf-8")
    found = registry.load(files)
    assert sorted(found.all("rule")) == list(range(1, 13))
    assert [p for p in found.problems if p.startswith("recipes/soup.yaml")]


def test_another_set_of_agents_can_come_from_another_folder(files, tmp_path):
    """On Saturday we compare one agent against several."""
    few = tmp_path / "one-agent"
    few.mkdir()
    shutil.copy(files / "agents" / "base.yaml", few)
    record = yaml.safe_load((files / "agents" / "conversation.yaml").read_text(encoding="utf-8"))
    (few / "solo.yaml").write_text(yaml.safe_dump({**record, "id": "solo"}), encoding="utf-8")
    found = registry.load(files, agents_dir=few)
    assert found.problems == [] and list(found.all("agent")) == ["solo"] and len(found.all("rule")) == 12


async def test_an_owner_change_to_an_agent_is_checked_the_same_way(market):
    await market.changes(entry="agent", id="outreach", set={"triggers": [{"event": "moon.rises"}]})
    await market.changes(entry="agent", id="outreach", set={"triggers": [{"event": "mail.received", "from": "prospect"}]})
    notes = market.notes("item")
    assert len(notes) == 2 and "moon.rises" in notes[0] and "conversation" in notes[1]
    assert market.run.live.get("agent", "outreach")["version"] == 10
