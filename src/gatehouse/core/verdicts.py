"""The second check of an agent's own words. A verdict belongs to exactly these words, claims, this team and the versions in use.

The core only reads verdicts here. Who gives them is not its business. Without a verdict nothing leaves, and a verdict can
only stop a text: it never lets through what the rules or the lists of words stop.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

from gatehouse.core.clock import parse, stamp
from gatehouse.core.office import Office
from gatehouse.core.proposals import Aim, kind_of
from gatehouse.core.store import as_json, hash_of

REVIEWER = "reviewer"  # id of the agent record
HOUSE_RULES = ("business", "rules")  # scope and subject in memory: what the owner's own people told us


def own_words(proposal: dict) -> dict[str, Any]:
    """What an agent wrote itself. Everything else in a message comes from approved entries."""
    return {name: proposal[name] for name in ("text", "slots", "promises", "start") if proposal.get(name)}


def calls_with(office: Office, aim: Aim, accepted: Iterable[dict] = ()) -> list[list[str]]:
    """Our calls with this team: person, start and state, from the saved actions and from nowhere else.

    `accepted`: calls that code has accepted in a job that is still at work. They are booked before the words of that job leave, so
    the words are read as if that had happened. At sending only the saved ones count. If one is not booked then, this list is another one.
    """
    ids = office.contacts.same_person(aim.person) or [aim.person]
    rows = office.store.every(
        f"SELECT person, state, finished_at, json_extract(proposal, '$.slot') AS slot FROM actions WHERE kind = 'call' AND state NOT IN ('refused', 'replaced') AND (team = ? OR person IN ({', '.join('?' * len(ids))}))", aim.team, *ids,
    )
    known = {(row["person"], stamp(parse(row["slot"]))): "cancelled" if row["finished_at"] else "booked" if row["state"] == "done" else "not booked yet" for row in rows}
    for one in accepted:
        known.setdefault((one["person"], stamp(parse(one["slot"]))), "booked")
    return sorted([person, at, state] for (person, at), state in known.items())


class Verdicts:
    def __init__(self, office: Office):
        self._office, self._store = office, office.store

    def needed(self, proposal: dict, aim: Aim) -> bool:
        """For everything that somebody outside our house reads. The own people may read which stack a team has."""
        outside = kind_of(proposal).contact or proposal["kind"] == "pilot"
        return outside and aim.person not in self._office.live.own_people and bool(own_words(proposal))

    def id_of(self, proposal: dict, aim: Aim, accepted: Iterable[dict] = ()) -> str:
        live = self._office.live
        products = {id: product["version"] for id, product in live.all("product").items() if product["status"] == "live" and id == (aim.product or id)}
        told = [row["id"] for row in self._store.every("SELECT id FROM memory WHERE scope = ? AND subject = ? AND replaced_by IS NULL AND forgotten_at IS NULL ORDER BY id", *HOUSE_RULES)]
        reviewer = live.get("agent", REVIEWER)
        about = [proposal["answers"]] if "answers" in proposal else []  # the same words can be wrong before a decision and right after it
        calls = [calls] if (calls := calls_with(self._office, aim, accepted)) else []  # and right for a call that stands, and wrong when it is cancelled
        about += [{"quote": proposal["quote"]}] if proposal.get("quote") else []  # and wrong without the words of the customer that they lean on
        return hash_of([own_words(proposal), sorted(proposal.get("claims", ())), aim.team or aim.person, products, told, reviewer["version"] if reviewer else None, *about, *calls])

    def of(self, proposal: dict, aim: Aim, accepted: Iterable[dict] = ()) -> list[dict] | None:
        """The problems that the reviewer found, none if it is fine. None if nobody has read it yet."""
        row = self._store.one("SELECT problems FROM verdicts WHERE id = ?", self.id_of(proposal, aim, accepted))
        return json.loads(row["problems"]) if row else None

    def save(self, proposal: dict, aim: Aim, problems: list[dict], *, model: str, accepted: Iterable[dict] = ()) -> None:
        self._store.run(
            "INSERT OR IGNORE INTO verdicts (id, problems, model, at) VALUES (?, ?, ?, ?)", self.id_of(proposal, aim, accepted), as_json(problems), model, stamp(self._office.clock.now()),
        )


def in_words(problems: list[dict]) -> list[str]:
    return [f"the second check objects to \"{one['quote']}\" ({one['kind']}): {one['why']}" for one in problems]
