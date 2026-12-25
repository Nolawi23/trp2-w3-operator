"""The agents in a run of Sim Hours. They are the same as in our own market. Four things differ, because the first run with real models showed that they are needed:

the tool for a mail names the slots of its template, an answer to our question does not start the next question, nobody plans
what code gives out, and a first mail that did not work out gets one more attempt.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from gatehouse.agents.crew import Crew
from gatehouse.agents.job import Job
from gatehouse.agents.loop import Loop
from gatehouse.agents.tools import Desk


class WorldDesk(Desk):
    def shown(self) -> list[dict]:
        """Observed: a model that sees only "one text for every slot" leaves slots out, because Gemini shows it no field without a name."""
        return [self._with_slots(tool) if tool["name"] == "mail" else tool for tool in super().shown()]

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
