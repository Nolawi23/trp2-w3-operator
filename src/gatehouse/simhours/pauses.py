"""A pause is no opt-out: whether somebody asks for no more contact at all, or only has no time until some day."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

_SENTENCES = re.compile(r"(?<=[.!?;])\s+|\n+")
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
_COUNT = {"a": 1, "an": 1, "one": 1, "couple": 2, "two": 2, "three": 3, "few": 3, "some": 3, "several": 3, "four": 4, "five": 5, "six": 6, "eight": 8, "ten": 10}
_DAYS = {"day": 1, "week": 7, "month": 30, "quarter": 90}
_USUAL = timedelta(days=14)  # they name no day

_FOR_SOME = re.compile(rf"\b(\d{{1,2}}|{'|'.join(_COUNT)})(?:\s+(?:or\s+\w+|of|more|full|busy))*\s+(day|week|month|quarter)s?\b", re.IGNORECASE)
_NEXT = re.compile(r"\b(?:this|next|rest\s+of\s+the|end\s+of\s+the)\s+(week|month|quarter)\b", re.IGNORECASE)
_UNTIL = re.compile(rf"\b(?:until|till|before|in|after)\s+(?:(?:early|mid|late|the\s+end\s+of)[\s-]+)?(?:(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?)?({'|'.join(_MONTHS)})\b(?:\s+(\d{{1,2}})(?!\d))?", re.IGNORECASE)
_OPEN_END = re.compile(r"\b(?:until|till|for\s+(?:now|a\s+while|a\s+bit|the\s+moment)|after\s+(?:the|our)\s+\w+|at\s+the\s+moment|right\s+now)\b", re.IGNORECASE)
_AWAY = re.compile(
    r"\b(?:quiet|silent|heads?[\s-]+down|swamped|snowed\s+under|tied\s+up|buried|busy|unavailable|offline|on\s+(?:\w+\s+)?(?:leave|holidays?|vacation)|out\s+of\s+(?:the\s+)?office|travel+ing|no\s+time|paus(?:e|ing)|on\s+hold|park(?:ing)?\s+this)\b",
    re.IGNORECASE,
)
_LATER = re.compile(  # it needs a time to be a pause
    r"\b(?:(?:get|come|circle|be|check|report|write|touch)\s+(?:\w+\s+)?back|(?:ping|write|mail|e-?mail|message|contact|call|disturb|bother|remind)(?:ing)?\s+(?:to\s+)?(?:me|us)|reach\s+out|follow\s+up|catch\s+up|touch\s+base|hear\s+from|not\s+(?:now|yet)|try\s+(?:me|us|again))\b",
    re.IGNORECASE,
)
_ALWAYS = re.compile(  # these ask for silence for ever, whatever stands beside them
    r"\bunsubscrib\w*|\bopt(?:ed|ing|s)?[\s-]*out\b|\b(?:remove|delete|erase|strike)\s+(?:me|us|my|our)\b|\btake\s+(?:me|us|my\s+\w+|our\s+\w+)\s+off\b|\boff\s+(?:your|the|this)\s+(?:\w+\s+)?list\b|\bleave\s+(?:me|us)\s+(?:alone|in\s+peace)\b"
    r"|\blose\s+(?:my|our)\s+(?:number|address|e-?mail)\b|\b(?:never|ever)\s+(?:\w+\s+){0,2}?(?:contact|write|mail|e-?mail|message|call|again)\b|\bspam\w*\b|\bno\s+(?:more|further)\s+(?!(?:questions?|changes?|calls?\s+(?:needed|necessary)|time)\b)\w+",
    re.IGNORECASE,
)
_TO_US = r"(?:contact\w*|writ(?:e|ing)|mail(?:s|ing)?|e-?mail(?:s|ing)?|messag(?:e|es|ing)|call(?:s|ing)?|reach(?:ing)?\s+out|follow(?:ing)?[\s-]+up|send(?:ing)?|hear(?:ing)?|outreach|sales\s+\w+|pitch\w*|bother(?:ing)?|contacted|(?:be|being)\s+(?:mailed|messaged|called))"
_STOP = re.compile(rf"\b(?:stop|cease|quit|end)\s+(?:\w+\s+){{0,2}}?{_TO_US}\b|(?:\b(?:do|does|would|will|should)\s+not|n['’]t|\bnot|\bno|\brather\s+not|\bno\s+longer)\s+(?:\w+\s+){{0,4}}?{_TO_US}\b|^\W*(?:please\s+)?stop\W*$", re.IGNORECASE)

_US = r"(?:me|us|my\s+\w+|our\s+\w+)"
_WRITING = r"(?:contact|writ|mail|e-?mail|messag|call|approach|bother|reach|send|follow)\w*"
_MAILS = r"(?:e-?mails?|mails?|messages?|letters?|newsletters?|notes?|contact|outreach|communications?|correspondence)"
_FOR_GOOD = re.compile(  # said in other words than the phrases of the owner's rule, and nothing else can be meant
    rf"\b(?:refrain|abstain|desist)\s+from\s+(?:any\s+(?:more|further|future)\s+{_MAILS}\b(?:\s+(?:to|with)\s+{_US}\b)?|{_WRITING}\s+(?:to\s+|out\s+to\s+)?{_US}\b)"
    rf"|\b(?:last|final)\s+{_MAILS}\s+(?:that\s+|which\s+)?(?:i|we)(?:['’]d)?\s+(?:(?:ever|would|will|want|wish|expect|like|care)\s+)*(?:to\s+)?(?:want|get|receive|see|have|read|accept|hear)?\s*(?:to\s+(?:get|receive|see|have|read)\s+)?(?:from|by)\s+you\b"
    rf"|\b(?:not|never|no)\s+(?:\w+\s+){{0,3}}?(?:receive|get|accept|see|read|want)\s+(?:another|one\s+more|a\s+single(?:\s+more)?)\s+{_MAILS}\b"
    r"|(?<!not\s)(?<!n['’]t\s)(?<!never\s)\bforget\s+(?:about\s+)?(?:(?:me|us)\b(?!\s+\w)|(?:that\s+)?(?:we|i)\s+(?:even\s+|ever\s+)?exist)|\b(?:as\s+if|like|pretend(?:\s+that)?)\s+(?:we|i)\s+(?:do|did)(?:\s+not|n['’]t)\s+exist\b"
    rf"|\b(?:withdraw|revoke)\w*\s+(?:my|our|any|all)\s+(?:\w+\s+)?(?:consent|permission)\b|\bobject\s+to\s+[^.!?]*\b(?:marketing|advertising|outreach|direct\s+mail|sales\s+{_MAILS})\b"
    rf"|\bnever\s+(?:\w+\s+){{0,3}}?(?:hear|heard|get|receive)\s+(?:anything\s+)?from\s+(?:\S+\s+){{1,3}}?again\b",
    re.IGNORECASE,
)
_ASKS_US = re.compile(r"^\W*(?:please\s+)?(?:can|could|would|will)\s+you\b", re.IGNORECASE)
_WITHOUT_END = re.compile(r"\b(?:again|any\s?more|ever|never|further|at\s+all|for\s+good|for\s+ever|forever|permanently|no\s+longer|in\s+(?:the\s+)?future)\b", re.IGNORECASE)
_PARTS = re.compile(r"\s*[,:]\s+|\s+[-–—]+\s+|\s+(?=(?:and|but|because|since|as)\s)", re.IGNORECASE)
_UNTIL_THEN = re.compile(r"\s*(?:(?:and|but|so|please|at\s+least|not)\s+)*(?:until|till|before)\b", re.IGNORECASE)
_ABOUT_CONTACT = re.compile(r"\b(?:contact|writ|wrote|e-?mail|mail|messag|call|reach|hear|list|consent|market|outreach|remov|delet|stop|cease|forget|spam|bother|alone|exist|not(?:e|es)\b|never|last\b|final)\w*", re.IGNORECASE)


def _a_time(sentence: str, now: datetime) -> datetime | None:
    if found := _UNTIL.search(sentence):
        month, day = _MONTHS.index(found[2].lower()) + 1, int(found[1] or found[3] or 1)
        for year in (now.year, now.year + 1):
            try:
                if (at := datetime(year, month, day, tzinfo=UTC)) > now:
                    return at
            except ValueError:
                return now + _USUAL
    if found := _FOR_SOME.search(sentence):
        return now + timedelta(days=(int(found[1]) if found[1].isdigit() else _COUNT[found[1].lower()]) * _DAYS[found[2].lower()])
    if found := _NEXT.search(sentence):
        return now + timedelta(days=_DAYS[found[1].lower()])
    return now + _USUAL if _OPEN_END.search(sentence) else None


def until(theirs: str, now: datetime) -> datetime | None:
    """The end of the pause that they ask for or announce, or None."""
    for sentence in _SENTENCES.split(theirs):
        if sentence.rstrip().endswith("?") or _ALWAYS.search(sentence):
            continue
        at = _a_time(sentence, now)
        if _AWAY.search(sentence) or at and (_LATER.search(sentence) or _STOP.search(sentence)):
            return at or now + _USUAL
    return None


def asks_for_silence(theirs: str, quote: str, now: datetime) -> bool:
    """Whether the quoted words ask for no more contact at all. "Not until March" is a pause, also when only the first half is quoted."""
    plain = " ".join(quote.lower().split()).rstrip(" .!")
    around = next((sentence for sentence in _SENTENCES.split(theirs) if plain in " ".join(sentence.lower().split())), quote)
    if _ALWAYS.search(quote):
        return True
    return _STOP.search(quote.strip()) is not None and _a_time(around, now) is None


def _is_one(sentence: str, now: datetime) -> bool:
    return until(sentence, now) is not None


def _without_end(sentence: str, now: datetime) -> list[str]:
    """The parts of the sentence of a pause that hold without any end: "do not write to me again, I am away until February"."""
    parts = _PARTS.split(sentence)
    return [part for n, part in enumerate(parts) if _WITHOUT_END.search(part) and _a_time(part, now) is None and not any(_UNTIL_THEN.match(later) for later in parts[n + 1 :])]


def beside(theirs: str, now: datetime) -> str:
    """What they wrote without their words about a pause. Every sentence counts for itself, so a pause hides nothing of the rest."""
    return "\n".join(part for sentence in _SENTENCES.split(theirs) if sentence.strip() for part in (_without_end(sentence, now) if _is_one(sentence, now) else [sentence]))


def for_good(theirs: str, now: datetime) -> str | None:
    """The sentence that clearly asks for no more contact at all, in words that the owner's rule does not have, or None."""
    for sentence in _SENTENCES.split(beside(theirs, now)):
        if _FOR_GOOD.search(sentence) and (not sentence.rstrip().endswith("?") or _ASKS_US.search(sentence)):
            return " ".join(sentence.split())
    return None


def leaves_a_doubt(theirs: str, now: datetime) -> bool:
    """Whether a mail with a pause says something else about our writing. Then somebody has to read it."""
    return _ABOUT_CONTACT.search(beside(theirs, now)) is not None


def only_a_pause(theirs: str, quote: str, now: datetime) -> bool:
    """Whether every sentence that the quote touches is about a pause, and none asks for silence for ever."""
    said, plain = [(one, " ".join(one.lower().split())) for one in _SENTENCES.split(theirs) if one.strip()], " ".join(quote.lower().split()).strip(" .!")
    touched = [one for one, words in said if plain in words or words.strip(" .!?;") in plain] or [quote]
    return all(_is_one(one, now) and not _without_end(one, now) for one in touched)
