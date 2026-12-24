"""What one run works with: its store, its clock, and everything that is read through them."""

from __future__ import annotations

from dataclasses import dataclass

from gatehouse.core.clock import Clock
from gatehouse.core.contacts import Contacts
from gatehouse.core.store import Store
from gatehouse.core.trace import Trace
from gatehouse.registry import Live


@dataclass(frozen=True)
class Office:
    run_id: str
    store: Store
    clock: Clock
    live: Live
    contacts: Contacts
    trace: Trace

    def name(self, person: str | None) -> str:
        """The full name of a prospect or of one of the owner's own people."""
        return self.live.own_people.get(person) or self.contacts.name("person", person)
