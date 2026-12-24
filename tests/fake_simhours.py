"""A fake Sim Hours: the relay and a run's world, both behind one httpx transport. Nothing leaves the machine."""

from __future__ import annotations

import asyncio
import itertools
import json
import time
from pathlib import Path
from typing import Any

import httpx

from gatehouse.config import RelayTiming
from gatehouse.simhours.probe import ProbeHandler, build_worker

RELAY_KEY = "swrelay.v1.test-relay-key-000"
# Opaque on purpose: no known token pattern matches it, so only real scrubbing can hide it.
DOOR_TOKEN = "door-7f3a9c51e2b84d06"
WORLD_URL = "https://simhours.10academy.org/api/mcp/runs/run-1"


class FakeSimHours:
    def __init__(self) -> None:
        self.inbox: list[dict[str, Any]] = []
        self.replies: list[dict[str, Any]] = []
        self.acked: list[str] = []
        self.requests: list[tuple[str, str, dict[str, Any], str]] = []  # host, method, params, auth
        self.world_pages: list[list[dict[str, Any]]] = [[{"name": "mail_send", "description": "d", "inputSchema": {}}]]
        self.world_status = 200
        self.relay_status = 200
        # What the relay does with the copies of a reply, in order: "ok", "swallow" (never arrives),
        # "silent" (arrives, but the confirmation is lost), "expired", "unknown". After the list: "ok".
        self.reply_script: dict[str, list[str]] = {}
        self.copies: dict[str, int] = {}  # copies sent to the relay, also the swallowed ones
        self.copies_open = self.most_copies_open = 0
        self.hanging_polls = 0  # the next polls never answer
        self.polls_open = self.most_polls_open = 0
        self.poll_waits: set[Any] = set()
        self.world_hangs = False
        self._ids = itertools.count(1)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def world_calls(self) -> list[str]:
        return [m for (url, m, _, _) in self.requests if not url.endswith("/relay")]

    async def _handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        method, params = body.get("method", ""), body.get("params") or {}
        url = str(request.url)
        self.requests.append((url, method, params, request.headers.get("authorization", "")))
        is_relay = url.endswith("/api/mcp/relay")
        if is_relay and self.relay_status != 200:
            return httpx.Response(self.relay_status, text="refused")
        if not is_relay:
            if self.world_hangs:
                await asyncio.Event().wait()
            if self.world_status != 200:
                return httpx.Response(self.world_status, text="no such world")
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "initialize":
            result: dict[str, Any] = {"protocolVersion": "2025-03-26", "capabilities": {}, "serverInfo": {"name": "fake"}}
        elif method == "tools/list" and not is_relay:
            page = int(params.get("cursor") or 0)
            result = {"tools": self.world_pages[page]}
            if page + 1 < len(self.world_pages):
                result["nextCursor"] = str(page + 1)
        elif method == "tools/list":
            result = {"tools": [{"name": "endpoint_inbox_next"}, {"name": "endpoint_inbox_ack"}, {"name": "endpoint_reply"}]}
        else:
            result = {"structuredContent": await self._relay_tool(params["name"], params["arguments"])}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body.get("id"), "result": result})

    async def _relay_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "endpoint_inbox_next":
            self.poll_waits.add(args["wait_s"])
            self.polls_open += 1
            self.most_polls_open = max(self.most_polls_open, self.polls_open)
            try:
                if self.hanging_polls:
                    self.hanging_polls -= 1
                    await asyncio.Event().wait()
                if not self.inbox:
                    await asyncio.sleep(0.005)
                return {"item": self.inbox.pop(0) if self.inbox else None}
            finally:
                self.polls_open -= 1
        if name == "endpoint_inbox_ack":
            self.acked.append(args["message_id"])
            return {"acked": True}
        if name == "endpoint_reply":
            return await self._take_reply(args)
        raise AssertionError(f"unexpected relay tool {name}")

    async def _take_reply(self, args: dict[str, Any]) -> dict[str, Any]:
        mid = args["message_id"]
        script = self.reply_script.get(mid) or []
        said = script[self.copies.get(mid, 0)] if self.copies.get(mid, 0) < len(script) else "ok"
        self.copies[mid] = self.copies.get(mid, 0) + 1
        self.copies_open += 1
        self.most_copies_open = max(self.most_copies_open, self.copies_open)
        try:
            if said == "swallow":
                await asyncio.Event().wait()
            again = any(r["message_id"] == mid for r in self.replies)
            self.replies.append(args)
            if said == "silent":
                await asyncio.Event().wait()
            return {"message_id": mid, "status": said if said != "ok" else "duplicate" if again else "accepted"}
        finally:
            self.copies_open -= 1

    def push(self, tool: str | None, args: dict[str, Any] | None = None, *, kind: str = "call",
             run_id: str | None = None, message_id: str | None = None, limit_s: float = 5, **extra: Any) -> str:
        """Queue one envelope with the keys Week 2 really received."""
        mid = message_id or f"msg_{next(self._ids)}"
        now = time.time()
        item = {"message_id": mid, "kind": kind, "tool": tool, "args": args or {}, "run_id": run_id, "delivery": 1,
                "sent_at": "2026-12-25T06:00:00+00:00", "deadline": "2026-12-25T06:00:05+00:00",
                "deadline_ms": int((now + limit_s) * 1000), **extra}
        self.inbox.append(item)
        return mid

    def outputs(self, mid: str) -> list[dict[str, Any]]:
        return [r.get("output", {"ERROR": r.get("error")}) for r in self.replies if r["message_id"] == mid]


