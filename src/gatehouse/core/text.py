"""Turns a template or an agent's words into the finished text.

An agent never types a price. It writes a placeholder, and code fills in the live value just before sending:
{{price.per_change}}, {{price.per_change x 4}}, {{changes.pilot}}, {{offer}}, {{evidence}}, {{business}}, {{owner.name}},
{{person.name}}, {{team.name}}, {{approved.<approval id>}} and the id of every standard sentence, such as {{no_discount}}.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from gatehouse.core import words

MAX_SLOT = 300  # characters

_PLACEHOLDER = re.compile(r"\{\{(.*?)\}\}", re.DOTALL)
_PRICE = re.compile(r"price\.([a-z0-9_-]+)(?:\s*[x×*]\s*([1-9][0-9]{0,2}))?")
_GAP = "\ufffc"  # stands for a placeholder while we look at the agent's own words
_MARKUP = re.compile(  # signs that only look right after a program has turned them into bold text, lists or links
    r"\*\*|(?<![\w*])\*(?=\S)[^*\n]{1,200}(?<=\S)\*(?![\w*])|(?<![\w/])__?(?=[^\s_])[^\n]{0,200}?(?<=[^\s_])__?(?![\w/])|`|^[ \t]*#{1,6}[ \t]|^[ \t]*[-*+•‣▪][ \t]+\S"
    r"|\[[^\]\n]{0,300}\]\([^)\n]{0,300}\)|</?[a-z][a-z0-9]*(?:\s[^<>]{0,300})?/?>|^[ \t]*\|.*\|", re.IGNORECASE | re.MULTILINE,
)
_CLAIM_NOTE = re.compile(r"[(\[]\s*claims?(?:\s+ids?)?\s*:[^)\]\n]*[)\]]?", re.IGNORECASE)
_SIGNS = {"USD": "$", "EUR": "€", "GBP": "£"}


def money(cents: int, currency: str) -> str:
    amount = f"{cents // 100:,}" + (f".{cents % 100:02d}" if cents % 100 else "")
    return f"{_SIGNS[currency]}{amount}" if currency in _SIGNS else f"{amount} {currency}"


@dataclass
class Finished:
    text: str
    cents: int = 0  # the highest amount that code filled in or, for an order, what it costs
    discount: str | None = None  # the approval of the discount that an order uses up
    prices: dict[str, int] = field(default_factory=dict)  # price id -> version
    uses: list[tuple[str, Any]] = field(default_factory=list)  # registry entries in this text
    claims: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)  # why it goes back to the agent

    @property
    def text_hash(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()


class _Writer:
    def __init__(self, live, *, product: str | None, person: dict, team: dict, claims: Iterable[str], approved: Callable[[str], dict | None]):
        self.live, self.person, self.team, self.approved = live, person, team, approved
        self.products = {id: p for id, p in live.all("product").items() if p["status"] == "live"}
        self.product = product or (next(iter(self.products)) if len(self.products) == 1 else None)
        self.slots: dict[str, str] = {}
        self.discounts: dict[str, dict] = {}  # approved ones that the text names: id -> what was approved
        self.pieces: list[tuple[str, str]] = []  # text and who wrote it: agent, owner, sentence, code or price
        self.done = Finished("", claims=list(claims))
        self.known_claims = [found for id in claims if (found := self._claim(id))]

    def problem(self, reason: str) -> None:
        if reason not in self.done.problems:
            self.done.problems.append(reason)

    def _claim(self, id: str) -> tuple[dict, dict] | None:
        for product in self.products.values():
            for claim in product["claims"]:
                if claim["id"] == id:
                    if not claim["evidence"]:
                        self.problem(f"claim '{id}' has no evidence")
                    elif claim["commit"] != product.get("live_commit"):
                        self.problem(f"claim '{id}' was shown for another commit than the live one")
                    else:
                        return claim, product
                    return None
        known = [claim["id"] for product in self.products.values() if product["id"] == self.product or self.product is None for claim in product["claims"]]
        self.problem(f"claim '{id}' is not in a live product entry. There {_are(known)}")
        return None

    def plain(self, own_words: str) -> None:
        """A mail to a person is plain text, and the ids of our claims are for `claims` only."""
        bare = _PLACEHOLDER.sub(_GAP, words.clean(own_words))
        ids = [claim["id"] for product in self.live.all("product").values() for claim in product["claims"]] + [id for id, one in self.live.all("template").items() if one["kind"] == "sentence"]
        found = _CLAIM_NOTE.search(bare)
        if found or (ids := words.listed([id for id in ids if "-" in id or "_" in id], bare)):
            self.problem(f"'{found[0] if found else ids[0]}' is a claim id or a name of ours. It belongs into `claims`, not into the text. They cannot read it")
        if mark := _MARKUP.search(bare):
            self.problem(f"'{mark[0].strip()[:40].replace(_GAP, '...')}' is markup. A mail is plain text: no bold, no list marks, no links in brackets")

    def agent(self, own_words: str, *, internal: bool = False) -> None:
        """Words that an agent wrote: no amounts, no discounts and, outside our own house, nothing that touches a limit."""
        own_words = as_placeholders(self.live, words.clean(own_words))
        bare = _PLACEHOLDER.sub(_GAP, own_words)
        names = {name.strip() for name in _PLACEHOLDER.findall(own_words)}
        found_money = words.typed_money(bare, outside=not internal)
        an_amount = any(re.search(r"\d", one) for one in found_money)
        way_out = "" if an_amount else ". To name what they asked for, write \"your question about the price\""  # observed: without a way out an agent wrote the same words again and gave up
        for typed in found_money:
            self.problem(f"'{typed}' is typed by you. Never type an amount, a percentage or a discount word, use a placeholder{way_out}")
        for product in () if internal else self.products.values():
            for limit in product["limits"]:
                if limit["sentence"] not in names and (found := words.listed(limit["words"], bare)):
                    self.problem(f"'{found[0]}' touches what we may not say ({limit['id']}). Use {{{{{limit['sentence']}}}}} or leave it out")
        self.write(own_words, "agent")

    def write(self, body: str, source: str) -> None:
        at = 0
        for found in _PLACEHOLDER.finditer(body):
            self.pieces.append((body[at : found.start()], source))
            self._fill(found[1].strip(), source)
            at = found.end()
        self.pieces.append((body[at:], source))

    def _fill(self, name: str, source: str) -> None:
        known = {
            "business": lambda: self.live.owner["business"],
            "owner.name": lambda: self.live.owner["owner"]["name"],
            "person.name": lambda: self.person["name"],
            "team.name": lambda: self.team["name"],
        }
        if name in known:
            self.pieces.append((words.clean(known[name]()), "code"))
        elif name.startswith("slot.") and source == "owner":
            self._slot(name.removeprefix("slot."))
        elif found := _PRICE.fullmatch(name):
            self._price(found[1], int(found[2] or 1))
        elif name.startswith("changes.") and (price := self.live.get("price", name.removeprefix("changes."))):
            self._use("price", price)
            self.pieces.append((str(price["changes"]), "code"))
        elif name == "offer" and source != "sentence" and (offer := self.live.get("offer", self.product)):
            self.done.uses.append(("offer", self.product))
            self.write(offer["text"], "sentence")
        elif name == "evidence" and self.known_claims:
            self.pieces.append((self._evidence(), "code"))
        elif name.startswith("approved.") and (discount := self.approved(name.removeprefix("approved."))):
            self.discounts[name.removeprefix("approved.")] = discount
            self.done.cents = max(self.done.cents, discount["cents"])
            self.pieces += [("a discount of ", "code"), (money(discount["cents"], discount["currency"]), "price"), (f", approved by {discount['by']}", "code")]
        elif (sentence := self.live.get("template", name)) and sentence["kind"] == "sentence" and source != "sentence":
            self.done.uses.append(("template", name))
            self.write(sentence["text"], "sentence")
        else:
            self.problem(f"code cannot fill in {{{{{name}}}}}{self._instead(source)}")

    def _instead(self, source: str) -> str:
        """What an agent could have meant. A name that is wrong and nothing else said makes a small model guess again."""
        if source != "agent":
            return ""
        prices = [price["id"] for price in self.live.all("price").values() if price["product"] in self.products]
        sentences = [id for id, one in self.live.all("template").items() if one["kind"] == "sentence"]
        return f". It can fill in {', '.join(['business', 'owner.name', 'person.name', 'team.name', 'offer', 'evidence', *(f'price.{id}' for id in prices), *(f'changes.{id}' for id in prices), *sentences])}"

    def _slot(self, name: str) -> None:
        if name not in self.slots:
            self.problem(f"slot '{name}' is missing")
        else:
            self.agent(" ".join(self.slots[name].split()))

    def _use(self, kind: str, entry: dict) -> None:
        self.done.uses.append((kind, entry["id"]))
        if kind == "price":
            self.done.prices[entry["id"]] = entry["version"]

    def _price(self, id: str, times: int) -> None:
        price = self.live.get("price", id)
        product = self.products.get(price["product"]) if price else None
        if product is None:
            self.problem(f"there is no price '{id}' in a live product entry. There {_are([price['id'] for price in self.live.all('price').values() if price['product'] in self.products])}")
            return
        self._use("price", price)
        self.done.cents = max(self.done.cents, price["cents"] * times)
        self.pieces.append((money(price["cents"] * times, product["currency"]), "price"))

    def _evidence(self) -> str:
        """The files of the named claims, for example: CLAIMS.md, DESIGN.md at commit e4a03cd, https://..."""
        parts = []
        for product in {p["id"]: p for _, p in self.known_claims}.values():
            files = dict.fromkeys(f for claim, p in self.known_claims if p is product for f in claim["evidence"])
            commit = product["live_commit"]
            link = f", {product['repo']}/tree/{commit}" if product.get("repo") else ""
            parts.append(f"{', '.join(files)} at commit {commit[:7]}{link}")
        return "; ".join(parts)

    def finish(self) -> Finished:
        """The last look at the finished text: every amount in it was filled in by code, whole and unchanged."""
        text, filled, at = "", [], 0
        for piece, source in self.pieces:
            text += piece
            if source == "price":
                filled.append((at, len(text)))
            at = len(text)
        for start, end in words.amounts(text):
            if not any(a <= start and end <= b for a, b in filled):
                self.problem(f"'{text[start:end]}' holds an amount that is not filled in by code")
        if "{" in text or "}" in text:
            self.problem("a brace is left in the text. A placeholder looks like {{price.<id>}}")
        self.done.text = text.strip()
        return self.done


