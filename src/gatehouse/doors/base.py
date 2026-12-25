"""What every door to the outside offers, and the two ways it can fail."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class Message:
    key: str  # the run id and the fixed key of the action
    recipient: str
    text: str
    data: dict[str, Any] = field(default_factory=dict)  # the same content field by field, for the service

    @property
    def text_hash(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()


class NotTaken(Exception):
    """The service surely did not take the message. Sending it again is safe."""


class NoAnswer(Exception):
    """Nobody knows whether the service took the message."""


class Door(Protocol):
    takes_key: bool  # the same key twice is taken once
    can_look_up: bool  # it can say whether it has a message
    tokens: tuple[str, ...]  # every secret that it holds: we cut them out of what a service says when something fails

    async def send(self, message: Message) -> str:
        """Hand the message over. Gives the service's own id for it."""

    async def look_up(self, message: Message) -> list[str]:
        """The service's ids for this key or, without keys, for this recipient and exact text."""
