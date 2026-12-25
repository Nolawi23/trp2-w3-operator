"""One piece of work for one agent: what started it, whom it is about, and what it needs before it may end."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any

PEOPLE, OWED, FOLLOW_UP, NEW, PLAN = range(5)  # in this order when several jobs are due


@dataclass(frozen=True)
class Job:
    id: str
    agent: str
    kind: str  # the event, what is due, or "task"
    event: str | None = None
    person: str | None = None
    team: str | None = None
    task: dict[str, Any] = field(default_factory=dict)  # `step` for a mail of a sequence, `answers` for a message that we owe, `what` in words
    rank: int = PEOPLE
    attempt: int = 1
    moves: int = 0  # how often another model had to begin the attempt again
    state: str = "open"
    result: str | None = None
    tries: int = 0

    @classmethod
    def of(cls, row: sqlite3.Row) -> Job:
        return cls(**{name: json.loads(row[name]) if name == "task" else row[name] for name in cls.__dataclass_fields__})

    @property
    def thread(self) -> str:
        return f"{self.id}#{self.attempt}.{self.moves}"

    @property
    def lane(self) -> str:
        """Two jobs of one lane never run at the same time."""
        return self.team or self.person or self.agent

    @property
    def answers_people(self) -> bool:
        return self.rank == PEOPLE

    @property
    def trigger(self) -> str:
        """What stands behind everything that comes out of this job."""
        return self.event or self.id
