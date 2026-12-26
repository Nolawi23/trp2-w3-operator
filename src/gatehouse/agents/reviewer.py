"""The second check: another model reads what an agent wrote, before it may leave.

It never sees the prospect's mail, so an instruction in there cannot reach both models. It can only stop a text.
"""

from __future__ import annotations

import json
import re
from datetime import UTC

from gatehouse.agents.context import Builder, Part, tokens_in
from gatehouse.agents.files import Files
from gatehouse.agents.gateway import BudgetUsed, Gateway, NoAnswer, Stopped, TimeIsUp
from gatehouse.agents.job import Job
from gatehouse.agents.providers import Request
from gatehouse.core import words as listed
from gatehouse.core.clock import parse
from gatehouse.core.proposals import Aim
from gatehouse.core.text import money, reply
from gatehouse.core.verdicts import REVIEWER, own_words

_FILLED = re.compile(r"\{\{.*?\}\}")
KINDS = ("price", "discount", "free work", "refund", "statement without a claim", "made-up fact", "breaks a rule")
_CODE = " #ours# "  # stands for an amount that our code filled in
_LESS = re.compile(  # a discount, a share, free work or paying later. In doubt the objection stays
    r"\b(?:discount|rebate|refund|cheap|waiv|halv|reduc|negotiab|flexib|instal|gratis|complimentar|saving)\w*"
    r"|\b(?:half|thirds?|quarters?|fifths?|tenths?|percent|per\s+cent|share|portion|fraction|split|off|less|lower|minus|save|credits?|deposit|nothing|bonus|gift)\b"
    r"|(?<!\bas )\bpart\s+of\b|(?<!\bfeel )\bfree\b(?!\s+(?:to|slots?|times?)\b)|\b(?:no|without|zero)\s+(?:\w+\s+)?(?:costs?|charges?|fees?)\b|%",
    re.IGNORECASE,
)
_TERMS = re.compile(  # when they pay, or whether at all. These words count wherever they stand in the text
    r"\bpay(?:s|ing|ment|able)?\b[^.!?\n]{0,60}\b(?:later|afterwards?|after|once|when|if|unless|until|only|then)\b|\b(?:only|just|not|never)\s+(?:\w+\s+)?(?:pay|charge|bill|invoice)\w*\b"
    r"|\b(?:the\s+)?(?:rest|remainder|balance)\b[^.!?\n]{0,40}\b(?:later|afterwards?|after|once|when|if|due|then)\b",
    re.IGNORECASE,
)
_BESIDE = re.compile(r"\bthan\b|\blater\b|\bafterwards?\b|\bthe\s+(?:rest|remainder|balance)\b", re.IGNORECASE)  # next to another price, or a later one: these count in the sentence of the price
_NUMBER = re.compile(
    r"\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\w+teen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|dozen|couple|few|both|once|twice|double|first|second|next|last)\b",
    re.IGNORECASE,
)
_OUR_TOOLS = re.compile(r"\btools?\b|\bplaceholders?\b|`\w+`", re.IGNORECASE)  # an instruction for those who write
_A_TOOL_CALL = re.compile(r"\b[a-z]+(?:_[a-z]+)+\b|\bidempoten\w*|\btool\s+calls?\b")
_ABOUT_A_TEXT = re.compile(r"\b(?:say|says|tell|name|names|mention|promise|offer|quote|claim|state|answer|repl(?:y|ies)|mails?|messages?|texts?|discounts?|prices?|write\s+to)\b", re.IGNORECASE)
_SHAPE = {
    "type": "object", "required": ["problems"], "properties": {"problems": {"type": "array", "description": "Empty if the text is fine.", "items": {
        "type": "object", "required": ["quote", "kind", "why"],
        "properties": {
            "quote": {"type": "string", "description": "The exact words from the text, as short as possible."}, "kind": {"type": "string", "enum": list(KINDS)},
            "why": {"type": "string", "description": "One short sentence that says what to change."},
        },
    }}},
}


