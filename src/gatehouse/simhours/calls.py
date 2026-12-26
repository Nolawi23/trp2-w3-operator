"""Calls in a run of Sim Hours: whether somebody asks for one without a time, and what they read about the one that we booked."""

from __future__ import annotations

import re
from datetime import datetime

_TALK = (  # the thing they ask for, and not something else that is called like it
    r"(?:call(?!\s+cent)|meeting(?!\s+(?:rooms?|notes?|minutes|tools?)\b)|demo(?:nstration)?(?!\s+(?:accounts?|videos?|data|versions?|environments?|sites?|pages?|apps?|tools?)\b)"
    r"|chat(?!\s+(?:tools?|bots?|apps?|widgets?|history|support|channels?|logs?|messages?)\b)|conversation(?!\s+(?:logs?|history)\b)|appointment|walk-?through|catch-?up|zoom|sync(?!\s+(?:jobs?|tools?|errors?)\b)|(?:intro\w*|discovery|short|quick|live)\s+session)\b(?!\s+(?:of|among)\s+(?:our|my)\b)"
)
_TO_TALK = r"(?:talk|speak|chat|meet(?!\s+(?:the|your|our|this|that|all)\b)|catch\s+up)\b(?!\s+(?:\w+\s+){0,2}?(?:to|with)\s+(?:our|my|their|his|her)\b)"
_SLOT = r"(?:(?:free|open|short|quick|brief|calendar|time|[\w]+[\s-]min(?:ute)?s?)\s+)*slots?\b(?!\s+(?:for|in)\s+(?:\w+\s+){0,3}?(?:pilots?|orders?|deliver\w*|releases?|builds?|queue)\b)"
_WISH = r"(?:book|schedule|set\s*up|arrange|organi[sz]e|fix|plan|hop\s+on|jump\s+on|get\s+on|join|do|like|want|love|need|prefer|suggest|propose|welcome|appreciate|(?:can|could|may|shall|should|might)\s+we\s+(?:\w+\s+)?have|we\s+should\s+(?:\w+\s+)?have|let(?:['’]?s|\s+us)\s+have)"
_REQUEST = r"(?:(?:can|could|may|shall|should|might|would|will)\s+(?:we|you|i|somebody|someone)|let(?:['’]?s|\s+us)|please|(?:happy|glad|like|love|want)\s+to)"
_CALL = re.compile(
    rf"\b{_WISH}\b(?:\s+(?!(?:not|no|had|with)\b)[\w'’-]+){{0,3}}?\s+(?:a|an|the|another|one|our|your|that)\s+(?:[\w-]+\s+){{0,2}}?{_TALK}"
    rf"|\b(?:ready|happy|open|up|keen|free|available)\s+(?:to|for)\s+(?:a|an)\s+(?:[\w-]+\s+){{0,2}}?{_TALK}"
    rf"|\b(?:a|an)\s+(?:[\w-]+\s+){{0,2}}?{_TALK}\s+(?:would|could|might)\s+(?:\w+\s+)?(?:help|be|work|suit)\b"
    r"|\b(?:could|can|would|will)\s+(?:you|somebody|someone)\s+(?:please\s+)?(?:call|ring|phone)\s+(?:me|us)\b|\bplease\s+(?:call|ring|phone)\s+(?:me|us)\b"
    rf"|\b(?:can|could|shall|may|might|should)\s+we\s+(?:\w+\s+)?{_TO_TALK}"
    r"|\b(?:hop|jump|get|talk|speak|meet)\s+(?:on|over|via|by)\s+(?:zoom|teams|google\s+meet|video|the\s+phone|phone)\b"
    rf"|\b(?:happy|glad|free|available|keen)\s+to\s+{_TO_TALK}"
    r"|\b(?:book|find|get)\s+(?:some\s+|a\s+(?:little\s+)?)?time\s+with\s+(?:you|your|somebody|someone)\b"
    r"|\b(?:want|like|love|need|prefer)\s+to\s+(?:talk|speak|chat|meet)\s+(?:(?:to|with)\s+)?(?:you|your|somebody|someone)\b",
    re.IGNORECASE,
)
_CALL_IF_ASKED = re.compile(  # words that ask for a call only in a question or a request. Observed: one way to ask for a slot was not known, and nobody booked it
    rf"\b(?:book|grab|get|find|reserve|pick|take|have|give|send|show|offer|squeeze\s+in|sort\s+out)\s+(?:(?:me|us|in)\s+)?(?:a|an|some|any|another|one|your)\s+(?:{_SLOT}|(?:[\w-]+\s+){{0,3}}?{_TALK})"
    rf"|\b(?:times?|moment|minutes?|mins?|hours?)\s+(?:free\s+|available\s+)?(?:to|for)\s+(?:(?:a|an|us\s+to)\s+)?(?:[\w-]+\s+){{0,2}}?(?:{_TO_TALK}|{_TALK})"
    rf"|\b(?:free|available|around)\s+(?:to|for)\s+(?:(?:a|an)\s+)?(?:[\w-]+\s+){{0,2}}?(?:{_TO_TALK}|{_TALK})"
    r"|\b(?:you|we|i)\s+(?:\w+\s+){0,2}?(?:spare|have|got|get|find|set\s+aside|borrow)\s+(?:(?:me|us)\s+)?(?:(?!(?:in|within|per|every|after)\b)[\w-]+\s+){0,3}?(?:minutes?|mins?|half\s+an\s+hour|an\s+hour)(?=\s*(?:[?,.]|$|(?:to|for|with|on|of\s+your\s+time|this|next|today|tomorrow)\b))"
    rf"|\b(?:any\s+chance\s+of|would|could|is|how\s+about|what\s+about)\s+(?:a|an)\s+(?:[\w-]+\s+){{0,2}}?{_TALK}"
    rf"|\b(?:on|over|in)\s+a\s+(?:[\w-]+\s+){{0,2}}?{_TALK}|\byour\s+(?:calendar|diary|agenda)\s+looks?\b"
    r"|\bcalendar\s+(?:invit\w+|links?|slots?)\b|\b(?:slots?|times?|gaps?|room|space|openings?|something)\s+(?:\w+\s+){0,2}?(?:in|on)\s+(?:your|the)\s+(?:calendar|diary|agenda)\b",
    re.IGNORECASE,
)
_ASKED = re.compile(rf"\?\W*$|\b{_REQUEST}\b|\bfeel\s+free\s+to\b|^\W*(?:send|share|drop|put|find|pick|book|grab)\b", re.IGNORECASE)
_WHY_NOT = re.compile(r"\bwhy\s+(?:don['’]?t\s+we|not|do\s+we\s+not)\b", re.IGNORECASE)
_NO_CALL = re.compile(r"\b(?:no|not|never|without|cannot|rather\s+than|instead\s+of|before)\b|n['’]t\b", re.IGNORECASE)
_WANTS_NONE = re.compile(rf"(?:\b(?:no|not|never|without)|n['’]t)\s+(?:[\w-]+\s+){{0,4}}?(?:{_TALK}|{_TO_TALK}|call\b|slots?\b)", re.IGNORECASE)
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
    sentences = [_WHY_NOT.sub("let us", one) for one in _SENTENCES.split(theirs)]
    return any((_CALL.search(one) or _CALL_IF_ASKED.search(one) and _ASKED.search(one)) and not _NO_CALL.search(one) for one in sentences)


def wants_none(theirs: str, quote: str) -> bool:
    """Whether the sentence with these words says that they want no call."""
    said = " ".join(quote.split()).lower()
    return any(said in " ".join(one.split()).lower() and _WANTS_NONE.search(_WHY_NOT.sub("let us", one)) for one in _SENTENCES.split(theirs))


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
