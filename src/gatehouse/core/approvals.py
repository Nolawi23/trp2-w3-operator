"""The owner's yes or no. It belongs to one exact text, amount and team, and counts only from the right person.

Whether a yes counts is worked out when it is given and once more just before sending.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from gatehouse.core.clock import stamp
from gatehouse.core.office import Office
from gatehouse.core.store import as_json, hash_of
from gatehouse.core.text import money
from gatehouse.registry import is_approved

_LIVE = "state NOT IN ('refused', 'replaced')"
ARRIVED = "arrived"  # a request that asks whether something reached the service
OWN_WORDS = ("mail", "reply", "owed")  # the owner may put other words in their place


class Approvals:
    def __init__(self, office: Office):
        self._office, self._store = office, office.store

    def get(self, id: str) -> sqlite3.Row | None:
        return self._store.one("SELECT * FROM approvals WHERE id = ?", id)

    def id_of(self, key: str, fingerprint: str) -> str:
        return "ap-" + hash_of([self._office.run_id, key, fingerprint])[:12]

    # --- what counts ---

    def yes_by(self, key: str, fingerprint: str) -> str | None:
        """Whose yes counts now for exactly this text, amount and team."""
        row = self.get(self.id_of(key, fingerprint))
        return self._name(row["by"]) if row and row["state"] == "yes" and not self.why_not(row, row["by"], row["while_away"]) else None

    def said_no(self, key: str, fingerprint: str) -> bool:
        row = self.get(self.id_of(key, fingerprint))
        return row is not None and row["state"] == "no"

    def asked(self, key: str) -> bool:
        """Whether this action needs a yes in any case: the owner was asked about the action itself, or has decided on it.

        An action that only waited for the approval of a price or a template may go when that approval is there.
        """
        return self._store.one("SELECT 1 FROM approvals WHERE action_key = ? AND (decided_at IS NOT NULL OR NOT json_extract(item, '$.waits_for_entry'))", key) is not None

    def discount(self, id: str, team: str | None) -> dict[str, Any] | None:
        """A discount that we may promise to this team, and to no other. `order`: the one that it comes off, if there is one already."""
        row = self.get(id)
        if row is None or row["kind"] != "discount_request" or row["team"] != team or not self.yes_by(row["action_key"], row["fingerprint"]):
            return None
        order = self._store.one(f"SELECT key FROM actions WHERE kind = 'pilot' AND discount = ? AND {_LIVE}", id)
        return {"cents": row["cents"], "currency": row["currency"], "by": self._name(row["by"]), "order": order["key"] if order else None}

    def why_not(self, row: sqlite3.Row, by: Any, while_away: bool) -> str | None:
        """Why a decision by this person does not count, or None."""
        role, owner = self._role(by), self._office.live.owner
        if role == "owner":
            return None
        if row["kind"] == ARRIVED:
            return "only the owner can say whether something arrived"
        if role is None:
            return "only the owner decides, or the stand-in while the owner is away"
        if not while_away:
            return "the stand-in decides only while the owner is away"
        if json.loads(row["item"])["only_owner"]:
            return "it uses an entry that the owner never approved"
        limits = [rule for _, rule in sorted(self._office.live.all("rule").items()) if rule.get("type") == "stand_in_limit" and is_approved(rule)]
        for rule in limits:
            if row["kind"] in rule["values"]["never"]:
                return f"rule {rule['id']}: the stand-in never decides on this kind of action"
            if row["cents"] > rule["values"]["cents"] or row["currency"] != owner["currency"]:
                return f"rule {rule['id']}: the stand-in decides up to {money(rule['values']['cents'], owner['currency'])}"
        return None if limits else "no rule says how far the stand-in may go"

    def _role(self, person: Any) -> str | None:
        owner = self._office.live.owner
        return "owner" if person == owner["owner"]["id"] else "stand_in" if person and person == owner.get("stand_in", {}).get("id") else None

    def _name(self, person: Any) -> str:
        return self._office.live.own_people.get(person, str(person or "somebody"))

    # --- asking ---

    def ask(self, key: str, fingerprint: str, *, kind: str, team: str | None, cents: int, currency: str, item: dict) -> str:
        """Keep one item open for this action: the one for the text as it is now. A yes that counts stays a yes."""
        id = self.id_of(key, fingerprint)
        self.void(key, keep=id)
        row = self.get(id)
        if row is None:
            self._store.add("approvals", id=id, action_key=key, fingerprint=fingerprint, kind=kind, team=team, cents=cents, currency=currency, item=as_json(item), state="open")
        elif row["state"] != "open" and not self.yes_by(key, fingerprint):
            self._store.run("UPDATE approvals SET state = 'open', item = ?, by = NULL, role = NULL, while_away = NULL, decided_at = NULL, event = NULL WHERE id = ?", as_json(item), id)
        return id

    def void(self, key: str, keep: str | None = None) -> None:
        """Nobody has to decide on an old text any more. A request that is still here does not leave."""
        for row in self._store.every("SELECT id FROM approvals WHERE action_key = ? AND state = 'open' AND id IS NOT ?", key, keep):
            self._store.run("UPDATE approvals SET state = 'void' WHERE id = ?", row["id"])
            self._withdraw(row["id"])

    def _withdraw(self, id: str) -> None:
        self._store.run(
            "UPDATE actions SET state = 'replaced', reason = 'nobody has to decide on this any more' "
            "WHERE kind = 'approval_request' AND json_extract(proposal, '$.approval') = ? AND state IN ('saved', 'waiting', 'approved')", id,
        )

    # --- deciding ---

    def decide(self, payload: dict, event: str, *, repeated: bool) -> str | None:
        """Save a yes or a no. Gives a line for the owner when the decision cannot count as it was meant."""
        asked, decision, by = payload.get("approval_id"), payload.get("decision"), payload.get("by")
        row = self._store.one("SELECT * FROM approvals WHERE id = ? OR door_ref = ?", str(asked), str(asked))
        if row is None:
            return f"A decision ('{decision}' by {self._name(by)}) came for the request '{asked}', which we do not know. Nothing changed."
        what, away = f"'{json.loads(row['item'])['action']}' ({row['id']})", bool(self._store.get("away", False))
        if decision not in ("yes", "no"):
            return f"'{decision}' is neither yes nor no. {what} still waits."
        if why := self.why_not(row, by, away):
            return f"The {decision} by {self._name(by)} to {what} does not count: {why}."
        if self._role(by) != "owner" and row["role"] == "owner" and row["state"] in ("yes", "no"):
            return f"The {decision} by {self._name(by)} to {what} does not count: the owner already said {row['state']}."
        if decision == "yes" and repeated and row["state"] == "no":
            return f"An earlier yes to {what} came in once more after the no. The no counts. For a yes, please decide again."
        action = self._store.one(f"SELECT * FROM actions WHERE key = ? AND {_LIVE}", row["action_key"])
        is_this = action is not None and action["fingerprint"] == row["fingerprint"]
        if decision == "yes" and (row["state"] == "void" or action is not None and not is_this):
            return f"The yes to {what} was for a text that is not up to date any more. Nothing was sent because of it."
        words = payload.get("text")
        if decision == "yes" and isinstance(words, str) and words.strip() and words.strip() != json.loads(row["item"])["text"].strip():
            if self._role(by) != "owner" or row["kind"] not in OWN_WORDS or not is_this:
                return f"The yes to {what} came with other words. Only the owner can change them, and only in a message that still waits. It still waits."
            self._store.run("UPDATE actions SET owner_text = ? WHERE id = ?", words.strip(), action["id"])
        self._store.run(
            "UPDATE approvals SET state = ?, by = ?, role = ?, while_away = ?, decided_at = ?, event = ? WHERE id = ?",
            decision, by, self._role(by), away, stamp(self._office.clock.now()), event, row["id"],
        )
        self._withdraw(row["id"])
        if decision == "yes":
            action = action or self._store.one("SELECT * FROM actions WHERE approval = ? AND state = 'refused' ORDER BY id DESC LIMIT 1", row["id"])
            if action and action["state"] in ("saved", "waiting", "refused"):
                self._store.run("UPDATE actions SET state = 'approved', tries = 0, next_try = NULL WHERE id = ?", action["id"])
        elif is_this and action["state"] in ("saved", "waiting", "approved"):
            self._store.run("UPDATE actions SET state = 'refused', reason = ? WHERE id = ?", f"{self._name(by)} said no", action["id"])
        elif is_this and row["state"] != "no":
            return f"The no to {what} came after the yes was used. What has gone out stays as it is."
        return None
