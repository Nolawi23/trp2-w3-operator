"""Owner, rules, products, templates, agents, their skills and their models are entries in files, never code.

`load` reads the files. An entry that fails its schema is left out, and `problems` says which field is wrong.
`Live` puts the versions on top that the owner makes during a run.
Prices and offers are entries of their own, because each has its own version and approval.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator, ValidationError
from referencing import Registry as SchemaFiles
from referencing import Resource

from gatehouse import vocabulary
from gatehouse.config import ConfigError
from gatehouse.core import text
from gatehouse.core.store import Store, as_json

_FOLDERS = {"owner": "owner", "products": "product", "templates": "template", "agents": "agent", "models": "model", "skills": "skill"}  # rules.yaml holds the rules
_SCHEMAS = {
    "owner": "owner.schema.json", "rule": "rule.schema.json", "product": "product.schema.json", "template": "template.schema.json",
    "agent": "agent.schema.json", "model": "model.schema.json", "skill": "skill.schema.json", "price": "product.schema.json#/$defs/price", "offer": "product.schema.json#/$defs/offer",
}
KINDS = tuple(_SCHEMAS)


def merge(base: Any, change: Any, *, add_lists: bool) -> Any:
    """`change` on top of `base`: mappings are merged, other values replaced, lists replaced or added."""
    if isinstance(base, dict) and isinstance(change, dict):
        return {**base, **{k: merge(base[k], v, add_lists=add_lists) if k in base else v for k, v in change.items()}}
    if add_lists and isinstance(base, list) and isinstance(change, list):
        return base + [item for item in change if item not in base]
    return change


@dataclass
class Registry:
    schemas: Path
    entries: dict[str, dict[Any, dict]] = field(default_factory=lambda: {kind: {} for kind in KINDS})
    problems: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        files = SchemaFiles().with_resources(
            (path.name, Resource.from_contents(json.loads(path.read_text(encoding="utf-8")))) for path in sorted(self.schemas.glob("*.json"))
        )
        self._checks = {kind: Draft202012Validator({"$ref": ref}, registry=files) for kind, ref in _SCHEMAS.items()}

    def get(self, kind: str, id: Any) -> dict | None:
        return self.entries[kind].get(id)

    def all(self, kind: str) -> dict[Any, dict]:
        return dict(self.entries[kind])

    @property
    def owner(self) -> dict:
        for entry in self.all("owner").values():
            return entry
        raise ConfigError("The registry has no valid owner entry: " + "; ".join(self.problems))

    @property
    def own_people(self) -> dict[str, str]:
        return _own_people(self.owner)

    def schema_faults(self, kind: str, data: Any) -> list[str]:
        return [fault for error in self._checks[kind].iter_errors(data) for fault in _name_the_field(error)]


def _own_people(owner: dict) -> dict[str, str]:
    """The owner, the stand-in and the staff: id and name. They work with us and are never prospects."""
    return {person["id"]: person["name"] for person in (owner["owner"], owner.get("stand_in"), *owner["staff"]) if person}


def _name_the_field(error: ValidationError) -> Iterator[str]:
    path = error.json_path.removeprefix("$").removeprefix(".")
    inside = f"{path}." if path else ""
    if error.validator == "required":
        yield from (f"{inside}{name}: is missing" for name in error.validator_value if name not in error.instance)
    elif error.validator == "additionalProperties" and isinstance(error.instance, dict) and error.validator_value is False:
        yield from (f"{inside}{name}: is not a known field" for name in error.instance if name not in error.schema.get("properties", {}))
    else:
        yield f"{path or 'entry'}: {error.message}"


def link_faults(live, kind: str, entry: dict) -> list[str]:
    """What a schema cannot see: ids that another product has already, placeholders, slots and claims that lead nowhere, and typed amounts."""
    if kind in ("product", "price"):
        return _taken_ids(live, kind, entry)
    if kind == "agent":
        return _unknown_names(live, entry) + _taken_triggers(live, entry)
    if kind == "model":
        return [] if entry["id"] in vocabulary.CLASSES else [f"id: '{entry['id']}' is not a class of models that the code knows"]
    if kind != "template":
        return []
    faults = [f"{name}: {p}" for name in ("subject", "body", "text") if name in entry for p in text.try_out(live, entry, name)]
    used, described = text.slots_in(entry), set(entry.get("slots", ()))
    faults += [f"slots.{name}: is used in the text, but not described" for name in sorted(used - described)]
    faults += [f"slots.{name}: is described, but not used in the text" for name in sorted(described - used)]
    claims = {claim["id"] for product in live.all("product").values() for claim in product["claims"]}
    faults += [f"claims[{n}]: '{id}' is not a claim of a product" for n, id in enumerate(entry.get("claims", ())) if id not in claims]
    if entry["kind"] == "mail" and live.get("product", entry["product"]) is None:
        faults.append(f"product: there is no product '{entry['product']}'")
    return faults


def _taken_ids(live, kind: str, entry: dict) -> list[str]:
    """An id names one price and one claim. If two products shared one, a mail about the first would quote the price of the second."""
    product, prices, claims = (entry["id"], entry.get("prices", ()), entry["claims"]) if kind == "product" else (entry["product"], (entry,), ())
    owners = {"prices": {p["id"]: p["product"] for p in live.all("price").values()}, "claims": {c["id"]: p["id"] for p in live.all("product").values() for c in p["claims"]}}
    return [
        f"{name}[{n}].id: '{part['id']}' belongs to product '{owners[name][part['id']]}'"
        for name, parts in (("prices", prices), ("claims", claims)) for n, part in enumerate(parts) if owners[name].get(part["id"], product) != product
    ]


def _unknown_names(live, agent: dict) -> list[str]:
    """Names in a record that nothing in the code or the registry answers to."""
    sources, skills = [source["id"] for source in agent["context"]["sources"]], live.all("skill")
    named = [
        ("model.class", "a class of models", vocabulary.CLASSES, [agent["model"]["class"]]),
        ("tools", "a tool", vocabulary.TOOLS, agent["tools"]),
        ("context.sources", "a source", vocabulary.SOURCES, sources),
        ("context.kept_out", "a source", vocabulary.SOURCES, agent["context"]["kept_out"]),
        ("skills", "a skill", skills, agent["skills"]),
    ]
    for n, trigger in enumerate(agent["triggers"]):
        for field_name, what, known in (("event", "an event", vocabulary.EVENTS), ("due", "something that code looks for", vocabulary.DUE), ("skill", "a skill", skills)):
            named.append((f"triggers[{n}].{field_name}", what, known, [trigger[field_name]] if field_name in trigger else []))
    faults = [f"{where}: '{name}' is not {what} that we know" for where, what, known, names in named for name in names if name not in known]
    return faults + [f"context.kept_out: '{id}' is one of its sources" for id in agent["context"]["kept_out"] if id in sources]


def _taken_triggers(live, agent: dict) -> list[str]:
    """An event and everything that is due has one receiver. Tasks name theirs, so several agents may take them."""
    others = [(id, trigger) for id, other in live.all("agent").items() if id != agent["id"] for trigger in other["triggers"]]
    return [f"triggers[{n}]: agent '{id}' has it already" for n, mine in enumerate(agent["triggers"]) for id, trigger in others if _overlap(mine, trigger)]


def _overlap(one: dict, other: dict) -> bool:
    """Whether something could start both."""
    if "event" in one and one["event"] == other.get("event"):
        senders = {one.get("from"), other.get("from")} - {None}
        decisions = {one.get("decision", "any"), other.get("decision", "any")} - {"any"}
        kinds = "kinds" not in one or "kinds" not in other or bool(set(one["kinds"]) & set(other["kinds"]))
        return len(senders) < 2 and len(decisions) < 2 and kinds
    return "due" in one and one["due"] == other.get("due")


def split(kind: str, entry: dict) -> Iterator[tuple[str, Any, dict]]:
    """An entry as the registry keeps it: a product gives one product, its offer and its prices."""
    if kind == "product":
        entry = dict(entry)
        for price in entry.pop("prices", ()):
            yield "price", price["id"], {**price, "product": entry["id"]}
        if offer := entry.pop("offer", None):
            yield "offer", entry["id"], offer
    yield kind, entry["id"], entry


def load(root: Path, agents_dir: Path | None = None) -> Registry:
    """`agents_dir`: another folder with agent records, for example to compare one agent against several."""
    found = Registry(Path(root) / "schemas")
    waiting = []  # templates and agents, checked when everything that they may name is known
    for where, kind, entry in _read(Path(root), agents_dir, found.problems):
        faults = found.schema_faults(kind, entry)
        parts = [] if faults else list(split(kind, entry))
        faults += [f"id: '{id}' ({part}) is used twice" for part, id, _ in parts if id in found.entries[part]]
        faults += link_faults(found, kind, entry) if kind in ("product", "model") and not faults else []
        if faults:
            found.problems += [f"{where}: {fault}" for fault in faults]
            continue
        if kind == "agent":
            waiting.append((where, kind, entry["id"], entry))
            continue
        for part, id, data in parts:
            found.entries[part][id] = data
            if part == "template":
                waiting.append((where, kind, id, data))
    for where, kind, id, data in waiting if found.entries["owner"] else ():  # without an owner nothing starts anyway
        if faults := ([f"id: '{id}' (agent) is used twice"] if kind == "agent" and id in found.entries[kind] else link_faults(found, kind, data)):
            if kind == "template":
                del found.entries[kind][id]
            found.problems += [f"{where}: {fault}" for fault in faults]
        elif kind == "agent":
            found.entries[kind][id] = data
    for product in found.all("product").values():
        for limit in product["limits"]:
            if (found.get("template", limit["sentence"]) or {}).get("kind") != "sentence":
                found.problems.append(f"product {product['id']}: limit '{limit['id']}' names the sentence '{limit['sentence']}', which is not loaded")
    return found


def _read(root: Path, agents_dir: Path | None, problems: list[str]) -> Iterator[tuple[str, str, Any]]:
    """Every entry with its place and kind. An agent comes merged with its base record."""
    base = None
    files = [(path.relative_to(root), path) for path in (*root.rglob("*.yaml"), *(root / "skills").glob("*.md")) if not (agents_dir and path.parent == root / "agents")]
    files += [(Path("agents") / path.name, path) for path in Path(agents_dir).glob("*.yaml")] if agents_dir else []
    for place, path in sorted(files, key=lambda f: (f[0].parent.name, f[0].name != "base.yaml", f[0].name)):
        name = place.as_posix()
        kind = _FOLDERS.get(place.parent.name) if place.parent.name else "rule"
        if kind is None:
            problems.append(f"{name}: is in a folder that we do not know")
            continue
        try:
            data = _skill(path.read_text(encoding="utf-8")) if path.suffix == ".md" else yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.CSafeLoader)
        except yaml.YAMLError as exc:
            problems.append(f"{name}: is no valid YAML ({' '.join(str(exc).split())})")
            continue
        if kind == "agent":
            if path.name == "base.yaml":
                if isinstance(data, dict) and isinstance(data.get("base_rules"), dict):
                    base = data
                else:
                    problems.append(f"{name}: base_rules: the base record must hold them")
                continue
            if base is None:
                problems.append(f"{name}: base: there is no valid base record")
                continue
            if isinstance(data, dict) and "base_rules" in data:
                named = data["base_rules"] if isinstance(data["base_rules"], dict) else [""]
                problems += [f"{name}: {f'base_rules.{rule}'.rstrip('.')}: a child cannot override a base rule" for rule in named or [""]]
                continue
            data = merge({k: v for k, v in base.items() if k not in ("id", "version")}, data, add_lists=True)
        entries = data if isinstance(data, list) else [data]
        for entry in entries:
            label = f"{name} ({entry.get('id', '?')})" if len(entries) > 1 and isinstance(entry, dict) else name
            yield label, kind, entry


def _skill(text: str) -> Any:
    """A skill is a text with a few fields on top, between two lines of dashes."""
    if not (parts := re.fullmatch(r"---\n(.*?)\n---\n(.*)", text, re.DOTALL)):
        return text
    fields = yaml.load(parts[1], Loader=yaml.CSafeLoader)
    return {**fields, "text": parts[2].strip()} if isinstance(fields, dict) else fields


def rule_text(live, id: int) -> str:
    """The text of a rule with its values and the names of today filled in."""
    rule, owner = live.get("rule", id), live.owner
    values = {name: text.money(v, owner["currency"]) if name.startswith("cents") else v for name, v in rule.get("values", {}).items()}
    names = {"owner": owner["owner"]["name"], "stand_in": owner.get("stand_in", {}).get("name", "the stand-in")}
    filled = rule["text"]
    for name, value in {**values, **names}.items():
        filled = filled.replace("{%s}" % name, str(value))
    return " ".join(filled.split())


class Live:
    """The files plus every version that the owner made during this run. A read always gives the newest version."""

    _APPROVED = ("owner", "rule", "price", "offer", "template")

    def __init__(self, files: Registry, store: Store):
        self.files, self._store = files, store

    def get(self, kind: str, id: Any) -> dict | None:
        row = self._store.one("SELECT data FROM entries WHERE kind = ? AND id = ? ORDER BY version DESC LIMIT 1", kind, as_json(id))
        versions = [v for v in (self.files.get(kind, id), json.loads(row["data"]) if row else None) if v]
        return max(versions, key=lambda v: v["version"]) if versions else None

    def all(self, kind: str) -> dict[Any, dict]:
        saved = [json.loads(row["id"]) for row in self._store.every("SELECT DISTINCT id FROM entries WHERE kind = ? ORDER BY id", kind)]
        return {id: self.get(kind, id) for id in dict.fromkeys([*self.files.all(kind), *saved])}

    @property
    def owner(self) -> dict:
        return self.get("owner", self.files.owner["id"])

    @property
    def own_people(self) -> dict[str, str]:
        return _own_people(self.owner)

    def change(self, kind: str, id: Any, changes: dict, approval_id: str) -> list[str]:
        """The owner's change is itself the approval. Gives the faults; with a fault nothing is saved."""
        if kind == "agent" and "base_rules" in changes:
            return ["base_rules: a base rule cannot be changed"]
        new = merge(self._whole(kind, id) or {"version": 1}, {k: v for k, v in changes.items() if k not in ("id", "version", "approved")}, add_lists=False)
        if kind != "offer":
            new["id"] = id
        faults = self.files.schema_faults(kind, {k: v for k, v in new.items() if (kind, k) != ("price", "product")})
        if kind == "price" and not faults and self.get("product", new.get("product")) is None:
            faults = ["product: a price belongs to a product that exists"]
        if faults := faults or link_faults(self, kind, new):
            return faults
        approved = {"by": self.owner["owner"]["name"], "role": "owner", "id": approval_id}
        with self._store.transaction():
            for part, part_id, data in [(kind, id, new)] if kind != "product" else split(kind, new):
                before = self.get(part, part_id)
                if before and _content(before) == _content(data) and (part not in self._APPROVED or is_approved(before)):
                    continue
                data = {**data, "version": before["version"] + 1 if before else 1, **({"approved": approved} if part in self._APPROVED else {})}
                self._store.run("INSERT INTO entries (kind, id, version, data) VALUES (?, ?, ?, ?)", part, as_json(part_id), data["version"], as_json(data))
        return []

    def _whole(self, kind: str, id: Any) -> dict | None:
        """An entry as it stands in its file: a product with its offer and its prices."""
        entry = self.get(kind, id)
        if kind != "product" or entry is None:
            return entry
        prices = [{k: v for k, v in p.items() if k != "product"} for p in self.all("price").values() if p["product"] == id]
        return {**entry, "offer": self.get("offer", id), "prices": prices}


def is_approved(entry: dict) -> bool:
    """Only the owner's approval counts for an entry of the registry."""
    return entry.get("approved", {}).get("role") == "owner"


def _content(entry: dict) -> dict:
    return {k: v for k, v in entry.items() if k not in ("version", "approved")}
