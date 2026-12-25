# Ported from my Week 2 harness (relay.py), commit e4a03cdc
# Changed since: no front door or Week 2 store, repeats handled by Once, captures, stops on a refused key, a reply is
# sent in several copies until the relay confirms one, a hanging poll is given up.
"""Relay loop: endpoint_inbox_next, endpoint_inbox_ack and the answer with endpoint_reply."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Coroutine
from typing import Any, Protocol

import httpx

from gatehouse.config import RELAY, RELAY_URL, RelayTiming
from gatehouse.transport.backoff import backoff_delay
from gatehouse.transport.captures import Captures
from gatehouse.transport.mcp_client import MCPHttpClient
from gatehouse.transport.redaction import redact_string, remember_secret, remember_secrets_in, sanitize_relay_output
from gatehouse.transport.store import Once, ProbeStore

logger = logging.getLogger(__name__)

_FINAL_WORDS = ("accepted", "duplicate", "expired")  # the relay's last word on a reply
_REFUSED = "The relay refused the key (HTTP 401 or 403)."


class CallError(Exception):
    """A structured error for the caller, sent as the relay's `error` object."""

    def __init__(self, code: str, message: str) -> None:
        self.code, self.message = code, message
        super().__init__(f"{code}: {message}")


class RelayAuthError(RuntimeError):
    """The relay refused our key. Trying again cannot help."""


class Handler(Protocol):
    async def dispatch_call(self, tool: str, args: dict[str, Any], *, run_id: str | None) -> dict[str, Any]: ...
    async def handle_health(self) -> dict[str, Any]: ...
    async def handle_probe(self, payload: dict[str, Any]) -> dict[str, Any]: ...
    async def handle_webhook(self, item: dict[str, Any]) -> dict[str, Any]: ...
    def after_reply(self, tool: str, args: dict[str, Any]) -> None: ...
    async def aclose(self) -> None: ...


