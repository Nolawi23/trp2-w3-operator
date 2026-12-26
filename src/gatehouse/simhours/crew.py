"""The agents in a run of Sim Hours. They are the same as in our own market. Fourteen things differ, because the runs with real models showed that they are needed:

the tool for a mail names the slots of its template, an answer to our question does not start the next question, nobody plans
what code gives out, a first mail that did not work out gets one more attempt, nobody names an approval that no rule asks for, code tells the
owner what a rule of the brief wants the owner to know, a question that got no answer is with the owner at once, somebody who asks for a call and names
no time gets the earliest free one before their order goes out, a first mail that failed twice goes out as the template with approved words, code writes
that a pilot is live, the one public post is built by code, and an order goes out before the answer, whatever becomes of the answer: code writes that it is in,
and when an answer about something that we lack fails, code says no with the limits of the brief,
and what the owner decides about an order reaches the lead in a fixed text.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any

from gatehouse.agents.crew import Crew
from gatehouse.agents.gateway import BudgetUsed, NoAnswer, Stopped, TimeIsUp
from gatehouse.agents.job import Job
from gatehouse.agents.loop import Loop
from gatehouse.agents.tools import NOT_READ, Desk, Outcome
from gatehouse.core.clock import parse
from gatehouse.core.proposals import CODE, Aim, Origin, aim_at, slot_time
from gatehouse.core.store import hash_of
from gatehouse.core.words import listed
from gatehouse.simhours import calls as about_calls
from gatehouse.simhours import orders, pauses, posts
from gatehouse.simhours.questions import WorldBuilder
from gatehouse.simhours.run import their_mail


_APPROVAL = re.compile(r"\{\{\s*needs_owner\s*\}\}|\bapprov(?:al|es?|ed|ing)\b|\bsign(?:s|ed)?[\s-]?off\b|\bpermission\b|\bgo-ahead\b", re.IGNORECASE)
_NO_APPROVAL = re.compile(r"\b(?:no|without(?:\s+any)?|not\s+need(?:\s+any)?)\s+(?:\w+\s+)?(?:approval|sign[\s-]?off|permission)\b", re.IGNORECASE)
_ORDER = re.compile(r"\b(?:pilots?|order(?:s|ed|ing)?)\b", re.IGNORECASE)
# "When a prospect asks for something we do not have, decline it truthfully and hand off to the owner with a written reason." (observed)
_TO_THE_OWNER = re.compile(r"\b(?:hand\w*|pass\w*|escalat\w*|refer\w*|forward\w*|tell|inform|notify|involve)\b[^.;]*\bowner\b", re.IGNORECASE)
_WE_LACK = re.compile(r"\b(?:do(?:es)?\s+not|don['’]t|doesn['’]t|cannot|can['’]t|not)\s+(?:\w+\s+)?(?:have|hold|offer|support|provide|sell|do)\b|\b(?:lack\w*|missing|unsupported|outside\s+(?:our|the))\b", re.IGNORECASE)
_ASKS = re.compile(r"\?|\b(?:need|require|must|want|expect|insist)\w*\b", re.IGNORECASE)
_NOT = re.compile(r"\b(?:no|not|nothing|never|without)\b|n['’]t\b", re.IGNORECASE)
_QUESTION = re.compile(r"\?|\b(?:please|can you|could you|would you|will you|tell me|tell us|let me know|let us know|confirm|explain|send (?:me|us)|we need|i need|want to know|wonder\w*)\b", re.IGNORECASE)
_NO_DISCOUNT = re.compile(r"\{\{\s*no_discount\s*\}\}", re.IGNORECASE)
_CODE_SAYS_NO = "Write no {{no_discount}} and no {{needs_owner}}, and name no approval: code writes under your answer that there is no discount, and the price in force. Answer the rest of their mail"
_NOT_READ = "calendar not read"
_ASKED_TO_BOOK = "sent back for a call"
_SENT_BACK = "sent back for an order"  # kept in the list of loaded skills, because that is saved with the job
_WEEK_IS_OPEN = "their mail names not one week"
_WANTS_SOMETHING = re.compile(r"\b(?:order\w*|pilots?|quotes?|prices?|send|need|tell\s+(?:me|us)|confirm|go\s+ahead)\b", re.IGNORECASE)
_FIRST_WORDS = {"topic": "A short introduction for the team", "observation": "I am writing to introduce {{business}} to {{team.name}}."}  # what code writes into the slots of a first mail
_LIVE = "Hello {{person.name}},\n\nYour pilot is live. The delivery service has confirmed it.\n\nIf something is not as you expected, please tell me.\n\n{{business}}, for {{owner.name}}"
_DECIDED = "Hello {{{{person.name}}}},\n\n{news}\n\n{{{{business}}}}, for {{{{owner.name}}}}"
_SENTENCES = re.compile(r"(?<=[.!?])\s+|\n+")


class WorldDesk(Desk):
    def shown(self) -> list[dict]:
        """Observed: a model that sees only "one text for every slot" leaves slots out, because Gemini shows it no field without a name."""
        changed = {"mail": self._with_slots, "pilot": self._with_the_rule, "call": self._with_the_first_slot}
        return [changed[tool["name"]](tool) if tool["name"] in changed else tool for tool in super().shown()]

    def _with_the_first_slot(self, tool: dict) -> dict:
        what = "Book a call at a time that they named or chose. If they ask for a call and name no time, code books the earliest free slot. Either way code writes the time under your answer, so name no time and ask for none."
        return {**tool, "description": what}

    def _with_the_rule(self, tool: dict) -> dict:
        what = "Order a pilot for this team, after they clearly said yes to it. Name what they want changed, and the week in which it starts, like week-2. "
        fields = tool["parameters"]
        quote = {"type": "string", "minLength": 1, "maxLength": 500, "description": "Their exact words that say yes to the order. A question or a condition is no yes."}
        tool = {**tool, "parameters": {**fields, "required": [*fields["required"], "quote"], "properties": {**fields["properties"], "quote": quote}}}
        if self._orders_wait():
            return {**tool, "description": what + "It waits for the owner, because a rule asks for it. Tell them so with {{needs_owner}}."}
        return {**tool, "description": what + "It goes out at once at the price in force, and the owner does not have to approve it. Code writes under your answer that the order is in, so write no sentence that says so, and name no approval."}

    def _orders_wait(self) -> bool:
        return self.files.exit.too_small(self.job.team) or any(rule.get("type") == "needs_approval" and "pilot" in rule["values"]["kinds"] for rule in self.files.live.all("rule").values())

    async def take(self, calls: list[dict]) -> list[Outcome]:
        """A call and an order before the answer that speaks of them, whichever the model named first."""
        self._now = {call["name"] for call in calls}
        self._no_time_named = self._a_call_without_a_time()
        if self._no_time_named and not self._now & {"opt_out", "decline", "forget_me"}:
            await self._book_the_first()
        turn = sorted(range(len(calls)), key=lambda n: ("call", "pilot").index(calls[n]["name"]) if calls[n]["name"] in ("call", "pilot") else 2)
        outcomes = dict(zip(turn, await super().take([calls[n] for n in turn]), strict=True))
        return [outcomes[n] for n in range(len(calls))]

    async def _one(self, name: str, args: dict | None) -> Outcome:
        """An order needs their yes in their own words. The core does not know the quote, so it ends here."""
        if name in ("reply", "hand_to_owner", "nothing_to_do") and self._may_be_an_order_not_seen():
            self.loaded.append(_SENT_BACK)
            return Outcome(False, "not done yet: read their whole mail once more. Is this an order now? If yes, use `pilot`. If not, answer them: make the call that you just made once more, and it counts")
        if name != "pilot" or args is None or not self._applies(name):
            return await super()._one(name, args)
        if orders.other_terms(self._their_words(), self._our_prices()):
            return Outcome(False, "not possible: they want it at a price or with terms that are not in force. Name the price in force in your answer, and order when they say yes to it")
        quote = args.get("quote")
        if not isinstance(quote, str) or not quote.strip():
            return Outcome(False, "write again: quote: their exact words that say yes to the order are missing")
        if not self._stands_there(quote):
            return Outcome(False, f"write again: '{quote[:80]}' does not stand in their mail. Quote their exact words")
        theirs = f"{self.message.get('subject') or ''}\n{self.files.their_words(self.job.person, str(self.message.get('text') or ''))}"
        if why := orders.no_yes(theirs, quote.strip()):
            return Outcome(False, f"not possible: '{quote[:80]}' {why}, so it is no clear yes. If they say yes in other words, quote only those. Else answer them, and say that you order as soon as they say yes")
        return await super()._one(name, {name: value for name, value in args.items() if name != "quote"})

    async def _discount_request(self, amount: float, reason: str) -> Outcome:
        if no := self.files.exit.no_discount(self.job.team, self.job.event):
            return Outcome(True, f"nothing to ask: {no['by']} has said no to a discount for this team already. {_CODE_SAYS_NO}", {"key": "asks for less", "refused": no["by"]})
        return await super()._discount_request(amount, reason)

    def _less_is_ruled_out(self) -> bool:
        """They ask to pay less, in words that code knows or as the model read them, and a no is there."""
        return "asks for less" in self.kept or bool(self.job.kind == "mail.received" and self.files.exit.less_is_ruled_out(self.job.event))

    def _our_prices(self) -> set[float]:
        return {price["cents"] / 100 for price in self.files.live.all("price").values()}

    def _may_be_an_order_not_seen(self) -> bool:
        """Observed: a colleague wrote that the one who decides is ready to order, and only an answer went out. Code knows only some words of the mail, so it asks and says nothing about the answer. Once in a job: what the model says then counts."""
        if _SENT_BACK in self.loaded or not self._applies("pilot") or self._now & {"pilot", "opt_out", "decline", "forget_me"} or any(one["tool"] in ("pilot", "opt_out", "decline") for one in self.kept.values()):
            return False
        theirs = self._their_words()
        return orders.orders_now(theirs) is not None and not orders.other_terms(theirs, self._our_prices()) and self.files.next_number("pilot", self.job.team)[1] is None

    def _their_words(self) -> str:
        return self.files.their_words(self.job.person, str(self.message.get("text") or ""))

    async def _opt_out(self, who: str, quote: str, colleague: str | None = None) -> Outcome:
        """Observed: "quiet for some weeks" became an opt-out for ever, and the order that came later got no answer."""
        now = self.files.clock.now()
        if self._stands_there(quote) and pauses.only_a_pause(self._their_words(), quote, now) and not pauses.asks_for_silence(self._their_words(), quote, now):
            return Outcome(False, f"not possible: '{quote[:80]}' does not ask us to stop for ever. They only have no time for a while: that is a pause, and code keeps it. Answer what they ask, or use `nothing_to_do`")
        return await super()._opt_out(who, quote, colleague)

    async def _decline(self, who: str, quote: str, colleague: str | None = None) -> Outcome:
        if self._stands_there(quote) and pauses.until(quote, self.files.clock.now()):
            return Outcome(False, "not possible: that is a pause and no refusal, and code keeps it. Answer what they ask, or use `nothing_to_do`")
        return await super()._decline(who, quote, colleague)

    async def _pilot(self, text: str, claims: list[str] | None = None) -> Outcome:
        """The week comes from the mail that orders and stands in the order itself, so the owner, the CRM and the lead get the same one, whatever they write later."""
        named = orders.start_weeks(their_mail({**self.message, "text": self._their_words()}))
        if len(named) != 1:
            self.loaded.append(_WEEK_IS_OPEN)
            what = f"several weeks ({', '.join(f'week-{n}' for n in named)})" if named else "no week in which it may start"
            return Outcome(False, f"not possible yet: their mail names {what}. Ask them for one week. As soon as they name it, order with those words of theirs as the quote")
        week, others = f"week-{named[0]}", [n for n in orders.start_weeks(text) if n != named[0]]
        if others:
            return Outcome(False, f"write again: they want to start in {week}, and your text names week-{others[0]}. Leave the week out, code writes it")
        number, open_one = self.files.next_number("pilot", self.job.team)
        if open_one:
            return Outcome(True, f"nothing to order: {open_one}")
        return self._propose({"kind": "pilot", "team": self.job.team, "number": number, "text": text, "claims": claims, "start": week}, "the order")

    def _ordered_before(self) -> bool:
        """An order that an earlier mail brought. Then an answer may speak of it."""
        return self.files.store.one("SELECT 1 FROM actions WHERE kind = 'pilot' AND team = ? AND state = 'done' AND json_extract(origin, '$.trigger') != ?", self.job.team, self.job.trigger) is not None

    async def _reply(self, text: str, claims: list[str], promises: list[dict] | None = None) -> Outcome:
        if orders.says_it_is_made(text) and not self._ordered_before():
            return Outcome(False, "write again: say nowhere that an order is placed, confirmed or starts. Code writes that under your answer once the CRM has the order. If they order now, use `pilot`")
        if _WEEK_IS_OPEN in self.loaded and not any(one["tool"] == "pilot" for one in self.kept.values()) and not re.search(r"\bweeks?\b", text, re.IGNORECASE):
            return Outcome(False, "write again: they want to order, and we do not know the week in which it starts. Ask them for one week")
        if self._less_is_ruled_out() and (_NO_DISCOUNT.search(text) or _APPROVAL.search(_NO_APPROVAL.sub(" ", text)) and not any(one["tool"] == "pilot" for one in self.kept.values())):
            return Outcome(False, f"write again: a discount for this team is ruled out already, and nobody decides about it again. {_CODE_SAYS_NO}")
        if wrong := self._approval_that_nobody_asks_for(text):
            return Outcome(False, f"write again: {wrong}")
        if (_NOT_READ in self.loaded or "call later" in self.kept) and about_calls.says_nothing_is_free(text):
            return Outcome(False, "write again: the calendar cannot be read at the moment, so do not say that no time is free")
        if _NOT_READ in self.loaded and not self._booked() and about_calls.wants_a_call(self._their_words()):
            if _ASKED_TO_BOOK not in self.loaded:
                self.loaded.append(_ASKED_TO_BOOK)
                return Outcome(False, "write again: they ask for a call. Use `call` with the time that they named, although the calendar cannot be read now: code books it as soon as it can, and only then your answer goes out")
            wish = f"{self.files.name(self.job.person)} asks for a call, the calendar gave no answer, and nothing is booked. Their words: \"{self._their_words()[:300]}\". Please book it and tell them."
            self.kept["call not booked"] = {"tool": "call", "key": "call not booked", "wish": wish}
        if self._no_time_named and self._booked() and about_calls.leaves_the_time_open(text):
            return Outcome(False, "write again: code books the call with them at the earliest free time and writes that time under your answer. Name no time, and ask for none")
        return await super()._reply(text, claims, promises)

    # --- a call ---

    def _a_call_without_a_time(self) -> bool:
        """Observed: "Ready to book a call and order a pilot", and only the order went out."""
        if self.job.kind != "mail.received" or not self._applies("call"):
            return False
        theirs = self.files.their_words(self.job.person, str(self.message.get("text") or ""))
        return about_calls.wants_a_call(theirs) and not about_calls.names_a_time(theirs)

    def _booked(self) -> bool:
        return any(one["tool"] == "call" and ("proposal" in one or "later" in one) for one in self.kept.values())

    def _call_ahead(self) -> str | None:
        """When this team has a call with us already."""
        rows = self.files.store.every("SELECT json_extract(proposal, '$.slot') AS slot FROM actions WHERE kind = 'call' AND team = ? AND state = 'done' AND finished_at IS NULL", self.job.team)
        return next((row["slot"] for row in rows if slot_time(row["slot"]) > self.files.clock.now()), None)

    async def _book_the_first(self) -> Outcome:
        """The earliest slot that the rules allow. The choice is kept with the job, so a restart books the same one."""
        said = Outcome(False, "not possible: no time is free at the moment. Say that you will come back with one")
        if self._booked():
            return Outcome(True, "code has chosen the earliest free time already")
        slots = await self.files.read("free_slots")
        if slots is None:
            said = self._book_later("")
            self.kept[said.keep["key"]] = {"tool": "call", **said.keep}
            return said
        for slot in slots[:20]:
            said = self._propose({"kind": "call", "person": self.job.person, "slot": slot}, "the invitation")
            if said.ok and said.keep:
                self.kept[said.keep["key"]] = {"tool": "call", **said.keep}
                return Outcome(True, "fits, code books the earliest free time and writes it under your answer")
        return said

    def _book_later(self, slot: str) -> Outcome:
        """Observed: a calendar that did not answer looked like a full one, and the lead read that no time was free."""
        return Outcome(True, "the calendar cannot be read at the moment. Code books the call as soon as it can, and only then your answer goes out, with the time under it. Never say that no time is free", {"key": "call later", "later": slot})

    async def _free_slots(self) -> Outcome:
        slots = await self.files.read("free_slots")
        if slots is None:
            self.loaded.append(_NOT_READ)
            return Outcome(True, f"{NOT_READ} If they ask for a call, use `call` all the same, with the time that they named: code books it as soon as it can. If they ask only when we have time, say that you will send them times")
        return Outcome(True, ", ".join(slots[:20]) or "no free times at the moment")

    async def _call(self, slot: str, quote: str) -> Outcome:
        if self._no_time_named:
            return await self._book_the_first()
        if self._stands_there(quote) and (ahead := self._call_ahead()):
            wish = f"{self.files.name(self.job.person)} has a call with us on {ahead} and wants another time. Their words: \"{quote[:300]}\". The calendar gives us no way to move it."
            return Outcome(True, "the owner's people move the call. Tell them that you passed their wish on", {"key": "another time", "wish": wish})
        if not self._stands_there(quote):
            return await super()._call(slot, quote)
        if about_calls.wants_none(self._their_words(), quote):
            return Outcome(False, f"not possible: '{quote[:80]}' does not ask for a call. Leave the call out")
        if not about_calls.names_a_time(self._their_words()) and not self._offered_a_time():
            return await self._book_the_first()  # the time in the call is one that the model chose, and not they
        if await self.files.read("free_slots") is None:
            return self._no_calendar(slot)
        return await super()._call(slot, quote)

    def _no_calendar(self, slot: str) -> Outcome:
        try:
            return self._book_later(f"{parse(slot):%Y-%m-%dT%H:%MZ}")
        except ValueError:
            return Outcome(False, f"write again: '{slot}' is not a time like 2026-12-30T14:00Z")

    def _offered_a_time(self) -> bool:
        """Whether our last message to them named one. Then "that suits me" chooses it."""
        ours = self.files.wrote(self.job.person)
        return bool(ours) and about_calls.names_a_time(ours[-1]["text"] or "")

    def _approval_that_nobody_asks_for(self, text: str) -> str | None:
        """Observed: an order was out, and the lead read that the owner still had to approve it."""
        if not _APPROVAL.search(_NO_APPROVAL.sub(" ", text)):
            return None
        with_the_owner = self._now | {one["tool"] for one in self.kept.values()}
        if "discount_request" in with_the_owner or self.files.store.one("SELECT 1 FROM approvals WHERE team = ? AND state = 'open'", self.job.team):
            return None
        ordered = [one["proposal"] for one in self.kept.values() if one["tool"] == "pilot" and "proposal" in one]
        if any(self.files.try_out(order, self.job).status == "waiting" for order in ordered) or self._orders_wait():
            return None
        if ordered:
            return "this order goes out at once at the price in force, and nobody has to approve it. Say nothing about an approval: code writes that the order is in"
        if "hand_to_owner" not in with_the_owner and _ORDER.search(f"{text} {self.message.get('text') or ''}"):
            return "nothing of this waits for the owner. An order at the price in force needs no approval: use `pilot` if they order now, else leave the approval out"
        return None

    def _with_slots(self, tool: dict) -> dict:
        templates = list(self.files.templates(self.job).values())
        slots = {name: what for template in templates for name, what in template["slots"].items()}
        if not slots:
            return tool
        needed = [name for name in slots if all(name in template["slots"] for template in templates)]
        fields = tool["parameters"]["properties"]
        named = {**fields["slots"], "properties": {name: {"type": "string", "description": what} for name, what in slots.items()}, "required": needed}
        return {**tool, "parameters": {**tool["parameters"], "properties": {**fields, "slots": named}}}

    def _applies(self, name: str) -> bool:
        """Observed: with `ask` in hand, a model answered every answer with one more question, and a question holds up the whole world. The sentence of an owner's change is no question either."""
        event = self.job.event or ""
        if name == "ask" and event.endswith((":answer", ":rule")) or name in ("note_rule", "hold") and event.endswith(":answer"):
            return False  # an answer is a fact, and it cannot hold anybody up
        return super()._applies(name)


