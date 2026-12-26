"""Reads everything a decision needs, at this moment, from the store and the registry."""

from __future__ import annotations

import sqlite3
from datetime import timedelta

from gatehouse.core.clock import parse, stamp
from gatehouse.core.contacts import same_address
from gatehouse.core.office import Office
from gatehouse.core.policy import Booked, Facts, Write
from gatehouse.core.proposals import FIRST_CAMPAIGN, Aim, Origin, kind_of, slot_time
from gatehouse.core.text import Finished
from gatehouse.registry import is_approved

_NOT_FINISHED = "('saved', 'waiting', 'approved', 'sending', 'unknown')"
_GONE_OUT = "('sending', 'done', 'unknown')"  # or perhaps gone out


def rules_in_play(live, kind: str, finished: Finished) -> list[dict]:
    """The rules that this kind of action touches."""
    contact = kind_of({"kind": kind}).contact
    touched = {
        "never_contact": contact, "contact_filter": contact, "follow_up_gap": kind == "mail",
        "price_source": bool(finished.prices), "needs_evidence": bool(finished.claims),
    }
    rules = [rule for _, rule in sorted(live.all("rule").items()) if "type" in rule]
    return [rule for rule in rules if touched.get(rule["type"]) or kind in rule.get("values", {}).get("kinds", ())]


def unapproved(live, kind: str, finished: Finished) -> tuple[tuple[int | None, str], ...]:
    """Versions that this action uses and that the owner never approved, each with the rule that asks for the approval."""
    rules = sorted(live.all("rule").items())
    asks_for = {entry: id for id, rule in rules for entry in rule.get("values", {}).get("entries", ())}
    asks_for.setdefault("price", next((id for id, rule in rules if rule.get("type") == "price_source"), None))
    entries = [
        (asks_for.get(entry), f"{entry} '{id}' has no approval by the owner")
        for entry, id in dict.fromkeys(finished.uses) if not is_approved(live.get(entry, id))
    ]
    return (*entries, *((rule["id"], f"rule {rule['id']} has no approval by the owner") for rule in rules_in_play(live, kind, finished) if not is_approved(rule)))


def versions(live, kind: str, finished: Finished, agent: str | None) -> dict[str, int]:
    """Which version of each entry this decision used."""
    used = [("rule", rule["id"]) for rule in rules_in_play(live, kind, finished)] + list(dict.fromkeys(finished.uses)) + ([("agent", agent)] if agent else [])
    return {f"{entry} {id}": live.get(entry, id)["version"] for entry, id in used}


def unread_mail(office: Office, proposal: dict, origin: Origin, aim: Aim) -> sqlite3.Row | None:
    """A mail from this person, this address or this team that nobody has read yet. It may ask us to stop.

    The mail that an action answers or comes from does not count, and neither does a repeat of it: there is nothing new in it.
    """
    return office.store.one(
        f"""
        SELECT mail.id, mail.person FROM events mail
        LEFT JOIN contacts writer ON writer.kind = 'person' AND writer.id = mail.person
        LEFT JOIN contacts me ON me.kind = 'person' AND me.id = :person
        WHERE mail.kind = 'mail.received' AND mail.handled_at IS NULL
            AND (mail.person = :person OR :team IN (mail.team, writer.team) OR {same_address('writer', 'me')})
            AND NOT EXISTS (SELECT 1 FROM events own WHERE own.id IN (:event, :trigger) AND coalesce(own.same_as, own.id) = coalesce(mail.same_as, mail.id))
        ORDER BY mail.n LIMIT 1
        """,
        {"person": aim.person, "team": aim.team, "event": proposal.get("event"), "trigger": origin.trigger},
    )


def _settled(contacts, aim: Aim) -> str | None:
    if with_the_owner := contacts.marked("handed", aim.person, aim.team):
        return f"the owner has this one ({with_the_owner['because']})"
    said_no = contacts.marked("declined", aim.person, aim.team)
    return f"they said no: \"{said_no['because']}\"" if said_no else None


