"""An exchange that goes in circles: they say only what they said before, and our answers change nothing about it.

Observed in a dry run: "you already sent me this" came 57 times from one person, and each time an agent answered. Code sees such an exchange without
a model. In doubt a message is new: one answer too many costs a cent, a question that nobody reads costs a customer.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

AGAIN = 2  # so many messages in a row without anything new get an answer. A short "yes" can mean something new each time


def same_words(one: str, other: str) -> bool:
    """The same words in the same order, whatever the signs, the breaks and the capitals. Another number is another word."""
    return _words(one) == _words(other)


def nothing_new_since(messages: Sequence[tuple[str, str]]) -> tuple[str, int]:
    """For the messages of one person as (id, text), the oldest first: the last one with something new in it, and how many came after it."""
    said: set[str] = set()
    last, after = "", 0
    for id, text in messages:
        sentences = {words for part in re.split(r"(?<=[.!?])\s+|\n+", text) if (words := _words(part))}
        if sentences <= said and last:
            after += 1
        else:
            last, after = id, 0
        said |= sentences
    return last, after


def _words(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))
