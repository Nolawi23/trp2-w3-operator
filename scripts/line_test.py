"""How good is this network for Sim Hours? Compares networks without using up a health check.

    .venv/bin/python scripts/line_test.py [--seconds 300]

Run it only while no check and no run is open. It asks the relay's inbox every 2 s, without waiting for an item,
and times the answer. After 1.5 s without an answer it asks a second time, as the agent does with its replies.
It never acknowledges an item: if one comes back, it says so and stops, and the relay offers that item again.
"""

from __future__ import annotations

import argparse
import asyncio
import math
import statistics
import sys
import time
from dataclasses import dataclass
from typing import Any

from gatehouse import config
from gatehouse.transport.mcp_client import MCPError, MCPHttpClient
from gatehouse.transport.redaction import redact_string, remember_secret

EVERY_S = 2.0


@dataclass(frozen=True)
class Question:
    """Seconds from the question to each copy's answer. None: an error, or no answer in time."""

    first_s: float | None
    second_s: float | None = None
    second_sent: bool = False


class ItemCameBack(Exception):
    pass


async def _ask(client: Any, second_after_s: float, gives_up_s: float) -> Question:
    began = time.monotonic()

    async def copy() -> float | None:
        try:
            async with asyncio.timeout(gives_up_s):
                result = await client.call_tool("endpoint_inbox_next", {"wait_s": 0})
        except Exception:
            return None
        item = result.get("item") if isinstance(result, dict) else None
        if item:
            raise ItemCameBack(f"{item.get('kind')} {item.get('tool') or ''}".strip())
        return time.monotonic() - began

    async with asyncio.TaskGroup() as group:
        first = group.create_task(copy())
        await asyncio.wait({first}, timeout=second_after_s)
        if first.done() and first.result() is not None:
            return Question(first.result())
        await asyncio.sleep(began + second_after_s - time.monotonic())
        second = group.create_task(copy())
    return Question(first.result(), second.result(), True)


async def measure(client: Any, *, seconds: float, every_s: float, second_after_s: float,
                  gives_up_s: float) -> list[Question]:
    """Ask on a fixed schedule. A slow answer never delays the next question: bad moments must not count less."""
    began, asked, item = time.monotonic(), [], None
    try:
        async with asyncio.TaskGroup() as group:
            for n in range(round(seconds / every_s)):
                await asyncio.sleep(began + n * every_s - time.monotonic())
                asked.append(group.create_task(_ask(client, second_after_s, gives_up_s)))
    except* ItemCameBack as found:
        item = found
    if item is not None:
        while isinstance(item, BaseExceptionGroup):
            item = item.exceptions[0]
        raise item
    return [question.result() for question in asked]


def _column(times: list[float | None]) -> list[str]:
    """A failure counts as slower than every limit."""
    known = [math.inf if t is None else t for t in times]
    middle = statistics.median(known)
    return [str(len(known)), "none" if math.isinf(middle) else f"{middle:.2f} s",
            *(f"{100 * sum(t > limit for t in known) / len(known):.1f} %" for limit in (1.5, 3)),
            str(times.count(None))]


def report(questions: list[Question]) -> str:
    alone = [q.first_s for q in questions]
    both = [min((t for t in (q.first_s, q.second_s) if t is not None), default=None) for q in questions]
    names = ["questions", "median", "over 1.5 s", "over 3 s", "failures"]
    lines = [f"{'':<14}{'one copy':>12}{'with a second':>16}"]
    lines += [f" {name:<13}{a:>12}{b:>16}" for name, a, b in zip(names, _column(alone), _column(both))]
    second = [q for q in questions if q.second_sent]
    won = sum(q.second_s is not None and (q.first_s is None or q.second_s < q.first_s) for q in second)
    lines.append(f"A second copy was sent {len(second)} times and came first {won} times.")
    return "\n".join(lines)


async def _run(relay_key: str, seconds: float) -> str:
    remember_secret(relay_key)
    timing = config.RELAY
    async with MCPHttpClient(config.RELAY_URL, bearer_token=relay_key) as client:
        await client.initialize()
        return report(await measure(client, seconds=seconds, every_s=EVERY_S, second_after_s=timing.reply_again_s,
                                    gives_up_s=timing.poll_gives_up_s))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Time the relay. Only while no check and no run is open.")
    parser.add_argument("--seconds", type=float, default=300)
    options = parser.parse_args(argv)
    try:
        relay_key = config.read_key(config.KEYS_FILE, config.RELAY_KEY_NAME)
        print(f"Asking the relay every {EVERY_S:.0f} s for {options.seconds:.0f} s ...", flush=True)
        print(asyncio.run(_run(relay_key, options.seconds)))
    except config.ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    except ItemCameBack as item:
        print(f"An item came back ({item}): a check or a run is open. Stopped, nothing acknowledged.", file=sys.stderr)
        return 3
    except MCPError as exc:
        print(f"The relay cannot be used: {redact_string(str(exc))[:200]}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