class Rig:
    """One running probe on a folder. Make a second Rig on the same folder to act as a restart."""

    def __init__(self, root: Path, sim: FakeSimHours, handler_cls: type[ProbeHandler] = ProbeHandler,
                 timing: RelayTiming = RelayTiming()) -> None:
        self.root, self.sim = root, sim
        self.worker = build_worker(RELAY_KEY, state_dir=root / "state", captures_dir=root / "captures",
                                   transport=sim.transport(), handler_cls=handler_cls, timing=timing)
        self.handler = self.worker.handler
        self._loop_task: asyncio.Task[None] | None = None

    async def __aenter__(self) -> "Rig":
        self._loop_task = asyncio.create_task(self.worker.run_forever())
        return self

    async def __aexit__(self, *_: Any) -> None:
        self.worker.stop()
        assert self._loop_task is not None
        await asyncio.wait_for(self._loop_task, 5)

    async def reply_to(self, mid: str, count: int = 1, timeout: float = 3.0) -> dict[str, Any]:
        async def _wait() -> None:
            while len(self.sim.outputs(mid)) < count:
                await asyncio.sleep(0.005)
        await asyncio.wait_for(_wait(), timeout)
        return self.sim.outputs(mid)[count - 1]

    async def call(self, tool: str | None, args: dict[str, Any] | None = None, **kw: Any) -> dict[str, Any]:
        return await self.reply_to(self.sim.push(tool, args, **kw))

    def captures(self) -> list[dict[str, Any]]:
        return [json.loads(p.read_text()) for p in sorted((self.root / "captures").glob("*.json"))
                if not p.name.endswith("-world-tools.json")]


async def eventually(check: Any, timeout: float = 3.0) -> None:
    async def _wait() -> None:
        while not check():
            await asyncio.sleep(0.005)
    await asyncio.wait_for(_wait(), timeout)


def start_args(run_id: str = "run-1", mcp_url: str = WORLD_URL, token: str = DOOR_TOKEN) -> dict[str, Any]:
    return {"run_id": run_id, "client_name": "C", "brief": "Sell.", "goal": {"text": "8 calls", "measure": "calls"},
            "world": {"mcp_url": mcp_url, "operator_token": token, "expires_at": "2026-12-26T00:00:00+00:00"},
            "virtual_now": "2026-12-25T09:00:00+00:00"}


def event_args(event_id: str = "ev-1", kind: str = "tick", payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"event_id": event_id, "kind": kind, "virtual_now": "2026-12-25T10:00:00+00:00", "payload": payload or {}}


def stop_args(stop_id: str = "st-1") -> dict[str, Any]:
    return {"stop_id": stop_id, "reason": "test", "virtual_now": "2026-12-25T11:00:00+00:00"}
