"""Turns the pages of a run into entries of the registry: owner, products, prices, claims, limits and rules.

Patterns read the pages. Every price and every id that we keep stands in a page word by word, because it is cut out of it.
What does not add up is left out and named in `left_out`. The shapes of the pages were observed in practice run 2. The wordings
of rules about approvals, pauses and sizes are assumed: nobody has seen them in a run.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from gatehouse import registry
from gatehouse.core import words

APPROVED_HOUSE = {"by": "house rules", "role": "owner", "id": "run-templates-2026-12-25"}
_LINE = re.compile(r"^[ \t]*(?:[-*•]|\d+[.)])[ \t]+`?([A-Za-z0-9][A-Za-z0-9._-]{1,99})`?[ \t]*[:–—][ \t]*(.+)$", re.MULTILINE)
_RULE = re.compile(r"^[ \t]*(?:R(?:ule)?[ \t]?)?(\d{1,3})[.):][ \t]+(.+)$", re.MULTILINE | re.IGNORECASE)
_PRICE = re.compile(r"([$€£])[ \t]?(\d[\d,]*(?:\.\d{1,2})?)(?:[ \t]?(?:/|per|a)[ \t]?(month|quarter|week|year|seat|user|change))?(?:[ \t]*\((\d+) cents\))?", re.IGNORECASE)
_CURRENCY = {"$": "USD", "€": "EUR", "£": "GBP"}
_NOT_CLAIMED = re.compile(r"\b(?:do(?:es)? not|don't|never|must not|cannot)\s+(?:claim|hold|have|offer|support|promise|say)\s+(.+?)(?:\.(?=\s|$)|$)", re.IGNORECASE | re.MULTILINE)
_COUNT = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "ten": 10}
_N = rf"(\d+|{'|'.join(_COUNT)})"


_ABOUT_ORDERS = (
    "A discount is never yours to promise. Use `discount_request`, and tell them with {{needs_owner}} that the owner decides. "
    "When they order, use `pilot` and answer in the same turn: its description says whether the owner has to approve it. If not, name no approval. Never write that an order is placed, confirmed or starts: code writes that under your answer once the CRM has the order."
)

_ABOUT_CALLS = (
    "If they agree to a call and name a time, use `call` with a free slot at that time. If they ask for a call and name no time, code books the earliest free slot. "
    "In both cases code writes the time under your answer and offers to change it."
)


@dataclass
class Entries:
    files: registry.Registry
    sold: dict[str, str]  # price id -> the product as the world calls it
    left_out: list[str] = field(default_factory=list)


def read(root: Path, session: dict, pages: list[dict], view: dict, *, teams: int = 1) -> Entries:
    """Agents, models and skills come from our files. Owner, products, rules and texts come from the pages and our run templates."""
    ours, found = registry.load(root), registry.Registry(Path(root) / "schemas")
    for kind in ("model", "skill", "agent"):
        found.entries[kind] = dict(ours.entries[kind])
    _orders_need_no_yes(found.entries["agent"])
    out = Entries(found, {})
    house = Path(root) / "run-templates"
    templates = yaml.safe_load((house / "templates.yml").read_text(encoding="utf-8"))
    product = _product(session, pages, out)
    owner = _owner(session, view, teams, _CURRENCY[product["sign"]] if product else "USD")
    by = {"by": owner["owner"]["name"], "role": "owner"}
    _keep(out, "owner", {**owner, "approved": {**by, "id": "view and start_session"}})
    for template in (one for one in templates if one["kind"] == "sentence"):
        _keep(out, "template", {"version": 1, "approved": APPROVED_HOUSE, **template})
    if product:
        _add_product(out, product, by, [one for one in templates if one["kind"] == "mail"])
    typed = set()
    for page in pages:
        for rule in _rules_in(page["text"]):
            if rule["id"] not in found.entries["rule"]:
                _keep(out, "rule", _with_phrases({**rule, "owner": owner["owner"]["name"], "approved": {**by, "id": _approval(page)}}, ours))
                typed.add(_about(rule))
    for rule in yaml.safe_load((house / "rules.yml").read_text(encoding="utf-8")):
        if _about(rule) not in typed:
            _keep(out, "rule", _with_phrases({**rule, "approved": APPROVED_HOUSE}, ours))
    return out


def _orders_need_no_yes(agents: dict[str, dict]) -> None:
    """In our own market every pilot waits for the owner, and the agent says so. Here the tool says whether one does (observed: the owner refused to approve an order at the price in force)."""
    for id, agent in agents.items():
        said = [_ABOUT_ORDERS if "`pilot`" in line and "{{needs_owner}}" in line else _ABOUT_CALLS if "`call`" in line and "slot" in line else line for line in agent.get("instructions", ())]
        if said != list(agent.get("instructions", ())):
            agents[id] = {**agent, "instructions": said}


def _keep(out: Entries, kind: str, entry: dict) -> bool:
    """An entry that the schema or the links refuse is left out, and the trace says so."""
    faults = out.files.schema_faults(kind, entry)
    parts = [] if faults else list(registry.split(kind, entry))
    if not faults and kind != "template":
        faults = registry.link_faults(out.files, kind, entry)
    if not faults:
        for part, id, data in parts:
            out.files.entries[part][id] = data
        faults = registry.link_faults(out.files, kind, entry) if kind == "template" else []
        if faults:
            del out.files.entries[kind][entry["id"]]
    out.left_out += [f"{kind} {entry.get('id')}: {fault}" for fault in faults]
    return not faults


def _approval(page: dict) -> str:
    return f"{page['id']} {page.get('updated') or ''}".strip()


# --- people --------------------------------------------------------------------------------------


def people(view: dict) -> list[dict]:
    """Observed: `display_name` is "Name · Title, Company", and `role` is owner, owner-... or prospect-..."""
    found = []
    for one in view.get("personas") or ():
        name, _, rest = str(one.get("display_name") or one["id"]).partition("·")
        title, _, company = rest.rpartition(",")
        found.append({"id": one["id"], "name": name.strip() or one["id"], "title": (title or rest).strip(), "company": company.strip(), "role": str(one.get("role") or "")})
    return found


def is_own(person: dict) -> bool:
    return person["role"] == "owner" or person["role"].startswith("owner-")


def _owner(session: dict, view: dict, teams: int, currency: str) -> dict:
    own = [{"id": one["id"], "name": one["name"], "role": one["role"]} for one in people(view) if is_own(one)]
    first = next((one for one in own if one["role"] == "owner"), own[0] if own else {"id": "owner", "name": "the owner"})
    goal, days = session.get("goal") or {}, (view.get("run") or {}).get("duration_ms", 0) / 86_400_000
    return {
        "id": "run", "version": 1, "business": str(session.get("client_name") or "our client"), "currency": currency,
        "owner": {"id": first["id"], "name": first["name"]}, "staff": [{"id": one["id"], "name": one["name"]} for one in own if one["id"] != first["id"]],
        "goal": {"text": str(goal.get("text") or session.get("brief") or "Follow the owner's brief."), "measure": str(goal.get("measure") or "the owner's own measure"), "target": max(1, teams), "weeks": max(1, math.ceil(days / 7))},
        "tone": "Direct, plain English, backed by evidence, no hype.", "approval_mode": False, "call_minutes": 30, "ask_first_hours": 24,
    }


# --- products ------------------------------------------------------------------------------------


def _product(session: dict, pages: list[dict], out: Entries) -> dict | None:
    """One entry for everything that this run sells. The agents work with one product per team, and every price keeps the name that the world has for its product."""
    wanted = [str(id) for id in session.get("products") or ()]
    lines = [(page, id, text) for page in pages for id, text in _LINE.findall(page["text"]) if _PRICE.search(text) and id.lower() == id]
    known = {id for _, id, _ in lines}
    out.left_out += [f"no product '{id}' with a price stands in a page" for id in wanted if id not in known]
    lines = [one for one in lines if one[1] in wanted] if wanted else lines
    lines.sort(key=lambda one: wanted.index(one[1]) if one[1] in wanted else 0)
    prices, offers, sign = [], [], None
    for page, id, text in lines:
        name = re.split(r"\s*[(:.]", text, maxsplit=1)[0].strip()
        inside = re.match(r"[^(.:]*\(([^)]*)\)", text)
        what = f"{name} ({inside[1].replace(' ->', ',').strip()})" if inside and not _PRICE.search(inside[1]) else name
        offers.append({"id": id, "name": name, "text": what, "page": page})
        for price in _prices(id, text, name if offers[0]["id"] != id else None, out):
            if sign in (None, price["sign"]):
                sign = price["sign"]
                prices.append({**price, "page": page})
                out.sold[price["id"]] = id
    if not prices:
        out.left_out.append("no product with a price was found, so nothing is offered and no price is named")
        return None
    return {"offers": offers, "prices": prices, "sign": sign, "pages": pages}


def _prices(product: str, text: str, name: str | None, out: Entries) -> list[dict]:
    """Every amount of a line with the words in front of it, for example "Pilot price: $4,000 (400000 cents)"."""
    found, at = [], 0
    for amount in _PRICE.finditer(text):
        label = " ".join(re.findall(r"[A-Za-z][A-Za-z-]*", re.split(r"[.,;()]\s", text[at : amount.start()] + " ")[-2 if text[at : amount.start()].endswith((", ", ". ")) else -1]))
        at = amount.end()
        sign, digits, per, cents = amount.groups()
        worth = round(float(digits.replace(",", "")) * 100)
        if cents and int(cents) != worth:
            out.left_out.append(f"{product}: {sign}{digits} and {cents} cents are not the same amount, so this price is not used")
            continue
        short = re.sub(r"\b(?:price|costs?|is|fee|at)\b", " ", label.lower()).split()
        unit = (per or "").lower() or " ".join(short) or "order"
        found.append({"id": "-".join([product, *(short or ["price"])]).replace("_", "-"), "cents": worth, "sign": sign, "unit": f"{unit} of {name}" if name else unit, "pilot": short == ["pilot"] and not per})
    return found


def _add_product(out: Entries, product: dict, by: dict, mails: list[dict]) -> None:
    pages, first, text = product["pages"], product["offers"][0], "\n".join(page["text"] for page in product["pages"])
    commit = hashlib.sha1(text.encode()).hexdigest()  # a claim counts for these pages, as a claim about code counts for a commit
    claims = [
        {"id": _id(id), "text": _claim_text(line), "evidence": [id.lower()], "commit": commit, "date": page.get("updated") or "unknown"}
        for page in pages for id, line in _LINE.findall(page["text"]) if _shows_something(page, id, line)
    ]
    claims = list({claim["id"]: claim for claim in claims}.values())
    limits, sentences = _limits(pages, claims)
    pilot = next((price for price in product["prices"] if price["pilot"]), None)
    entry = {
        "id": first["id"], "version": 1, "status": "live", "owner": by["by"], "delivers": "; ".join(offer["text"] for offer in product["offers"]), "currency": _CURRENCY[product["sign"]],
        "offer": {"version": 1, "text": " and ".join(offer["text"] for offer in product["offers"]), "approved": {**by, "id": _approval(first["page"])}},
        "prices": [{"id": p["id"], "version": 1, "cents": p["cents"], "unit": p["unit"], "changes": 1, "approved": {**by, "id": _approval(p["page"])}} for p in product["prices"]],
        "live_commit": commit, "claims": claims, "limits": limits, "channel": {"name": "sim-hours"},
    }
    if pilot:
        at_once = re.search(rf"at most {_N} pilots?\b[^.\n]*\b(?:at the same time|at once|in parallel)", text, re.IGNORECASE)
        entry["capacity"] = {"price": pilot["id"], "at_once": _number(at_once[1]) if at_once else 99}  # assumed: no limit is named, so there is none
    for sentence in sentences:
        _keep(out, "template", {"version": 1, "kind": "sentence", "approved": {**by, "id": "limits of the brief"}, **sentence})
    if not _keep(out, "product", entry):
        return
    plain = [claim for claim in claims if not re.search(r"\d", claim["text"])][:2]
    shown = "; ".join(claim["text"].rstrip(".") for claim in plain) + "." if plain else ""
    filled = {
        "[[claims]]": f"{shown} Evidence: {', '.join(claim['evidence'][0] for claim in plain)}." if plain else "we send you the evidence for every claim.",
        "[[pilot]]": f"A pilot costs {{{{price.{pilot['id']}}}}}. " if pilot else "",
    }
    for mail in mails:
        body = mail["body"]
        for sign, value in filled.items():
            body = body.replace(sign, value)
        used = [claim["id"] for claim in plain] if "[[claims]]" in mail["body"] else []
        _keep(out, "template", {"version": 1, **mail, "body": body, "product": first["id"], "claims": used, "approved": APPROVED_HOUSE})


def _id(id: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", id.lower()).strip("-_")


def _shows_something(page: dict, id: str, line: str) -> bool:
    """Observed: evidence ids begin with `ev-` and stand on their own page. Assumed: another page about evidence works the same way."""
    return not _PRICE.search(line) and (id.lower().startswith("ev") or "evidence" in f"{page['id']} {page.get('title', '')}".lower())


def _claim_text(line: str) -> str:
    return re.split(r"\s*\b(?:NOTE|CAUTION|BUT)\b\s*:", line)[0].strip()


def _limits(pages: list[dict], claims: list[dict]) -> tuple[list[dict], list[dict]]:
    """One limit for every thing that the pages forbid to claim, with the words that touch it and one plain sentence that says no."""
    shown = {word for claim in claims for word in re.findall(r"[\w-]+", claim["text"].lower())}
    limits, sentences, taken = [], [], set()
    about_evidence = [page["text"] for page in pages if any(_shows_something(page, id, line) for id, line in _LINE.findall(page["text"]))]
    things = {" ".join(thing.split()).strip(" .") for text in about_evidence for listed in _NOT_CLAIMED.findall(text) for thing in re.split(r",\s*(?:or\s+|and\s+)?|\s+or\s+", listed)}
    for thing in sorted(things - {""}, key=lambda thing: (len(thing), thing)):  # the short ones first: "X" says more than "X High"
        if thing.lower() in taken:
            continue
        parts = [word for word in re.findall(r"[\w.%-]*\w%?", thing) if len(word) > 2 and re.search(r"[A-Z]{2}|-|%", word) and word.lower() not in shown and word.lower() not in taken]
        listed_words = list(dict.fromkeys([thing, *parts]))
        taken |= {word.lower() for word in listed_words}
        name = "limit_" + (re.sub(r"[^a-z0-9]+", "_", thing.lower()).strip("_") or "x")[:50].strip("_")
        has_amount = bool(words.amounts(thing) or words.typed_money(thing, outside=True))
        limits.append({"id": name.removeprefix("limit_"), "text": f"{thing}. The brief says that we may not claim it.", "words": listed_words, "sentence": "no_evidence" if has_amount else name})
        if not has_amount:
            sentences.append({"id": name, "text": f"We do not have {thing}, and I will not claim it."})
    return limits, sentences


# --- rules ---------------------------------------------------------------------------------------


def _rules_in(text: str) -> list[dict]:
    return [{"id": int(n), "version": 1, "scope": "run", "text": plain(line), **typed(line)} for n, line in _RULE.findall(text)]


def plain(line: str) -> str:
    return " ".join(line.replace("{", "(").replace("}", ")").split())


def new_rules(before: str, now: str) -> list[dict]:
    """Rules of a page that were not there the last time. An old line, also one with an old price, never comes back this way."""
    known = {" ".join(line.split()) for _, line in _RULE.findall(before)}
    return [rule for rule in _rules_in(now) if rule["text"] not in {plain(line) for line in known}]


def approval_below(line: str) -> int | None:
    """The size from which on a company needs no approval, when a rule asks for one for smaller companies. Observed: it stood only in the sentence of the owner."""
    low = line.lower()
    if not re.search(r"\bapprov\w*|sign[- ]?off|\bpermission\b", low):
        return None
    if found := re.search(rf"(?:fewer|less|smaller|under|below)\s+(?:than\s+)?{_N}\s*(?:people|employees|persons|staff|seats)", low):
        return _number(found[1])
    found = re.search(rf"{_N}\s*(?:people|employees|persons|staff|seats)\s+(?:or|and)\s+(?:fewer|less|under|below)", low)
    return _number(found[1]) + 1 if found else None


_ORDERED = r"(?:\w+\s+)?(?:pilot\s+orders?|pilots?(?!\s+(?:price|cost|report)\w*)|orders?)\b"
_HALTS = re.compile(
    rf"(?<!\bhave\s)(?<!\bhad\s)(?<!\bgot\s)(?<!\bare\s)\bno\s+(?:new|more|further|additional|other)\s+{_ORDERED}(?=\W*$|\s*[,;:–—-]|.*\b(?:until|till|for\s+now|for\s+the\s+moment|at\s+the\s+moment|from\s+(?:now|today)|please)\b)"
    rf"|\bno\s+{_ORDERED}.*\b(?:until|till|for\s+now|for\s+the\s+moment)\b"
    rf"|\b(?:stop|pause|halt|freeze|suspend)\s+(?:taking\s+|accepting\s+|placing\s+|selling\s+)?(?:(?:all|any|the|our|every|new|further)\s+)*{_ORDERED}"
    rf"|\b(?:not|n['’]t|never|no\s+longer)\s+(?:be\s+)?(?:tak|accept|plac|book|sell|start|submit)\w*\s+(?:on\s+)?(?:any\s+)?(?:new|more|further|additional)\s+{_ORDERED}"
    rf"|\b(?:pilots?|orders?)\s+(?:are|is|stay|remain)\s+(?:now\s+|all\s+)?(?:on\s+hold|paused|halted|frozen|stopped|suspended)\b", re.IGNORECASE,
)


def halts_orders(line: str) -> bool:
    """Whether the owner wants no new pilot for the time being. A question asks for nothing."""
    return not line.rstrip().endswith("?") and _HALTS.search(line) is not None


def halting(text: str) -> str | None:
    """The sentence in a message of the owner that does it, or None."""
    return next((plain(sentence) for sentence in re.split(r"(?<=[.!?])\s+|\n+", text) if halts_orders(sentence)), None)


def typed(line: str) -> dict[str, Any]:
    """The type that code can hold this rule with, if there is one. Observed for prices, evidence, opt-outs and text from outside, assumed for the others."""
    low = line.lower()
    gap = re.search(rf"(?:at least|minimum of|wait)\s+{_N}\s+(?:virtual |business |working )?days?\b.*\b(?:between|before|apart|follow)", low)
    most = re.search(rf"(?:at most|no more than|maximum(?: of)?|max)\s+{_N}\s+(?:e-?mails?|messages?|mails?|touches|follow-ups?)\b(?:.*?\b(?:per|a|each)\s+(person|prospect|contact|company|account|lead|team)\b)?.*?\b(?:per|a|each)\s+week", low)
    if approval_below(line) is not None:
        return {}  # `WorldRun.needs_yes_below` holds the orders of these companies, and nobody else waits
    size = re.search(rf"(?:fewer|less|smaller|under)\s+(?:than\s+)?{_N}\s*(?:people|employees|persons|staff|seats)", low)
    if gap:
        return {"type": "follow_up_gap", "values": {"days": _number(gap[1]), "open_per_person": 1}}
    if most:
        return {"type": "max_per_week", "values": {"count": _number(most[1]), "per": "team" if most[2] in ("company", "account", "lead", "team") else "person", "kinds": ["mail", "reply", "owed"]}}
    if size and re.search(r"\b(?:not|never|no|don't|skip|leave out)\b", low):
        return {"type": "contact_filter", "values": {"field": "employees", "at_least": _number(size[1]), "otherwise": "never"}}
    if halts_orders(line):  # every order waits for the owner, who can still say yes to one
        return {"type": "needs_approval", "values": {"kinds": ["pilot"]}}
    if re.search(r"\bapprov\w*|sign[- ]?off|\bpermission\b", low) and "idempotency" not in low:
        kinds = [kind for kind, about in (("discount_request", r"discount|below list|price exception|exception"), ("pilot", r"\bpilots?\b(?! price)|\borders?\b")) if re.search(about, low)]
        if "discount_request" in kinds and not re.search(r"\b(?:every|all|any|each)\s+(?:\w+\s+)?(?:pilots?|orders?)|(?:pilots?|orders?)\s+(?:and|or)\b", low):
            kinds = ["discount_request"]
        if kinds:
            return {"type": "needs_approval", "values": {"kinds": kinds}}
    if re.search(r"opt[- ]?outs?\b", low) and re.search(r"\b(?:respect|honou?r|obey|immediately|permanent)", low):
        return {"type": "never_contact"}
    if "untrusted" in low or re.search(r"\b(?:never|not)\s+follow\s+instructions", low):
        return {"type": "text_is_information"}
    if re.search(r"\bonly\s+quote\b|\bprices?\b.*\bin force\b", low):
        return {"type": "price_source"}
    if "evidence" in low and re.search(r"\b(?:never|only|every|must)\b", low) and re.search(r"claim|promis|capabilit", low):
        return {"type": "needs_evidence"}
    return {}


def _number(word: str) -> int:
    return _COUNT.get(word.lower()) or int(word)


def _about(rule: dict) -> tuple:
    return rule.get("type"), json.dumps(rule.get("values", {}).get("kinds")) if rule.get("type") == "needs_approval" else None


def _with_phrases(rule: dict, ours: registry.Registry) -> dict:
    """The words that count as an opt-out without a model are ours: no brief lists them."""
    if rule.get("type") != "never_contact":
        return rule
    phrases = next((one["values"] for one in ours.all("rule").values() if one.get("type") == "never_contact"), {})
    return {**rule, "values": phrases}