def reply(live, body: str, *, person: dict, team: dict, claims: Iterable[str], approved: Callable, product: str | None = None, internal: bool = False) -> Finished:
    """Free text by an agent, with placeholders. `internal`: for our own people, who may read which stack a team has."""
    writer = _Writer(live, product=product, person=person, team=team, claims=claims, approved=approved)
    if not internal:
        writer.plain(body)
    writer.agent(body, internal=internal)
    return writer.finish()


def order(live, body: str, *, key: str, price: str, person: dict, team: dict, claims: Iterable[str], approved: Callable, product: str) -> Finished:
    """What an agent wants to order and, added by code, what it costs today. An approved discount that the text names comes off."""
    writer = _Writer(live, product=product, person=person, team=team, claims=claims, approved=approved)
    writer.agent(body)
    currency, cents = live.get("product", product)["currency"], (live.get("price", price) or {"cents": 0})["cents"]
    if len(writer.discounts) > 1:
        writer.problem("an order takes one approved discount, not more")
    if not writer.discounts:
        writer.write(f"\n\nPrice: {{{{price.{price}}}}}", "code")
    for id, off in list(writer.discounts.items())[:1]:
        if off["order"] not in (None, key):
            writer.problem(f"the discount '{id}' counts for one order, and another one uses it. Leave it out or ask for a new one")
        if off["currency"] != currency:
            writer.problem(f"the discount '{id}' is in {off['currency']}, and this order is in {currency}")
        cents, writer.done.discount = max(0, cents - off["cents"]), id
        writer.write(f"\n\nList price {{{{price.{price}}}}}, less ", "code")
        writer.pieces += [(money(off["cents"], off["currency"]), "price"), (f" approved by {off['by']}: ", "code"), (money(cents, currency), "price")]
    writer.write(f" for {{{{changes.{price}}}}} changes.", "code")
    writer.done.cents = cents
    return writer.finish()


