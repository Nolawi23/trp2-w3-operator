"""The single agent of the evals is as well equipped as the several agents together. Else a comparison would show what its record lacks, and not what one agent lacks.

Observed on 2026-12-26: its record had stood still while the five others got new versions. Ten of their instructions were missing, and it saw half of a long plan.
"""

from __future__ import annotations

import pytest

from gatehouse import registry
from gatehouse.config import REGISTRY_DIR, REPO_ROOT

SEVERAL = registry.load(REGISTRY_DIR).entries["agent"]
SINGLE = registry.load(REGISTRY_DIR, agents_dir=REPO_ROOT / "evals" / "single_agent").entries["agent"]
WORKERS, ONE = {id: record for id, record in SEVERAL.items() if id != "reviewer"}, SINGLE["operator"]
ONLY_FOR_SEVERAL = "Never write to a prospect."  # the lead has others for that


def plain(text):
    return " ".join(text.split())


@pytest.mark.parametrize("agent", WORKERS)
def test_it_has_every_instruction_word_for_word(agent):
    known = "\n".join(map(plain, ONE["instructions"]))
    assert [line for line in map(plain, WORKERS[agent]["instructions"]) if line not in known and not line.startswith(ONLY_FOR_SEVERAL)] == []


@pytest.mark.parametrize("agent", WORKERS)
def test_it_sees_as_much_and_may_say_as_much(agent):
    record, room = WORKERS[agent], {source["id"]: source["max_tokens"] for source in ONE["context"]["sources"]}
    assert {source["id"]: source["max_tokens"] for source in record["context"]["sources"] if room.get(source["id"], 0) < source["max_tokens"]} == {}
    assert ONE["context"]["size_budget_tokens"] >= record["context"]["size_budget_tokens"]
    assert all(ONE["model"][most] >= record["model"][most] for most in ("max_turns", "max_output_tokens"))
    assert set(record["skills"]) <= set(ONE["skills"])


def test_it_has_the_same_tools_tiers_and_money():
    several = {name: tier for record in WORKERS.values() for name, tier in record["tools"].items() if tier != "never" and name != "pipeline"}  # code alone writes the pipeline
    assert {name: tier for name, tier in ONE["tools"].items() if tier != "never" and name != "pipeline"} == several
    assert ONE["budget_cents_per_day"] == sum(record["budget_cents_per_day"] for record in WORKERS.values())


def test_the_second_check_is_the_same():
    assert SINGLE["reviewer"] == SEVERAL["reviewer"]


def test_its_lineage_names_the_versions_that_it_was_made_from():
    assert all(f"{id} v{record['version']}" in ONE["lineage"]["from"] for id, record in WORKERS.items())
