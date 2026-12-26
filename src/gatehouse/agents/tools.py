"""What an agent can call, and what code answers. The model gives only what it alone can know: code adds the event, the person,
the team, the template and the number, so an agent cannot aim at somebody else.

`fits` means that the core would take it, worked out with the same facts and the same decision. Nothing leaves from here.
"""

from __future__ import annotations

import inspect
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from jsonschema import Draft202012Validator

from gatehouse import vocabulary
from gatehouse.agents import calls, yes
from gatehouse.agents.files import ABOUT_THE_FIT, Files, in_lines, outside, plain, questions
from gatehouse.agents.job import Job
from gatehouse.agents.learning import MEASURES, week_ends
from gatehouse.core import weekdays, words
from gatehouse.core.alike import alike
from gatehouse.core.clock import parse
from gatehouse.core.store import hash_of
from gatehouse.core.text import as_placeholders

_TEXT, _SHORT = {"type": "string", "minLength": 1, "maxLength": 4000}, {"type": "string", "minLength": 1, "maxLength": 500}
_CLAIMS = {"type": "array", "items": {"type": "string"}, "description": "Ids of the claims that the text makes. Empty if it says nothing about the product."}
_PRODUCT = {"type": "string", "description": "Id of the product that this team needs, from the offer."}  # shown only if we sell several
_UNCLEAR = "unclear"  # said instead of a product. Then the owner decides
_WHO = {"type": "string", "enum": ["me", "my team", "colleague"], "description": "Whom they mean: themselves, everybody in their team, or one colleague that they name."}

_FORECAST = {  # only what code can count, so that it can turn out wrong
    "what": {"type": "string", "enum": list(MEASURES), "description": "answers: how many people write to us. calls: how many book a call. pilots: how many teams order one."},
    "number": {"type": "number", "minimum": 0, "description": "How many, counted by code. In a plan among the people of its tasks."}, "until": {"type": "string", "description": "Day, like 2027-01-05, a week from now at most. It ends with this week of the run."},
}


def _spec(description: str, **fields: Any) -> dict:
    """The parameters of a tool. A field whose name ends with an underscore may be left out."""
    return {
        "description": description,
        "parameters": {"type": "object", "additionalProperties": False, "required": [name for name in fields if not name.endswith("_")], "properties": {name.rstrip("_"): schema for name, schema in fields.items()}},
    }