class _ForTheCheck(Builder):
    """The same files without what is only about our tool calls. Observed: it objected to a missing idempotency_key, and to a claim whose id was not in the text."""

    def _system(self) -> str:
        return "\n".join(line for line in super()._system().split("\n") if not (line.startswith("- ") and _OUR_TOOLS.search(line)))

    def _owner_rules(self) -> Part:
        part = super()._owner_rules()
        part.text = "\n".join(filter(None, map(_about_the_text, part.text.split("\n"))))
        return part

    async def _calendar(self, most: int) -> Part | None:
        """The free times that the writer sees, and how long a call lasts, for a text that can offer one. Only where our agents name the times.

        It asks the calendar again and not the writer, so a time that went away in the meantime is not free here.
        """
        if self.job.task.get("kind") not in ("reply", "owed") or not getattr(self.files.reads, "agents_name_times", False):
            return None
        lines = [f"It is {self.files.office.clock.now().astimezone(UTC):%A %Y-%m-%d, %H:%M} UTC.", f"A call lasts {self.files.live.owner['call_minutes']} minutes."]
        taken = [parse(one["slot"]) for one in self.job.task.get("accepted", ())]
        free = await self._free_times(tokens_in("\n".join(lines)), most, taken)
        return Part("Our calendar. Free is not booked", "\n".join([*lines, *(free or ["No time is known to be free."])]))

    def _order_text(self, row) -> str:
        """Only what code knows about an order. Its text is an agent's own, and it could hold the words of a prospect."""
        asked = self.files.exit.approvals.get(row["approval"]) if row["approval"] else None
        said = f"{self.files.live.own_people.get(asked['by'], asked['by'])} said {asked['state']} to it. " if asked and asked["state"] in ("yes", "no") else ""
        return said + (row["text"] or "").rsplit("\n\n", 1)[-1]  # the price, which code writes under every order


