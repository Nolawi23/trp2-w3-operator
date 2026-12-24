"""Constants and local paths. Nothing here is a secret."""

from __future__ import annotations

from pathlib import Path

AGENT_NAME = "gatehouse-operator"
AGENT_VERSION = "0.0.1"

RELAY_URL = "https://simhours.10academy.org/api/mcp/relay"
WORLD_HOST = "simhours.10academy.org"  # the only host that may ever receive a door token
POLL_WAIT_S = 20  # the relay allows 0-25
POLL_CONCURRENCY = 2  # the relay allows 4

MAX_REPLY_BYTES = 65_536  # 64 KiB, relay limit
MAX_SUMMARY_CHARS = 2_000  # operator@1.0.0

REPO_ROOT = Path(__file__).resolve().parents[2]
STATE_DIR = REPO_ROOT / "state"
CAPTURES_DIR = REPO_ROOT / "captures"

KEYS_FILE = Path.home() / ".config" / "trp2" / "keys.env"
RELAY_KEY_NAME = "SIMHOURS_RELAY_KEY_OPERATOR"


class ConfigError(RuntimeError):
    """The program cannot start with this configuration."""


def read_key(path: Path, name: str) -> str:
    """Read one value from a KEY=value file ("export " and quotes allowed). The last entry wins.

    Error messages name the key and the file, never a value.
    """
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ConfigError(f"Cannot read {path} ({type(exc).__name__}).") from None
    value = ""
    for line in lines:
        left, sep, right = line.strip().removeprefix("export ").partition("=")
        if sep and left.strip() == name:
            value = right.strip().strip("'\"")
    if not value:
        raise ConfigError(f"{name} is missing in {path}. Add it, then start again.")
    return value
