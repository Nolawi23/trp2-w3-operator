"""An automatic reply that asks us to write later. Code reads it, so that one message is due when they are back.

Observed in the real run of 30 teams: "Away until day 5. Please follow up after I am back." The job ended with nothing to do, and nobody wrote again.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from gatehouse.core.weekdays import dates_in

AWAY = "away"  # how the key of such a promise begins
WHAT = "Write to them again now that they are back. Their automatic reply asked for it."
_LONGEST = timedelta(days=120)
_AUTOMATIC = re.compile(r"\bauto(?:mat(?:ic|ed))?[\s-]*(?:reply|response|answer|message|responder)\b|\bout[\s-]+of[\s-]+(?:the[\s-]+)?office\b|\babwesenheit", re.IGNORECASE)
_LATER = re.compile(r"\b(?:follow(?:ing)?\s+up|write|get\s+in\s+touch|reach\s+out|contact\s+(?:me|us)|try|e-?mail|message|check\s+in|get\s+back\s+to\s+(?:me|us)|resend|ping)\b[^.!?\n]*\b(?:after|once|when|then|later|again|from|as\s+of|on)\b", re.IGNORECASE)
_NOT_US = re.compile(r"\b(?:i|we)\s*(?:will|shall|['’]ll|am\s+going\s+to|are\s+going\s+to)\b|\b(?:not|never|urgent\w*|emergenc\w+|instead|colleagues?|meantime|meanwhile)\b|n['’]t\b", re.IGNORECASE)


def asks_to_write_later(text: str) -> bool:
    """Only an automatic reply, and only a sentence in it that asks us for it. "I will answer when I am back" asks for nothing."""
    return bool(_AUTOMATIC.search(text)) and any(_LATER.search(one) and not _NOT_US.search(one) for one in re.split(r"(?<=[.!?])\s+|\n+", text))


def due(text: str, now: datetime, gap_days: int) -> date:
    """The day after the last date that they name. If there is none that we can read, after the gap between two mails."""
    ahead = [day for day in dates_in(text, now) if now.date() <= day <= (now + _LONGEST).date()]
    return max(ahead) + timedelta(days=1) if ahead else (now + timedelta(days=gap_days)).date()
