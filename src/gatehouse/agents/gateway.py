"""The one way to a model. It picks the model, keeps the limits of the owner and of the provider, and writes down every call.

The limits of the owner count at list price, because a free model would never reach them. Real money has its own cap.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from datetime import timedelta

from gatehouse.agents.providers import Answer, Fault, Provider, Request
from gatehouse.agents.spend import Spend
from gatehouse.config import JOBS, JobTiming
from gatehouse.core.clock import stamp
from gatehouse.core.office import Office

ONLY_PEOPLE_FROM = 0.8  # of the day's limit: from here on only answers to people still run


class NoAnswer(Exception):
    """No model answers at the moment. The job waits."""


class Moved(Exception):
    """The model that began this job is out. Another one cannot go on with its messages, so the attempt starts again."""


class TimeIsUp(Exception):
    """The job has to give control back. It goes on from its checkpoint."""


class Stopped(Exception):
    """The kill switch is on."""


class BudgetUsed(Exception):
    def __init__(self, why: str, until: str):
        super().__init__(why)
        self.until = until  # virtual time


class Gateway:
    def __init__(self, providers: dict[str, Provider], spend: Spend, *, timing: JobTiming = JOBS, pause: bool = True, clock: Callable[[], float] = time.monotonic, only: str | None = None):
        """`only`: one provider alone. Then its own list in the registry counts, and no other."""
        self._providers, self.spend, self.timing, self._pause, self.clock, self._list = providers, spend, timing, pause, clock, f"{only}_only" if only else "candidates"
        self._turns: dict[str, asyncio.Lock] = {}
        self._last: dict[str, float] = {}
        self._rests: dict[str, float] = {}  # model -> until when it stands at the end of the line

    def join(self, office: Office, stopped: Callable[[], bool]) -> None:
        self._office, self._store, self._stopped = office, office.store, stopped

    async def ask(self, model_class: str, request: Request, *, by: str | None = None, until: float | None = None, for_people: bool = False) -> Answer:
        """One answer. `by`: the model that began this job. `until`: when control has to go back."""
        faults = []
        for candidate in self._in_line(model_class):
            id = f"{candidate['provider']}/{candidate['model']}"
            if by not in (None, id):
                continue
            for last_try in (False, True):
                self._may_ask(request, for_people)
                if why := self._out(candidate, id):
                    faults.append(f"{id}: {why}")
                    break
                try:
                    return await self._one_call(model_class, candidate, id, request, until)
                except Fault as fault:
                    faults.append(f"{id}: {fault}")
                    if fault.daily:
                        self.spend.mark_used_up(id, fault.wait_s)
                    wait = self.timing.busy_wait_s if by and fault.wait_s is None and (fault.status or 0) >= 500 else fault.wait_s
                    if last_try or fault.daily or wait is None or wait > self.timing.short_wait_s:
                        self._rests[id] = self.clock() + self.timing.rest_s
                        break
                    await self._wait(wait, until)
        if by:
            raise Moved("; ".join(faults) or f"{by} is no candidate any more")
        raise NoAnswer("; ".join(faults) or f"the class '{model_class}' has no model that we can use")

    # --- may we? ---

    def _in_line(self, model_class: str) -> list[dict]:
        entry = self._office.live.get("model", model_class)
        return sorted(entry.get(self._list, ()) if entry else (), key=lambda c: self._rests.get(f"{c['provider']}/{c['model']}", 0) > self.clock())

    def _out(self, candidate: dict, id: str) -> str | None:
        return "we have no key for it" if candidate["provider"] not in self._providers else "its limit of the day is used up" if self.spend.used_up(id) else None

    def _may_ask(self, request: Request, for_people: bool) -> None:
        if self._stopped():
            raise Stopped
        now = self._office.clock.now()
        day, tomorrow = f"{now:%Y-%m-%d}", stamp((now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0))
        spent = self.spent(day)
        for _, rule in sorted(self._office.live.all("rule").items()):
            if rule.get("type") == "spend_limit":
                limit = rule["values"]["cents_per_day"]
                if spent >= limit:
                    raise BudgetUsed(f"rule {rule['id']}: the models have used up the {limit / 100:g} {self._office.live.owner['currency']} of this day", tomorrow)
                if not for_people and spent >= limit * ONLY_PEOPLE_FROM:
                    raise BudgetUsed(f"rule {rule['id']}: the rest of this day's limit is kept for answers to people", tomorrow)
        agent = self._office.live.get("agent", request.agent)
        if agent and self.spent(day, request.agent) >= agent["budget_cents_per_day"]:
            raise BudgetUsed(f"the agent '{request.agent}' has used up its budget of this day", tomorrow)

    def spent(self, day: str, agent: str | None = None) -> float:
        """In cents, at list price."""
        return self._store.one("SELECT coalesce(sum(list_cents), 0) AS cents FROM model_calls WHERE day = ? AND (? IS NULL OR agent = ?)", day, agent, agent)["cents"]

    # --- one call ---

    async def _one_call(self, model_class: str, candidate: dict, id: str, request: Request, until: float | None) -> Answer:
        await self._my_turn(id, candidate.get("pause_s", 0) if self._pause else 0, until)
        if self._stopped():  # it may have come while we waited
            raise Stopped
        reserved = None
        if candidate["paid"]:
            size = sum(len(str(part)) for part in (request.system, request.messages, request.tools)) / 2  # more than the real number of tokens
            most = (size * candidate["usd_in"] + (request.max_tokens + candidate.get("thinking_tokens", 0)) * candidate["usd_out"]) / 1e6
            if (reserved := self.spend.reserve(self._office.run_id, id, most)) is None:
                raise Fault(f"it costs real money, and the cap of ${self.spend.cap_usd:.2f} does not allow another call")
        begun, room = self.clock(), None if until is None else until - self.clock()
        limit = self.timing.call_gives_up_s if room is None else min(self.timing.call_gives_up_s, room)
        try:
            async with asyncio.timeout(limit):
                answer = await self._providers[candidate["provider"]].answer(candidate, request)
        except TimeoutError:
            self._book(model_class, candidate, id, request, Answer(), self.clock() - begun, "no answer in time")
            if limit < self.timing.call_gives_up_s:
                raise TimeIsUp from None  # that was our own hurry, not a fault of the model
            raise Fault(f"no answer in {limit:g} s") from None
        except Fault as fault:
            self._book(model_class, candidate, id, request, Answer(), self.clock() - begun, str(fault))
            if reserved and fault.status:  # it answered, so it did not work for us
                self.spend.settle(reserved, 0)
            raise
        answer.by = id
        answer.list_cents = (answer.tokens_in * candidate["usd_in"] + answer.tokens_out * candidate["usd_out"]) / 1e4
        paid = 0.0 if not candidate["paid"] else answer.paid_usd if answer.paid_usd is not None else answer.list_cents / 100
        if reserved:
            self.spend.settle(reserved, paid)
        self._rests.pop(id, None)
        self._book(model_class, candidate, id, request, answer, self.clock() - begun, "answered", paid * 100)
        return answer

    async def _my_turn(self, id: str, pause_s: float, until: float | None) -> None:
        """Two calls to one model keep their distance, so that we stay under its limit per minute."""
        async with self._turns.setdefault(id, asyncio.Lock()):
            if pause_s and id in self._last:
                await self._wait(self._last[id] + pause_s - self.clock(), until)
            elif until is not None and self.clock() >= until:
                raise TimeIsUp
            self._last[id] = self.clock()

    async def _wait(self, seconds: float, until: float | None) -> None:
        if until is not None and self.clock() + max(seconds, 0) >= until:
            raise TimeIsUp
        if seconds > 0:
            await asyncio.sleep(seconds)

    def _book(self, model_class: str, candidate: dict, id: str, request: Request, answer: Answer, seconds: float, outcome: str, paid_cents: float = 0.0) -> None:
        agent, now = self._office.live.get("agent", request.agent), self._office.clock.now()
        self._store.add(
            "model_calls", job=request.job, agent=request.agent, agent_version=agent["version"] if agent else None, **{"class": model_class}, provider=candidate["provider"], model=candidate["model"],
            tokens_in=answer.tokens_in, tokens_out=answer.tokens_out, paid_cents=paid_cents, list_cents=answer.list_cents, day=f"{now:%Y-%m-%d}", at=stamp(now), seconds=round(seconds, 3), outcome=outcome,
        )
        self._office.trace.write(
            "model call", trigger=request.job, agent=request.agent, agent_version=agent["version"] if agent else None, context=list(request.sources), model=id, model_class=model_class,
            tokens={"in": answer.tokens_in, "out": answer.tokens_out}, cost_cents=round(answer.list_cents, 5), paid_cents=round(paid_cents, 5), seconds=round(seconds, 3), reason=outcome,
        )
