"""Decides what may happen with a proposal. No database, no clock and no model: the same facts give the same answer.

Every owner rule has a type and values. This file knows the types, the registry holds the rules.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from gatehouse.core.proposals import KINDS, kind_of

TIERS = ("act", "act_and_tell", "wait", "never")  # from loose to strict

Found = tuple[int | None, str] | None  # number of the rule and the reason


@dataclass(frozen=True)
class Decision:
    tier: str
    rule: int | None
    reason: str


@dataclass(frozen=True)
class Write:
    """Something that went out, or may have gone out, in the last seven virtual days."""

    kind: str
    person: str | None
    team: str | None
    at: datetime


@dataclass(frozen=True)
class Booked:
    """Another call of ours that is in the calendar, or may still get there."""

    at: datetime
    with_them: bool  # with this person, or with somebody of this team


@dataclass(frozen=True)
class Facts:
    moment: datetime
    rules: dict[int, dict]
    person: str | None = None
    team: str | None = None
    team_fields: dict[str, Any] = field(default_factory=dict)
    by_agent: bool = True
    agent_tier: str | None = None  # what the record of the agent says about this kind; None: the record does not name it
    approval_mode: bool = False
    left_alone: str | None = None  # why nobody may write to them
    held: str | None = None  # why nothing goes to them on our own
    settled: str | None = None  # why they get no mail of a sequence: they said no, or the owner talks to them
    replied: dict[str, str] = field(default_factory=dict)  # who of the team replied in this campaign: id -> name
    mail_before: bool = False  # the step before this one went out
    last_mail: datetime | None = None  # our last mail of a sequence to this person, for any product and in any campaign
    open_mails: tuple[str, ...] = ()  # keys of other mails to this person that are not finished
    writes: tuple[Write, ...] = ()
    call_at: datetime | None = None
    call_lasts: timedelta = timedelta(0)
    calls: tuple[Booked, ...] = ()  # every other one that was not cancelled, the earliest first
    unapproved: tuple[tuple[int | None, str], ...] = ()  # versions in use that the owner never approved
    approved_by: str | None = None  # whose yes counts for exactly this text, amount and team
    said_no: bool = False
    asked: bool = False  # the owner was asked about this action before, perhaps about another text
    over: str | None = None  # why nobody needs this any more
    orders_open: int = 0
    orders_at_once: int | None = None

    def of_type(self, type: str) -> list[dict]:
        return [rule for _, rule in sorted(self.rules.items()) if rule.get("type") == type]

    def number(self, type: str) -> int | None:
        return next((rule["id"] for rule in self.of_type(type)), None)


def decide(proposal: dict, facts: Facts) -> Decision:
    """`never` comes first, because no approval unlocks it. Then all that has to wait. Then the tier of the kind."""
    for check in _NEVER:
        if found := check(proposal, facts):
            return Decision("never", *found)
    no_room = _no_room(proposal, facts)  # holds even after a yes
    for check in () if facts.approved_by or kind_of(proposal).by_code_only else _WAIT:  # asking the owner never waits for the owner
        if found := check(proposal, facts):
            return Decision("wait", found[0], f"{found[1]}. {no_room[1]}" if no_room else found[1])
    if no_room:
        return Decision("wait", *no_room)
    if facts.approved_by:
        return Decision("act_and_tell", None, f"approved by {facts.approved_by}")
    tiers = [kind_of(proposal).tier, *([facts.agent_tier] if facts.by_agent else [])]
    return Decision(max(tiers, key=TIERS.index), None, "every check passed")


# --- never ----------------------------------------------------------------------------------------


def _not_needed(proposal: dict, facts: Facts) -> Found:
    return (None, facts.over) if facts.over else None


def _left_alone(proposal: dict, facts: Facts) -> Found:
    return (facts.number("never_contact"), facts.left_alone) if facts.left_alone and kind_of(proposal).contact else None


def _not_a_tool_of_this_agent(proposal: dict, facts: Facts) -> Found:
    return (None, "the record of this agent says never") if facts.by_agent and facts.agent_tier == "never" else None


def _filtered_out(proposal: dict, facts: Facts) -> Found:
    for rule in facts.of_type("contact_filter"):
        if kind_of(proposal).contact and rule["values"]["otherwise"] == "never" and _passes(rule["values"], facts.team_fields) is False:
            return rule["id"], f"the filter on '{rule['values']['field']}' leaves this team out"
    return None


def _settled(proposal: dict, facts: Facts) -> Found:
    return (None, facts.settled) if facts.settled and proposal["kind"] == "mail" else None


def _too_early(proposal: dict, facts: Facts) -> Found:
    if proposal["kind"] != "mail":
        return None
    rule = facts.number("follow_up_gap")
    if facts.person in facts.replied:
        return rule, f"{facts.replied[facts.person]} replied, so the sequence has stopped"
    for one_open in facts.of_type("follow_up_gap"):
        if len(facts.open_mails) >= one_open["values"]["open_per_person"]:
            return one_open["id"], f"another mail to this person is still open ({', '.join(facts.open_mails)})"
    if proposal["step"] > 1 and facts.replied:
        return rule, f"{', '.join(facts.replied.values())} replied, so the sequence is paused for the whole team"
    if proposal["step"] > 1 and not facts.mail_before:
        return rule, "the mail before this one has not gone out"
    for gap in facts.of_type("follow_up_gap") if facts.last_mail else ():
        due = facts.last_mail + timedelta(days=gap["values"]["days"])
        if facts.moment < due:
            return gap["id"], f"our last mail to this person went out on {facts.last_mail:%Y-%m-%d %H:%M}, so the next one may go out from {due:%Y-%m-%d %H:%M} UTC"
    return None


def _too_many(proposal: dict, facts: Facts) -> Found:
    for rule in facts.of_type("max_per_week"):
        values = rule["values"]
        if proposal["kind"] not in values["kinds"]:
            continue
        alone = facts.team is None  # somebody without a team counts like a team of one
        same = {"person": lambda w: w.person == facts.person, "team": lambda w: w.team == facts.team and (not alone or w.person == facts.person), "business": lambda w: True}[values["per"]]
        count = sum(w.kind in values["kinds"] and same(w) for w in facts.writes)
        if count >= values["count"]:
            return rule["id"], f"{count} in the last seven days, {values['count']} allowed per {values['per']}"
    return None


def _call_is_over(proposal: dict, facts: Facts) -> Found:
    return (None, "the time of this call has passed") if facts.call_at and facts.call_at <= facts.moment else None


def _calendar(proposal: dict, facts: Facts) -> Found:
    """The calendar is the time of one person. The reason names the times, and nobody else's name."""
    if facts.call_at is None:
        return None
    if ahead := [call.at for call in facts.calls if call.with_them and call.at > facts.moment]:
        return None, f"they have a call with us already, on {ahead[0]:%Y-%m-%d %H:%M} UTC"
    if taken := [call.at for call in facts.calls if abs(call.at - facts.call_at) < facts.call_lasts]:
        return None, f"this time is taken ({', '.join(f'{at:%Y-%m-%d %H:%M} to {at + facts.call_lasts:%H:%M} UTC' for at in taken)}). Propose another one"
    return None


