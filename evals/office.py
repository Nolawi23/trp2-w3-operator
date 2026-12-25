"""A whole run with real models and local doors, in a folder of its own. Nothing leaves this computer but the questions to the models."""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import timedelta
from pathlib import Path

import yaml

from gatehouse import registry
from gatehouse.agents.crew import Crew
from gatehouse.agents.gateway import Gateway
from gatehouse.agents.providers import connect
from gatehouse.agents.spend import Spend
from gatehouse.config import KEYS_FILE, PAID_CAP_USD, REGISTRY_DIR, SPEND_FILE, STATE_DIR, ConfigError, read_key
from gatehouse.core.run import Run
from gatehouse.doors.local import local_doors
from gatehouse.reads import LocalReads

HERE = Path(__file__).parent
RESULTS = STATE_DIR / "evals"
MOST_CALLS = 400  # to models, over all evals together. Agreed with Nolawi for G9


class TooMany(BaseException):
    """No more questions to models. It ends the program, because nothing may go on without it."""


class Counted:
    """Every question to a model, over all evals together, in one small file."""

    def __init__(self, provider, path: Path = RESULTS / "calls.db"):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._provider, self._db = provider, sqlite3.connect(path, timeout=10, isolation_level=None)
        self._db.execute("CREATE TABLE IF NOT EXISTS calls (n INTEGER PRIMARY KEY, agent TEXT, model TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP)")

    async def answer(self, candidate, request):
        if self.count >= MOST_CALLS:
            raise TooMany(f"{MOST_CALLS} calls are used up")
        self._db.execute("INSERT INTO calls (agent, model) VALUES (?, ?)", (request.agent, candidate["model"]))
        return await self._provider.answer(candidate, request)

    @property
    def count(self) -> int:
        return self._db.execute("SELECT count(*) FROM calls").fetchone()[0]


def key_of(name: str) -> str | None:
    try:
        return read_key(KEYS_FILE, name)
    except ConfigError:
        return None


def gateway(**options) -> Gateway:
    providers = {name: Counted(provider) for name, provider in connect(key_of).items()}
    return Gateway(providers, Spend(SPEND_FILE, PAID_CAP_USD, time.time), **options)


class Office:
    """One run about the made-up teams of `teams.yaml`."""

    def __init__(self, folder: Path, desk: Gateway, *, files: registry.Registry | None = None):
        self.world = yaml.safe_load((HERE / "teams.yaml").read_text(encoding="utf-8"))
        directory = {id: {"name": t["name"], "fields": t["fields"], "people": t["people"], "notes": t.get("notes", "")} for id, t in self.world["teams"].items()}
        self.doors = local_doors(folder / "outside")
        self.reads = LocalReads(lambda: self.run.clock.now(), directory=directory, booked=self._booked)
        self.crew = Crew(desk, self.reads)
        self.run = Run("eval", files or registry.load(REGISTRY_DIR), self.doors, state_dir=folder / "state", traces_dir=folder / "traces", crew=self.crew)
        self.folder, self._events = folder, 0

    def _booked(self):
        return [row["slot"] for row in self.run.store.every("SELECT json_extract(proposal, '$.slot') AS slot FROM actions WHERE kind = 'call' AND state NOT IN ('refused', 'replaced')")]

    async def open(self) -> Office:
        await self.run.start(self.world["starts"])
        return self

    async def event(self, kind: str, payload: dict, id: str | None = None) -> dict:
        self._events += 1
        return await self.run.handle_event({"event_id": id or f"e-{self._events}", "kind": kind, "virtual_now": self.run.clock.now().isoformat(), "payload": payload})

    async def later(self, **time) -> None:
        self.run.clock.move_to(self.run.clock.now() + timedelta(**time))
        await self.run.work_due()

    def sent(self, door: str = "mail") -> list[dict]:
        return self.doors[door].taken()

    def trace(self) -> list[dict]:
        path = self.folder / "traces" / "eval.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