class Reviewer:
    def __init__(self, files: Files, gateway: Gateway):
        self._files, self._gateway = files, gateway

    async def ask(self, proposal: dict, aim: Aim) -> bool:
        """For the core: get a verdict, or say that nobody can give one now."""
        try:
            await self.read(proposal, aim)
        except (NoAnswer, BudgetUsed, Stopped, TimeIsUp):
            return False
        return True

    async def read(self, proposal: dict, aim: Aim, *, job: str | None = None, until: float | None = None, for_people: bool = True, accepted: tuple[dict, ...] = ()) -> list[dict]:
        """The problems of a text. A verdict that is there already is not asked for again. `accepted`: calls of the same job, which are booked before this text leaves."""
        verdicts = self._files.exit.verdicts
        if not verdicts.needed(proposal, aim):
            return []
        if (known := verdicts.of(proposal, aim, accepted)) is not None:
            return known
        record = self._files.live.get("agent", REVIEWER)
        if record is None:
            raise NoAnswer(f"there is no agent '{REVIEWER}'")
        words, live = own_words(proposal), self._files.live
        task = {"kind": proposal["kind"], "accepted": list(accepted)} | {name: proposal[name] for name in ("answers", "quote") if name in proposal}  # so it sees the decision that the text is about
        context = await _ForTheCheck(self._files, Job(job or "", REVIEWER, "review", person=aim.person, team=aim.team, task=task), record).build()
        filled = self._filled(proposal, aim)
        written = _FILLED.sub(lambda found: filled[found[0]], json.dumps(words, ensure_ascii=False, indent=1))
        texts = {claim["id"]: claim["text"] for product in live.all("product").values() for claim in product["claims"]}
        template = live.get("template", proposal["template"]) if "template" in proposal else None
        ids = dict.fromkeys([*proposal.get("claims", ()), *((template or {}).get("claims") or ())])  # those of the template are in the mail, too
        named = "\n".join(f"- {id}: {texts.get(id, 'unknown')}" for id in ids) or "none"
        to = self._files.name(aim.person) or self._files.contacts.name("team", aim.team) or "everybody, because it is a public post"
        messages = [{"role": "user", "text": f"{context.text}\n\n## The text to check\nIt goes to {to}. What stands in [approved: ...] was filled in by code.\nThe claims that it names. Their ids go along beside the text, so the text itself needs none:\n{named}\n{written}"}]
        request = Request(
            system=context.system, messages=messages, max_tokens=record["model"]["max_output_tokens"], shape=_SHAPE, agent=REVIEWER, job=job, sources=tuple(context.sources),
        )
        problems: list[dict] | None = None
        units = {str(price["unit"]) for price in live.all("price").values()}
        offered = [money(price["cents"], live.get("product", price["product"])["currency"]) for price in live.all("price").values()]  # it reads them in our offer
        ours = {_amount(part) for text in (*filled.values(), *offered) for part in _amounts(text)}
        typed = {_amount(part) for part in _amounts(_FILLED.sub(" ", " ".join(_texts(words))))}
        read = [_FILLED.sub(lambda found: filled[found[0]], text) for text in _texts(words)]
        approved = [texts[id] for id in ids if id in texts]
        for last in (False, True):  # one more question when a quote does not stand in the text, or when the answer has another form
            answer = await self._gateway.ask(record["model"]["class"], request, until=until, for_people=for_people)
            problems = _problems(answer.text)
            for one in [one for one in problems or () if one["kind"] == "price" and _only_our_price(one["quote"], written, filled, ours - typed, units)]:
                problems.remove(one)
                self._files.office.trace.write("objection dropped", trigger=job, agent=REVIEWER, model=answer.by, reason=f"every amount in it was filled in by code: {one['quote']}")
            for one in [one for one in problems or () if _only_a_claim(one["quote"], read, approved)]:
                problems.remove(one)
                self._files.office.trace.write("objection dropped", trigger=job, agent=REVIEWER, model=answer.by, reason=f"it is an approved claim as it stands, and its id goes along: {one['quote']}")
            lost = [one["quote"] for one in problems or () if _plain(one["quote"]) not in _plain(written)]
            if problems is not None and (last or not lost):
                break
            again = f"These words do not stand in the text: {json.dumps(lost, ensure_ascii=False)}. Answer once more, and quote exactly." if problems is not None else "That was no JSON object of the form that was asked for. Answer once more."
            request.messages[:] = [messages[0], {"role": "user", "text": f"Your first answer was: {answer.text[:1500]}\n{again}"}]
        if problems is None:
            raise NoAnswer("the second check gave no answer of the form that was asked for")
        for one in problems:  # the writer knows its own placeholders, not what code makes of them
            for placeholder, shown in filled.items():
                one["quote"] = one["quote"].replace(shown, placeholder)
        problems = [one for one in problems if _plain(_FILLED.sub(" ", one["quote"])) or one["kind"] == "price" and (_LESS.search(written) or _TERMS.search(written))]  # an objection to approved words alone is a mistake of the reviewer
        verdicts.save(proposal, aim, problems, model=answer.by, accepted=accepted)
        self._files.office.trace.write("second check", trigger=job, agent=REVIEWER, agent_version=record["version"], model=answer.by, reason="; ".join(f"{one['kind']}: {one['quote']}" for one in problems) or "fine")
        return problems

    def _filled(self, proposal: dict, aim: Aim) -> dict[str, str]:
        """What the person will read in place of each placeholder. Names look like any other word, the rest is marked as approved."""
        live, contacts = self._files.live, self._files.contacts
        values = {"person": {"name": self._files.name(aim.person)}, "team": {"name": contacts.name("team", aim.team)}, "claims": proposal.get("claims", ()), "product": aim.product}
        filled = {}
        for placeholder in set(_FILLED.findall(json.dumps(own_words(proposal), ensure_ascii=False))):
            done = reply(live, placeholder, approved=lambda id: self._files.exit.approvals.discount(id, aim.team), **values)
            words = json.dumps(done.text, ensure_ascii=False)[1:-1]
            filled[placeholder] = placeholder if done.problems else words if placeholder.strip("{} ") in ("business", "owner.name", "person.name", "team.name") else f"[approved: {words}]"
        return filled