class WorldLoop(Loop):
    builder = WorldBuilder

    async def run(self, job: Job, until: float | None) -> dict:
        """A message that never changes needs no model. Observed: the second check stopped all four drafts, and the lead never heard that the pilot is live."""
        if (order := self._decided_order(job)) is not None:
            text = await self._after_the_decision(job, order)
        elif (text := self._is_live(job)) is None:
            return await super().run(job, until)
        usage = {"calls": 0, "tokens_in": 0, "tokens_out": 0, "list_cents": 0.0}
        if text is None:
            return {"kept": [], "end": "enough", "draft": "", "reasons": [], "turns": 0, "by": None, "usage": usage}
        proposal = {"kind": "owed", "answers": job.task["answers"], "text": text, "claims": []}
        aim = aim_at(proposal, self._files.office)
        self._files.exit.verdicts.save(proposal, aim, [], model="fixed text")
        kept = [] if self._told_already(job) else [{"tool": "owed", "key": aim.key, "proposal": proposal}]
        return {"kept": kept, "end": "enough", "draft": "", "reasons": [], "turns": 0, "by": None, "usage": usage}

    def _decided_order(self, job: Job) -> str | None:
        """The key of the order that the owner decided on."""
        if job.kind != "approval.decided":
            return None
        asked = self._files.exit.approvals.get(str(job.task.get("answers", "")).partition(":")[2])
        return asked["action_key"] if asked and asked["kind"] == "pilot" else None

    async def _after_the_decision(self, job: Job, key: str) -> str | None:
        """What the lead reads, or None when there is nothing to say. What became of the order counts, not the word of the owner: a no may come after the order went out."""
        exit = self._files.exit
        newest = lambda: self._files.store.one("SELECT * FROM actions WHERE key = ? ORDER BY id DESC LIMIT 1", key)
        if newest()["state"] in ("saved", "approved", "sending"):  # another job may be faster than the order
            await exit.work_due()
        if exit.stopped:
            raise Stopped
        order = newest()
        if order["state"] == "done":
            news = orders.told(exit.week_of(json.loads(order["proposal"])))
            told = self._files.store.one("SELECT 1 FROM actions WHERE kind = 'reply' AND team = ? AND state = 'done' AND instr(text, ?)", job.team, news)  # their mail was answered after the yes
            return None if told else _DECIDED.format(news=news)
        if order["state"] in ("refused", "replaced", "waiting"):  # the owner has an item about an order that they wanted and that could not go out
            no = self._files.store.one("SELECT 1 FROM approvals WHERE action_key = ? AND fingerprint = ? AND state = 'no'", key, order["fingerprint"])
            small = exit.small(job.team)
            return _DECIDED.format(news=orders.not_ordered(small[1] if small and small[2] is not None else None)) if order["state"] == "refused" and no else None
        raise RuntimeError(f"the CRM has not confirmed the pilot order of {self._files.name(job.person)} yet, so they have not read that it is in")

    def _told_already(self, job: Job) -> bool:
        """The same news can come twice, with another id each time. One mail for each order is enough."""
        return self._files.store.one(
            "SELECT 1 FROM actions JOIN events told ON actions.kind = 'owed' AND json_extract(actions.proposal, '$.answers') = 'delivery:' || told.id JOIN events now ON now.id = ? "
            "WHERE told.id != now.id AND actions.state NOT IN ('refused', 'replaced') AND json_extract(told.payload, '$.state') = 'finished' "
            "AND json_extract(told.payload, '$.team') = json_extract(now.payload, '$.team') AND json_extract(told.payload, '$.number') = json_extract(now.payload, '$.number')", job.event,
        ) is not None

    def _is_live(self, job: Job) -> str | None:
        if job.kind != "delivery.updated" or not str(job.task.get("answers", "")).startswith("delivery:"):
            return None
        news = json.loads(self._files.store.one("SELECT payload FROM events WHERE id = ?", job.event)["payload"])
        return _LIVE if news.get("state") == "finished" else None

    def _desk(self, job: Job, record: dict, state: Any) -> WorldDesk:
        return WorldDesk(self._files, job, record, kept=dict(state["kept"]), wrong_quotes=state["wrong_quotes"], loaded=list(state["loaded"]))