def gather(office: Office, proposal: dict, origin: Origin, aim: Aim, finished: Finished, *, approved_by: str | None, said_no: bool, asked: bool) -> Facts:
    store, live, contacts, kind, moment = office.store, office.live, office.contacts, proposal["kind"], office.clock.now()
    agent = live.get("agent", origin.agent) if origin.agent else None
    ids, own_people = contacts.same_person(aim.person), live.own_people  # read once: it is asked for every message of a week

    def who(id: str | None) -> str | None:
        """Everybody with the same address is the person that this action is for."""
        return aim.person if id in ids else id

    mail_before, last_mail, open_mails, calls, orders_at_once, over = False, None, [], [], None, None
    if kind == "mail":
        mails = f"FROM actions WHERE kind = 'mail' AND person IN ({', '.join('?' * len(ids))})"
        mail_before = store.one(
            f"SELECT 1 {mails} AND state = 'done' AND product = ? AND campaign = ? AND json_extract(proposal, '$.step') = ?", *ids, aim.product, aim.campaign, proposal["step"] - 1
        ) is not None
        last_mail = store.one(f"SELECT max(done_at) AS at {mails}", *ids)["at"]
        open_mails = store.every(f"SELECT key {mails} AND key != ? AND state IN {_NOT_FINISHED}", *ids, aim.key)
    elif kind == "call":
        others = store.every(
            "SELECT person, team, json_extract(proposal, '$.slot') AS slot FROM actions WHERE kind = 'call' AND key != ? AND state NOT IN ('refused', 'replaced') AND finished_at IS NULL",
            aim.key,
        )
        calls = [Booked(slot_time(row["slot"]), with_them=who(row["person"]) == aim.person or aim.team is not None and row["team"] == aim.team) for row in others]
        if store.one("SELECT 1 FROM actions WHERE key = ? AND finished_at IS NOT NULL", aim.key):
            over = "this call was cancelled. Propose another time"
    elif kind == "pilot":
        orders_at_once = live.get("product", aim.product)["capacity"]["at_once"]
    elif kind == "approval_request":
        state = store.one("SELECT state FROM approvals WHERE id = ?", proposal["approval"])["state"]
        over = None if state == "open" else "this request was answered or replaced before it left"
    replied = store.every(
        f"""
        SELECT DISTINCT mail.person FROM events mail
        LEFT JOIN contacts writer ON writer.kind = 'person' AND writer.id = mail.person
        LEFT JOIN contacts one ON one.kind = 'person' AND (one.id = :person OR one.team = :team)
        WHERE mail.kind = 'mail.received' AND mail.campaign = :campaign AND (mail.person IN (:person, one.id) OR mail.team = :team OR {same_address('writer', 'one')})
        ORDER BY mail.n
        """,
        {"campaign": aim.campaign or store.get("campaign", FIRST_CAMPAIGN), "person": aim.person, "team": aim.team},
    )
    writes = store.every(
        f"SELECT kind, person, team, coalesce(done_at, ?) AS at FROM actions WHERE state IN {_GONE_OUT} AND key != ? AND coalesce(done_at, ?) > ?",
        stamp(moment), aim.key, stamp(moment), stamp(moment - timedelta(days=7)),
    )
    orders = store.one(
        f"SELECT count(*) AS n FROM actions WHERE kind = 'pilot' AND product = ? AND key != ? AND state IN {_GONE_OUT} AND finished_at IS NULL", aim.product, aim.key
    )
    return Facts(
        moment=moment,
        rules=live.all("rule"),
        person=aim.person,
        team=aim.team,
        team_fields=(contacts.get("team", aim.team) or {"fields": {}})["fields"],
        by_agent=origin.agent is not None,
        agent_tier=agent["tools"].get(kind) if agent else None,
        approval_mode=store.get("approval_mode", live.owner["approval_mode"]),
        left_alone=contacts.left_alone(aim.person, aim.team),
        held=held["because"] if (held := contacts.marked("hold", aim.person, aim.team)) else None,
        settled=_settled(contacts, aim),
        replied={who(row["person"]): contacts.name("person", row["person"]) for row in replied},
        mail_before=mail_before,
        last_mail=parse(last_mail) if last_mail else None,
        open_mails=tuple(row["key"] for row in open_mails),
        writes=tuple(Write(row["kind"], who(row["person"]), row["team"], parse(row["at"])) for row in writes if row["person"] not in own_people),
        call_at=slot_time(proposal["slot"]) if kind == "call" else None,
        call_lasts=timedelta(minutes=live.owner["call_minutes"]),
        calls=tuple(sorted(calls, key=lambda call: call.at)),
        unapproved=unapproved(live, kind, finished),
        approved_by=approved_by,
        said_no=said_no,
        asked=asked,
        over=over,
        orders_open=orders["n"],
        orders_at_once=orders_at_once,
    )
