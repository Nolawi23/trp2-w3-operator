"""Whether words of a customer order a pilot. The model says that they do, and code stops what is plainly no order.

What makes a sentence a question, a no, a maybe or a condition is the check of the Sim Hours orders. Here comes what our own orders need beside it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from gatehouse.simhours.orders import no_yes, taken_back

__all__ = ["no_order", "other_number", "taken_back", "that_order"]

_MOST_SHOWN = 300
_SENTENCES = re.compile(r"(?<=[.!?])\s+|\n+")
_ORDERS_IT = re.compile(
    r"\bgo(?:es|ing)?\s+ahead\b|\bmov(?:e|ing)\s+(?:ahead|forward)\b|\bkick(?:ing)?\s+off\b|\bput\b.{0,40}\bthrough\b|\bcount\s+us\s+in\b|\b(?:order|place|submit|start|begin|proceed|launch|take|buy|run)\b"
    r"|\b(?:want|like|love|need)\s+(?:a|an|the|one|your|this|that)\b|\blet['’]?s\s+(?:do|try)\b|\bagreed?\b", re.IGNORECASE,
)
_WANTS_WORDS = re.compile(r"\b(?:tell|send|show|give|explain|know|learn|hear|read|see|understand)\b[^.!?]*\b(?:more|about|what|how|whether|details?|information|info)\b", re.IGNORECASE)
_ABOUT_IT = re.compile(r"\bpilots?\b|\border(?:s|ed|ing)?\b|\bchanges?\b|\bgo\s+ahead\b", re.IGNORECASE)
_NUMBERS = {word: n for n, word in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
_CHANGES = re.compile(rf"\b(\d{{1,3}}|{'|'.join(_NUMBERS)})(?:\s*-\s*|\s+(?:\w+\s+)?)changes?\b", re.IGNORECASE)


def _without_our_yes(text: str, owners: Iterable[str]) -> str:
    """"Once your founder approves" is no condition of theirs: every order waits for that. "Once our board approves" is one."""
    ours = "|".join([r"your\s+\w+", r"the\s+owner", *map(re.escape, owners)])
    return re.sub(rf"[\s,]*\b(?:once|when|after|as\s+soon\s+as|if)\s+(?:(?:{ours})\s+(?:has\s+)?(?:approve[sd]?|sign(?:s|ed)\s+off|agree[sd]?|says\s+yes)|approved)(?:\s+it)?\b(?!\s+by\b)", "", text, flags=re.IGNORECASE)


def _plain(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.replace("’", "'").replace("'", "").lower()))


def no_order(theirs: str, quote: str, owners: Iterable[str] = ()) -> str | None:
    """Why this quote, which stands in their mail, orders nothing. None if it does."""
    owners = list(owners)
    if why := no_yes(_without_our_yes(theirs, owners), _without_our_yes(quote, owners)):
        return why
    return None if that_order(theirs, quote) else "does not order a pilot"


def that_order(theirs: str, quote: str) -> str:
    """Of what they quoted, the whole sentences that order, and nothing else of their mail. It is short, because it goes to the second check."""
    wanted = _plain(quote)
    near = [one.strip() for one in _SENTENCES.split(theirs) if wanted and _plain(one) and (wanted in _plain(one) or _plain(one) in wanted)]
    return " ".join(one for one in near if _ORDERS_IT.search(one) and _ABOUT_IT.search(one) and not _WANTS_WORDS.search(one))[:_MOST_SHOWN]


def other_number(text: str, changes: int) -> int | None:
    """A number of changes in this text that our pilot does not have."""
    found = [_NUMBERS.get(one.lower()) or int(one) for one in _CHANGES.findall(text)]
    return next((n for n in found if n != changes), None)
