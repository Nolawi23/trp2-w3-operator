"""A run whose agents have models that a test writes itself. Everything else is the real program: gateway, loop, reviewer, core."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from gatehouse import registry
from gatehouse.agents.crew import Crew
from gatehouse.agents.gateway import Gateway
from gatehouse.agents.providers import Answer, Fault
from gatehouse.agents.spend import Spend
from gatehouse.config import JOBS, REGISTRY_DIR
from gatehouse.reads import LocalReads
from market import MONDAY, Market

FAST_JOBS = replace(JOBS, call_gives_up_s=1, short_wait_s=0.02, rest_s=0.05, read_gives_up_s=0.5)
FILES = registry.load(REGISTRY_DIR)
QUIET = registry.load(REGISTRY_DIR)  # the lead neither asks first nor plans, so a test sees only what it is about
QUIET.entries["agent"]["lead"] = {**FILES.get("agent", "lead"), "triggers": [trigger for trigger in FILES.get("agent", "lead")["triggers"] if "due" not in trigger]}
DOWN = Fault("HTTP 503: overloaded", status=503)


def use(name, **args):
    """One tool call."""
    return name, args


class Models:
    """Stands in for every provider. `says[agent]` is a list with one answer per question, and the last one stays, or a function of the request.

    An answer is a list of tool calls, a text, or a fault. The reviewer finds everything fine unless a test says otherwise.
    """

    def __init__(self, **says):
        self.says, self.asked, self.out = says, [], set()  # out: models that do not answer

    async def answer(self, candidate, request):
        if candidate["model"] in self.out or "all" in self.out:
            raise DOWN
        self.asked.append((request.agent, candidate["model"], request))
        said = self.says.get(request.agent, [use("nothing_to_do", reason="nothing fits")] if request.tools else '{"problems": []}')
        if callable(said):
            said = said(request)
        elif isinstance(said, list) and said and not isinstance(said[0], tuple):
            said = said.pop(0) if len(said) > 1 else said[0]
        if isinstance(said, Exception):
            raise said
        numbers = {"tokens_in": sum(len(str(m)) for m in request.messages) // 4, "tokens_out": 50}
        if isinstance(said, str):
            return Answer(text=said, raw={"content": said}, **numbers)
        calls = [{"id": f"c{len(self.asked)}-{n}", "name": name, "args": args} for n, (name, args) in enumerate(said)]
        return Answer(calls=calls, raw={"tool_calls": [name for name, _ in said]}, **numbers)

    def count(self, agent):
        return sum(one == agent for one, _, _ in self.asked)

    def seen(self, agent, n=-1):
        """Everything that an agent was shown in one question."""
        request = [request for one, _, request in self.asked if one == agent][n]
        return request.system + "\n" + "\n".join(message.get("text") or "" for message in request.messages)

    def told(self, agent, n=-1):
        """What the tools answered before this question."""
        request = [request for one, _, request in self.asked if one == agent][n]
        return [message["text"] for message in request.messages if message["role"] == "tool"]

    def tools(self, agent, n=-1):
        request = [request for one, _, request in self.asked if one == agent][n]
        return {tool["name"] for tool in request.tools}


class Office(Market):
    """The market with agents. `models` decides what they say."""

    def __init__(self, folder, models=None, *, reads=True, timing=FAST_JOBS, cap=1.0, files=None, **options):
        self.models = models or Models()
        self.spend = Spend(Path(folder) / "spend.db", cap, lambda: 1_766_646_000.0)
        self.reads = LocalReads(lambda: self.run.clock.now()) if reads is True else reads
        gateway = Gateway({name: self.models for name in ("gemini", "groq", "openrouter")}, self.spend, timing=timing, pause=False)
        self.crew = Crew(gateway, self.reads or None)
        super().__init__(folder, files=files or QUIET, crew=self.crew, **options)

    async def close(self):
        await super().close()
        self.spend.close()

    def jobs(self, state=None):
        rows = [dict(row) for row in self.run.store.every("SELECT * FROM jobs ORDER BY n")]
        return [row for row in rows if state in (None, row["state"])]

    def outcome(self, n=-1):
        return json.loads(self.jobs("done")[n]["outcome"])

    def handled(self, event):
        return self.run.store.one("SELECT handled_at FROM events WHERE id = ?", event)["handled_at"] is not None


async def office(folder, models=None, now=MONDAY, **options):
    return await Office(folder, models, **options).open(now)
