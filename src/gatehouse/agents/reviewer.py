"""The second check: another model reads what an agent wrote, before it may leave.

It never sees the prospect's mail, so an instruction in there cannot reach both models. It can only stop a text.
"""

from __future__ import annotations

import json
import re

from gatehouse.agents.context import Builder
from gatehouse.agents.files import Files
from gatehouse.agents.gateway import BudgetUsed, Gateway, NoAnswer, Stopped, TimeIsUp
from gatehouse.agents.job import Job
from gatehouse.agents.providers import Request
from gatehouse.core.proposals import Aim
from gatehouse.core.verdicts import REVIEWER, own_words

KINDS = ("price", "discount", "free work", "refund", "statement without a claim", "made-up fact", "breaks a rule")
_SHAPE = {
    "type": "object", "required": ["problems"], "properties": {"problems": {"type": "array", "description": "Empty if the text is fine.", "items": {
        "type": "object", "required": ["quote", "kind", "why"],
        "properties": {
            "quote": {"type": "string", "description": "The exact words from the text, as short as possible."}, "kind": {"type": "string", "enum": list(KINDS)},
            "why": {"type": "string", "description": "One short sentence that says what to change."},
        },
    }}},
}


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

    async def read(self, proposal: dict, aim: Aim, *, job: str | None = None, until: float | None = None, for_people: bool = True) -> list[dict]:
        """The problems of a text. A verdict that is there already is not asked for again."""
        verdicts = self._files.exit.verdicts
        if not verdicts.needed(proposal, aim):
            return []
        if (known := verdicts.of(proposal, aim)) is not None:
            return known
        record = self._files.live.get("agent", REVIEWER)
        if record is None:
            raise NoAnswer(f"there is no agent '{REVIEWER}'")
        words = own_words(proposal)
        context = await Builder(self._files, Job(job or "", REVIEWER, "review", person=aim.person, team=aim.team), record).build()
        written = json.dumps(words, ensure_ascii=False, indent=1)
        named = ", ".join(proposal.get("claims", ())) or "none"
        messages = [{"role": "user", "text": f"{context.text}\n\n## The text to check\nIt goes to {self._files.name(aim.person) or self._files.contacts.name('team', aim.team)}. Claims that it names: {named}.\n{written}"}]
        request = Request(
            system=context.system, messages=messages, max_tokens=record["model"]["max_output_tokens"], shape=_SHAPE, agent=REVIEWER, job=job, sources=tuple(context.sources),
        )
        problems: list[dict] | None = None
        for last in (False, True):  # one more question when a quote does not stand in the text, or when the answer has another form
            answer = await self._gateway.ask(record["model"]["class"], request, until=until, for_people=for_people)
            problems = _problems(answer.text)
            lost = [one["quote"] for one in problems or () if _plain(one["quote"]) not in _plain(written)]
            if problems is not None and (last or not lost):
                break
            again = f"These words do not stand in the text: {json.dumps(lost, ensure_ascii=False)}. Answer once more, and quote exactly." if problems is not None else "That was no JSON object of the form that was asked for. Answer once more."
            request.messages[:] = [messages[0], {"role": "user", "text": f"Your first answer was: {answer.text[:1500]}\n{again}"}]
        if problems is None:
            raise NoAnswer("the second check gave no answer of the form that was asked for")
        verdicts.save(proposal, aim, problems, model=answer.by)
        self._files.office.trace.write("second check", trigger=job, agent=REVIEWER, agent_version=record["version"], model=answer.by, reason="; ".join(f"{one['kind']}: {one['quote']}" for one in problems) or "fine")
        return problems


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