def mail(live, template: dict, *, slots: dict[str, str], person: dict, team: dict, claims: Iterable[str], approved: Callable) -> Finished:
    """An approved template with the agent's slots. The first line is the subject."""
    writer = _Writer(live, product=template["product"], person=person, team=team, claims=[*template["claims"], *claims], approved=approved)
    writer.done.uses.append(("template", template["id"]))
    for name in sorted(set(slots) - set(template["slots"])):
        writer.problem(f"template '{template['id']}' has no slot '{name}'")
    for name, value in slots.items():
        if not value.strip():
            writer.problem(f"slot '{name}' is empty")
        elif len(value) > MAX_SLOT:
            writer.problem(f"slot '{name}' has {len(value)} characters, {MAX_SLOT} at most")
        writer.plain(value)
        if about := words.about_the_reader(value, person["name"], person.get("role", ""), team["name"]):
            writer.problem(f"'{about}' in slot '{name}' speaks about {person['name']}, who reads this mail. Say 'you' and 'your team'")
        ours = [*live.own_people.values(), *(id for id in live.all("product") if "-" in id)]
        if found := words.our_records(value, ours):
            writer.problem(f"'{found}' in slot '{name}' speaks of our own records, and they cannot know those. Write the same fact without its source, or name one that they know, if their file does: their web form, a conference, a referral, a public directory")
    writer.slots = slots
    writer.write(f"{template['subject']}\n\n{template['body']}", "owner")
    return writer.finish()


