"""Calls in a run of Sim Hours: whether somebody asks for one without a time, and what they read about the one that we booked."""

from __future__ import annotations

import re
from datetime import datetime

_WISH = r"(?:book|schedule|set\s*up|arrange|organi[sz]e|fix|plan|hop\s+on|jump\s+on|get\s+on|join|do|like|want|love|need|prefer|suggest|propose|(?:can|could|may|shall|should|might)\s+we\s+(?:\w+\s+)?have|let(?:['’]?s|\s+us)\s+have)"
_CALL = re.compile(
    rf"\b{_WISH}\b(?:\s+(?!(?:not|no|had|with)\b)[\w'’-]+){{0,3}}?\s+(?:a|an|the|another|one|our|your|that)\s+(?:[\w-]+\s+){{0,2}}?(?:call|meeting|demo)\b(?!\s+cent)"
    r"|\b(?:ready|happy|open|up|keen|free)\s+(?:to|for)\s+(?:a|an)\s+(?:\w+\s+)?(?:call|meeting|demo)\b"
    r"|\b(?:could|can|would|will)\s+(?:you|somebody|someone)\s+(?:please\s+)?(?:call|ring|phone)\s+(?:me|us)\b|\bplease\s+(?:call|ring|phone)\s+(?:me|us)\b"
    r"|\b(?:can|could|shall|may)\s+we\s+(?:talk|speak)\b",
    re.IGNORECASE,
)
_NO_CALL = re.compile(r"\b(?:no|not|never|without|cannot|rather\s+than|instead\s+of|before)\b|n['’]t\b", re.IGNORECASE)
_WHEN = re.compile(  # "week-2" is the start of an order, so it is no time for a call
    r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)days?\b|\b(?:mon|tue|wed|thu|fri|sat)\b|\b(?:january|february|march|april|june|july|august|september|october|november|december)\b"
    r"|\bmay\s+\d|\b\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?may\b|\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}[:.h]\d{2}\b|\b\d{1,2}\s*(?:am|pm|a\.m\.|p\.m\.|uhr|o['’]?clock|utc|gmt)\b|\b\d{1,2}/\d{1,2}\b"
    r"|\b(?:today|tonight|tomorrow|noon|midday|mornings?|afternoons?|evenings?)\b|\b(?:this|next|following)\s+(?:week|month)\b|\bin\s+\w+\s+(?:hours?|days?|weeks?)\b|\bday\s*-?\d"
    r"|\b(?:first|second|third|last|other|either|that|this|same)\s+(?:one|slot|time|option|date)\b",
    re.IGNORECASE,
)
_ASKS_FOR_A_TIME = re.compile(
    r"\b(?:what|which)\s+(?:day|date|time|slot)s?\b|\bwhen\s+(?:would|could|can|are|is|do|does|suits?)\b|\b(?:day|date|time|slot)s?\s+(?:that\s+)?(?:would\s+)?(?:suits?|works?)\b[^.!]*\?"
    r"|\b(?:propose|suggest|name|pick|choose|send)\s+(?:me\s+|us\s+)?(?:a|some|one|any|two|your)\s+(?:\w+\s+)?(?:day|date|time|slot)s?\b",
    re.IGNORECASE,
)
_FULL = re.compile(
    r"\b(?:no|not\s+any|n['’]t\s+any)\s+(?:\w+\s+){0,2}?(?:slots?|times?|dates?|appointments?|availability)\b|\bnothing\s+(?:is\s+)?(?:free|open|available)\b|\b(?:fully\s+booked|booked\s+out|calendar\s+is\s+(?:full|empty))\b", re.IGNORECASE
)
_SENTENCES = re.compile(r"(?<=[.!?;])\s+|\n+")


def wants_a_call(theirs: str) -> bool:
    """They ask for a call. A sentence with a no in it is for the agent to read."""
    return any(_CALL.search(one) and not _NO_CALL.search(one) for one in _SENTENCES.split(theirs))


def names_a_time(text: str) -> bool:
    return _WHEN.search(text) is not None


def leaves_the_time_open(text: str) -> bool:
    """An answer of ours that asks for a time or names one, although code books the call."""
    return names_a_time(text) or _ASKS_FOR_A_TIME.search(text) is not None


def says_nothing_is_free(text: str) -> bool:
    return _FULL.search(text) is not None


def told(at: datetime, slot: str | None = None) -> str:
    """What code writes under our answer. `slot`: the calendar gave it no clock time, so its name has to do."""
    when = f"in the slot '{slot}'" if slot else f"on {at:%A} {at.day} {at:%B %Y} at {at:%H:%M} UTC"
    return f"Your call with us is booked {when}. If another time suits you better, tell me and we will change it."