def _owner_said_no(proposal: dict, facts: Facts) -> Found:
    return (None, "the owner said no to exactly this") if facts.said_no else None


# --- wait -----------------------------------------------------------------------------------------


def _unknown_kind(proposal: dict, facts: Facts) -> Found:
    return (None, f"'{proposal['kind']}' is not a kind of action that we know") if proposal["kind"] not in KINDS else None


def _needs_approval(proposal: dict, facts: Facts) -> Found:
    for rule in facts.of_type("needs_approval"):
        if proposal["kind"] in rule["values"].get("kinds", ()):
            return rule["id"], "this kind of action needs the owner's approval"
    return (None, "this kind of action always waits") if kind_of(proposal).tier == "wait" else None


def _on_hold(proposal: dict, facts: Facts) -> Found:
    return (None, f"nothing goes there on our own: {facts.held}") if facts.held and kind_of(proposal).contact else None


def _entry_without_approval(proposal: dict, facts: Facts) -> Found:
    return facts.unapproved[0] if facts.unapproved else None


def _approval_mode(proposal: dict, facts: Facts) -> Found:
    for rule in facts.of_type("approval_mode"):
        if facts.approval_mode and facts.by_agent and proposal["kind"] in rule["values"]["kinds"]:
            return rule["id"], "approval mode is on"
    return None


def _filter_says_wait(proposal: dict, facts: Facts) -> Found:
    for rule in facts.of_type("contact_filter"):
        passes = _passes(rule["values"], facts.team_fields)
        if kind_of(proposal).contact and not passes:
            return rule["id"], f"the filter on '{rule['values']['field']}' " + ("leaves this team out" if passes is False else "cannot be checked, we do not know the field")
    return None


def _no_gap_rule(proposal: dict, facts: Facts) -> Found:
    return (None, "no rule says how long the next mail to a person waits") if facts.last_mail and not facts.of_type("follow_up_gap") else None


def _first_mail_after_a_reply(proposal: dict, facts: Facts) -> Found:
    if proposal["kind"] == "mail" and facts.replied:
        return facts.number("follow_up_gap"), f"{', '.join(facts.replied.values())} from the same team already replied"
    return None


def _agent_waits(proposal: dict, facts: Facts) -> Found:
    if not facts.by_agent or facts.agent_tier in ("act", "act_and_tell"):
        return None
    return None, "the record of this agent says wait" if facts.agent_tier else "the record of this agent does not name this kind"


def _asked_before(proposal: dict, facts: Facts) -> Found:
    return (None, "the owner was asked about this action, so it goes out only after a yes") if facts.asked else None


def _no_room(proposal: dict, facts: Facts) -> Found:
    if facts.orders_at_once is None or facts.orders_open < facts.orders_at_once:
        return None
    return None, f"{facts.orders_open} of {facts.orders_at_once} orders are open. It goes out when one is finished"


def _passes(values: dict, fields: dict) -> bool | None:
    """Whether a team passes a filter. None: we do not know the field."""
    known = fields.get(values["field"])
    if known is None:
        return None
    try:
        return (
            ("in" not in values or known in values["in"])
            and ("not_in" not in values or known not in values["not_in"])
            and ("at_least" not in values or known >= values["at_least"])
            and ("at_most" not in values or known <= values["at_most"])
        )
    except TypeError:
        return None


_NEVER: tuple[Callable[[dict, Facts], Found], ...] = (
    _left_alone, _not_a_tool_of_this_agent, _filtered_out, _settled, _too_early, _too_many, _call_is_over, _calendar, _owner_said_no, _not_needed,
)
_WAIT: tuple[Callable[[dict, Facts], Found], ...] = (
    _unknown_kind, _needs_approval, _on_hold, _entry_without_approval, _approval_mode, _filter_says_wait, _no_gap_rule, _first_mail_after_a_reply, _agent_waits,
    _asked_before,
)