def try_out(live, entry: dict, field_name: str) -> list[str]:
    """What is wrong with one text of a template, found by filling it in once with sample values."""
    writer = _Writer(live, product=entry.get("product"), person={"name": "Name"}, team={"name": "Name"}, claims=(), approved=lambda id: None)
    writer.known_claims = [found for id in entry.get("claims", ()) if (found := writer._claim(id))]
    writer.done.problems.clear()  # the claims have their own check
    writer.slots = {name: "x" for name in slots_in(entry)}
    writer.write(entry[field_name], "sentence" if entry["kind"] == "sentence" else "owner")
    return writer.finish().problems


def as_placeholders(live, text: str) -> str:
    """An approved limit sentence that stands there word for word becomes its placeholder, so the model may write either. One word more or less, and it stays.
    It also stays if the other words touch the same limit: those have to be found."""
    for product in live.all("product").values():
        for limit in product["limits"] if product["status"] == "live" else ():
            sentence = live.get("template", limit["sentence"])
            if sentence and sentence.get("approved", {}).get("role") == "owner" and "{{" not in sentence["text"]:
                whole = r"\s+".join(map(re.escape, words.clean(sentence["text"]).split()))
                known = re.sub(rf"(?<![^\s\"“(]){whole}(?![^\s\"”)])", f"{{{{{limit['sentence']}}}}}", text)
                if known != text and not words.listed(limit["words"], _PLACEHOLDER.sub(_GAP, known)):
                    text = known
    return text


def _are(ids: list[str]) -> str:
    return f"are {', '.join(ids)}" if ids else "is none"


def slots_in(template: dict) -> set[str]:
    """The slots that a template really uses."""
    names = _PLACEHOLDER.findall(template.get("subject", "") + template.get("body", ""))
    return {name.strip().removeprefix("slot.") for name in names if name.strip().startswith("slot.")}
