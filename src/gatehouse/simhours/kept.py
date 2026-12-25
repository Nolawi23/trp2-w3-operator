"""The only file with the token of a run. `start_session` comes once, so a program that starts again in the middle of a run needs it.

It holds the address of the world, the token and the end of its validity, and nothing else. Nothing in here writes to a log what it read.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

from gatehouse.core.clock import parse
from gatehouse.core.store import run_file

_FIELDS = ("mcp_url", "operator_token", "expires_at")


def file_of(state_dir: Path, run_id: str) -> Path:
    return Path(state_dir) / "secret" / f"{run_file(Path(), run_id).stem}.json"


def save(file: Path, door: dict) -> None:
    """All of it or nothing: a kill in the middle must not cost us the token that we have."""
    file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    file.parent.chmod(0o700)
    new = file.with_suffix(".new")
    new.unlink(missing_ok=True)
    with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
        json.dump({name: door.get(name) for name in _FIELDS}, out)
        out.flush()
        os.fsync(out.fileno())
    os.replace(new, file)


def read(file: Path) -> dict | None:
    """None when there is no such file, or none that holds an address and a token."""
    try:
        door = json.loads(file.read_text())
    except (OSError, ValueError):
        return None
    whole = isinstance(door, dict) and all(isinstance(door.get(name), str) and door[name] for name in _FIELDS[:2])
    return door if whole else None


def expired(door: dict, now: datetime | None = None) -> bool:
    """Without a time that we can read, only the world can say it."""
    try:
        return parse(door["expires_at"]) <= (now or datetime.now(UTC))
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def keep_only(state_dir: Path, file: Path | None) -> None:
    """Delete every file with a token but this one, half-written ones too."""
    folder = Path(state_dir) / "secret"
    for one in folder.iterdir() if folder.is_dir() else ():
        if one != file:
            one.unlink(missing_ok=True)
