"""The finished text of every kind of action, what it is in plain words, and what the service or the owner gets with it."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from gatehouse.core import text, weekdays, words
from gatehouse.core.office import Office
from gatehouse.core.proposals import Aim, kind_of, slot_time
from gatehouse.core.text import Finished, money
from gatehouse.registry import rule_text

_MAILS = ("mail", "reply", "owed")  # what a prospect reads


def currency(office: Office, aim: Aim) -> str:
    return (office.live.get("product", aim.product) or office.live.owner)["currency"]


def finish(office: Office, proposal: dict, aim: Aim, *, by_code: bool, approved: Callable[[str], dict | None]) -> Finished:
    """The text as it would leave now. `problems` says why it has to go back to the agent."""
    live, contacts, kind = office.live, office.contacts, proposal["kind"]
    role = ((contacts.get("person", aim.person) or {}).get("fields") or {}).get("role")
    person, team = {"name": office.name(aim.person), "role": str(role or "")}, {"name": contacts.name("team", aim.team)}
    values = {"person": person, "team": team, "claims": proposal.get("claims", ()), "approved": approved}
    match kind:
        case "ask" | "approval_request" | "report" | "new_version" if by_code:
            return Finished(proposal["text"])
        case "record":
            return Finished(_lines(proposal["slots"]))
        case "mail":
            done = text.mail(live, live.get("template", proposal["template"]), slots=proposal["slots"], **values)
        case "pilot":
            start = f"\n\nStart: {proposal['start']}" if "start" in proposal else ""  # in the text, so that a yes of the owner covers it
            done = text.order(live, proposal["text"] + start, key=aim.key, product=aim.product, price=live.get("product", aim.product)["capacity"]["price"], **values)
        case "call":
            done = Finished(describe(office, proposal, aim))
        case "discount_request":  # the reason is for the owner, who has to read what they asked for
            done = Finished(f"{describe(office, proposal, aim, proposal['amount_cents'])}\n\nReason: {proposal['reason']}", cents=proposal["amount_cents"])
        case "pipeline":
            done = text.reply(live, _lines(proposal["slots"]), product=aim.product, internal=True, **values)
        case "ask":
            done = text.reply(live, proposal["text"], internal=True, **values)
        case "reply" | "owed":
            done = text.reply(live, proposal["text"], product=aim.product, **values)
        case _:
            done = text.reply(live, _lines({name: value for name, value in proposal.items() if name != "kind"}), **values)
    for promise in proposal.get("promises", ()):
        done.problems += [f"'{typed}' is typed by you in a promise. Leave the amount out" for typed in words.typed_money(promise["text"], outside=True)]
    if kind in _MAILS:
        done.problems += weekdays.wrong(done.text, office.clock.now())
    return done


def _lines(values: dict[str, Any]) -> str:
    return "\n".join(f"{name}: {value}" for name, value in sorted(values.items()))


def describe(office: Office, proposal: dict, aim: Aim, cents: int = 0) -> str:
    """The action in a few plain words."""
    person, team = office.name(aim.person), office.contacts.name("team", aim.team)
    who, amount = f"{person} ({team})" if person and team else person or team, money(cents, currency(office, aim))
    match proposal["kind"]:
        case "mail":
            return f"Mail {proposal['step']} to {who}"
        case "reply":
            return f"Reply to {who}"
        case "owed":
            return f"Message that we owe {who} ({proposal['answers'].partition(':')[0]})"
        case "call":
            return f"Call with {who} on {slot_time(proposal['slot']):%Y-%m-%d %H:%M} UTC"
        case "pilot":
            return f"Pilot order {proposal['number']} for {team}, {amount}"
        case "discount_request":
            return f"Discount of {amount} for {team}"
        case "pipeline":
            return f"Pipeline record of {team}"
        case "ask":
            return f"Question to {who}"
        case "approval_request":
            return f"Request {proposal['approval']} to the owner"
        case "report":
            return f"Report to {who} ({proposal['about']})"
        case "new_version":
            return f"Version {proposal['number']} of the agent '{proposal['about']}'"
        case "record":
            return f"Record '{proposal['what']}'" + (f" of {who}" if who else "")
        case kind:
            return f"'{kind}'" + (f" for {who}" if who else "")


def after(kind: str) -> tuple[str, str]:
    """What happens on a yes and on a no."""
    if kind == "discount_request":
        return "We may promise exactly this amount to this team.", "No discount is promised."
    if kind == "new_version":
        return "The agent works with it from then on.", "Nothing changes, and your reason stands in the next proposal."
    if kind_of({"kind": kind}).door is None:
        return "It is noted. No service takes this kind of action, so nothing is sent.", "It is closed."
    return "It goes out once, exactly as it stands here.", "Nothing is sent, and this text is not proposed again."


def told(kind: str, what: str) -> str:
    """The line in the owner notes."""
    if kind == "discount_request":
        return f"{what}: approved. We may promise it to this team now."
    if kind == "new_version":
        return f"{what}: approved. It counts from now on."
    return f"{what}: noted. No service takes this kind of action." if kind_of({"kind": kind}).door is None else f"{what}: gone out."


def evidence(live, claims: list[str]) -> list[dict]:
    found = [claim for product in live.all("product").values() for claim in product["claims"] if claim["id"] in claims]
    return [{"claim": c["id"], "text": c["text"], "files": c["evidence"], "commit": c["commit"], "date": c["date"]} for c in found]


def request(live, id: str, item: dict) -> str:
    """What the owner reads in the approval queue. The text that waits is quoted, so that nothing in it can pass for a line of ours."""
    why = f"Rule {item['rule']}: {rule_text(live, item['rule'])} ({item['reason']})" if item["rule"] else item["reason"]
    files = [f"Evidence for {e['claim']}: {', '.join(e['files'])} at commit {e['commit'][:7]}" for e in item["evidence"]]
    quoted = [f"> {line}" for line in item["text"].splitlines()]
    return "\n".join([f"Please decide: {item['action']}", f"Why it waits: {why}", "", *quoted, "", *files, f"On yes: {item['on_yes']}", f"On no: {item['on_no']}", f"Request: {id}"])


def for_the_service(office: Office, proposal: dict, aim: Aim, cents: int, item: dict | None) -> dict[str, Any]:
    """The same content field by field."""
    data = {"kind": proposal["kind"], "person": aim.person, "team": aim.team}
    match proposal["kind"]:
        case "call":
            data["slot"] = f"{slot_time(proposal['slot']):%Y-%m-%dT%H:%MZ}"
        case "pilot":
            price = office.live.get("price", office.live.get("product", aim.product)["capacity"]["price"])
            data |= {"product": aim.product, "number": proposal["number"], "cents": cents, "currency": currency(office, aim), "changes": price["changes"]}
            data |= {"start": proposal["start"]} if "start" in proposal else {}
        case "pipeline":
            data["fields"] = proposal["slots"]
        case "record":
            data |= {"what": proposal["what"], "about": proposal["about"], "fields": proposal["slots"]}
        case "approval_request":
            data |= {"approval": proposal["approval"], "item": item}
    return data
