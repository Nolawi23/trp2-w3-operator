"""The agents in a run of Sim Hours. They are the same as in our own market. Five things differ, because the runs with real models showed that they are needed:

the tool for a mail names the slots of its template, an answer to our question does not start the next question, nobody plans
what code gives out, a first mail that did not work out gets one more attempt, and nobody names an approval that no rule asks for.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from gatehouse.agents.crew import Crew
from gatehouse.agents.job import Job
from gatehouse.agents.loop import Loop
from gatehouse.agents.tools import Desk, Outcome


_APPROVAL = re.compile(r"\{\{\s*needs_owner\s*\}\}|\bapprov(?:al|es?|ed|ing)\b|\bsign(?:s|ed)?[\s-]?off\b|\bpermission\b|\bgo-ahead\b", re.IGNORECASE)
_NO_APPROVAL = re.compile(r"\b(?:no|without(?:\s+any)?|not\s+need(?:\s+any)?)\s+(?:\w+\s+)?(?:approval|sign[\s-]?off|permission)\b", re.IGNORECASE)
_ORDER = re.compile(r"\b(?:pilots?|order(?:s|ed|ing)?)\b", re.IGNORECASE)


class WorldDesk(Desk):
    def shown(self) -> list[dict]:
        """Observed: a model that sees only "one text for every slot" leaves slots out, because Gemini shows it no field without a name."""
        return [self._with_slots(tool) if tool["name"] == "mail" else self._with_the_rule(tool) if tool["name"] == "pilot" else tool for tool in super().shown()]

    def _with_the_rule(self, tool: dict) -> dict:
        what = "Order a pilot for this team, after they clearly said yes to it. Name what they want changed, and the week in which it starts, like week-2. "
        if self._orders_wait():
            return {**tool, "description": what + "It waits for the owner, because a rule asks for it. Tell them so with {{needs_owner}}."}
        return {**tool, "description": what + "It goes out at once at the price in force, and the owner does not have to approve it. Confirm it in your reply, and name no approval."}

    def _orders_wait(self) -> bool:
        return any(rule.get("type") == "needs_approval" and "pilot" in rule["values"]["kinds"] for rule in self.files.live.all("rule").values())

    async def take(self, calls: list[dict]) -> list[Outcome]:
        """An order before the answer that speaks of it, whichever the model named first."""
        self._now = {call["name"] for call in calls}
        turn = sorted(range(len(calls)), key=lambda n: calls[n]["name"] != "pilot")
        outcomes = dict(zip(turn, await super().take([calls[n] for n in turn]), strict=True))
        return [outcomes[n] for n in range(len(calls))]

    async def _reply(self, text: str, claims: list[str], promises: list[dict] | None = None) -> Outcome:
        if wrong := self._approval_that_nobody_asks_for(text):
            return Outcome(False, f"write again: {wrong}")
        return await super()._reply(text, claims, promises)

    def _approval_that_nobody_asks_for(self, text: str) -> str | None:
        """Observed: an order was out, and the lead read that the owner still had to approve it."""
        if not _APPROVAL.search(_NO_APPROVAL.sub(" ", text)):
            return None
        with_the_owner = self._now | {one["tool"] for one in self.kept.values()}
        if "discount_request" in with_the_owner or self.files.store.one("SELECT 1 FROM approvals WHERE team = ? AND state = 'open'", self.job.team):
            return None
        orders = [one["proposal"] for one in self.kept.values() if one["tool"] == "pilot" and "proposal" in one]
        if any(self.files.try_out(order, self.job).status == "waiting" for order in orders) or self._orders_wait():
            return None
        if orders:
            return "this order goes out at once at the price in force, and nobody has to approve it. Confirm it, and say nothing about an approval"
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
        return not (name == "ask" and (self.job.event or "").endswith((":answer", ":rule"))) and super()._applies(name)


class WorldLoop(Loop):
    def _desk(self, job: Job, record: dict, state: Any) -> WorldDesk:
        return WorldDesk(self._files, job, record, kept=dict(state["kept"]), wrong_quotes=state["wrong_quotes"], loaded=list(state["loaded"]))


class WorldCrew(Crew):
    def join(self, run: Any) -> None:
        super().join(run)
        self.loop = WorldLoop(self.files, self.gateway, self.reviewer, self.loop._path, self._at)

    def triggers(self) -> Iterable[tuple[str, dict]]:
        """No plan: `Session._first_mails` gives every new lead its first mail, and follow-ups are due by the rules."""
        return [(id, trigger) for id, trigger in super().triggers() if trigger.get("due") != "plan"]

    async def _carry_out(self, job: Job, result: dict) -> None:
        if job.kind == "task" and job.task.get("step") == 1 and job.attempt == 1 and result["end"] != "enough":
            return await self._once_more(job, "; ".join(result["reasons"]) or result["end"])
        await super()._carry_out(job, result)
