"""What an agent may propose, and the fixed key of every action.

Code works out who an action is for and what its key is. An agent can never set the author, the source or an approval:
a field that its kind does not have is refused.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Any

from jsonschema import Draft202012Validator

from gatehouse.core.clock import parse
from gatehouse.core.contacts import Contacts
from gatehouse.core.office import Office
from gatehouse.core.store import Store, hash_of


@dataclass(frozen=True)
class Origin:
    """Who wrote a proposal, and from what. Code sets it, an agent never does."""

    agent: str | None = None  # id of an agent record; None means that code made it
    trigger: str = ""  # the event or job behind it
    context: tuple[dict, ...] = ()  # what entered the context: source and size
    model: str | None = None
    tokens: int | None = None
    cost_cents: float | None = None


CODE = Origin()


@dataclass(frozen=True)
class Result:
    status: str  # done, waiting, refused, rewrite, replaced, stopped, later or unknown
    key: str = ""
    rule: int | None = None
    reason: str = ""
    approval: str | None = None  # id of the approval item, while it waits


FIRST_CAMPAIGN = "1"


class Unfit(ValueError):
    """The proposal has a wrong field or points to something that does not exist."""


_ID = {"type": "string", "pattern": r"^[^\s\x00-\x1f]([^\x00-\x1f]*[^\s\x00-\x1f])?$", "maxLength": 200}
_TEXT = {"type": "string", "pattern": r"\S", "maxLength": 5000}
_NUMBER = {"type": "integer", "minimum": 1}
_FIELDS: dict[str, dict] = {
    "person": _ID, "team": _ID, "template": _ID, "event": _ID, "answers": _ID, "follows": _ID, "approval": _ID, "about": _ID, "what": _ID,
    "text": _TEXT, "reason": _TEXT, "quote": {**_TEXT, "maxLength": 500}, "slot": _ID, "start": _ID,
    "slots": {"type": "object", "additionalProperties": {"type": "string"}},
    "claims": {"type": "array", "items": _ID},
    "promises": {
        "type": "array",
        "items": {
            "type": "object", "additionalProperties": False, "required": ["text"],
            "properties": {"text": _TEXT, "due": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}"}},
        },
    },
    "step": _NUMBER, "number": _NUMBER, "amount_cents": _NUMBER,
}


@dataclass(frozen=True)
class Kind:
    tier: str  # when every check passes
    door: str | None
    needs: tuple[str, ...]
    may_have: tuple[str, ...] = ()
    contact: bool = False  # writes to a prospect
    by_code_only: bool = False
    check: Draft202012Validator = field(init=False, compare=False)

    def __post_init__(self) -> None:
        names = (*self.needs, *self.may_have)
        schema = {"type": "object", "required": list(self.needs), "properties": {"kind": {}} | {name: _FIELDS[name] for name in names}, "additionalProperties": False}
        object.__setattr__(self, "check", Draft202012Validator(schema))


KINDS = {
    "mail": Kind("act_and_tell", "mail", ("person", "step", "template", "slots"), ("claims", "promises"), contact=True),
    "reply": Kind("act_and_tell", "mail", ("event", "text"), ("claims", "promises"), contact=True),
    "owed": Kind("act_and_tell", "mail", ("answers", "text"), ("claims",), contact=True),
    "call": Kind("act_and_tell", "calendar", ("person", "slot"), ("promises",), contact=True),
    "pilot": Kind("wait", "orders", ("team", "number", "text"), ("claims", "start", "quote")),  # quote: the customer's own yes
    "discount_request": Kind("wait", None, ("team", "number", "amount_cents", "reason")),
    "pipeline": Kind("act", "pipeline", ("team", "follows", "slots"), ("person",)),
    "ask": Kind("act", "mail", ("person", "text")),
    "approval_request": Kind("act", "approvals", ("approval", "text"), by_code_only=True),
    "new_version": Kind("wait", None, ("about", "number", "text"), by_code_only=True),  # of an agent record. A yes changes it, and nothing is sent
    "report": Kind("act", "mail", ("about", "text"), by_code_only=True),
    "record": Kind("act", "pipeline", ("what", "about", "slots"), ("person", "team"), by_code_only=True),  # what a service has to know: an opt-out, a new policy
}
OTHER = Kind("wait", None, (), tuple(_FIELDS))  # a kind that is not in the table waits, and no door takes it


def kind_of(proposal: dict) -> Kind:
    return KINDS.get(proposal["kind"], OTHER)


def check_fields(proposal: Any, *, by_code: bool) -> None:
    """Refuse a proposal with a field that its kind does not have, or with a wrong value."""
    if not isinstance(proposal, dict) or not isinstance(proposal.get("kind"), str) or not proposal["kind"]:
        raise Unfit("a proposal needs a kind")
    kind = kind_of(proposal)
    if kind.by_code_only and not by_code:
        raise Unfit(f"'{proposal['kind']}' is made by code only")
    for name in proposal:
        if name != "kind" and name not in kind.needs and name not in kind.may_have:
            raise Unfit(f"'{name}' is not a field of '{proposal['kind']}'")
    for error in kind.check.iter_errors(proposal):
        raise Unfit(f"{error.json_path.removeprefix('$').removeprefix('.') or proposal['kind']}: {error.message}")


@dataclass(frozen=True)
class Aim:
    """Who an action is for, and its key. Worked out from the store, never taken from an agent."""

    key: str
    recipient: str
    person: str | None = None
    team: str | None = None
    campaign: str | None = None
    product: str | None = None


def aim_at(proposal: dict, office: Office) -> Aim:
    store, live, contacts = office.store, office.live, office.contacts
    match proposal["kind"]:
        case "mail":
            person = _known(contacts, "person", proposal["person"])
            template = live.get("template", proposal["template"])
            if template is None or template["kind"] != "mail":
                raise Unfit(f"there is no mail template '{proposal['template']}'. A new template needs the owner")
            if template["step"] != proposal["step"]:
                raise Unfit(f"template '{template['id']}' is for step {template['step']}")
            campaign = store.get("campaign", FIRST_CAMPAIGN)
            keys = [f"mail:{_part(template['product'])}-{_part(campaign)}:{_part(id)}:{proposal['step']}" for id in contacts.same_person(person["id"])]
            used = (key for key in keys if store.one("SELECT 1 FROM actions WHERE key = ? AND state NOT IN ('refused', 'replaced')", key))
            return Aim(next(used, keys[0]), person["id"], person["id"], person["team"], campaign, template["product"])
        case "reply":
            event = store.one("SELECT * FROM events WHERE id = ? AND kind = 'mail.received' AND person IS NOT NULL", proposal["event"])
            if event is None:
                raise Unfit(f"there is no mail from a person with the event id '{proposal['event']}'")
            key = f"reply:{_part(_told_by(event))}"
            if event["person"] in live.own_people:
                return Aim(key, event["person"], event["person"])
            person = _known(contacts, "person", event["person"])
            return Aim(key, person["id"], person["id"], person["team"], product=product_of(store, live, person["team"]))
        case "owed":
            person = owed_to(store, proposal["answers"])
            if person is None:
                raise Unfit(f"we owe nobody a message about '{proposal['answers']}'")
            person = _known(contacts, "person", person)
            return Aim(f"owed:{_part(proposal['answers'])}", person["id"], person["id"], person["team"], product=product_of(store, live, person["team"]))
        case "call":
            person = _known(contacts, "person", proposal["person"])
            return Aim(f"call:{_part(person['team'] or person['id'])}:{slot_time(proposal['slot']):%Y-%m-%dT%H:%MZ}", person["id"], person["id"], person["team"])
        case "pilot":
            team = _known(contacts, "team", proposal["team"])["id"]
            product = product_of(store, live, team, sells_orders=True)
            if product is None:
                raise Unfit("it is not clear which product this order is for")
            return Aim(_numbered(store, "pilot", team, proposal["number"]), team, team=team, product=product)
        case "discount_request":
            team = _known(contacts, "team", proposal["team"])["id"]
            return Aim(_numbered(store, "discount", team, proposal["number"]), team, team=team, product=product_of(store, live, team))
        case "pipeline":
            team = _known(contacts, "team", proposal["team"])["id"]
            event = store.one("SELECT * FROM events WHERE id = ?", proposal["follows"])
            if event is None and store.one("SELECT 1 FROM actions WHERE key = ? UNION SELECT 1 FROM jobs WHERE id = ?", proposal["follows"], proposal["follows"]) is None:
                raise Unfit(f"there is no event, action or job '{proposal['follows']}' that this record could follow")
            key = f"pipeline:{_part(team)}:{_part(_told_by(event)) if event else proposal['follows']}"
            if "person" not in proposal:
                return Aim(key, team, team=team)
            person = _known(contacts, "person", proposal["person"])
            if person["team"] != team:
                raise Unfit(f"'{person['id']}' is not in the team '{team}'")
            return Aim(f"{key}:{_part(person['id'])}:{_part(proposal['slots'].get('stage', ''))}", team, person["id"], team)
        case "ask":
            if proposal["person"] not in live.own_people:
                raise Unfit(f"'{proposal['person']}' is not the owner or one of the owner's own people")
            return Aim(f"ask:{_part(proposal['person'])}:{hash_of(proposal['text'])[:12]}", proposal["person"], proposal["person"])
        case "report":
            return Aim(f"report:{_part(proposal['about'])}", live.owner["owner"]["id"], live.owner["owner"]["id"])
        case "new_version":
            return Aim(f"new_version:{_part(proposal['about'])}:{proposal['number']}", "")
        case "record":
            person, team = (_known(contacts, what, proposal[what])["id"] if what in proposal else None for what in ("person", "team"))
            return Aim(f"record:{_part(proposal['what'])}:{_part(proposal['about'])}", person or team or "", person, team)
        case "approval_request":
            approval = store.one("SELECT action_key, fingerprint, team FROM approvals WHERE id = ?", proposal["approval"])
            return Aim(f"approval:{approval['action_key']}:{approval['fingerprint'][:16]}", live.owner["owner"]["id"], team=approval["team"])
        case kind:
            for what in ("person", "team"):
                if what in proposal:
                    _known(contacts, what, proposal[what])
            return Aim(f"{_part(kind)}:{hash_of(proposal)[:16]}", "", proposal.get("person"), proposal.get("team"))


def due_together(store: Store, promise: str) -> list[sqlite3.Row]:
    """The promise `<n>:<action key>`, and every open one to the same person that is due no later. One message keeps them all."""
    n, _, key = promise.partition(":")
    day = "coalesce(substr({0}due, 1, 10), date(substr({0}made_at, 1, 10), '+1 day'))"
    return store.every(
        f"SELECT other.* FROM commitments one JOIN commitments other ON other.rowid = one.rowid OR other.person = one.person AND other.kept_at IS NULL AND {day.format('other.')} <= {day.format('one.')} "
        "WHERE one.action_key = ? AND one.n = ? ORDER BY other.made_at, other.n", key, n,
    )


def owed_to(store: Store, answers: str) -> str | None:
    """Who waits for a message: `promise:<n>:<action key>`, `decision:<approval id>` or `delivery:<event id>`."""
    what, _, id = answers.partition(":")
    if what == "promise":
        n, _, key = id.partition(":")
        made = store.one("SELECT person FROM commitments WHERE action_key = ? AND n = ?", key, n)
        return made["person"] if made else None
    if what == "decision":
        about = store.one("SELECT actions.* FROM approvals JOIN actions ON actions.key = approvals.action_key WHERE approvals.id = ? ORDER BY actions.id DESC LIMIT 1", id)
    elif what == "delivery":
        about = store.one(
            "SELECT actions.* FROM events JOIN actions ON actions.kind = 'pilot' AND actions.team = json_extract(events.payload, '$.team') "
            "AND json_extract(actions.proposal, '$.number') = json_extract(events.payload, '$.number') WHERE events.id = ? AND events.kind = 'delivery.updated' ORDER BY actions.id DESC LIMIT 1", id,
        )
    else:
        about = None
    return behind(store, about) if about else None


def behind(store: Store, action: sqlite3.Row) -> str | None:
    """The person of an action or, for one that belongs to a team, who asked for it, else who of the team wrote last."""
    if action["person"]:
        return action["person"]
    asked = store.one("SELECT person FROM events WHERE id = json_extract(?, '$.trigger') AND team = ?", action["origin"], action["team"])
    last = asked or store.one("SELECT person FROM events WHERE kind = 'mail.received' AND team = ? ORDER BY n DESC LIMIT 1", action["team"])
    return last["person"] if last else None


def for_the_rules(proposal: dict, aim: Aim, live) -> dict:
    """A reply to the owner or to one of the owner's own people stays in the house. The rules treat it like a question to them."""
    return {**proposal, "kind": "ask"} if proposal["kind"] == "reply" and aim.person in live.own_people else proposal