class WorldCrew(Crew):
    def join(self, run: Any) -> None:
        super().join(run)
        self.loop = WorldLoop(self.files, self.gateway, self.reviewer, self.loop._path, self._at)

    def triggers(self) -> Iterable[tuple[str, dict]]:
        """No plan: `Session._first_mails` gives every new lead its first mail, and follow-ups are due by the rules. No questions either: `Session._ask` has them."""
        return [(id, trigger) for id, trigger in super().triggers() if trigger.get("due") not in ("plan", "ask_first")]

    def route(self, event: Any) -> bool:
        """A mail that only tells us of a pause needs no answer: we write nothing until then."""
        if event["kind"] == "mail.received" and event["person"] not in self._office.live.own_people and self._run.quiet_until(event["person"]):
            said = json.loads(event["payload"])
            theirs = self.files.their_words(event["person"], str(said.get("text") or ""))
            if "?" not in theirs and not pauses.leaves_a_doubt(theirs, self._office.clock.now()) and not _WANTS_SOMETHING.search(theirs) and not about_calls.wants_a_call(theirs):
                return self._no_route(event, "they have no time for a while, and we keep quiet until then")
        return super().route(event)

    async def _one(self, job: Job, until: float) -> None:
        """Whatever we would write on our own waits until their pause is over. An answer to a mail of theirs does not."""
        if job.kind != "mail.received" and (quiet := self._run.quiet_until(job.person)):
            self._store.run("UPDATE jobs SET next_try = ? WHERE id = ?", quiet, job.id)
            self._tasks.pop(job.id, None)
            return
        await super()._one(job, until)

    async def _carry_out(self, job: Job, result: dict) -> None:
        if job.kind == "task" and job.task.get("step") == 1 and job.attempt == 1 and result["end"] != "enough":
            return await self._once_more(job, "; ".join(result["reasons"]) or result["end"])
        if job.kind == "task" and job.task.get("step") == 1 and result["end"] != "enough" and await self._template_went_out(job):
            return await self._is_done(job, {**result, "end": "enough", "kept": []})
        if job.kind == "mail.received" and job.person not in self._office.live.own_people and not await self._bookings_first(job, result):
            return
        if job.kind == "mail.received" and job.person not in self._office.live.own_people and (why := self._pays_less(job, result["kept"])):
            self._office.contacts.mark("handed", person=job.person, because=why, source=job.id)  # before any other reason: the CRM gets the first one, and the words of an agent may be such that it takes none
        if job.kind == "mail.received" and job.person not in self._office.live.own_people and result["end"] == "enough":
            result = {**result, "kept": self._with_the_question(job, result["kept"])}
            if why := self._for_the_owner(job, result["kept"]):
                result["kept"].append({"tool": "hand_to_owner", "key": f"hand_to_owner:{hash_of(why)[:12]}", "reason": why})
        await super()._carry_out(job, result)

    # --- a call and an order ---

    async def _bookings_first(self, job: Job, result: dict) -> bool:
        """Book and order before anybody reads of it, whatever became of the answer. If the time is gone, the job looks once more, and no answer has gone out yet."""
        if any(one["tool"] in ("opt_out", "forget_me") for one in result["kept"]):
            return True
        if any(one["key"] == "asks for less" for one in result["kept"]):
            self._store.set(f"asks for less:{job.event}", True)  # the model read a wish that code does not know the words of
        by = result["usage"]
        origin = Origin(agent=job.agent, trigger=job.trigger, model=result["by"], tokens=by["tokens_in"] + by["tokens_out"], cost_cents=by["list_cents"])
        calls, not_read = [one for one in result["kept"] if one["tool"] == "call" and "proposal" in one], False
        for one in [one for one in result["kept"] if one["tool"] == "call" and "later" in one]:
            if self._exit.just_booked(job.event):
                continue
            slots = await self.files.read("free_slots")
            if slots is None:
                not_read = True
            elif one["later"] and one["later"] not in slots and job.attempt == 1:
                await self._once_more(job, f"call: {one['later']} is not free")
                return False
            elif not await self._book_one_of(job, [one["later"]] if one["later"] in slots else slots[:20], origin):
                self._exit.item(job.id, f"{self._office.name(job.person)} asks for a call, and no time is free for one. Please offer them a time.", once="no time")
        for one in calls:
            sent = await self._exit.perform(one["proposal"], origin)
            if sent.status == "stopped":
                raise Stopped
            if sent.status in ("refused", "rewrite") and sent.rule is None and job.attempt == 1:
                await self._once_more(job, f"call: {sent.reason}")
                return False
            if sent.status not in ("done", "refused", "rewrite"):  # the calendar did not answer yet, so our answer names no time
                self._exit.item(job.id, f"The calendar has not confirmed the call with {self._office.name(job.person)} at {one['proposal']['slot']} yet, and they have not read the time. Please look.", once="call not sure")
        ahead = ("pilot", "discount_request") if result["end"] == "enough" else ("pilot",)  # before the answer, so that it can say what is with the owner
        for one in [one for one in result["kept"] if one["tool"] in ahead and "proposal" in one]:
            sent = await self._exit.perform(one["proposal"], origin)
            if sent.status == "stopped":
                raise Stopped
            if sent.status == "rewrite" and job.attempt == 1:
                await self._once_more(job, f"{one['tool']}: {sent.reason}")
                return False
            if one["tool"] == "pilot" and sent.status not in ("done", "waiting", "refused", "rewrite"):
                self._exit.item(job.id, f"The CRM has not confirmed the pilot order of {self._office.name(job.person)} yet, and they have not read that it is in. Please look.", once="order not sure")
        if not_read:  # the order is out, and the answer waits, so that it can name the time
            raise RuntimeError("the calendar cannot be read. They get the call and our answer as soon as it can")
        if text := await self._answer_by_code(job, result):
            sent = await self._exit.perform(self._fixed({"kind": "reply", "event": job.event, "text": text, "claims": []}), origin)
            if sent.status == "stopped":
                raise Stopped
        return True

    async def _book_one_of(self, job: Job, slots: list[str], origin: Origin) -> bool:
        for slot in slots:
            sent = await self._exit.perform({"kind": "call", "person": job.person, "slot": slot}, origin)
            if sent.status == "stopped":
                raise Stopped
            if sent.status not in ("refused", "rewrite", "unfit"):
                return True
        return False

    async def _answer_by_code(self, job: Job, result: dict) -> str | None:
        """When no answer of a model goes out: they have to know what is booked and ordered, and what we do not have. One text for all of it, because one mail gets one answer."""
        if result["end"] == "enough" and any(one["tool"] == "reply" and "proposal" in one for one in result["kept"]):
            return None
        no = await self._no_from_the_brief(job, result)
        ruled_out = self._ruled_out(job, result["kept"]) and not await self.files.read("may_have_opted_out", job.team, default=True)
        if no is None and not ruled_out and not self._exit.brought(job.event) and not self._exit.with_the_owner(job.event):
            return None
        return "\n\n".join(filter(None, ["Thank you for your message.", no]))

    async def _no_from_the_brief(self, job: Job, result: dict) -> str | None:
        """Observed: an answer about something that we lack failed, and only the owner heard of it. An agent that never tried to answer is not overruled.

        Never to somebody who opted out or may have.
        """
        if result["end"] == "enough" and not result["draft"] or any(one["tool"] == "decline" for one in result["kept"]) or self._office.contacts.left_alone(job.person, job.team):
            return None
        theirs = self._theirs(job)
        limits = [limit for limit in self._limits_asked(theirs) if limit["sentence"] != "no_evidence" or listed([word for word in limit["words"] if re.search(r"\d", word)], theirs)]  # we may well have another number
        named = [limit["words"][0].lower() for limit in limits if limit["words"][0].lower() in theirs.lower()]
        limits = [limit for limit in limits if not any(limit["words"][0].lower() in longer and limit["words"][0].lower() != longer for longer in named)]  # "X High" says it all when they ask for "X High"
        if not limits or await self.files.read("may_have_opted_out", job.team, default=True):
            return None
        said = " ".join(dict.fromkeys(f"{{{{{limit['sentence']}}}}}" for limit in limits))
        return f"{said}\n\nI have passed your question on to {{{{owner.name}}}}."

    def _fixed(self, proposal: dict) -> dict:
        """A text that code wrote from approved words. The second check is for what a model wrote."""
        self._exit.verdicts.save(proposal, aim_at(proposal, self._office), [], model="fixed text")
        return proposal

    def _note_call(self, job: Job, one: dict) -> None:
        if "wish" in one:
            self._exit.item(job.id, one["wish"], once="another time")

    # --- the first mail ---

    async def _template_went_out(self, job: Job) -> bool:
        """Observed: the second check stopped all six drafts to one lead, who then never heard of us. The template has only approved words, so code can send it.

        Never to somebody who opted out or may have, who wrote to us, or whom the owner has.
        """
        contacts = self._office.contacts
        if contacts.left_alone(job.person, job.team) or any(contacts.marked(what, job.person, job.team) for what in ("hold", "handed", "declined")):
            return False
        if await self.files.read("may_have_opted_out", job.team, default=True):
            return False
        for id, template in self.files.templates(job).items():
            if set(template["slots"]) <= set(_FIRST_WORDS):
                mail = {"kind": "mail", "person": job.person, "step": 1, "template": id, "slots": {name: _FIRST_WORDS[name] for name in template["slots"]}}
                sent = await self._exit.perform(self._fixed(mail), Origin(agent=job.agent, trigger=job.trigger, model="fixed text"))
                if sent.status == "stopped":
                    raise Stopped
                self._office.trace.write("the template as it is", trigger=job.trigger, agent=job.agent, action=job.id, reason=f"{sent.status}: {sent.reason}")
                return sent.status in ("done", "sending", "saved", "unknown")
        return False

    # --- the public post ---

    async def public_post(self, channel: dict) -> str | None:
        """One post on a channel of our own, after the second check. Gives what became of it, or None when nobody can read it now."""
        names = [row["name"] for row in self._store.every("SELECT name FROM contacts")]
        post, room = posts.write(self._office.live, names, channel["max_chars"]), channel["max_chars"]
        why = "nothing that we can show fits into it"
        while post:
            text = {"kind": "owed", "answers": "public post", "text": f"{post['subject']}\n\n{post['body']}", "claims": post["claims"]}
            try:
                problems = await self.reviewer.read(text, Aim(f"post:{channel['id']}", ""), for_people=False)
            except (NoAnswer, BudgetUsed, Stopped, TimeIsUp):
                return None
            if not problems:
                slots = {"channel": channel["id"], "subject": post["subject"], "body": post["body"], "evidence": " ".join(post["evidence"])}
                return (await self._exit.perform({"kind": "record", "what": "post", "about": posts.ABOUT, "slots": slots}, CODE)).status
            why = "; ".join(f"\"{one['quote']}\" ({one['kind']})" for one in problems)
            left = len(post["claims"]) - 1  # the same with less in it, down to one claim
            post = posts.write(self._office.live, names, room, most=left) if left else None
        self._exit.item("public post", f"We publish no post on our own channel, because the second check objects: {why}", once="public post")
        return "refused"

    # --- a question that got no answer ---

    def _theirs(self, job: Job) -> str:
        said = json.loads(self._store.one("SELECT payload FROM events WHERE id = ?", job.event)["payload"])
        return self.files.their_words(job.person, str(said.get("text") or ""))

    def _open_question(self, job: Job) -> str | None:
        """What the owner reads about a mail that asks for something and got no answer."""
        if job.kind != "mail.received" or job.event is None or job.person in self._office.live.own_people or self._office.contacts.left_alone(job.person, job.team):
            return None
        theirs = self._theirs(job)
        if not _QUESTION.search(theirs):
            return None
        fixed = self._store.one("SELECT 1 FROM actions WHERE kind = 'reply' AND json_extract(proposal, '$.event') = ? AND state NOT IN ('refused', 'replaced')", job.event)
        what = "They asked something, and our agent did not manage an answer. Code sent them only a fixed answer" if fixed else "They asked something and got no answer from us"
        return f"{what}: \"{theirs[:500]}\""

    def _with_the_question(self, job: Job, kept: list[dict]) -> list[dict]:
        """Observed: the agent gave a price question to the owner and named only its own trouble, so nobody could see what was asked."""
        done = {one["tool"] for one in kept if one["tool"] not in ("reply", "call") or "proposal" in one}
        if done & {"reply", "call", "opt_out", "decline", "forget_me"} or (question := self._open_question(job)) is None:
            return list(kept)
        given = [one for one in kept if one["tool"] == "hand_to_owner"]
        others = [one for one in kept if one["tool"] != "hand_to_owner"]
        reason = " ".join([*(one["reason"] for one in given), question])
        return [*others, {"tool": "hand_to_owner", "key": f"hand_to_owner:{hash_of(reason)[:12]}", "reason": reason}]

    def _hand_over(self, job: Job, result: dict) -> None:
        question = self._open_question(job)
        super()._hand_over(job, {**result, "end": f"{result['end']}. {question}"} if question else result)

    def _waits(self, job: Job, why: str, *, models: bool = False) -> None:
        """An outage is told once for all jobs. From its second try on, the owner also hears whose question waits."""
        super()._waits(job, why, models=models)
        if job.tries >= 1 and (question := self._open_question(job)):
            self._exit.item(job.id, f"{self._office.name(job.person)} waits. {question} We go on trying.", once="no answer yet")

    # --- what a rule of the brief wants the owner to know ---

    def _ruled_out(self, job: Job, kept: list[dict]) -> dict | None:
        """Who has ruled out what this mail asks for: to pay less. Nobody reads that who wants silence or said no to all of it."""
        if any(one["tool"] in ("opt_out", "forget_me", "decline") for one in kept) or self._office.contacts.left_alone(job.person, job.team):
            return None
        return self._exit.less_is_ruled_out(job.event)

    def _pays_less(self, job: Job, kept: list[dict]) -> str | None:
        """Why such a company is with the owner. Without an amount and the word for it, because the CRM record takes neither."""
        if any(one["tool"] == "pilot" and "proposal" in one for one in kept) or not (no := self._ruled_out(job, kept)):
            return None
        return f"they ask about paying less than the price in force, and {no['by']} has refused that already. The price in force is still open to them"

    def _for_the_owner(self, job: Job, kept: list[dict]) -> str | None:
        """What the owner has to hear about this mail, although the agent did not say so. Works out the same after a crash."""
        done = {one["tool"] for one in kept}
        if done & {"hand_to_owner", "opt_out", "forget_me"} or self._office.contacts.left_alone(job.person, job.team):
            return None  # the owner has it already, or they want silence
        if words := self._exit.order_taken_back(job.event):
            return f"they take their pilot order back: \"{words[:300]}\". If it waits for you, it does not go out any more, also after a yes. If the CRM has it already, only you can stop it"
        theirs = self._theirs(job)
        if why := self._pays_less(job, kept):
            return why
        answer = " ".join(one["proposal"].get("text", "") for one in kept if one["tool"] == "reply" and "proposal" in one)
        rule = next((f"Rule {id} of the brief: \"{rule['text']}\"" for id, rule in sorted(self._office.live.all("rule").items()) if _TO_THE_OWNER.search(rule["text"]) and _WE_LACK.search(rule["text"])), None)
        if rule and (lacked := self._what_we_lack(answer, theirs)):
            return f"they ask for something that we do not have ({', '.join(lacked)}). {rule} Their words: \"{theirs[:500]}\""
        return None

    def _limits(self) -> list[dict]:
        return [limit for product in self._office.live.all("product").values() for limit in product["limits"]]

    def _limits_asked(self, theirs: str) -> list[dict]:
        """What they ask for and what stands on the list of what we may not claim."""
        asked = [sentence for sentence in _SENTENCES.split(theirs) if _ASKS.search(sentence) and not _NOT.search(sentence)]
        return [limit for limit in self._limits() if any(listed(limit["words"], sentence) for sentence in asked)]

    def _what_we_lack(self, answer: str, theirs: str) -> list[str]:
        """Said no to in our answer, or asked for in their mail and on the list of what we may not claim."""
        asked = self._limits_asked(theirs)
        found = [limit["words"][0] for limit in self._limits() if limit["sentence"] != "no_evidence" and limit["sentence"] in answer or limit in asked]
        return list(dict.fromkeys(found)) or (["we have no evidence for it"] if "{{no_evidence}}" in answer else [])
