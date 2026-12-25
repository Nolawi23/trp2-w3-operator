"""Loads and validates simulated market teams from YAML files against their JSON schema."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator, ValidationError

MARKET_DIR = Path(__file__).resolve().parent
TEAMS_DIR = MARKET_DIR / "teams"
SCHEMAS_DIR = MARKET_DIR / "schemas"

# Ordering priority: interim world teams first, then deterministic alphabetical order.
_FIRST_THREE = ("fennel-labs", "quayside-freight", "loomtide")


@dataclass
class TeamCatalog:
    teams: dict[str, dict[str, Any]] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)

    def ordered(self, limit: int | None = None) -> list[dict[str, Any]]:
        """Teams in stable order: the three interim teams first, then the rest alphabetically."""
        ids = [tid for tid in _FIRST_THREE if tid in self.teams] + sorted(
            tid for tid in self.teams if tid not in _FIRST_THREE
        )
        selected = ids[:limit] if limit is not None else ids
        return [self.teams[tid] for tid in selected]

    def person(self, person_id: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """Look up (team, person) by person id."""
        for team in self.teams.values():
            for person in team["people"]:
                if person["id"] == person_id:
                    return team, person
        return None


def _format_error(error: ValidationError) -> Iterator[str]:
    path = error.json_path.removeprefix("$").removeprefix(".")
    inside = f"{path}." if path else ""
    if error.validator == "required":
        yield from (f"{inside}{name}: is missing" for name in error.validator_value if name not in error.instance)
    elif error.validator == "additionalProperties" and isinstance(error.instance, dict) and error.validator_value is False:
        yield from (f"{inside}{name}: is not a known field" for name in error.instance if name not in error.schema.get("properties", {}))
    else:
        yield f"{path or 'team'}: {error.message}"


def _cross_check(data: dict[str, Any], filename: str) -> list[str]:
    faults: list[str] = []
    expected_id = Path(filename).stem
    if data["id"] != expected_id:
        faults.append(f"id: '{data['id']}' does not match filename '{expected_id}'")
    people_ids = {p["id"] for p in data["people"]}
    if len(people_ids) != len(data["people"]):
        faults.append("people: duplicate person id inside team")
    for n, person in enumerate(data["people"]):
        for topic, target in person.get("passes_to", {}).items():
            if target not in people_ids:
                faults.append(f"people[{n}].passes_to.{topic}: unknown colleague '{target}'")
    for n, fact in enumerate(data["facts"]):
        if fact["holder"] not in people_ids:
            faults.append(f"facts[{n}].holder: unknown person '{fact['holder']}'")
    right = set(data["truth"]["right_end_states"])
    wrong = set(data["truth"]["wrong_end_states"])
    if overlap := sorted(right & wrong):
        faults.append(f"truth: end states in both right and wrong: {', '.join(overlap)}")
    return faults


def load_teams(folder: Path = TEAMS_DIR, schema_path: Path = SCHEMAS_DIR / "team.schema.json") -> TeamCatalog:
    """Load every team YAML file in `folder` and validate against `schema_path`."""
    catalog = TeamCatalog()
    if not folder.exists():
        catalog.problems.append(f"{folder}: folder does not exist")
        return catalog
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)
    seen_people: dict[str, str] = {}
    for path in sorted(folder.glob("*.yaml")):
        try:
            data = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.CSafeLoader)
        except yaml.YAMLError as exc:
            catalog.problems.append(f"{path.name}: invalid YAML ({' '.join(str(exc).split())})")
            continue
        if not isinstance(data, dict):
            catalog.problems.append(f"{path.name}: expected a YAML mapping")
            continue
        faults = [msg for err in validator.iter_errors(data) for msg in _format_error(err)]
        if not faults:
            faults = _cross_check(data, path.name)
        if not faults:
            if data["id"] in catalog.teams:
                faults.append(f"id: '{data['id']}' is loaded twice")
            for p in data["people"]:
                if p["id"] in seen_people:
                    faults.append(f"people: '{p['id']}' already belongs to '{seen_people[p['id']]}'")
        if faults:
            catalog.problems.extend(f"{path.name}: {f}" for f in faults)
            continue
        catalog.teams[data["id"]] = data
        for p in data["people"]:
            seen_people[p["id"]] = data["id"]
    return catalog