def slot_time(slot: str):
    try:
        return parse(slot)
    except ValueError:
        raise Unfit(f"'{slot}' is not a time like 2026-12-30T14:00Z") from None


def product_of(store: Store, live, team: str | None, *, sells_orders: bool = False) -> str | None:
    """The product that this team hears about: that of our last mail, else the one noted as what they need, else the only one there is.

    None if it is not clear. Then the owner has to say it. An order is never for another product than the one that they heard about.
    """
    products = {id: p for id, p in live.all("product").items() if p["status"] == "live"}
    last = store.one("SELECT product FROM actions WHERE kind = 'mail' AND state = 'done' AND team = ? ORDER BY id DESC LIMIT 1", team)
    noted = store.one("SELECT value AS product FROM memory WHERE scope = 'prospect' AND subject = ? AND key = 'product' AND replaced_by IS NULL AND forgotten_at IS NULL", team)
    if known := next((row["product"] for row in (last, noted) if row and row["product"] in products), None):
        return known if products[known].get("capacity") or not sells_orders else None
    left = [id for id, p in products.items() if p.get("capacity") or not sells_orders]
    return left[0] if len(left) == 1 else None


def _known(contacts: Contacts, kind: str, id: str) -> dict:
    found = contacts.get(kind, id)
    if found is None:
        raise Unfit(f"there is no {kind} '{id}'")
    return found


def _told_by(event: sqlite3.Row) -> str:
    """The id that stays the same when something is told twice. A mail keeps its own id, also when a copy of it looks different."""
    own = event["inner_id"] if event["kind"] == "mail.received" else None
    return own or event["same_as"] or event["id"]


def _numbered(store: Store, name: str, team: str, number: int) -> str:
    """Orders of a team are counted by us: an agent that miscounts cannot order the same thing twice."""
    prefix = f"{name}:{_part(team)}:"
    rows = store.every("SELECT key FROM actions WHERE substr(key, 1, ?) = ? AND state NOT IN ('refused', 'replaced')", len(prefix), prefix)
    used = {int(row["key"].removeprefix(prefix)) for row in rows}
    free = next(n for n in range(1, len(used) + 2) if n not in used)
    if number != free and number not in used:
        raise Unfit(f"the next {name} of team '{team}' has the number {free}")
    return f"{prefix}{number}"


def _part(id: str) -> str:
    """An id as one part of a key: a colon in it cannot make two different keys look the same."""
    return id.replace("%", "%25").replace(":", "%3A")