def extract_call(item: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """(tool, arguments) of an envelope. Week 2 envelopes used `tool` and `args`."""
    tool = next((v.strip() for k in ("tool", "name") if isinstance(v := item.get(k), str) and v.strip()), "")
    args = next((v for k in ("args", "arguments", "input") if isinstance(v := item.get(k), dict)), {})
    return tool, args


def _until_deadline(item: dict[str, Any], default_s: float) -> float:
    """Seconds left until the item's deadline, by this Mac's clock."""
    deadline_ms = item.get("deadline_ms")
    if isinstance(deadline_ms, (int, float)) and not isinstance(deadline_ms, bool):
        return deadline_ms / 1000 - time.time()
    return default_s


def _is_refused_key(exc: Exception) -> bool:
    return "MCP HTTP 401" in str(exc) or "MCP HTTP 403" in str(exc)


class RelayWorker:
    def __init__(self, handler: Handler, store: ProbeStore, captures: Captures, *, relay_key: str,
                 transport: httpx.AsyncBaseTransport | None = None, timing: RelayTiming = RELAY) -> None:
        remember_secret(relay_key)
        self.handler, self.store, self.captures, self.timing = handler, store, captures, timing
        self.client = MCPHttpClient(RELAY_URL, bearer_token=relay_key, transport=transport)
        self._once = Once(store)
        self._stop = asyncio.Event()
        self.nothing_waits = asyncio.Event()  # set once a poll found the inbox empty: everything that waited there is taken
        self._tasks: set[asyncio.Task[None]] = set()

    def stop(self) -> None:
        self._stop.set()

    async def run_forever(self) -> None:
        """Serve until stop() is called or the relay refuses the key."""
        serve, stop = asyncio.create_task(self._serve()), asyncio.create_task(self._stop.wait())
        try:
            await asyncio.wait({serve, stop}, return_when=asyncio.FIRST_COMPLETED)
            if serve.done():
                serve.result()
        finally:
            # An item cut off here was not acknowledged, so the relay offers it again.
            serve.cancel()
            stop.cancel()
            await asyncio.gather(serve, stop, return_exceptions=True)
            await self.aclose()

    async def aclose(self) -> None:
        if self._tasks:
            _, late = await asyncio.wait(set(self._tasks), timeout=10)
            for task in late:
                task.cancel()
            await asyncio.gather(*late, return_exceptions=True)
        await self.handler.aclose()
        await self.client.aclose()
        self.store.close()

    async def _serve(self) -> None:
        await self._retrying(self._connect, once=True)
        refused = False
        try:
            async with asyncio.TaskGroup() as group:
                for _ in range(self.timing.polls):
                    group.create_task(self._retrying(self.poll_once))
        except* RelayAuthError:
            refused = True
        if refused:
            raise RelayAuthError(_REFUSED)

    async def _retrying(self, step: Any, *, once: bool = False) -> None:
        """Repeat a step (or do it once), waiting longer after each failure in a row."""
        failures = 0
        while True:
            try:
                await step()
                failures = 0
                if once:
                    return
            except Exception as exc:
                if _is_refused_key(exc):
                    raise RelayAuthError(_REFUSED) from None
                failures += 1
                delay = backoff_delay(failures, cap_s=self.timing.poll_retry_cap_s)
                logger.warning("Relay %s failed (%s: %s), next try in %.1f s", step.__name__.strip("_"),
                               type(exc).__name__, redact_string(str(exc))[:200], delay)
                await asyncio.sleep(delay)

    async def _connect(self) -> None:
        tools = await self.client.list_tools()
        logger.info("Relay connected. Its tools: %s. Waiting for items.", [t.get("name") for t in tools])

    async def poll_once(self) -> None:
        """Take one item from the inbox and answer it in the background."""
        try:
            async with asyncio.timeout(self.timing.poll_gives_up_s):
                result = await self.client.call_tool("endpoint_inbox_next", {"wait_s": self.timing.poll_wait_s},
                                                     retry_on_404=True)
        except TimeoutError:
            logger.warning("A poll hung for %.0f s and was given up", self.timing.poll_gives_up_s)
            return  # the next poll starts at once, on another connection
        item = result.get("item") if isinstance(result, dict) else None
        if not isinstance(item, dict):
            if isinstance(result, dict):
                self.nothing_waits.set()
            return
        remember_secrets_in(item)  # before anything is logged or saved
        message_id = item.get("message_id")
        if not isinstance(message_id, str) or not message_id:
            logger.warning("Item without message_id skipped, keys=%s", sorted(item))
            return
        # Answer first and acknowledge at the same time: a 5 s call must not wait for the acknowledgement.
        self._spawn(self.handle_item(item, message_id))
        self._spawn(self._ack(message_id))

    def _spawn(self, work: Coroutine[Any, Any, None]) -> None:
        async def guarded() -> None:
            try:
                await work
            except Exception as exc:
                logger.warning("Relay task failed (%s: %s)", type(exc).__name__, redact_string(str(exc))[:200])

        task = asyncio.create_task(guarded())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _ack(self, message_id: str) -> None:
        await self.client.call_tool("endpoint_inbox_ack", {"message_id": message_id}, retry_on_404=True)

    async def handle_item(self, item: dict[str, Any], message_id: str) -> None:
        began = time.monotonic()
        tool, args = extract_call(item)
        capture = self.captures.received(item, tool)
        try:
            self.store.log_item(item)
        except Exception as exc:
            logger.warning("Item not logged (%s)", type(exc).__name__)

        reply, is_repeat = await self._once.run(f"msg:{message_id}", lambda: self._answer(item, tool, args))
        handled_ms = round((time.monotonic() - began) * 1000, 1)
        said, copies = await self._send_reply(item, message_id, reply)
        reply_ms = round((time.monotonic() - began) * 1000, 1)
        self.captures.answered(capture, reply=reply, repeated_message=is_repeat, handled_ms=handled_ms,
                               reply_ms=reply_ms, relay_said=said, copies=copies)
        if said not in _FINAL_WORDS:
            logger.warning("Reply to %s %s not confirmed by the relay: %d copies in %.1f s, last word: %s",
                           item.get("kind"), tool or "-", copies, reply_ms / 1000, said)
            return
        logger.info("%s %s answered in %.0f ms%s%s, relay said %s", item.get("kind"), tool or "-", reply_ms,
                    " (repeat)" if is_repeat else "", f" ({copies} copies)" if copies > 1 else "", said)
        if "output" in reply and said != "expired":
            self.handler.after_reply(tool, args)

    async def _answer(self, item: dict[str, Any], tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """{"output": ...} or {"error": ...}. Never raises, so every item gets an answer."""
        try:
            return {"output": sanitize_relay_output(await self._dispatch(item, tool, args))}
        except CallError as exc:
            return {"error": {"code": exc.code, "message": redact_string(exc.message)[:500]}}
        except Exception as exc:
            logger.error("Handling %s failed (%s: %s)", tool, type(exc).__name__, redact_string(str(exc))[:500])
            return {"error": {"code": "internal_error", "message": type(exc).__name__}}

    async def _dispatch(self, item: dict[str, Any], tool: str, args: dict[str, Any]) -> dict[str, Any]:
        kind = item.get("kind")
        run_id = item.get("run_id")
        run_id = run_id if isinstance(run_id, str) and run_id else None
        if kind == "call" or (kind == "health" and tool == "status"):
            return await self.handler.dispatch_call(tool, args, run_id=run_id)
        if kind == "health":
            return await self.handler.handle_health()
        if kind == "probe":
            payload = item.get("payload")
            return await self.handler.handle_probe(payload if isinstance(payload, dict) else args or item)
        if kind == "webhook":
            return await self.handler.handle_webhook(item)
        raise CallError("unsupported_kind", f"Unsupported item kind: {kind!r}")

    async def _send_reply(self, item: dict[str, Any], message_id: str, reply: dict[str, Any]) -> tuple[str, int]:
        """Send copies of the reply until the relay gives a final word. Returns (its last word, copies sent).

        One lost packet must not cost us the answer to a call with a 5 s limit, so a new copy starts while the
        older ones are still running. A second copy is harmless: the relay answers "duplicate".
        """
        timing, now = self.timing, time.monotonic()
        # The first copy always gets its full time: only the relay's clock can say that we are too late.
        end = now + max(_until_deadline(item, timing.reply_default_limit_s) + timing.reply_after_deadline_s,
                        timing.reply_copy_gives_up_s)
        next_copy, sent, last_word = now, 0, "no answer"
        running: set[asyncio.Task[str]] = set()
        try:
            while (now := time.monotonic()) < end:
                room = len(running) < timing.reply_copies
                if room and now >= next_copy:
                    running.add(asyncio.create_task(self._send_copy(message_id, reply)))
                    sent += 1
                    next_copy = now + timing.reply_again_s
                    continue
                pause = (min(next_copy, end) if room else end) - now
                if not running:
                    await asyncio.sleep(pause)
                    continue
                done, running = await asyncio.wait(running, timeout=pause, return_when=asyncio.FIRST_COMPLETED)
                for copy in done:
                    last_word = copy.result()
                    if last_word in _FINAL_WORDS:
                        return last_word, sent
            return last_word, sent
        finally:
            for copy in running:
                copy.cancel()
            await asyncio.gather(*running, return_exceptions=True)

    async def _send_copy(self, message_id: str, reply: dict[str, Any]) -> str:
        """Send the reply once. Returns the relay's word, or what went wrong."""
        try:
            async with asyncio.timeout(self.timing.reply_copy_gives_up_s):
                said = await self.client.call_tool("endpoint_reply", {"message_id": message_id, **reply},
                                                   retry_on_404=True)
        except Exception as exc:
            return redact_string(f"{type(exc).__name__} {exc}".strip())[:200]
        return str(said.get("status") if isinstance(said, dict) else said)