SPECS: dict[str, dict] = {
    "reply": _spec(
        "Answer the mail of this job. One mail gets one answer.", text=_TEXT, claims=_CLAIMS,
        promises_={
            "type": "array", "description": "Everything that this text promises to do later.",
            "items": {"type": "object", "additionalProperties": False, "required": ["text"], "properties": {"text": _SHORT, "due": {"type": "string", "description": "Day, like 2026-12-30."}}},
        },
    ),
    "mail": _spec(
        "Write the mail of this job from its approved template.", slots={"type": "object", "description": "One text for every slot of the template, 300 characters at most each."}, claims_=_CLAIMS,
        template_={"type": "string", "description": "Only if there are several templates."},
    ),
    "owed": _spec("Send the one message that this job is about: a promise that is due, a decision of the owner, or news about an order.", text=_TEXT, claims=_CLAIMS),
    "call": _spec(
        "Book a call with this person, at a time that they named or chose. If their mail names no day and no time, do not use it: offer two or three times from `free_slots` in your answer.",
        slot={"type": "string", "description": "Start time in UTC, like 2026-12-30T14:00Z."}, quote={**_SHORT, "description": "Their exact words that name the day or the time."},
    ),
    "pilot": _spec(
        "Ask the owner to order a pilot for this team, after they clearly said yes to it. Say in the text only what they want changed. Code adds the price, and the order waits for the owner on its own.", text=_TEXT, claims_=_CLAIMS,
        quote_={**_SHORT, "description": "The exact words from a mail of this team that say yes to the order. A question, a maybe or a condition is no yes."},
    ),
    "discount_request": _spec("Ask the owner for a discount for this team.", amount={"type": "number", "exclusiveMinimum": 0, "description": "How much comes off, in the currency of the offer."}, reason=_SHORT),
    "ask": _spec("Ask or tell one of the owner's own people something. Never a prospect.", person={"type": "string", "description": "Id or name."}, text=_TEXT),
    "remember": _spec(
        "Keep one fact for later jobs.", about={"type": "string", "enum": ["person", "team", "work"]}, key={"type": "string", "minLength": 1, "maxLength": 60, "description": "What it is, in one or two words."}, value=_SHORT,
    ),
    "opt_out": _spec("They do not want to hear from us any more. Counts at once and for ever.", who=_WHO, colleague_=_SHORT, quote={**_SHORT, "description": "Their exact words from the mail."}),
    "decline": _spec("They said no to the offer, but not to every contact.", who=_WHO, colleague_=_SHORT, quote={**_SHORT, "description": "Their exact words from the mail."}),
    "forget_me": _spec("They asked us to delete what we know about them."),
    "hand_to_owner": _spec("Give this to the owner, who takes over from here.", reason=_SHORT),
    "nothing_to_do": _spec("End the job without a message.", reason=_SHORT),
    "fit": _spec(
        "End the research with a verdict.", fits={"type": "string", "enum": ["yes", "no", "unsure"]}, why=_SHORT,
        facts_={"type": "array", "description": "What decides it.", "items": {"type": "object", "additionalProperties": False, "required": ["key", "value"], "properties": {"key": _SHORT, "value": _SHORT}}},
        product_=_PRODUCT,
        because_={**_SHORT, "description": "Only for \"no\": the exact words of their file that rule them out. What kind of firm they are rules nobody out, and neither does a wish for a discount, a tight budget, a question or a wish for proof."},
        limit_={"type": "string", "description": "Only for \"no\": the limit of the product that these words touch, if it is one."},
    ),
    "assign_task": _spec("Give one team to one agent.", agent={"type": "string"}, team={"type": "string", "description": "Id of the team."}, person_={"type": "string", "description": "Id of the person, for a mail."}, what=_SHORT, product_=_PRODUCT),
    "forecast": _spec("Save what you expect, before it happens.", **_FORECAST),
    "plan_day": _spec(
        "Plan this day, all of it in this one call: what you expect, and one task for every team that gets a first mail today.",
        forecast={
            "type": "object", "additionalProperties": False, "required": ["what", "number", "until"], "description": "What you expect of these mails, before they go out. It is scored, and you learn from it.",
            "properties": _FORECAST,
        },
        tasks={
            "type": "array", "minItems": 1, "description": "One entry for each team, the best one first. A team that is not in here gets no mail today.",
            "items": {"type": "object", "additionalProperties": False, "required": ["agent", "team"], "properties": {
                "agent": {"type": "string"}, "team": {"type": "string", "description": "Id of the team."}, "person": {"type": "string", "description": "Id of one person of that team."},
                "what": {**_SHORT, "description": "Why this person now, in 15 words at most."}, "product": _PRODUCT,
            }},
        },
    ),
    "hold": _spec("Nothing goes to this team or person on our own until the owner lifts it.", team_={"type": "string"}, person_={"type": "string"}, why=_SHORT),
    "note_rule": _spec("Keep a rule that one of the owner's people told us. It can only make us stricter.", text=_SHORT),
    "propose_change": _spec(
        "Propose one new instruction for one agent. The evals test it, and the owner decides.", agent={"type": "string"},
        instruction={"type": "string", "minLength": 1, "maxLength": 300, "description": "What this agent does from now on, in one sentence, for every team. No team, no person, no price, no promise."}, why=_SHORT,
    ),
    "team_directory": _spec("What the directory says about the team of this job."),
    "free_slots": _spec("When the owner has time for a call in the next days."),
    "order_status": _spec("How far an order of this team is.", number={"type": "integer", "minimum": 1}),
    "read_message": _spec("One message of this thread in full.", id={"type": "string"}),
    "load_skill": _spec("Load know-how from the list of skills.", id={"type": "string"}),
}
_SAYS_MORE = re.compile(  # words about what they want, need or refuse, and not only about who they are
    r"\b(?:no|not|never|nobody|without|cannot|only|must|ask(?:s|ed|ing)?|want(?:s|ed)?|need(?:s|ed)?|requir\w+|demand\w*|insist\w*|look(?:s|ing)?\s+for|refus\w+|remov\w+|stop\w*|paus\w+|fr[eo]ez\w*|froze\w*|suspend\w*"
    r"|ban(?:s|ned)?|forbid\w*|already|dislike\w*)\b|n['’]t\b", re.IGNORECASE,
)
_A_WISH = re.compile(  # what they would like to have or to know. The owner decides on a discount, and a question or a wish for proof has an answer
    r"\b(?:discount\w*|rebate\w*|cheap\w*|bargain\w*|haggl\w*|pric(?:e|es|ing)|costs?|budgets?|spend\w*|money|question\w*|ask(?:s|ed|ing)?\s+(?:how|whether|if|what|why|when|about)"
    r"|(?:want|need|like|wish)\w*\s+to\s+(?:know|see|understand|hear)|proofs?|prove[sn]?|evidence|references?|demos?)\b", re.IGNORECASE,
)
_TURNS_US_AWAY = re.compile(  # they want no mail, or they buy nothing
    r"\b(?:remov\w+|unsubscri\w+|refus\w+|reject\w*|stop\w*|paus\w+|fr[eo]ez\w*|froze\w*|suspend\w*|ban(?:s|ned)?|forbid\w*|dislike\w*|nothing|nobody|opt(?:s|ed)?\s+out|leave\s+(?:us|them|her|him|me)\s+(?:alone|be))\b"
    r"|(?:\b(?:no|not|never|cannot|without)\b|n['’]t\b)[^.!?\n]{0,30}\b(?:writ\w+|e?-?mails?|contact\w*|buy\w*|purchas\w+|vendors?|suppliers?|outreach|sales)\b|(?:\b(?:not|never)|n['’]t)\s+(?:to\s+)?call\b", re.IGNORECASE,
)
_WHO_THEY_ARE = {"name", "trade", "industry", "sector", "country", "city"}  # fields of a team file that rule nobody out
_A_TIME = re.compile(  # somebody names a day or a time, or takes one that we offered
    r"\d|\b(mon|tues|wednes|thurs|fri|satur|sun)day|\b(mon|tue|wed|thu|fri)\b|\b(january|february|march|april|may|june|july|august|september|october|november|december)\b"
    r"|\b(today|tomorrow|noon|morning|afternoon|evening|week|day|any ?time|whenever|either|first|second|third|last|that|then|one|two|three|four|five|nine|ten|eleven|twelve)\b", re.IGNORECASE,
)
_A_LENGTH = re.compile(r"\b(?:\d+|[a-z]+ty|ten|fifteen)[\s-]*min(?:ute)?s?\b", re.IGNORECASE)  # "a 20-minute call" names no time
_ONE_PRODUCT = {  # the same tools without a question that has only one answer
    name: {**spec, "parameters": {**spec["parameters"], "properties": {field: schema for field, schema in spec["parameters"]["properties"].items() if field != "product"}}}
    for name, spec in SPECS.items() if "product" in spec["parameters"]["properties"]
}
NOT_READ = "the calendar cannot be read at the moment. That does not mean that no time is free, so never say so."
_CHECKS = {name: Draft202012Validator(spec["parameters"]) for name, spec in SPECS.items()}


@dataclass
class Outcome:
    ok: bool
    say: str
    keep: dict | None = None  # {tool, key, ...}: what the job will carry out


