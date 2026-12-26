"""The second check of an agent's own words. A verdict belongs to exactly these words, claims, this team and the versions in use.

The core only reads verdicts here. Who gives them is not its business. Without a verdict nothing leaves, and a verdict can
only stop a text: it never lets through what the rules or the lists of words stop.
"""

from __future__ import annotations

import json
from typing import Any

from gatehouse.core.clock import stamp
from gatehouse.core.office import Office
from gatehouse.core.proposals import Aim, kind_of
from gatehouse.core.store import as_json, hash_of

REVIEWER = "reviewer"  # id of the agent record
HOUSE_RULES = ("business", "rules")  # scope and subject in memory: what the owner's own people told us


def own_words(proposal: dict) -> dict[str, Any]:
    """What an agent wrote itself. Everything else in a message comes from approved entries."""
    return {name: proposal[name] for name in ("text", "slots", "promises", "start") if proposal.get(name)}


class Verdicts:
    def __init__(self, office: Office):
        self._office, self._store = office, office.store

    def needed(self, proposal: dict, aim: Aim) -> bool:
        """For everything that somebody outside our house reads. The own people may read which stack a team has."""
        outside = kind_of(proposal).contact or proposal["kind"] == "pilot"
        return outside and aim.person not in self._office.live.own_people and bool(own_words(proposal))

    def id_of(self, proposal: dict, aim: Aim) -> str:
        live = self._office.live
        products = {id: product["version"] for id, product in live.all("product").items() if product["status"] == "live" and id == (aim.product or id)}
        told = [row["id"] for row in self._store.every("SELECT id FROM memory WHERE scope = ? AND subject = ? AND replaced_by IS NULL AND forgotten_at IS NULL ORDER BY id", *HOUSE_RULES)]
        reviewer = live.get("agent", REVIEWER)
        about = [proposal["answers"]] if "answers" in proposal else []  # the same words can be wrong before a decision and right after it
        return hash_of([own_words(proposal), sorted(proposal.get("claims", ())), aim.team or aim.person, products, told, reviewer["version"] if reviewer else None, *about])

    def of(self, proposal: dict, aim: Aim) -> list[dict] | None:
        """The problems that the reviewer found, none if it is fine. None if nobody has read it yet."""
        row = self._store.one("SELECT problems FROM verdicts WHERE id = ?", self.id_of(proposal, aim))
        return json.loads(row["problems"]) if row else None

    def save(self, proposal: dict, aim: Aim, problems: list[dict], *, model: str) -> None:
        self._store.run(
            "INSERT OR IGNORE INTO verdicts (id, problems, model, at) VALUES (?, ?, ?, ?)", self.id_of(proposal, aim), as_json(problems), model, stamp(self._office.clock.now()),
        )


def in_words(problems: list[dict]) -> list[str]:
    return [f"the second check objects to \"{one['quote']}\" ({one['kind']}): {one['why']}" for one in problems]
