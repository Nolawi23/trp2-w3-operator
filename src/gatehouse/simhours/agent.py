"""The operator: answers the five tools of Sim Hours over Relay and works on the open run.

Start with: python -m gatehouse.simhours.agent --stand-in
Until the agents are joined (step 8), a stand-in takes their place: opt-outs, the owner's changes, decisions and the stop
work, and nobody is written to.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from gatehouse import config
from gatehouse.core.proposals import Origin
from gatehouse.core.run import Work
from gatehouse.simhours import contract_shapes as shapes
from gatehouse.simhours.probe import ProbeHandler, _key, _need_id, setup_logging
from gatehouse.simhours.run import TIMING
from gatehouse.simhours.session import Session, SessionTiming
from gatehouse.simhours.world import WorldTiming
from gatehouse.simhours.world_tools import refused_host
from gatehouse.transport.captures import Captures
from gatehouse.transport.relay import RelayAuthError, RelayWorker
from gatehouse.transport.store import ProbeStore

logger = logging.getLogger(__name__)

STORE_FILE = Path("simhours") / "relay.db"


class AgentHandler(ProbeHandler):
    """The probe answers, and a session does the work. A check with invented addresses gets the answers of the probe alone."""

    def __init__(self, store: ProbeStore, captures: Captures, transport: httpx.AsyncBaseTransport | None, open_session: Callable[[str, dict], Session]) -> None:
        super().__init__(store, captures, transport)
        self._open_session, self.session = open_session, None

    def _session_of(self, run: str | None) -> Session | None:
        """Without a run in the envelope the open one is meant."""
        if self.session and run in (None, self.session.id):
            return self.session
        if run and run == self._store.current_run() and not run.startswith("check-") and not self._store.is_stopped(run):
            logger.error("Run %s is open, but this program does not work on it: going on after a restart is not built yet", run)
        return None

    async def dispatch_call(self, tool: str, args: dict[str, Any], *, run_id: str | None) -> dict[str, Any]:
        if tool == "status" and (session := self._session_of(run_id or self._store.current_run())):
            return session.status()
        return await super().dispatch_call(tool, args, run_id=run_id)

    async def handle_webhook(self, item: dict[str, Any]) -> dict[str, Any]:
        """Observed: `body` holds `type` and `data`, and `webhook_id` stays the same when it comes again. Saved, then answered, then worked on."""
        body = item.get("body") if isinstance(item.get("body"), dict) else {}
        session = self._session_of(item.get("run_id") or self._store.current_run())
        id = item.get("webhook_id") or item.get("message_id")
        if session and id:
            session.hear({"event_id": str(id), "kind": str(body.get("type") or item.get("type") or "webhook"), "payload": body.get("data")})
        return {}

    async def _start_session(self, args: dict[str, Any]) -> dict[str, Any]:
        run = _need_id(args, "run_id")

        async def work() -> dict[str, Any]:
            world = args.get("world") if isinstance(args.get("world"), dict) else {}
            self._store.open_run(run)
            if refused := refused_host(world.get("mcp_url")):
                logger.warning("No session for run %s: its address is %s", run, refused)
            elif not isinstance(world.get("operator_token"), str) or not world["operator_token"]:
                logger.error("No session for run %s: no operator_token", run)
            else:
                before, self.session = self.session, self._open_session(run, args)
                if before:
                    self._keep(before.aclose())
            return shapes.start_session_reply()

        return (await self._once.run(_key("start_session", run), work))[0]

    async def on_event(self, run_id: str, args: dict[str, Any]) -> dict[str, Any]:
        session = self._session_of(run_id)
        return shapes.deliver_reply(args["event_id"]) | ({"status": await session.deliver(args)} if session else {})

    async def _stop(self, run: str, args: dict[str, Any]) -> dict[str, Any]:
        self._store.stop_run(run)  # first, and also when the stop_id is missing: a stop must always stop
        session = self._session_of(run)

        async def work() -> dict[str, Any]:
            return shapes.stop_reply() | ({"open_actions": await session.stop(str(args.get("reason") or "stop"))} if session else {})

        return (await self._once.run(_key("stop", run, args.get("stop_id")), work))[0]

    def _keep(self, work: Any) -> None:
        task = asyncio.create_task(work)
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def aclose(self) -> None:
        await super().aclose()
        if self.session:
            await self.session.aclose()


async def _silent(event: dict, run: Any) -> Work:
    return Work(Origin(agent="conversation"))


def stand_in(reads: Any) -> dict[str, Any]:
    """In the place of the agents: it reads everything and proposes nothing."""
    return {"think": _silent}


def build(
    relay_key: str, *, agents: Callable[[Any], dict] = stand_in, state_dir: Path = config.STATE_DIR, captures_dir: Path = config.CAPTURES_DIR, traces_dir: Path = config.TRACES_DIR,
    transport: httpx.AsyncBaseTransport | None = None, timing: SessionTiming = SessionTiming(), world_timing: WorldTiming = WorldTiming(), core_timing: config.CoreTiming = TIMING,
) -> RelayWorker:
    """`agents` gets the reads of a run and gives what the core needs of them: `crew`, or `think` in a test."""

    def open_session(run_id: str, start: dict) -> Session:
        return Session(run_id, start, state_dir=state_dir, traces_dir=traces_dir, agents=agents, transport=transport, timing=timing, world_timing=world_timing, core_timing=core_timing)

    (Path(state_dir) / STORE_FILE).parent.mkdir(parents=True, exist_ok=True)
    store, captures = ProbeStore(Path(state_dir) / STORE_FILE), Captures(captures_dir)
    return RelayWorker(AgentHandler(store, captures, transport, open_session), store, captures, relay_key=relay_key, transport=transport, timing=config.RELAY)


async def _run(relay_key: str) -> None:
    worker = build(relay_key)
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, worker.stop)
    await worker.run_forever()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m gatehouse.simhours.agent", description="The operator for Sim Hours.")
    parser.add_argument("--stand-in", action="store_true", required=True, help="run without agents: nobody is written to. The agents are joined in step 8")
    parser.parse_args(argv)
    try:
        relay_key = config.read_key(config.KEYS_FILE, config.RELAY_KEY_NAME)
    except config.ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    setup_logging()
    logger.warning("A stand-in takes the place of the agents: this program writes to nobody")
    try:
        asyncio.run(_run(relay_key))
    except RelayAuthError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
