"""One JSON file per incoming item, so we can read later what Sim Hours really sends. Never holds a secret."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from gatehouse.transport.redaction import redact_data, redact_string

logger = logging.getLogger(__name__)


def safe_name(value: Any) -> str:
    """A remote name as one harmless piece of a file name."""
    return re.sub(r"[^A-Za-z0-9_-]+", "_", redact_string(str(value or "none")))[:80]


def _allowed_seconds(item: dict[str, Any]) -> float | None:
    try:
        sent, until = (datetime.fromisoformat(item[k].replace("Z", "+00:00")) for k in ("sent_at", "deadline"))
        return (until - sent).total_seconds()
    except (KeyError, AttributeError, TypeError, ValueError):
        return None


class Captures:
    """Writing a capture never raises: a full disk must not cost us a reply."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def _write(self, path: Path, data: Any, mode: str) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        with path.open(mode, encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, default=str)

    def save(self, name: str, data: Any) -> None:
        """Save already redacted data under a fixed name."""
        try:
            self._write(self.folder / f"{name}.json", data, "w")
        except OSError as exc:
            logger.warning("Capture %s not saved: %s", name, exc)

    def received(self, item: dict[str, Any], tool: str) -> tuple[Path, dict[str, Any]] | None:
        """Save the item as it arrives, so a crash while handling it still leaves the evidence."""
        now = datetime.now(timezone.utc)
        record = {
            "received_at": now.isoformat(),
            "deadline": {"deadline": item.get("deadline"), "deadline_ms": item.get("deadline_ms"),
                         "allowed_s": _allowed_seconds(item)},
            "item": redact_data(item),
        }
        stem = f"{now:%Y%m%dT%H%M%S.%fZ}-{safe_name(item.get('kind'))}-{safe_name(tool)}"
        for n in range(1, 100):
            path = self.folder / (f"{stem}.json" if n == 1 else f"{stem}-{n}.json")
            try:
                self._write(path, record, "x")
                return path, record
            except FileExistsError:
                continue
            except OSError as exc:
                logger.warning("Capture not saved: %s", exc)
                return None
        return None

    def answered(self, capture: tuple[Path, dict[str, Any]] | None, **facts: Any) -> None:
        if capture is None:
            return
        path, record = capture
        try:
            self._write(path, {**record, **redact_data(facts)}, "w")
        except OSError as exc:
            logger.warning("Capture not updated: %s", exc)
