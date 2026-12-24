"""One JSON line for every step: what started it, what was decided and why, and which versions counted."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from gatehouse.core.clock import Clock, stamp
from gatehouse.transport.redaction import redact_values


_FIELDS = ("trigger", "agent", "agent_version", "context", "model", "tokens", "cost_cents", "action", "tier", "rule", "reason", "versions")


class Trace:
    def __init__(self, path: Path, run_id: str, clock: Clock):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._path, self._run_id, self._clock = path, run_id, clock

    def write(self, step: str, **fields: Any) -> None:
        times = {"virtual_time": stamp(self._clock.now()), "wall_time": datetime.now(UTC).isoformat()}
        line = {"step": step, "run": self._run_id, **times, **dict.fromkeys(_FIELDS), **fields}
        with self._path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(redact_values(line), ensure_ascii=False) + "\n")