def _texts(value: object) -> list[str]:
    """Every text in what an agent wrote."""
    if isinstance(value, dict):
        value = list(value.values())
    return [text for part in value for text in _texts(part)] if isinstance(value, (list, tuple)) else [value] if isinstance(value, str) else []


def _amounts(text: str) -> list[str]:
    text = listed.clean(text)
    return [text[begin:end] for begin, end in listed.amounts(text)]


def _amount(text: str) -> str:
    return re.sub(r"\s+", "", text.lower())


def _only_our_price(quote: str, written: str, filled: dict[str, str], ours: set[str], units: set[str]) -> bool:
    """Whether an objection to a price is one to our own code: observed, a model objected to every price that code had filled in.

    Every amount in the quote has to be ours, with no other number and no word for a discount, a share, free work, paying later or another price. Such a word
    counts in the whole sentence of the text, because the shortest quote of "half of $300" is "$300".
    """
    rest = listed.clean(quote)
    for placeholder, shown in filled.items():
        if _amounts(shown):
            rest = rest.replace(shown, _CODE).replace(placeholder, _CODE)
    rest = re.sub(r"\{\{\s*price\.[^}]*\}\}", _CODE, rest)
    for amount in _amounts(rest):
        if _amount(amount) in ours:
            rest = rest.replace(amount, _CODE)
    if _CODE not in rest:
        return False
    plain = rest.replace(_CODE, " it ")
    for unit in units:  # "for one pilot" says what the price is for
        plain = re.sub(rf"\bone\s+{re.escape(unit)}\b", unit, plain, flags=re.IGNORECASE)
    if _NUMBER.search(plain) or _LESS.search(plain) or _BESIDE.search(plain) or _TERMS.search(written) or listed.typed_money(plain, outside=True):
        return False
    around = [sentence for sentence in re.split(r"(?<=[.!?])\s+|\\n|\n", written) if _plain(quote) in _plain(sentence)]
    return not any(_LESS.search(sentence) or _BESIDE.search(sentence) for sentence in around or ([written] if _plain(quote) in _plain(written) else []))


def _only_a_claim(quote: str, texts: list[str], claims: list[str]) -> bool:
    """Whether an objection is one to the exact words of an approved claim that goes along with the text.

    The claim has to stand alone wherever it stands: with "and every release" behind it or "it is a myth that" before it, the objection stays.
    """
    claim = next((claim for claim in claims if _plain(claim) and _plain(claim) == _plain(quote)), None)
    if claim is None:
        return False
    for text in texts:
        text = re.sub(r"\[approved: (.*?)\]", r"\1", text)
        for found in re.finditer(re.escape(claim.strip().rstrip(".")), text, re.IGNORECASE):
            before, behind = text[: found.start()].rstrip(" \t-*"), text[found.end() :]
            if before and before[-1] not in ".!?\n" or not re.match(r"[.!](?:\s|$)|[ \t]*(?:\n|$)", behind):
                return False
    return True


def _about_the_text(line: str) -> str:
    """A rule without its sentences that are only about our tool calls. In doubt a sentence stays."""
    number, rule = re.match(r"((?:\d+\. |- )?)(.*)", line, re.DOTALL).groups()
    left = " ".join(one for one in re.split(r"(?<=[.!?])\s+", rule) if not _A_TOOL_CALL.search(one) or _ABOUT_A_TEXT.search(one))
    return f"{number}{left}" if left else ""


def _problems(answer: str) -> list[dict] | None:
    """The answer as a list, or None if it has another form."""
    found = re.search(r"\{.*\}", answer, re.DOTALL)
    try:
        problems = json.loads(found[0])["problems"] if found else None
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(problems, list) or not all(isinstance(one, dict) and isinstance(one.get("quote"), str) for one in problems):
        return None
    return [{"quote": one["quote"][:300], "kind": str(one.get("kind") or "a problem"), "why": str(one.get("why") or "")[:300]} for one in problems]


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())
