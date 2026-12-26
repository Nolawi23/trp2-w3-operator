"""The gateway to the models for a run of our own market: the one of the agents, with two caps and a clean end.

In Sim Hours time goes on while no model answers, so there a job waits and is tried again later. Here virtual time can stand still.
So an outage is waited out in real time, and when that does not help, or a cap or the limit of a day is reached, or a key has no money
left, the run ends where it is. Nothing of that is told to the agents or the owner, and `--resume` goes on as if there had been no break.
"""

from __future__ import annotations

import asyncio
import re
import sqlite3
import time
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

from gatehouse.agents.gateway import Gateway, NoAnswer, TimeIsUp
from gatehouse.agents.providers import KEYS, Answer, Fault, Provider, Request, connect
from gatehouse.agents.spend import Spend
from gatehouse.config import JOBS, KEYS_FILE, PAID_CAP_USD, SPEND_FILE, ConfigError, JobTiming, read_key

MODELS = {"fake": (), "fake-hard": (), "gemini": ("gemini",), "free": ("gemini", "groq"), "openrouter": ("openrouter",), "all": ("gemini", "groq", "openrouter")}
CALM = replace(JOBS, slice_s=24 * 3600, start_slice_s=24 * 3600)  # Sim Hours waits for us no longer than a minute or two. Our own market does
WAITS_S = (15.0, 30.0, 60.0, 120.0, 240.0)  # when no model answers. After the last one the run pauses
_OUTAGE = re.compile(r"HTTP (?:429|5\d\d)|no connection|no answer in [\d.]+ s")  # the service, not this one question
_NO_MONEY = re.compile(r"HTTP 40[23]: (?![^;]*(?:moderation|flagged))", re.IGNORECASE)  # the key, not the service. A 403 of a filter is about this one question
_NOT_SENT = re.compile(r"no connection \(Connect(?:Error|Timeout)\)")
_ENDED = float("inf")


class Caps:
    """What this run may still ask and spend. In a file beside the run, so that a pause does not begin the count anew."""

    def __init__(self, path: Path, calls: int, usd: float):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.most_calls, self.most_usd = calls, usd
        self._db = sqlite3.connect(path, timeout=10, isolation_level=None)
        self._db.execute("CREATE TABLE IF NOT EXISTS calls (n INTEGER PRIMARY KEY, at REAL NOT NULL, agent TEXT, model TEXT NOT NULL)")
        self._db.execute("CREATE TABLE IF NOT EXISTS paid (n INTEGER PRIMARY KEY, usd REAL NOT NULL)")

    @property
    def calls(self) -> int:
        return self._db.execute("SELECT count(*) FROM calls").fetchone()[0]

    @property
    def usd(self) -> float:
        return self._db.execute("SELECT coalesce(sum(usd), 0) FROM paid").fetchone()[0]

    def count(self, agent: str, model: str) -> int | None:
        """One more question, if there is one left. It counts before it is asked, whatever comes back."""
        if self.calls >= self.most_calls:
            return None
        return self._db.execute("INSERT INTO calls (at, agent, model) VALUES (?, ?, ?)", (time.time(), agent, model)).lastrowid

    def give_back(self, n: int) -> None:
        """This question never left the machine."""
        self._db.execute("DELETE FROM calls WHERE n = ?", (n,))

    def reserve(self, usd: float) -> int | None:
        return self._db.execute("INSERT INTO paid (usd) VALUES (?)", (usd,)).lastrowid if self.usd + usd <= self.most_usd else None

    def settle(self, n: int, usd: float) -> None:
        self._db.execute("UPDATE paid SET usd = ? WHERE n = ?", (usd, n))


class CappedSpend(Spend):
    """The books of all runs, and the cap of this one before them."""

    def __init__(self, path: Path, cap_usd: float, wall: Callable[[], float], caps: Caps):
        super().__init__(path, cap_usd, wall)
        self._caps, self._ours, self.refused = caps, {}, None

    def reserve(self, run: str, model: str, usd: float) -> int | None:
        ours = self._caps.reserve(usd)
        if ours is None:
            self.refused = f"the cap of ${self._caps.most_usd:.2f} for this run allows no other call (${self._caps.usd:.4f} spent)"
            return None
        n = super().reserve(run, model, usd)
        if n is None:
            self._caps.settle(ours, 0)
            self.refused = f"the cap of ${self.cap_usd:.2f} for all runs together allows no other call (${self.paid_usd:.4f} spent)"
            return None
        self._ours[n] = ours
        return n

    def settle(self, n: int, usd: float) -> None:
        super().settle(n, usd)
        self._caps.settle(self._ours.pop(n), usd)


class _Counted:
    """A provider that counts every question before it is asked."""

    def __init__(self, provider: Provider, desk: Desk):
        self._provider, self._desk = provider, desk

    async def answer(self, candidate: dict, request: Request) -> Answer:
        n = None if self._desk.over else self._desk.caps.count(request.agent, candidate["model"])
        if n is None:
            self._desk.end(f"the cap of {self._desk.caps.most_calls} calls is reached")
            raise TimeIsUp
        begun = time.monotonic()
        try:
            answer = await self._provider.answer(candidate, request)
        except Fault as fault:
            if _NOT_SENT.search(str(fault)):
                self._desk.caps.give_back(n)
            raise
        answer.took = time.monotonic() - begun
        return answer

    def join(self, run: Any, reads: Any) -> None:
        if hasattr(self._provider, "join"):
            self._provider.join(run, reads)


