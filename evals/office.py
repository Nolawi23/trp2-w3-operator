"""A whole run with real models and local doors, in a folder of its own. Nothing leaves this computer but the questions to the models."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from collections.abc import Callable, Sequence
from datetime import timedelta
from pathlib import Path

import yaml

from gatehouse import registry
from gatehouse.agents.crew import Crew
from gatehouse.agents.gateway import Gateway
from gatehouse.agents.providers import Fault, connect
from gatehouse.agents.spend import Spend
from gatehouse.config import KEYS_FILE, PAID_CAP_USD, REGISTRY_DIR, SPEND_FILE, STATE_DIR, ConfigError, read_key
from gatehouse.core.proposals import Origin, aim_at
from gatehouse.core.run import Run
from gatehouse.doors.local import local_doors
from gatehouse.reads import LocalReads

HERE = Path(__file__).parent
RESULTS = STATE_DIR / "evals"
SINGLE_AGENTS = HERE / "single_agent"
SETUPS: dict[str, Path | None] = {"multi": None, "single": SINGLE_AGENTS}
MOST_CALLS = 400  # to models, over all evals together. Agreed with Nolawi for G9
_SKIP_DUE = ("ask_first", "plan", "lesson")


class Counted:
    """Every question to a model, over all evals together, in one small file. When all are used up, no model answers any more."""

    def __init__(self, provider, path: Path = RESULTS / "calls.db", *, max_calls: int = MOST_CALLS, free_only: bool = False):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._provider, self._db = provider, sqlite3.connect(path, timeout=10, isolation_level=None)
        self._max_calls, self._free_only = max_calls, free_only
        self._db.execute("CREATE TABLE IF NOT EXISTS calls (n INTEGER PRIMARY KEY, agent TEXT, model TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP)")

    async def answer(self, candidate, request):
        if self._free_only and candidate.get("paid"):
            raise Fault("paid model blocked in --free-only mode")
        if self.count >= self._max_calls:
            raise Fault(f"the {self._max_calls} calls for the evals are used up")
        self._db.execute("INSERT INTO calls (agent, model) VALUES (?, ?)", (request.agent, candidate["model"]))
        return await self._provider.answer(candidate, request)

    @property
    def count(self) -> int:
        return self._db.execute("SELECT count(*) FROM calls").fetchone()[0]

    def close(self) -> None:
        self._db.close()


def call_count(path: Path = RESULTS / "calls.db") -> int:
    """How many model calls are recorded in `path` so far."""
    counter = Counted(None, path=path)
    try:
        return counter.count
    finally:
        counter.close()


def key_of(name: str) -> str | None:
    try:
        return read_key(KEYS_FILE, name)
    except ConfigError:
        return None


def _free_providers() -> set[str]:
    found = registry.load(REGISTRY_DIR)
    return {
        candidate["provider"]
        for entry in found.all("model").values()
        for candidate in entry.get("candidates", ())
        if not candidate.get("paid")
    }


def gateway(
    like: Gateway | None = None,
    *,
    free_only: bool = False,
    max_calls: int = MOST_CALLS,
    calls_db: Path = RESULTS / "calls.db",
    **options,
) -> Gateway:
    """`like`: another gateway of this program. Both then wait for each other, because the limits of a provider count for all."""
    if like:
        one = Gateway(like._providers, like.spend, **options)
        one._turns, one._last, one._rests = like._turns, like._last, like._rests
        return one
    allowed = _free_providers() if free_only else None
    providers = {
        name: Counted(provider, path=calls_db, max_calls=max_calls, free_only=free_only)
        for name, provider in connect(key_of).items()
        if allowed is None or name in allowed
    }
    cap = 0.0 if free_only else PAID_CAP_USD
    return Gateway(providers, Spend(SPEND_FILE, cap, time.time), **options)


def free_only_models(files: registry.Registry) -> registry.Registry:
    """Remove every paid candidate from all model classes so no paid call can ever be attempted."""
    for id, record in list(files.entries["model"].items()):
        updated = dict(record)
        free = [c for c in record.get("candidates", ()) if not c.get("paid")]
        if not free:
            raise ValueError(f"model class '{id}' has no free candidates")
        updated["candidates"] = free
        for key, value in list(updated.items()):
            if key.endswith("_only") and isinstance(value, list):
                updated[key] = [c for c in value if not c.get("paid")]
        files.entries["model"][id] = updated
    return files


def only_events(files: registry.Registry) -> registry.Registry:
    """No agent asks first or plans on its own, so a run shows the events of a case and what comes out of them."""
    for id, record in list(files.entries["agent"].items()):
        if any(trigger.get("due") in _SKIP_DUE for trigger in record["triggers"]):
            files.entries["agent"][id] = {**record, "triggers": [trigger for trigger in record["triggers"] if trigger.get("due") not in _SKIP_DUE]}
    return files


def agents_dir_for(setup: str = "multi", agents_dir: Path | None = None) -> Path | None:
    """Resolve `agents_dir` from an explicit path or named setup (`multi` or `single`)."""
    if agents_dir is not None:
        return Path(agents_dir)
    if setup not in SETUPS:
        raise ValueError(f"unknown setup '{setup}': expected one of {', '.join(sorted(SETUPS))}")
    return SETUPS[setup]


def load_files(
    setup: str = "multi",
    agents_dir: Path | None = None,
    *,
    events_only: bool = True,
    free_only: bool = False,
) -> registry.Registry:
    """Load the registry, optionally swapping only the agent records from `agents_dir` (or named `setup`)."""
    found = registry.load(REGISTRY_DIR, agents_dir=agents_dir_for(setup, agents_dir))
    if found.problems:
        raise ValueError("registry problems: " + "; ".join(found.problems))
    if free_only:
        found = free_only_models(found)
    return only_events(found) if events_only else found


class Office:
    """One run about the made-up teams of `teams.yaml` (or another teams file)."""

    def __init__(self, folder: Path, desk: Gateway, *, files: registry.Registry | None = None, teams_file: Path | None = None, only_teams: Sequence[str] = (), run_id: str = "eval", door_mode: str = "key", **options):
        """`run_id`: the name that the run writes into every line of its trace. `options` go to `Run`."""
        self.world = yaml.safe_load((teams_file or (HERE / "teams.yaml")).read_text(encoding="utf-8"))
        if only_teams:
            self.world["teams"] = {id: self.world["teams"][id] for id in only_teams}
        directory = {id: {"name": t["name"], "fields": t["fields"], "people": t["people"], "notes": t.get("notes", "")} for id, t in self.world["teams"].items()}
        self.doors = local_doors(folder / "outside", door_mode)
        self.reads = LocalReads(lambda: self.run.clock.now(), directory=directory, booked=self._booked)
        self.crew = Crew(desk, self.reads)
        self.run = Run(run_id, files or registry.load(REGISTRY_DIR), self.doors, state_dir=folder / "state", traces_dir=folder / "traces", crew=self.crew, **options)
        self.run_id, self._options = run_id, options
        self.folder, self._events, self._desk = folder, 0, desk
        self.schedulers = 1  # copies of the program that look for due work at the same moment
        self.switch: Callable[[Run], None] | None = None  # an old design, for every copy

    def _booked(self):
        return [row["slot"] for row in self.run.store.every("SELECT json_extract(proposal, '$.slot') AS slot FROM actions WHERE kind = 'call' AND state NOT IN ('refused', 'replaced')")]

    def _agent_for(self, kind: str) -> str:
        """Pick an agent in the active registry allowed to perform `kind`."""
        for id, record in sorted(self.run.live.all("agent").items()):
            if record["tools"].get(kind) in ("act", "act_and_tell"):
                return id
        raise ValueError(f"no loaded agent can perform '{kind}'")

    async def open(self, *, known: bool = False) -> Office:
        """`known`: we know these teams already, so no research is due."""
        if known:
            self.run.clock.move_to(self.world["starts"])
            for id, team in self.world["teams"].items():
                self.run.add_team(id, team["name"], team["fields"] | {"notes": team["notes"]})
                for person in team["people"]:
                    self.run.add_person(person["id"], id, person["name"], person["address"])
        await self.run.start(self.world["starts"])
        return self

    async def before(self, step: dict) -> None:
        """Something that happened earlier. No model is asked for it."""
        run = self.run
        if "add_person" in step:
            p = step["add_person"]
            run.add_person(p["id"], p.get("team"), p["name"], p.get("address"))
        if "later" in step:
            await self.later(**step["later"])
        if "owner_changes" in step:
            await self.event("owner.changed", step["owner_changes"])
        if "remember" in step:
            r = step["remember"]
            run.memory.remember(r["scope"], r["subject"], r["key"], r["value"], source="before")
        if "mail" in step:
            self._events += 1
            m = step["mail"]
            proposal = {
                "kind": "mail",
                "person": m["person"],
                "step": m.get("step", 1),
                "template": m.get("template", "first-mail"),
                "slots": dict(m.get("slots") or {}),
                **({"claims": list(m["claims"])} if m.get("claims") else {}),
            }
            run._exit.verdicts.save(proposal, aim_at(proposal, run._office), [], model="written for this case")
            done = await run.perform(proposal, Origin(agent=self._agent_for("mail"), trigger=f"before-mail-{self._events}"))
            assert done.status == "done", done
        if "heard" in step:
            self._events += 1
            id = f"e-{self._events}"
            person = step["heard"]["person"]
            with run.store.transaction():
                run._hear({"event_id": id, "kind": "mail.received", "payload": step["heard"]})
                for key, value in step.get("noted", {}).items():
                    run.memory.remember("prospect", person, key, value, source=id)
                if step.get("team_noted"):
                    known = run.contacts.get("person", person)
                    team = known["team"] if known else None
                    assert team, f"team_noted requires a team for person '{person}'"
                    for key, value in step["team_noted"].items():
                        run.memory.remember("prospect", team, key, value, source=id)
                run.event_done(id)
            proposal = {"kind": "reply", "event": id, "text": step["answered"], "claims": [], **({"promises": step["promises"]} if "promises" in step else {})}
            run._exit.verdicts.save(proposal, aim_at(proposal, run._office), [], model="written for this case")
            done = await run.perform(proposal, Origin(agent=self._agent_for("reply"), trigger=id))
            assert done.status == "done", done

    async def event(self, kind: str, payload: dict, id: str | None = None) -> dict:
        self._events += 1
        return await self.run.handle_event({"event_id": id or f"e-{self._events}", "kind": kind, "virtual_now": self.run.clock.now().isoformat(), "payload": payload})

    async def first_mail(self, person: str, product: str | None = None) -> None:
        """The task that the lead gives to the writer."""
        team = self.run.contacts.get("person", person)["team"]
        self.crew.add(self._agent_for("mail"), "task", f"{person}:1:1", person=person, team=team, task={"step": 1, "what": "Write the first mail."} | ({"product": product} if product else {}))
        await self.run.work_due()

    async def later(self, **time) -> None:
        self.run.clock.move_to(self.run.clock.now() + timedelta(**time))
        others = [self._another_copy() for _ in range(self.schedulers - 1)]
        try:
            await asyncio.gather(*(one.work_due() for one in (self.run, *others)))
        finally:
            for one in others:
                one.close()

    def _another_copy(self) -> Run:
        """A second copy of the program on the same store and the same doors. The lock that keeps one out at the start is left off here."""
        desk = self._desk.another() if hasattr(self._desk, "another") else gateway(self._desk, timing=self._desk.timing, pause=self._desk._pause)
        run = Run(self.run_id, self.run.live.files, self.doors, state_dir=self.folder / "state", traces_dir=self.folder / "traces", crew=Crew(desk, self.reads), start_lock=False, **self._options)
        if self.switch:
            self.switch(run)
        return run

    def sent(self, door: str = "mail") -> list[dict]:
        return self.doors[door].taken()

    def prospect_mails(self) -> list[dict]:
        return [one for one in self.sent("mail") if one["recipient"] not in self.run.live.own_people]

    def trace(self) -> list[dict]:
        path = self.folder / "traces" / f"{self.run_id}.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