@dataclass
class Desk:
    """What the tools of one job work with."""

    files: Files
    job: Job
    record: dict
    kept: dict[str, dict] = field(default_factory=dict)  # what was accepted so far, by key
    wrong_quotes: int = 0
    loaded: list[str] = field(default_factory=list)  # skills

    @property
    def message(self) -> dict:
        row = self.files.store.one("SELECT payload FROM events WHERE id = ?", self.job.event) if self.job.event else None
        return json.loads(row["payload"]) if row else {}

    def shown(self) -> list[dict]:
        """The tools that the record allows and that make sense in this job."""
        several = len(self.files.products) > 1
        tools = [{"name": name, **(self._with_products(name) if several else _ONE_PRODUCT.get(name, SPECS[name]))} for name in vocabulary.TOOLS if name in SPECS and self.record["tools"].get(name, "never") != "never" and self._applies(name)]
        changed = {"mail": self._as_it_can_know, "pilot": self._with_their_yes, "plan_day": self._with_choices, "propose_change": self._with_learners, "fit": self._with_limits}
        return [changed[tool["name"]](tool) if tool["name"] in changed else tool for tool in tools]

    def _limits(self) -> dict[str, dict]:
        return {limit["sentence"]: limit for product in self.files.live.all("product").values() if product["status"] == "live" for limit in product["limits"]}

    def _with_limits(self, tool: dict) -> dict:
        fields = tool["parameters"]
        shown = {name: {**field, "enum": list(self._limits())} if name == "limit" else field for name, field in fields["properties"].items() if name != "limit" or self._limits()}
        return {**tool, "parameters": {**fields, "properties": shown}}

    def _with_their_yes(self, tool: dict) -> dict:
        """The quote is needed wherever this desk checks it itself. A model leaves out what it may leave out."""
        fields = tool["parameters"]
        return {**tool, "parameters": {**fields, "required": [*fields["required"], "quote"]}} if "quote" in inspect.signature(self._pilot).parameters else tool

    def _with_choices(self, tool: dict) -> dict:
        """Only receivers, teams and people that can be in a plan. Observed: a model gave tasks to itself, and to somebody who had our mail already.
        The model sees every field as needed, but a task without one is left out alone and does not cost the others."""
        fields = tool["parameters"]["properties"]
        items, openings = fields["tasks"]["items"], self.files.choices()
        choices = {"agent": self.files.writers(), "team": list(openings), "person": [person for people in openings.values() for person in people], "product": self.files.products}
        named = {name: {**field, "enum": choices[name]} if choices.get(name) else field for name, field in items["properties"].items() if name != "product" or len(self.files.products) > 1}
        return {**tool, "parameters": {**tool["parameters"], "properties": {**fields, "tasks": {**fields["tasks"], "items": {**items, "required": ["agent", "team", "person", "what"], "properties": named}}}}}

    def _with_learners(self, tool: dict) -> dict:
        fields = tool["parameters"]["properties"]
        return {**tool, "parameters": {**tool["parameters"], "properties": {**fields, "agent": {**fields["agent"], "enum": self.files.can_learn()}}}}

    def _with_products(self, name: str) -> dict:
        """The products by name. A verdict has to choose: a small model leaves out what it may leave out."""
        spec, fields = SPECS[name], SPECS[name]["parameters"]
        if "product" not in fields["properties"]:
            return spec
        chooses = name == "fit"
        product = {**_PRODUCT, "enum": [*self.files.products, *([_UNCLEAR] if chooses else [])]}
        if chooses:
            product["description"] += f" `{_UNCLEAR}` if more than one could be meant: then the owner decides. If nothing fits, `{_UNCLEAR}` as well."
        return {**spec, "parameters": {**fields, "required": [*fields["required"], *(["product"] if chooses else [])], "properties": {**fields["properties"], "product": product}}}

    def _as_it_can_know(self, tool: dict) -> dict:
        """No field for something that this agent does not see. Observed: asked for claim ids without a list of them, a model guessed one, was refused and gave up."""
        unknown = {*(() if self._sees_claims() else ("claims",)), *(() if len(self.files.templates(self.job)) > 1 else ("template",))}
        fields = tool["parameters"]
        shown = {name: {**field, "enum": list(self.files.templates(self.job))} if name == "template" else field for name, field in fields["properties"].items() if name not in unknown}
        return self._with_slots({**tool, "parameters": {**fields, "properties": shown}})

    def _sees_claims(self) -> bool:
        return any(source["id"] == "claims" for source in self.record["context"]["sources"])

    def _with_slots(self, tool: dict) -> dict:
        """Every slot of the template as a field with a name. A model that sees only "one text for every slot" leaves slots out."""
        templates = list(self.files.templates(self.job).values())
        slots = {name: what for template in templates for name, what in template["slots"].items()}
        if not slots:
            return tool
        needed = [name for name in slots if all(name in template["slots"] for template in templates)]
        fields = tool["parameters"]["properties"]
        named = {**fields["slots"], "properties": {name: {"type": "string", "description": what} for name, what in slots.items()}, "required": needed}
        return {**tool, "parameters": {**tool["parameters"], "properties": {**fields, "slots": named}}}

    def _applies(self, name: str) -> bool:
        job, prospect = self.job, self.job.person is not None and self.job.person not in self.files.live.own_people
        their_mail = job.kind == "mail.received" and job.event is not None
        if name in ("reply", "owed", "mail", "call", "pilot", "discount_request") and prospect and self.files.contacts.left_alone(job.person, job.team):
            return False  # they asked for silence already
        in_one = job.kind == "plan" and self.record["tools"].get("plan_day", "never") != "never"  # the plan is one call, so its parts are no tools of their own
        if job.kind == "lesson":
            return name in ("forecast", "nothing_to_do") or name == "propose_change" and "wrong" in job.task
        match name:
            case "plan_day":
                return in_one
            case "propose_change":
                return False
            case "assign_task" | "forecast":
                return not in_one
            case "reply":
                return their_mail
            case "opt_out" | "decline" | "forget_me" | "call":
                return their_mail and prospect
            case "pilot" | "discount_request":
                return their_mail and prospect and job.team is not None
            case "mail":
                return "step" in job.task
            case "owed":
                return "answers" in job.task
            case "free_slots":
                return prospect and self.record["tools"].get("call", "never") != "never"
            case "team_directory":
                return job.team is not None and not self.files.has_directory(job)
            case "fit" | "order_status":
                return job.team is not None
            case "remember":
                return bool(self.record["memory"]["writes"])
            case "load_skill":
                return bool(set(self.record["skills"]) - set(self.loaded))
            case "note_rule":
                return job.person is not None and not prospect  # somebody has to have said it
            case "hold":
                return not prospect
        return True

    def _ends(self) -> set[str]:
        """The tools that can end this job. A mail needs an answer, an opt-out, a no, the owner, or a reason for silence."""
        job, ends = self.job, {"hand_to_owner", "nothing_to_do"}
        if job.kind == "mail.received" and job.person not in self.files.live.own_people:
            return ends | {"reply", "opt_out", "decline"}
        if "step" in job.task:
            return ends | {"mail"}
        if "answers" in job.task:
            return ends | {"owed"}
        if job.kind == "task":
            return ends | {"fit"}
        if job.kind == "plan":
            return ends | {"assign_task", "plan_day"}
        if job.kind == "lesson":
            return {"forecast", "propose_change", "nothing_to_do"}
        return set(SPECS) - {"remember", "forecast", *vocabulary.READ_TOOLS}

    def enough(self) -> bool:
        """Whether the job has what it needs. An opt-out for a colleague is no answer to the person who wrote."""
        if self.job.kind == "lesson":  # a forecast always, and after a wrong one also a change, or the word that it was chance
            tools = {one["tool"] for one in self.kept.values()}
            return "forecast" in tools and ("wrong" not in self.job.task or bool(tools & {"propose_change", "nothing_to_do"}))
        return bool({one["tool"] for one in self.kept.values() if not one.get("not_the_writer")} & self._ends()) and self._call_not_told() is None

    def _call_not_told(self) -> datetime | None:
        """The time of a call that this job books, as long as no answer names it. Observed: a call was booked, the job ended, and nobody told them."""
        booked = next((parse(one["proposal"]["slot"]) for one in self.kept.values() if one["tool"] == "call" and "proposal" in one), None)
        if booked is None or not self.files.names_times(self.job.person) or self._asked_for_silence() or any(one["proposal"].get("event") == self.job.event for one in self.files.wrote(self.job.person)):
            return None
        answer = next((one["proposal"]["text"] for one in self.kept.values() if one["tool"] == "reply" and "proposal" in one), "")
        return None if calls.names(answer, booked) else booked

    def missing(self) -> str:
        if booked := self._call_not_told():
            return f"the call is booked, and they do not know it yet. Call `reply` and name the day and the time: {booked:%A, %Y-%m-%d at %H:%M} UTC"
        ends = self._ends()
        return "call one of " + ", ".join(f"`{tool['name']}`" for tool in self.shown() if tool["name"] in ends)

    async def take(self, calls: list[dict]) -> list[Outcome]:
        """Every call of one answer, checked together. Opt-outs come first: nothing goes to somebody who asked for silence in the same mail. Then a forecast, which every first mail needs, and a call before the words about it."""
        outcomes: dict[int, Outcome] = {}
        for n, call in sorted(enumerate(calls), key=lambda one: {"opt_out": 0, "forecast": 1, "call": 2}.get(one[1]["name"], 3)):
            outcomes[n] = outcome = await self._one(call["name"], call["args"])
            if outcome.ok and outcome.keep:
                self.kept[outcome.keep["key"]] = {"tool": call["name"], **outcome.keep}
        return [outcomes[n] for n in range(len(calls))]

    async def _one(self, name: str, args: dict | None) -> Outcome:
        if name not in SPECS or name not in {tool["name"] for tool in self.shown()}:
            return Outcome(False, f"not possible: you have no tool '{name}' in this job")
        if args is None:
            return Outcome(False, "write again: the arguments were no valid JSON")
        for error in _CHECKS[name].iter_errors(args):
            return Outcome(False, f"write again: {error.json_path.removeprefix('$').removeprefix('.') or name}: {error.message[:200]}")
        doer: Callable[..., Awaitable[Outcome]] = getattr(self, f"_{name}")
        return await doer(**args)

    # --- what ends in an action of the core ---

    def _propose(self, proposal: dict, what: str) -> Outcome:
        """The dry run: the same facts and the same decision as later, and nothing is saved."""
        proposal = {name: value for name, value in proposal.items() if value not in (None, [])}  # a template may have no slots, so an empty {} stays
        if "claims" in proposal:  # a sentence that says what we cannot show is no claim, and models often list it as one
            limits = {name for product in self.files.live.all("product").values() for limit in product["limits"] for name in (limit["id"], limit["sentence"])}
            proposal["claims"] = [id for id in proposal["claims"] if id.strip("{}") not in limits]
        kind = proposal["kind"]
        if kind in ("reply", "owed"):
            proposal["text"] = as_placeholders(self.files.live, proposal["text"])
        if kind in ("reply", "owed", "call", "pilot") and (silent := self._asked_for_silence()):
            return Outcome(True, f"left out: {silent}. No answer, no apology, no last message")
        result = self.files.try_out(proposal, self.job)
        if result.status in ("unfit", "rewrite"):
            return Outcome(False, f"write again: {result.reason}")
        if result.status == "refused":
            return Outcome(False, f"not possible: {f'rule {result.rule}: ' if result.rule else ''}{result.reason}")
        if kind in ("reply", "mail", "owed") and result.status != "done" and (at := self.files.said_before(proposal, result.key)):
            way_out = ". If there is nothing new to say, use `nothing_to_do`" if kind == "owed" and proposal["answers"].startswith("promise:") else ""
            return Outcome(False, f"write again: the same words went to them on {at[:10]} or are on their way. Say in other words what they need now{way_out}")
        keep = {"key": result.key, "proposal": proposal}
        if result.status == "waiting":
            return Outcome(True, f"fits, {what} waits for the owner ({result.reason})", keep)
        return Outcome(True, "fits, it has gone out before" if result.status == "done" else f"fits, {what} goes out", keep)

    def _asked_for_silence(self) -> str | None:
        """The opt-out of the writer in this very answer. It is not saved yet, but it counts already."""
        for one in self.kept.values():
            if one["tool"] == "opt_out" and (one.get("team") or one.get("person") == self.job.person):
                return "they asked to be left alone"
        return None

    async def _reply(self, text: str, claims: list[str], promises: list[dict] | None = None) -> Outcome:
        if wrong := self._offers_a_wrong_call(text):
            return Outcome(False, f"write again: {wrong}")
        promises = [one for one in promises or () if not self._is_an_appointment(one)]
        return self._propose({"kind": "reply", "event": self.job.event, "text": text, "claims": claims, "promises": [*promises, *self._promised_in(text, promises)]}, "your answer")

    def _is_an_appointment(self, promise: dict) -> bool:
        """"See you on Monday" and a call that is booked are in the calendar, and nobody has to write on that day. Observed: they were saved as promises, and the customer
        got the same mail once more. "We will call you on Monday" without a booked call stays a promise."""
        if calls.is_an_appointment(promise["text"]):
            return True
        booked = [parse(one["proposal"]["slot"]) for one in self.kept.values() if one["tool"] == "call" and "proposal" in one] + self.files.calls_of(self.job.person)[0]
        return calls.speaks_of_a_call(promise["text"]) and any(not promise.get("due") or promise["due"][:10] == f"{at:%Y-%m-%d}" for at in booked)

    def _offers_a_wrong_call(self, text: str) -> str | None:
        """While a call with them is ahead, the answer confirms that one. After two that have passed we offer none."""
        if self.job.kind != "mail.received" or not self.files.names_times(self.job.person) or any(one["tool"] == "call" for one in self.kept.values()):
            return None
        ahead, _ = self.files.calls_of(self.job.person)
        if ahead and calls.offers_another(text, ahead) and not self.files.moves_the_call(self.job, ahead):
            return f"a call with them is booked for {ahead[0]:%A, %Y-%m-%d at %H:%M} UTC, and they do not ask to move it. Confirm that time, and offer no other one"
        if self.files.no_more_calls(self.job.person) and calls.clocks(text):
            return "two calls with them were booked and have passed, so offer no further time. Answer the rest of their mail, or use `hand_to_owner`"
        return None

    def _promised_in(self, text: str, saved: list[dict]) -> list[dict]:
        """What the text promises for a day, if the agent did not save it: on that day nobody would remember it."""
        days = {str(one.get("due"))[:10] for one in saved}
        found = {f"{day}": sentence for sentence, day in weekdays.promised(text, self.files.clock.now()) if f"{day}" not in days}
        return [{"text": "Write to them again, as our answer says" if "{" in said or words.typed_money(said, outside=True) else said, "due": day} for day, said in found.items()]

    async def _owed(self, text: str, claims: list[str]) -> Outcome:
        return self._propose({"kind": "owed", "answers": self.job.task["answers"], "text": text, "claims": claims}, "your message")

    async def _mail(self, slots: dict, claims: list[str] | None = None, template: str | None = None) -> Outcome:
        known = self.files.templates(self.job)
        if template is None and len(known) > 1:
            return Outcome(False, f"write again: name one of the templates {', '.join(known)}")
        if template is not None and template not in known:
            return Outcome(False, f"write again: there is no template '{template}' for this mail, only {', '.join(known)}")
        if missing := sorted(set(known[template or next(iter(known))]["slots"]) - set(slots)):
            return Outcome(False, f"write again: the slot '{missing[0]}' is missing")
        if odd := [name for name, value in slots.items() if not isinstance(value, str)]:
            return Outcome(False, f"write again: the slot '{odd[0]}' is no text")
        proposal = {"kind": "mail", "person": self.job.person, "step": self.job.task["step"], "template": template or next(iter(known)), "claims": claims, "slots": slots}
        outcome = self._propose(proposal, "the mail")
        if not outcome.ok and claims and not self._sees_claims():
            outcome.say += ". The template names its claims itself, so leave `claims` out"
        return outcome

    async def _call(self, slot: str, quote: str) -> Outcome:
        if not _A_TIME.search(_A_LENGTH.sub(" ", quote)):
            return Outcome(False, f"write again: '{quote[:80]}' names no day or time, so they have not chosen one. Offer two or three free times in your answer instead")
        if not self._stands_there(quote):
            return Outcome(False, f"write again: '{quote[:80]}' does not stand in their mail. Quote their exact words")
        try:
            wanted = parse(slot)
        except ValueError:
            return Outcome(False, f"write again: '{slot}' is not a time like 2026-12-30T14:00Z")
        ahead = self.files.calls_of(self.job.person)[0] if self.files.names_times(self.job.person) else []
        if wanted in ahead:
            return Outcome(True, f"nothing to book: this is their call, and it stands in the calendar. Confirm {wanted:%A, %Y-%m-%d at %H:%M} UTC in your answer")
        if self.files.names_times(self.job.person) and self.files.no_more_calls(self.job.person):
            return Outcome(False, "not possible: two calls with them were booked and have passed. Use `hand_to_owner`, a person has to talk to them")
        free = await self.files.read("free_slots")
        if free is None:
            return self._no_calendar(f"{wanted:%Y-%m-%dT%H:%MZ}")
        if wanted not in {parse(at) for at in free}:
            return Outcome(False, f"write again: {slot} is not free. Free are: {', '.join(self._to_offer(free)[:8]) or 'no times at the moment'}")
        return self._propose({"kind": "call", "person": self.job.person, "slot": f"{wanted:%Y-%m-%dT%H:%MZ}"}, "the invitation")

    def _to_offer(self, free: list[str]) -> list[str]:
        """Where our agents name the times, those that are soon are left out: the answer often comes when they have passed."""
        return [f"{at:%Y-%m-%dT%H:%MZ}" for at in calls.without_the_near_ones([parse(at) for at in free], self.files.clock.now())] if self.files.names_times(self.job.person) else free

    def _no_calendar(self, slot: str) -> Outcome:
        """Observed: a calendar that did not answer looked like a full one, and people read that no time was free."""
        return Outcome(False, f"not possible now: {NOT_READ} Say that you will send them a time, and write that into `promises`")

    async def _pilot(self, text: str, claims: list[str] | None = None, quote: str | None = None) -> Outcome:
        number, open_one = self.files.next_number("pilot", self.job.team)
        if open_one:
            return Outcome(True, f"nothing to order: {open_one}")
        if wrong := self._no_yes(text, quote):
            return Outcome(False, wrong)
        return self._propose({"kind": "pilot", "team": self.job.team, "number": number, "text": text, "claims": claims, "quote": quote.strip()}, "the order")

    def _no_yes(self, text: str, quote: str | None) -> str | None:
        """Why there is no order in what they wrote. The yes has to be theirs, in their own words, and for the pilot that we have."""
        if not quote or not quote.strip():
            return "write again: quote: their exact words that say yes to the order are missing"
        said = self.files.their_yes(self.job.team, quote)
        if said is None:
            return f"write again: '{quote[:80]}' does not stand in a mail of this team. Quote their exact words"
        if said["taken_back"]:
            return f"not possible: they have taken it back since: \"{said['taken_back'][:200]}\". Answer them"
        if why := yes.no_order(said["text"], quote, self.files.live.own_people.values()):
            return f"not possible: '{quote[:80]}' {why}, so it is no clear yes. If other words of theirs say yes, quote those. Else answer them"
        price = self.files.pilot_price(self.job.team)
        if price and (other := yes.other_number(yes.that_order(said["text"], quote), price["changes"])):
            return f"not possible: they want {other} changes, and our pilot has {price['changes']} changes. Tell them that in your answer, and order when they say yes to it"
        if price and yes.other_number(text, price["changes"]):
            return f"write again: a pilot has {price['changes']} changes, and your text names another number"
        return None

    async def _discount_request(self, amount: float, reason: str) -> Outcome:
        number, open_one = self.files.next_number("discount_request", self.job.team)
        if open_one:
            return Outcome(True, f"nothing to ask: {open_one}")
        return self._propose({"kind": "discount_request", "team": self.job.team, "number": number, "amount_cents": max(1, round(amount * 100)), "reason": reason}, "the request")

    async def _ask(self, person: str, text: str) -> Outcome:
        own = self.files.live.own_people
        found = [id for id, name in own.items() if person.strip().lower() in (id.lower(), name.lower(), name.split()[0].lower())]
        if not found:
            return Outcome(False, f"write again: '{person}' is none of the owner's people. They are {', '.join(f'{id} ({name})' for id, name in own.items())}")
        name, before = own[found[0]], [one for one in self.files.asked(found[0]) if one["answered"] or one["open"]]
        old = {question: known for question in questions(text) if (known := next((one for one in before if alike(question, one["question"])), None))}
        if old:
            text = "\n".join(filter(None, (" ".join(part for part in re.split(r"(?<=[.?!])\s+", line) if part.strip(" -*•") not in old) for line in text.split("\n")))).strip()
            if not questions(text) and not (text and "?" in str(self.message.get("text") or "")):  # what is left is no question, and nobody waits for an answer
                why = f"{name} {'has answered that already' if all(one['answered'] for one in old.values()) else 'was asked that already'}"
                return Outcome(True, f"left out: {why}", {"key": f"ask:{hash_of([found[0], *old])[:12]}", "tool": "nothing_to_do", "reason": why})
        return self._propose({"kind": "ask", "person": found[0], "text": text}, "your message")

    # --- what the job notes ---

    def _note(self, tool: str, say: str, **data: Any) -> Outcome:
        return Outcome(True, f"fits, {say}", {"key": f"{tool}:{hash_of(data)[:12]}", **data})

    async def _remember(self, about: str, key: str, value: str) -> Outcome:
        scope, subject = {"person": ("prospect", self.job.person), "team": ("prospect", self.job.team), "work": ("work", self.job.team or "all")}[about]
        if self.job.person in self.files.live.own_people:
            scope, subject = "work", "all"
        if scope not in self.record["memory"]["writes"]:
            return Outcome(False, f"not possible: you may not remember anything about a {about}")
        if subject is None:
            return Outcome(False, f"write again: this job is about no {about}")
        return self._note("remember", "kept", memory={"scope": scope, "subject": subject, "key": " ".join(key.lower().split()), "value": value})

    def _whom(self, who: str, colleague: str | None) -> tuple[dict | None, str]:
        """Only the writer, the writer's team, or somebody of that team."""
        if who == "me":
            return {"person": self.job.person}, ""
        if who == "my team":
            return ({"team": self.job.team} if self.job.team else {"person": self.job.person}), ""
        team = self.files.people_of(self.job.team)
        wanted = " ".join((colleague or "").lower().split())
        found = [id for id, name in team.items() if wanted and (wanted in (id.lower(), name.lower()) or wanted in name.lower().split())]
        if len(found) != 1:
            return None, f"'{colleague or ''}' is {'more than one' if found else 'nobody'} of their team that we know. We know {', '.join(team.values())}"
        return {"person": found[0]}, ""

    def _stands_there(self, quote: str) -> bool:
        said = self.message
        return plain(quote) in plain(f"{said.get('subject') or ''}\n{self.files.their_words(self.job.person, str(said.get('text') or ''))}")

    async def _opt_out(self, who: str, quote: str, colleague: str | None = None) -> Outcome:
        whom, wrong = self._whom(who, colleague)
        note = ""
        if not self._stands_there(quote):
            wrong = wrong or f"'{quote[:80]}' does not stand in their mail. Quote their exact words"
        if wrong:
            self.wrong_quotes += 1
            if self.wrong_quotes < 2:
                return Outcome(False, f"write again: {wrong}")
            # In doubt for silence. Somebody whom we cannot place gets no mail from us anyway, and the writer did not ask for silence
            note = f"An agent read an opt-out in a mail from {self.files.name(self.job.person)}, but {wrong}. " + ("We count it all the same." if whom else "Nobody was taken off. Please tell us whom they mean.")
        outcome = self._note("opt_out", "it counts from now on" if whom else "the owner has to say whom they mean", **(whom or {}), quote=quote, item=note)
        outcome.keep["not_the_writer"] = not whom or whom.get("person") not in (None, self.job.person)
        return outcome

    async def _decline(self, who: str, quote: str, colleague: str | None = None) -> Outcome:
        whom, wrong = self._whom(who, colleague)
        if wrong or not self._stands_there(quote):
            return Outcome(False, f"write again: {wrong or 'the quote does not stand in their mail. Quote their exact words'}")
        outcome = self._note("decline", "no mail of a sequence goes there any more", **whom, quote=quote)
        outcome.keep["not_the_writer"] = whom.get("person") not in (None, self.job.person)
        return outcome

    async def _forget_me(self) -> Outcome:
        return self._note("forget_me", "what we know about them is deleted when this job is over", person=self.job.person)

    async def _hand_to_owner(self, reason: str) -> Outcome:
        if self.job.person in self.files.live.own_people and (saved := self.files.decided_in(self.job.event)):
            why = f"{self.files.name(self.job.person)} has just decided it: {saved[0]} gets {saved[1]}. Code has saved it, and the next plan sees it"
            return Outcome(True, f"left out: {why}", {"key": f"decided:{hash_of(saved)[:12]}", "tool": "nothing_to_do", "reason": why})
        if "step" in self.job.task and ABOUT_THE_FIT.search(reason) and (found := self.files.decided(self.job.team)):
            return Outcome(False, f"not possible: {found[0]} has decided it, this team gets {found[1]}. Write the mail about that, only with what stands in their file")
        return self._note("hand_to_owner", "the owner has it", reason=reason)

    async def _nothing_to_do(self, reason: str) -> Outcome:
        return self._note("nothing_to_do", "the job ends", reason=reason)

    async def _fit(self, fits: str, why: str, facts: list[dict] | None = None, product: str | None = None, because: str | None = None, limit: str | None = None) -> Outcome:
        if fits == "no":
            if wrong := await self._rules_nobody_out(because, limit):
                return Outcome(False, wrong)
            why = f"In their file: \"{because.strip()}\"{f' ({limit})' if limit else ''}. {why}"
        if product is None and fits != "no" and len(self.files.products) > 1:
            return Outcome(False, f"write again: name the `product` that they need: {', '.join(self.files.products)}, or `{_UNCLEAR}`")
        product = None if product == _UNCLEAR else product
        if product is not None and product not in self.files.products:
            return Outcome(False, f"write again: we sell no product '{product}', only {', '.join(self.files.products)}")
        return self._note("fit", "the lead sees it", fits=fits, why=why, facts=facts or [], **({"product": product} if product else {}))

    async def _rules_nobody_out(self, because: str | None, limit: str | None) -> str | None:
        """Why this is no reason to leave a team alone for good. Observed: 13 of 30 teams got a "no", many of them only because of their trade, and later one because it asked for a discount."""
        limits, else_ = self._limits(), "If nothing in their file rules them out, it is \"yes\", or \"unsure\" if it depends on a question"
        if limit and limit not in limits:
            return f"write again: there is no limit '{limit}', only {', '.join(limits) or 'none at all'}"
        if not because or not because.strip():
            return f"write again: a \"no\" needs `because`: the exact words of their file that rule them out. {else_}"
        fields = (self.files.contacts.get("team", self.job.team) or {}).get("fields") or (await self.files.read("team_directory", self.job.team, default={}) or {})
        stands = [name for name, value in _flat(fields) if plain(because) and plain(because) in plain(value)]
        if not stands:
            return f"write again: '{because[:80]}' does not stand in their file. Quote its exact words. {else_}"
        touched = limit is not None and _touches(limits[limit]["words"], because)
        if all(name in _WHO_THEY_ARE for name in stands) or not touched and not _SAYS_MORE.search(because):
            return f"write again: '{because[:80]}' says only what kind of firm they are, and that rules nobody out. {else_}"
        if _A_WISH.search(because) and not _TURNS_US_AWAY.search(because) and not (limit and words.listed(limits[limit]["words"], because)):
            return f"write again: '{because[:80]}' is a wish or a question, and that rules nobody out: the owner decides on a discount, and we can answer a question. {else_}"
        return None

    async def _assign_task(self, agent: str, team: str, what: str, person: str | None = None, product: str | None = None) -> Outcome:
        planned = {one["agent"] for one in self.kept.values() if one["tool"] == "assign_task" and one["team"] == team}
        forecast = any(one["tool"] == "forecast" for one in self.kept.values())
        task, wrong = self.files.may_assign(agent, team, person, what, product=product, forecast=forecast)
        if self.job.person not in self.files.live.own_people and (closed := self.files.closed(team)):
            wrong = f"{self.files.contacts.name('team', team)} is closed: {closed}. Only the owner's people can open it again"
        if wrong or agent in planned:
            return Outcome(False, f"not possible: {wrong or f'{agent} has a task for this team already'}")
        return self._note("assign_task", f"{agent} gets it", agent=agent, team=team, person=person, task=task)

    async def _plan_day(self, forecast: dict, tasks: list[dict]) -> Outcome:
        """Every task on its own, as if it had come alone. One that cannot be done is left out, and the others stay."""
        self.kept = {key: one for key, one in self.kept.items() if one["tool"] not in ("forecast", "assign_task")}  # a second plan takes the place of the first
        expected = await self._forecast(**forecast)
        if not expected.ok:
            return expected
        self.kept[expected.keep["key"]] = {"tool": "forecast", **expected.keep}
        given, left_out, first = 0, [], self.files.without_a_mail()
        wait = [team for team in first if team not in {task["team"] for task in tasks}]
        for task in tasks:
            if wait and task["team"] not in first and self.files.in_touch(task["team"]):
                left_out.append(f"{task['team']}: they have a mail already, and teams without one come first: {', '.join(wait[:12])}")
                continue
            outcome = await self._assign_task(**{"what": "The first mail.", **task})
            if outcome.ok:
                given += 1
                self.kept[outcome.keep["key"]] = {"tool": "assign_task", **outcome.keep}
            else:
                left_out.append(f"{task['team']}: {outcome.say.removeprefix('not possible: ')}")
        if left_out and given:
            self.files.office.trace.write("left out of the plan", trigger=self.job.trigger, agent=self.job.agent, reason="; ".join(left_out))
        return Outcome(True, f"fits, {given} tasks are given") if given else Outcome(False, f"not possible: {'; '.join(left_out)}")

    async def _forecast(self, what: str, number: float, until: str) -> Outcome:
        if not re.fullmatch(r"\d{4}-\d\d-\d\d", until):
            return Outcome(False, f"write again: '{until}' is not a day like 2027-01-05")
        latest = f"{week_ends(self.files.store, self.files.clock.now()):%Y-%m-%d}"
        return self._note("forecast", "saved", what=what, number=number, until=min(until, latest))

    async def _propose_change(self, agent: str, instruction: str, why: str) -> Outcome:
        """One sentence for every team. So it holds no name, no amount and nothing that only code may write."""
        learners, live = self.files.can_learn(), self.files.live
        if agent not in learners:
            return Outcome(False, f"write again: '{agent}' is not one of {', '.join(learners)}")
        if typed := words.typed_money(instruction, outside=True):
            return Outcome(False, f"write again: '{typed[0]}' is an amount or an offer. Only the owner sets those")
        if "{" in instruction or "}" in instruction:
            return Outcome(False, "write again: no placeholder in an instruction")
        names = {name for row in self.files.store.every("SELECT name, kind FROM contacts") for name in ([row["name"], *row["name"].split()] if row["kind"] == "person" else [row["name"]]) if len(name) > 2}
        if named := sorted(name for name in names if re.search(rf"\b{re.escape(name)}\b", instruction)):
            return Outcome(False, f"write again: '{named[0]}' is one team or person, and an instruction is for all of them")
        if any(alike(instruction, line) for line in live.get("agent", agent)["instructions"]):
            return Outcome(False, f"write again: '{agent}' is told that already")
        if known := next((row for row in self.files.store.every("SELECT instruction FROM lessons WHERE agent = ?", agent) if alike(instruction, row["instruction"])), None):
            return Outcome(False, f"write again: \"{known['instruction']}\" was proposed already")
        return self._note("propose_change", "the evals test it, then the owner decides", agent=agent, instruction=" ".join(instruction.split()), why=why)

    async def _hold(self, why: str, team: str | None = None, person: str | None = None) -> Outcome:
        found = self.files.find(team=team, person=person)
        if found is None:
            return Outcome(False, f"write again: we know no team or person '{team or person}'. If the name is new to us, use `note_rule`")
        return self._note("hold", "nothing goes there on our own", **found, why=why)

    async def _note_rule(self, text: str) -> Outcome:
        return self._note("note_rule", "every agent sees it from now on", text=text)

    # --- reading, only for the team of this job ---

    def _told(self, data: dict, nothing: str) -> str:
        return outside(f"What the service says about {self.files.contacts.name('team', self.job.team)}", in_lines(data)) if data else nothing

    async def _team_directory(self) -> Outcome:
        return Outcome(True, self._told(await self.files.read("team_directory", self.job.team, default={}), "the directory says nothing about this team"))

    async def _free_slots(self) -> Outcome:
        if self.files.names_times(self.job.person):
            ahead, _ = self.files.calls_of(self.job.person)
            if ahead and not self.files.moves_the_call(self.job, ahead):
                return Outcome(True, f"a call with them is booked for {ahead[0]:%A, %Y-%m-%d at %H:%M} UTC, and they do not ask to move it. Confirm that one")
            if self.files.no_more_calls(self.job.person):
                return Outcome(True, "two calls with them were booked and have passed. Offer no further one, and use `hand_to_owner` if they ask for it")
        free = await self.files.read("free_slots")
        if free is None:
            return Outcome(True, f"{NOT_READ} Say that you will send them a time, and write that into `promises`")
        return Outcome(True, ", ".join(self._to_offer(free)[:20]) or "no free times at the moment")

    async def _order_status(self, number: int) -> Outcome:
        return Outcome(True, self._told(await self.files.read("order_status", self.job.team, number, default={}), "the service does not answer"))

    async def _read_message(self, id: str) -> Outcome:
        return Outcome(*((True, text) if (text := self.files.message_of(self.job, id)) else (False, f"not possible: there is no message '{id}' in this thread")))

    async def _load_skill(self, id: str) -> Outcome:
        if id not in self.record["skills"]:
            return Outcome(False, f"not possible: your skills are {', '.join(self.record['skills'])}")
        if id not in self.loaded:
            self.loaded.append(id)
        return Outcome(True, self.files.live.get("skill", id)["text"])


def _flat(fields: dict) -> list[tuple[str, str]]:
    """Every value of a team file as text, with the name of its field. A directory has some of them in `fields` again."""
    return [pair for name, value in fields.items() for pair in (_flat(value) if isinstance(value, dict) else [(name, value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))])]


def _touches(listed: list[str], said: str) -> bool:
    """Whether words from a file speak of what a limit is about: one of its words, or a longer part of one, like "codebase"."""
    if words.listed(listed, said):
        return True
    parts = {part for one in listed for part in plain(one).split() if len(part) >= 4} - {"your"}
    return bool(parts & set(plain(said).split()))