class Desk(Gateway):
    def __init__(self, providers: dict[str, Provider], spend: CappedSpend, caps: Caps, *, waits_s: Iterable[float] = WAITS_S, timing: JobTiming = CALM, pause: bool = True, only: str | None = None):
        self.over: str | None = None  # why this part of the run ends. From then on no model is asked
        super().__init__({name: _Counted(provider, self) for name, provider in providers.items()}, spend, timing=timing, pause=pause, clock=self._time, only=only)
        self.caps, self._waits_s = caps, tuple(waits_s)
        self._tried: dict[tuple, int] = {}  # question -> how often we waited for an answer

    def _time(self) -> float:
        """When this part is over, every deadline is: the crew gives control back and keeps its jobs open as they are."""
        return _ENDED if self.over else time.monotonic()

    def another(self) -> Desk:
        """For the evals of a new version: its own office, and the same caps, books, waits and turns."""
        one = Desk({name: counted._provider for name, counted in self._providers.items()}, self.spend, self.caps, waits_s=self._waits_s, timing=self.timing, pause=self._pause)
        one._list, one._turns, one._last, one._rests = self._list, self._turns, self._last, self._rests
        return one

    def end(self, why: str) -> None:
        self.over = self.over or why

    async def ask(self, model_class: str, request: Request, *, by: str | None = None, until: float | None = None, for_people: bool = False) -> Answer:
        question = (request.agent, request.job)
        while True:
            if self.over:
                raise TimeIsUp
            try:
                answer = await super().ask(model_class, request, by=by, until=until, for_people=for_people)
            except NoAnswer as none:
                if self.spend.refused:
                    self.end(self.spend.refused)
                elif why := self._day_is_used_up(model_class):
                    self.end(why)
                elif _NO_MONEY.search(str(none)) and not _OUTAGE.search(str(none)):  # waiting brings no money, but another model may come back
                    self.end(f"a key has no money left or has reached its limit, and no other model answers: {str(none)[:300]}")
                elif not _OUTAGE.search(str(none)):
                    raise  # this question gets no good answer from any model. The crew knows what to do
                elif self._tried.get(question, 0) >= len(self._waits_s):
                    self.end(f"no model has answered for {sum(self._waits_s) / 60:.0f} minutes: {str(none)[:300]}")
                else:
                    wait = self._waits_s[self._tried.get(question, 0)]
                    self._tried[question] = self._tried.get(question, 0) + 1
                    await asyncio.sleep(wait)
                continue
            self._tried.pop(question, None)
            if self.spend.refused:  # a free model answered after all, but the money is used up
                self.end(self.spend.refused)
            return answer

    def _day_is_used_up(self, model_class: str) -> str | None:
        """Whether every model that we have a key for has used up its day, or there is none."""
        ours = [f"{one['provider']}/{one['model']}" for one in self._in_line(model_class) if one["provider"] in self._providers]
        if not ours:
            return f"there is no key for a model of the class '{model_class}'"
        if not all(self.spend.used_up(id) for id in ours):
            return None
        until = min(self.spend._db.execute("SELECT until FROM used_up WHERE model = ?", (id,)).fetchone()[0] for id in ours)
        return f"the limit of the day is used up for {', '.join(ours)}, until {datetime.fromtimestamp(until):%Y-%m-%d %H:%M} here"

    def _book(self, model_class: str, candidate: dict, id: str, request: Request, answer: Answer, seconds: float, outcome: str, paid_cents: float = 0.0) -> None:
        if seconds == _ENDED:  # it was on its way when this part ended
            seconds = getattr(answer, "took", 0.0)
        super()._book(model_class, candidate, id, request, answer, seconds, outcome, paid_cents)


def _key_of(name: str) -> str | None:
    try:
        return read_key(KEYS_FILE, name)
    except ConfigError:
        return None


def open_desk(models: str, out: Path, *, calls: int, usd: float) -> Desk:
    """The gateway for `--models`. The key of a provider that was not chosen is not even read."""
    caps = Caps(out / "caps.db", calls, usd)
    if not MODELS[models]:
        try:
            from .fake_model import FakeModel, HardModel
        except ImportError:
            from fake_model import FakeModel, HardModel
        return Desk({"gemini": HardModel() if models == "fake-hard" else FakeModel()}, CappedSpend(out / "fake-spend.db", 0, time.time, caps), caps, pause=False)
    chosen = MODELS[models]
    providers = connect(lambda entry: _key_of(entry) if entry in {KEYS[name] for name in chosen} else None)
    if missing := [KEYS[name] for name in chosen if name not in providers]:
        raise ConfigError(f"{', '.join(missing)} is missing in {KEYS_FILE}. --models {models} needs it.")
    return Desk(providers, CappedSpend(SPEND_FILE, PAID_CAP_USD, time.time, caps), caps, only="openrouter" if models == "openrouter" else None)
