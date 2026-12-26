"""What the words of a mail say about a call: which times they name, whether they want to move it, and whether they want nothing but a call.

Observed in the real run of 30 teams: a customer whose call stood in the calendar was offered other times, was told that the time of their own call
was not available, and had seven calls booked one after the other. The check for circles saw nothing, because each mail had another time in it.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

SOON = timedelta(hours=24)  # an answer often comes later than that, and then the time has passed
ENOUGH_LATER = 3
MOST_PASSED = 2  # so many calls with one person whose time has passed, and then a person has to look at it

_CLOCK = re.compile(r"(?<![\d:.])(\d{1,2}):(\d\d)(?::\d\d)?(?!\d)\s*(am|pm)?\b|(?<![\d:.])(\d{1,2})\s*(am|pm)\b|\b(?:at|or|and)\s+(\d{1,2})\s*(?:utc|gmt|o['’]clock)\b|T(\d\d):(\d\d)", re.IGNORECASE)
_DATE = re.compile(r"\b(\d{4}-\d\d-\d\d)")
_MOVE = re.compile(
    r"\b(?:mov(?:e|ing)|reschedul\w*|postpon\w*|cancel\w*|push\w*\s+(?:it|the|our|back)|(?:an)?other\s+(?:time|day|slot|date)s?|(?:different|new|better)\s+(?:time|day|slot|date)s?|change\s+(?:the|our|my)\s+(?:call|time|day|date|slot|meeting)"
    r"|instead|earlier|later|cannot\s+(?:make|do|join|attend|come)|(?:not|no\s+longer)\s+(?:work|suit|fit|possible|able))\b|\b(?:ca|wo|does|do)n['’]t\s+(?:make|do|join|attend|work|suit|fit|come)\b", re.IGNORECASE,
)
_A_CALL = re.compile(r"\b(?:calls?|slots?|meet(?:ing)?s?|appointments?|book(?:ed|ing)?|talk|speak)\b", re.IGNORECASE)
_NOT_ONLY = re.compile(r"\?|\b(?:pric\w*|cost\w*|discount\w*|pilots?|orders?|stop|remove|unsubscribe|not|never)\b|n['’]t\b", re.IGNORECASE)
_NOT_FREE = re.compile(r"\b(?:not|no\s+longer)\s+(?:\w+\s+)?(?:available|free|open|possible)\b|\bn['’]t\s+(?:available|free)\b|\b(?:already\s+)?taken\b|\bunavailable\b", re.IGNORECASE)
_AN_APPOINTMENT = re.compile(r"\b(?:see(?:ing)?|meet(?:ing)?|speak(?:ing)?|talk(?:ing)?)\s+(?:to\s+|with\s+)?you\b|\bcalls?\b|\bmeeting\b|\bappointment\b", re.IGNORECASE)
_ONLY_SEE_YOU = re.compile(r"^\W*(?:we\s+)?(?:see\s+you|look(?:ing)?\s+forward|speak\s+(?:then|soon|to\s+you)|talk\s+(?:then|soon|to\s+you))\b", re.IGNORECASE)
_SOMETHING_TO_DO = re.compile(r"\b(?:write|send|mail|email|share|prepare|confirm|follow\s+up|get\s+back|come\s+back|check|answer|reply|tell|let\s+you\s+know|bring|show|find|ask|remind)\b", re.IGNORECASE)


def clocks(text: str) -> set[tuple[int, int]]:
    """Every time of day that a text names, as hour and minute."""
    found = set()
    for h1, m1, half1, h2, half2, h3, h4, m4 in _CLOCK.findall(text):
        hour, minute, half = int(h1 or h2 or h3 or h4), int(m1 or m4 or 0), (half1 or half2).lower()
        found.add((hour % 12 + 12 * (half == "pm") if half else hour, minute))
    return found


def names(text: str, at: datetime) -> bool:
    return (at.hour, at.minute) in clocks(text)


def wants_another(text: str, booked: list[datetime]) -> bool:
    """Whether they ask to move a call that is booked, in words or by naming another time."""
    days = {f"{at:%Y-%m-%d}" for at in booked}
    return bool(_MOVE.search(text)) or bool(clocks(text) - {(at.hour, at.minute) for at in booked}) or bool(set(_DATE.findall(text)) - days)


def offers_another(text: str, booked: list[datetime]) -> bool:
    """Whether our answer names a time that is not the one of their call, or says that this one cannot be had."""
    return bool(clocks(text) - {(at.hour, at.minute) for at in booked}) or bool(_NOT_FREE.search(text))


def without_the_near_ones(free: list[datetime], now: datetime) -> list[datetime]:
    """The free times that we offer. One that comes too soon is left out if enough later ones are there."""
    later = [at for at in free if at - now >= SOON]
    return later if len(later) >= ENOUGH_LATER else free


def only_a_call(text: str, before: list[str]) -> bool:
    """Whether a mail wants a call and nothing else: every other sentence in it stood in an earlier mail."""
    said = {_words(one) for text in before for one in _sentences(text)}
    now = _sentences(text)
    asks = [one for one in now if _A_CALL.search(one) and not _NOT_ONLY.search(one)]
    return bool(asks) and all(one in asks or _words(one) in said for one in now)


def is_an_appointment(text: str) -> bool:
    """"See you on Monday" is nothing that we have to do on that day."""
    return bool(_ONLY_SEE_YOU.search(text)) and not _SOMETHING_TO_DO.search(text)


def speaks_of_a_call(text: str) -> bool:
    return bool(_AN_APPOINTMENT.search(text)) and not _SOMETHING_TO_DO.search(text)


def _sentences(text: str) -> list[str]:
    return [one for one in re.split(r"(?<=[.!?])\s+|\n+", text) if re.search(r"\w", one)]


def _words(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))
