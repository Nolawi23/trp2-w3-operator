"""The one place that calls a tool of the world.

Every shape named here was observed in the practice runs of 25 December: an answer comes in a frame
`{ok, data: {status, replayed, response, tool}, error, grade}`; a refusal is `ok: true` with `status: "error"` inside;
an unknown person comes as an error of the tool with a code.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from gatehouse.doors.base import NoAnswer, NotTaken
from gatehouse.transport.mcp_client import MCPError, MCPHttpClient, MCPRpcError, MCPToolError
from gatehouse.transport.redaction import redact_string, remember_secret

QUESTION = "ask_person"
# Observed: slot_unknown, lead_unknown, persona_unknown, channel_unknown, invalid_stage_transition, approval_required,
# owner_decision_required, person_opted_out. Assumed: other names of the same kinds. A word that we do not know may get better.
_FOR_GOOD = re.compile(r"unknown|invalid|required|opted_out|taken|not_allowed|forbidden|unauthori[sz]ed|denied|mismatch|closed|below|exceeds|not_found|unsupported|conflict")
_MAY_GET_BETTER = re.compile(r"unavailable|rate|quota|busy|timeout|retry|internal")
_NOT_LIKE_THAT = (-32601, -32602)  # JSON-RPC: no such tool, or wrong arguments. It did not run.


@dataclass(frozen=True)
class WorldTiming:
    call_gives_up_s: float = 8
    question_gives_up_s: float = 60  # observed: 20 s for one, 37 s on average in a row. The world works on it to the end, also when we give up, and until then no other call gets an answer. So 25 s would cost us the next calls
    at_once: int = 6


class Refused(NotTaken):
    """The world said no, so nothing was done. `for_good`: the same call will be refused again."""

    def __init__(self, reason: str, detail: str = "", replayed: bool = False) -> None:
        self.reason, self.detail, self.replayed = reason, detail, replayed
        self.for_good = bool(_FOR_GOOD.search(reason)) and not _MAY_GET_BETTER.search(reason)
        super().__init__(redact_string(f"{reason}: {detail}" if detail else reason))


class Answer(dict):
    """What the service said. `replayed`: it said so before, under the same key."""

    replayed = False


class Halted(NotTaken):
    """The run is stopped, so this call never started."""


class WorldClient:
    def __init__(self, url: str, token: str, *, transport: httpx.AsyncBaseTransport | None = None, timing: WorldTiming = WorldTiming()) -> None:
        remember_secret(token)
        # The line stays open longer than our own limits, so that it is always we who give up. Until then the client may
        # repeat a call by itself after a broken line or a 503, with the same arguments and so with the same key; a question never.
        patience = httpx.Timeout(connect=5, read=timing.question_gives_up_s + 30, write=15, pool=15)
        self._client = MCPHttpClient(url, bearer_token=token, transport=transport, timeout=patience)
        self._timing = timing
        self._turn = asyncio.Condition()
        self._waiting = self._running = 0  # calls that are no question
        self._asking = False
        self._halted = asyncio.Event()
        self.ended = False  # the world says that the run is over

    async def call(self, tool: str, *, check: Callable[[], None] | None = None, **args: Any) -> Answer:
        """The answer without its frame. Raises `Refused` when surely nothing was done, `NoAnswer` when nobody knows.

        `check` runs when the turn has come, directly before the request. What it raises keeps the call from leaving.
        """
        question = tool == QUESTION
        await self._wait_for_turn(question)
        try:
            if check:
                check()
            return await self._within(self._timing.question_gives_up_s if question else self._timing.call_gives_up_s, tool, args)
        finally:
            async with self._turn:
                if question:
                    self._asking = False
                else:
                    self._running -= 1
                self._turn.notify_all()

    async def _wait_for_turn(self, question: bool) -> None:
        """The world answers one call of a run after another and a question takes 20 s (observed), so a question goes alone
        and only when nothing else waits. A call that waits for it has not started its own time yet."""
        async with self._turn:
            if question:
                await self._turn.wait_for(lambda: self._halted.is_set() or not (self._asking or self._running or self._waiting))
            else:
                self._waiting += 1
                try:
                    await self._turn.wait_for(lambda: self._halted.is_set() or not (self._asking or self._running >= self._timing.at_once))
                finally:
                    self._waiting -= 1
                    self._turn.notify_all()
            if self._halted.is_set():
                raise Halted("the run has stopped")
            if question:
                self._asking = True
            else:
                self._running += 1

    async def _within(self, limit_s: float, tool: str, args: dict[str, Any]) -> Answer:
        call = asyncio.ensure_future(self._client.call_tool(tool, args))
        halted = asyncio.ensure_future(self._halted.wait())
        try:
            # A question changes nothing in the world, so a halt cuts it off. A write that is under way gets its answer.
            await asyncio.wait({call, halted} if tool == QUESTION else {call}, timeout=limit_s, return_when=asyncio.FIRST_COMPLETED)
            if not call.done():
                raise NoAnswer(f"{tool}: " + ("the run has stopped" if self._halted.is_set() else f"no answer in {limit_s:g} s"))
            return self._read(tool, call)
        finally:
            for one in (call, halted):
                one.cancel()
            await asyncio.gather(call, halted, return_exceptions=True)

    def _read(self, tool: str, call: asyncio.Future[Any]) -> Answer:
        try:
            return _answer(tool, call)
        except Refused as no:
            if no.reason != "run_ended":
                raise
            self.ended = True  # observed: every tool says so after the end
            self.halt()
            raise Halted("the run has ended") from None

    def halt(self) -> None:
        """From now on nothing starts, and what still waits for its turn ends."""
        self._halted.set()
        self._news = asyncio.ensure_future(self._tell())  # kept, so that it is not collected before it ran

    async def _tell(self) -> None:
        async with self._turn:
            self._turn.notify_all()

    async def quiet(self) -> None:
        """Until no call is under way. After a halt this takes no longer than the limit of one call."""
        async with self._turn:
            await self._turn.wait_for(lambda: not (self._running or self._asking))

    @property
    def halted(self) -> bool:
        return self._halted.is_set()

    async def aclose(self) -> None:
        await self._client.aclose()


def _answer(tool: str, call: asyncio.Future[Any]) -> Answer:
    try:
        frame = call.result()
    except MCPToolError as error:
        wrong = _error_in(error.raw_result)
        if wrong:
            raise Refused(*wrong) from None
        raise NoAnswer(redact_string(f"{tool}: {error}")) from None
    except MCPRpcError as error:
        if error.code in _NOT_LIKE_THAT:
            raise Refused("invalid_call", str(error)) from None
        raise NoAnswer(redact_string(f"{tool}: {error}")) from None
    except (MCPError, httpx.HTTPError) as error:
        raise NoAnswer(redact_string(f"{tool}: {type(error).__name__}: {error}")) from None
    if not isinstance(frame, dict):
        raise NoAnswer(f"{tool}: an answer without its frame")
    if frame.get("ok") is False:
        wrong = _error_in({"structuredContent": frame})
        if wrong:
            raise Refused(*wrong)
        raise NoAnswer(f"{tool}: an error without a code")
    data = frame.get("data") if "data" in frame else frame
    if not isinstance(data, dict):
        raise NoAnswer(f"{tool}: an answer without data")
    if "response" not in data:  # observed: `view`, `ask_person` and the channel tools have no inner frame
        return Answer(data)
    inside = data["response"] if isinstance(data["response"], dict) else {}
    if data.get("status") == "error" or "error" in inside:
        raise Refused(str(inside.get("error") or "refused without a reason"), str(inside.get("detail") or ""), bool(data.get("replayed")))
    answer = Answer(inside)
    answer.replayed = bool(data.get("replayed"))
    return answer


def _error_in(result: Any) -> tuple[str, str] | None:
    inside = result.get("structuredContent") if isinstance(result, dict) else None
    error = inside.get("error") if isinstance(inside, dict) else None
    if not isinstance(error, dict) or not error.get("code"):
        return None
    return str(error["code"]), str(error.get("message") or "")
