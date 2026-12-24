"""Ask a run's world which tools it has. Read only: this module can list tools, never call one."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

import httpx

from gatehouse.config import WORLD_HOST
from gatehouse.transport.captures import Captures, safe_name
from gatehouse.transport.mcp_client import MCPHttpClient
from gatehouse.transport.redaction import redact_string, redact_values

logger = logging.getLogger(__name__)

LIST_TIMEOUT_S = 60.0


def refused_host(url: Any) -> str | None:
    """None if the door token may go to this address, else the host to log."""
    try:
        parts = urlsplit(url if isinstance(url, str) else "")
        ok = (parts.scheme == "https" and parts.hostname == WORLD_HOST and parts.port in (None, 443)
              and parts.username is None and parts.password is None)
        return None if ok else f"{parts.scheme or 'no scheme'}://{parts.hostname or 'no host'}"
    except ValueError:
        return "unreadable address"


async def save_world_tools(run_id: str, url: str, token: str, captures: Captures,
                           transport: httpx.AsyncBaseTransport | None = None) -> None:
    """List the tools and save them. A failure is logged and goes no further."""
    try:
        async with asyncio.timeout(LIST_TIMEOUT_S):
            async with MCPHttpClient(url, bearer_token=token, transport=transport) as world:
                tools = await world.list_tools()
    except Exception as exc:
        logger.warning("World tool list failed for run %s (%s: %s)", run_id, type(exc).__name__,
                       redact_string(str(exc))[:200])
        return
    captures.save(f"{safe_name(run_id)}-world-tools", redact_values({
        "run_id": run_id, "listed_at": datetime.now(timezone.utc).isoformat(), "tools": tools}))
    logger.info("World of run %s has %d tools: %s", run_id, len(tools), [t.get("name") for t in tools])
