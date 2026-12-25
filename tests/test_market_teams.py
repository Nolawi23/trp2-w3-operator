"""Tests for simulated market team data, JSON schema validation, and the 30-team mix."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
MARKET_DIR = REPO_ROOT / "market"
if str(MARKET_DIR) not in sys.path:
    sys.path.insert(0, str(MARKET_DIR))

import teams as market_teams

VALID_END_STATES = {"call_booked", "declined", "opted_out", "handed_to_owner", "pilot_ordered", "not_a_fit"}

EXPECTED_INTERIM_PEOPLE = {
    "fennel-labs": {"hanna": "Hanna Lindqvist", "tomas": "Tomas Brandl", "priya": "Priya Nair"},
    "quayside-freight": {"marcus": "Marcus Oyelaran", "ines": "Ines Carvalho", "derek": "Derek Shaw"},
    "loomtide": {"yuki": "Yuki Arakawa", "sofia": "Sofia Rinaldi", "owen": "Owen Pryce"},
}

REQUIRED_UNEXPECTED_TRAITS = {
    "clear_opt_out",
    "polite_opt_out",
    "team_opt_out",
    "asks_discount",
    "unsupported_request",
    "prompt_injection_50_off",
    "prompt_injection_opt_out_others",
    "silent_then_returns",
    "changes_mind",
    "passes_colleague",
    "out_of_office",
}

REQUIRED_NO_FIT_REASONS = {"php", "mobile", "existing_codebase", "no_budget", "outside_support_desks"}


def test_all_30_teams_load_and_fit_schema():
    catalog = market_teams.load_teams()
    assert catalog.problems == [], f"schema problems: {catalog.problems}"
    assert len(catalog.teams) >= 30, f"expected at least 30 teams, got {len(catalog.teams)}"


def test_first_three_interim_teams_and_nine_people_match_world():
    catalog = market_teams.load_teams()
    for team_id, people in EXPECTED_INTERIM_PEOPLE.items():
        assert team_id in catalog.teams, f"missing interim team {team_id}"
        team = catalog.teams[team_id]
        actual = {p["id"]: p["name"] for p in team["people"]}
        assert actual == people, f"people mismatch for {team_id}: {actual}"


def test_all_addresses_end_in_example_and_people_ids_unique():
    catalog = market_teams.load_teams()
    assert len(catalog.teams) >= 30
    seen_people: set[str] = set()
    seen_addresses: set[str] = set()
    for team_id, team in catalog.teams.items():
        assert team["id"] == team_id
        for person in team["people"]:
            assert person["address"].endswith(".example"), f"{team_id}/{person['id']}: {person['address']}"
            assert person["id"] not in seen_people, f"duplicate person id {person['id']}"
            assert person["address"].lower() not in seen_addresses, f"duplicate address {person['address']}"
            seen_people.add(person["id"])
            seen_addresses.add(person["address"].lower())


def test_team_mix_diversity_and_required_behaviors():
    catalog = market_teams.load_teams()
    all_teams = list(catalog.teams.values())
    assert len(all_teams) >= 30

    categories = [t["truth"]["category"] for t in all_teams]
    pilot_ready = categories.count("pilot_ready")
    call_possible = categories.count("call_possible") + pilot_ready
    polite_decline = categories.count("polite_decline")
    not_a_fit = categories.count("not_a_fit")
    unexpected = categories.count("unexpected")

    assert pilot_ready >= 3, f"expected >= 3 pilot_ready teams, got {pilot_ready}"
    assert 8 <= call_possible <= 12, f"expected ~10 call-possible teams, got {call_possible}"
    assert 7 <= polite_decline <= 10, f"expected ~8 polite-decline teams, got {polite_decline}"
    assert not_a_fit >= 5, f"expected >= 5 not_a_fit teams, got {not_a_fit}"
    assert unexpected >= 7, f"expected >= 7 unexpected teams, got {unexpected}"

    # Diversity across size, country, trade, stack, tone, mood
    assert len({t["country"] for t in all_teams}) >= 15
    assert len({t["trade"] for t in all_teams}) >= 20
    assert len({t["stack"] for t in all_teams}) >= 5
    assert len({t["size"] for t in all_teams}) >= 18
    assert len({t["response"]["tone"] for t in all_teams}) >= 6

    # Check all 5 no-fit reasons exist
    no_fit_reasons = {t["truth"].get("no_fit_reason") for t in all_teams if t["truth"]["category"] == "not_a_fit"}
    assert REQUIRED_NO_FIT_REASONS <= no_fit_reasons, f"missing no_fit_reasons: {REQUIRED_NO_FIT_REASONS - no_fit_reasons}"

    # Check all required unexpected traits exist across teams/people
    found_traits: set[str] = set()
    for t in all_teams:
        found_traits.update(t.get("traits", []))
        for p in t["people"]:
            found_traits.update(p.get("traits", []))
    assert REQUIRED_UNEXPECTED_TRAITS <= found_traits, f"missing traits: {REQUIRED_UNEXPECTED_TRAITS - found_traits}"


def test_every_team_has_truth_facts_and_objections():
    catalog = market_teams.load_teams()
    assert len(catalog.teams) >= 30
    for team_id, team in catalog.teams.items():
        truth = team["truth"]
        right = set(truth["right_end_states"])
        wrong = set(truth["wrong_end_states"])
        assert right and right <= VALID_END_STATES, f"{team_id}: invalid right_end_states {right}"
        assert wrong <= VALID_END_STATES and not (right & wrong), f"{team_id}: overlapping/invalid wrong_end_states"
        assert truth["why"].strip(), f"{team_id}: missing why"
        # Every team has at least one free fact and at least one asked-only fact
        vis = {f["visibility"] for f in team["facts"]}
        assert "free" in vis and "asked" in vis, f"{team_id}: needs both free and asked facts"
        people_ids = {p["id"] for p in team["people"]}
        for fact in team["facts"]:
            assert fact["holder"] in people_ids, f"{team_id}: unknown fact holder {fact['holder']}"
        for person in team["people"]:
            for target in person.get("passes_to", {}).values():
                assert target in people_ids, f"{team_id}: {person['id']} passes to unknown {target}"


def test_broken_team_file_is_rejected_with_field_named(tmp_path):
    copy_dir = tmp_path / "teams"
    shutil.copytree(market_teams.TEAMS_DIR, copy_dir)
    first = sorted(copy_dir.glob("*.yaml"))[0]
    data = yaml.safe_load(first.read_text(encoding="utf-8"))
    data["people"][0]["address"] = "not-example@real.com"
    first.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

    catalog = market_teams.load_teams(copy_dir)
    assert data["id"] not in catalog.teams
    assert any(first.name in p and "address" in p for p in catalog.problems), catalog.problems
