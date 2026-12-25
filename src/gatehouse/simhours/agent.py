"""The operator: answers the five tools of Sim Hours over Relay and works on the open run.

Start with: python -m gatehouse.simhours.agent
The same command goes on with a run that is still open, whatever ended the program before.
With --models openrouter only OpenRouter is asked, never Gemini or Groq directly.
With --stand-in nobody is written to: opt-outs, the owner's changes, decisions and the stop work, and no model is asked.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from gatehouse import config, registry
from gatehouse.agents.gateway import Gateway
from gatehouse.agents.providers import KEYS, OPENAI_STYLE, Provider, connect
from gatehouse.agents.spend import Spend
from gatehouse.core.proposals import Origin
from gatehouse.core.run import Work
from gatehouse.simhours import contract_shapes as shapes
from gatehouse.simhours import kept
from gatehouse.simhours.crew import WorldCrew
from gatehouse.simhours.probe import ProbeHandler, _key, _need_id, setup_logging
from gatehouse.simhours.run import TIMING
from gatehouse.simhours.session import Session, SessionTiming, open_actions
from gatehouse.simhours.world import WorldTiming
from gatehouse.simhours.world_tools import refused_host
from gatehouse.transport.captures import Captures
from gatehouse.transport.relay import RelayAuthError, RelayWorker
from gatehouse.transport.store import ProbeStore

logger = logging.getLogger(__name__)

STORE_FILE = Path("simhours") / "relay.db"


class AgentWorker(RelayWorker):
    async def run_forever(self) -> None:
        self.handler.go_on(self.nothing_waits)
        await super().run_forever()


class AgentHandler(ProbeHandler):
    """The probe answers, and a session does the work. A check with invented addresses gets the answers of the probe alone."""

    def __init__(self, store: ProbeStore, captures: Captures, transport: httpx.AsyncBaseTransport | None, open_session: Callable[..., Session], state_dir: Path) -> None:
        super().__init__(store, captures, transport)
        self._open_session, self._state_dir, self.session = open_session, state_dir, None

    def go_on(self, nothing_waits: asyncio.Event) -> None:
        """Before the first item is taken: go on with the run that an earlier program left open, if it is not stopped and its token is still good. Every other token goes."""
        run = self._store.current_run()
        file = kept.file_of(self._state_dir, run) if run else None
        door = kept.read(file) if file and not self._store.is_stopped(run) else None
        if door and (why := "its token has expired" if kept.expired(door) else refused_host(door["mcp_url"])):
            logger.warning("We do not go on with run %s: %s", run, why)
            door = None
        kept.keep_only(self._state_dir, file if door else None)
        if door:
            logger.info("We go on with run %s, as soon as we have heard what waits at the relay", run)
            self.session = self._open_session(run, door, nothing_waits)

    def _session_of(self, run: str | None) -> Session | None:
        """Without a run in the envelope the open one is meant."""
        if self.session and run in (None, self.session.id):
            return self.session
        if run and run == self._store.current_run() and not run.startswith("check-") and not self._store.is_stopped(run):
            logger.error("Run %s is open, but this program does not work on it: there is no token for it that is still good", run)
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
            elif self._store.is_stopped(run):
                logger.warning("No session for run %s: it is stopped already", run)
            elif self.session and self.session.works_on(run, world["operator_token"]):
                logger.info("Run %s is open already", run)  # the program ended before its first answer left, and went on with the run by itself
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
            return shapes.stop_reply() | {"open_actions": await session.stop(str(args.get("reason") or "stop")) if session else open_actions(self._state_dir, run)}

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


def with_models(providers: dict[str, Provider], spend: Spend, **options: Any) -> Callable[[Any], dict[str, Any]]:
    """The real agents. Every run gets a gateway of its own, and all of them share the books of what models cost."""
    return lambda reads: {"crew": WorldCrew(Gateway(providers, spend, **options), reads)}


def _key_of(name: str) -> str | None:
    """A model without a key is left out."""
    try:
        return config.read_key(config.KEYS_FILE, name)
    except config.ConfigError:
        return None


def providers_for(only: str | None) -> dict[str, Provider]:
    """With `only`, the key of no other provider is even read."""
    return connect(lambda name: _key_of(name) if only is None or name == KEYS[only] else None)


async def openrouter_state(key: str, spend: Spend, transport: httpx.AsyncBaseTransport | None = None) -> list[str]:
    """For the start: which models, and what is left. A question that costs nothing. The key itself is never in it."""
    lines = [f"{id}: {', then '.join(one['model'] for one in entry['openrouter_only'])}" for id, entry in sorted(registry.load(config.REGISTRY_DIR).all("model").items())]
    try:
        async with httpx.AsyncClient(timeout=10, transport=transport) as client:
            reply = await client.get(f"{OPENAI_STYLE['openrouter']}/key", headers={"Authorization": f"Bearer {key}"})
        data = reply.json()["data"] if reply.status_code == 200 else None
        if data is None:
            left = f"What is left on the key could not be read (HTTP {reply.status_code})"
        elif data.get("limit_remaining") is None:
            left = f"${data['usage']:.2f} used, the key has no limit"
        else:
            left = f"${data['limit_remaining']:.2f} of ${data['limit']:.2f} left on the key"
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as fault:
        left = f"What is left on the key could not be read ({type(fault).__name__})"
    return [*lines, left, f"${max(spend.cap_usd - spend.paid_usd, 0):.2f} of ${spend.cap_usd:.2f} left of our own cap"]


def build(
    relay_key: str, *, agents: Callable[[Any], dict], state_dir: Path = config.STATE_DIR, captures_dir: Path = config.CAPTURES_DIR, traces_dir: Path = config.TRACES_DIR,
    transport: httpx.AsyncBaseTransport | None = None, timing: SessionTiming = SessionTiming(), world_timing: WorldTiming = WorldTiming(), core_timing: config.CoreTiming = TIMING,
) -> RelayWorker:
    """`agents` gets the reads of a run and gives what the core needs of them: `crew`, or `think` in a test."""

    def open_session(run_id: str, start: dict, nothing_waits: asyncio.Event | None = None) -> Session:
        return Session(run_id, start, nothing_waits, state_dir=state_dir, traces_dir=traces_dir, agents=agents, transport=transport, timing=timing, world_timing=world_timing, core_timing=core_timing)

    (Path(state_dir) / STORE_FILE).parent.mkdir(parents=True, exist_ok=True)
    store, captures = ProbeStore(Path(state_dir) / STORE_FILE), Captures(captures_dir)
    return AgentWorker(AgentHandler(store, captures, transport, open_session, Path(state_dir)), store, captures, relay_key=relay_key, transport=transport, timing=config.RELAY)


async def _run(relay_key: str, alone: bool, only: str | None) -> None:
    if alone:
        agents = stand_in
    else:
        providers, spend = providers_for(only), Spend(config.SPEND_FILE, config.PAID_CAP_USD, time.time)
        agents = with_models(providers, spend, only=only)
        logger.info("The agents are joined. We have keys for: %s", ", ".join(sorted(providers)))
        if only:
            for line in await openrouter_state(_key_of(KEYS[only]), spend):
                logger.info(line)
    worker = build(relay_key, agents=agents)
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, worker.stop)
    await worker.run_forever()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m gatehouse.simhours.agent", description="The operator for Sim Hours.")
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--stand-in", action="store_true", help="run without agents: nobody is written to")
    choice.add_argument("--models", choices=["openrouter"], help="ask the models of this provider alone")
    chosen = parser.parse_args(argv)
    alone, only = chosen.stand_in, chosen.models
    try:
        relay_key = config.read_key(config.KEYS_FILE, config.RELAY_KEY_NAME)
    except config.ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    if only and not _key_of(KEYS[only]):
        print(f"No {KEYS[only]} in {config.KEYS_FILE}, and --models {only} asks nobody else. Add it, then start again.", file=sys.stderr)
        return 2
    if not alone and not any(_key_of(name) for name in KEYS.values()):
        print(f"No key for a model in {config.KEYS_FILE}, so no agent can work. Add one of {', '.join(KEYS.values())}, or use --stand-in.", file=sys.stderr)
        return 2
    setup_logging()
    if alone:
        logger.warning("A stand-in takes the place of the agents: this program writes to nobody")
    try:
        asyncio.run(_run(relay_key, alone, only))
    except RelayAuthError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
