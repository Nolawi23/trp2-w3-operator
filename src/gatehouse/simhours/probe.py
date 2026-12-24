"""Contract probe: answers the five operator tools over Relay and records what Sim Hours really sends.

Start with: python -m gatehouse.simhours.probe
After a change of contract_shapes.py add --fresh: a check repeats its ids, so it would get the old first replies.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import signal
import sys
from pathlib import Path
from typing import Any

import httpx

from gatehouse import config
from gatehouse.simhours import contract_shapes as shapes
from gatehouse.simhours.world_tools import refused_host, save_world_tools
from gatehouse.transport.captures import Captures
from gatehouse.transport.redaction import redact_string
from gatehouse.transport.relay import CallError, RelayAuthError, RelayWorker
from gatehouse.transport.store import Once, ProbeStore, set_aside

logger = logging.getLogger(__name__)

STORE_FILE = "probe.db"


def _key(*parts: Any) -> str:
    """A key that cannot collide, whatever characters the ids hold."""
    return json.dumps(parts, ensure_ascii=False)


def _need_id(args: dict[str, Any], name: str) -> str:
    value = args.get(name)
    if not isinstance(value, str) or not value:
        raise CallError("invalid_input", f"{name} must be a non-empty string.")
    return value


class ProbeHandler:
    def __init__(self, store: ProbeStore, captures: Captures,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._store, self._captures, self._transport = store, captures, transport
        self._once = Once(store)
        self._worlds: dict[str, tuple[str, str]] = {}  # run -> address and door token, in memory only
        self._background: set[asyncio.Task[None]] = set()

    async def dispatch_call(self, tool: str, args: dict[str, Any], *, run_id: str | None) -> dict[str, Any]:
        """`run_id` is the envelope's, if it has one: it wins over the open run."""
        if tool == "describe":
            return shapes.describe_reply()
        if tool == "start_session":
            return await self._start_session(args)
        run = run_id or self._store.current_run() or shapes.NO_RUN
        if tool == "deliver":
            return await self._deliver(run, args)
        if tool == "status":
            return shapes.status_reply(stopped=self._store.is_stopped(run))
        if tool == "stop":
            return await self._stop(run, args)
        raise CallError("unknown_tool", f"Unknown tool: {tool!r}")

    async def handle_health(self) -> dict[str, Any]:
        return shapes.describe_reply()

    async def handle_probe(self, payload: dict[str, Any]) -> dict[str, Any]:
        echo = {k: payload[k] for k in ("challenge", "nonce", "echo") if isinstance(payload.get(k), (str, int, float))}
        return {"ok": True, "status": "ok", **echo}

    async def handle_webhook(self, item: dict[str, Any]) -> dict[str, Any]:
        return {}  # not part of this contract; the item is captured like every other

    async def _start_session(self, args: dict[str, Any]) -> dict[str, Any]:
        run = _need_id(args, "run_id")

        async def work() -> dict[str, Any]:
            self._store.open_run(run)
            world = args.get("world") if isinstance(args.get("world"), dict) else {}
            self._worlds[run] = (world.get("mcp_url"), world.get("operator_token"))
            return shapes.start_session_reply()

        return (await self._once.run(_key("start_session", run), work))[0]

    async def _deliver(self, run: str, args: dict[str, Any]) -> dict[str, Any]:
        event_id = _need_id(args, "event_id")

        async def work() -> dict[str, Any]:
            if self._store.is_stopped(run):
                return shapes.deliver_reply(event_id, stopped=True)
            return await self.on_event(run, args)

        return (await self._once.run(_key("deliver", run, event_id), work))[0]

    async def on_event(self, run_id: str, args: dict[str, Any]) -> dict[str, Any]:
        """The work for one event. The probe has none; the agent will do its work here."""
        return shapes.deliver_reply(args["event_id"])

    async def _stop(self, run: str, args: dict[str, Any]) -> dict[str, Any]:
        self._store.stop_run(run)  # first, and also when the stop_id is missing: a stop must always stop

        async def work() -> dict[str, Any]:
            return shapes.stop_reply()

        return (await self._once.run(_key("stop", run, args.get("stop_id")), work))[0]

    def after_reply(self, tool: str, args: dict[str, Any]) -> None:
        """Once a start_session is answered, ask its world for the tool list, once per run."""
        world = self._worlds.pop(args.get("run_id"), None) if tool == "start_session" else None
        if world is None:
            return
        url, token = world
        refused = refused_host(url)
        if refused or not isinstance(token, str) or not token:
            logger.warning("World tool list skipped: %s", f"address {refused}" if refused else "no operator_token")
            return
        task = asyncio.create_task(save_world_tools(args["run_id"], url, token, self._captures, self._transport))
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def aclose(self) -> None:
        tasks = list(self._background)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def build_worker(relay_key: str, *, state_dir: Path = config.STATE_DIR, captures_dir: Path = config.CAPTURES_DIR,
                 transport: httpx.AsyncBaseTransport | None = None,
                 handler_cls: type[ProbeHandler] = ProbeHandler,
                 timing: config.RelayTiming = config.RELAY) -> RelayWorker:
    store, captures = ProbeStore(state_dir / STORE_FILE), Captures(captures_dir)
    return RelayWorker(handler_cls(store, captures, transport), store, captures, relay_key=relay_key,
                       transport=transport, timing=timing)


class _RedactingFormatter(logging.Formatter):
    """The last guard: whatever a log call holds, tracebacks included, no secret is printed."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_string(super().format(record))


def setup_logging() -> logging.Handler:
    handler = logging.StreamHandler()
    handler.setFormatter(_RedactingFormatter("%(asctime)s %(levelname)s %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return handler


async def _run(relay_key: str) -> None:
    worker = build_worker(relay_key)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, worker.stop)
    await worker.run_forever()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m gatehouse.simhours.probe", description="Operator contract probe.")
    parser.add_argument("--fresh", action="store_true",
                        help="move the saved first replies to state/old-<time>/ and start empty; use after a shape change")
    options = parser.parse_args(argv)
    try:
        relay_key = config.read_key(config.KEYS_FILE, config.RELAY_KEY_NAME)
    except config.ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    setup_logging()
    if options.fresh:
        logger.info("Fresh start. Old replies moved to: %s", set_aside(config.STATE_DIR / STORE_FILE) or "none saved")
    try:
        asyncio.run(_run(relay_key))
    except RelayAuthError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
