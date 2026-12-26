"""Constants and local paths. Nothing here is a secret."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

AGENT_NAME = "gatehouse-operator"
AGENT_VERSION = "0.0.1"

RELAY_URL = "https://simhours.10academy.org/api/mcp/relay"
WORLD_HOST = "simhours.10academy.org"  # the only host that may ever receive a door token


@dataclass(frozen=True)
class RelayTiming:
    """How long we wait for the relay. In Week 2 health checks expired because one lost reply cost 30 s."""

    polls: int = 4  # at once; the relay allows 4
    poll_wait_s: float = 5  # the relay allows 0-25
    poll_gives_up_s: float = 10  # one whole poll, so that a dead connection cannot hold it for long
    poll_retry_cap_s: float = 5  # longest wait after failed polls, so that we are back soon after a break
    reply_again_s: float = 1.5  # no confirmation yet: send the same reply on another connection
    reply_copies: int = 4  # at the same time
    reply_copy_gives_up_s: float = 6  # a stuck copy makes room for a new one
    reply_after_deadline_s: float = 5  # then nobody waits for the reply any more
    reply_default_limit_s: float = 60  # for an item that carries no deadline


RELAY = RelayTiming()


@dataclass(frozen=True)
class CoreTiming:
    """Technical limits of the one exit. Limits of the owner are in the registry, never here."""

    door_gives_up_s: float = 8  # one door call, with the look-up before it
    stop_waits_s: float = 10  # longer than a door call, shorter than the 15 s that Sim Hours gives `stop`
    retry_after_min: tuple[float, ...] = (15, 60, 240, 720)  # virtual minutes after a failed call. The last wait stays: we never give up for good


CORE = CoreTiming()


@dataclass(frozen=True)
class JobTiming:
    """How long the agents work before they give control back, in real seconds. Sim Hours allows 120 s for one `deliver`."""

    slice_s: float = 80  # then a job stops at its checkpoint and goes on with the next event. The rest is for the services
    start_slice_s: float = 25  # the same at a start, which has 60 s
    call_gives_up_s: float = 15  # one answer of a model
    short_wait_s: float = 10  # a model that names a shorter wait gets a second try, else the next model has its turn
    busy_wait_s: float = 2.5  # the model that began a job is busy: a second try, because another model would begin the job again
    rest_s: float = 60  # a model that failed goes to the end of the line for so long
    read_gives_up_s: float = 8  # one look at the world
    at_once: int = 4  # jobs
    kept_free: int = 1  # of these, for answers to people


JOBS = JobTiming()

PAID_CAP_USD = 1.80  # real money for models, all runs together. Raised from 1.00, agreed with Nolawi on 2026-12-26

MAX_REPLY_BYTES = 65_536  # 64 KiB, relay limit
MAX_SUMMARY_CHARS = 2_000  # operator@1.0.0

REPO_ROOT = Path(__file__).resolve().parents[2]
STATE_DIR = REPO_ROOT / "state"
CAPTURES_DIR = REPO_ROOT / "captures"
SPEND_FILE = STATE_DIR / "spend.db"  # one for all runs: what models cost us, and which of them have used up their day
TRACES_DIR = STATE_DIR / "traces"  # git ignores them. `traces/` in the repository is only for the ones that we copy there on purpose
REGISTRY_DIR = REPO_ROOT / "registry"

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
