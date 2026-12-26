"""Finds a weekday that does not fit the date next to it. Models count days badly, and the reader comes on the wrong one.

A weekday without a date says nothing that we can check. A date without a year is the one nearest to now.
"""

from __future__ import annotations

import re
from datetime import date, datetime

_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_WEEKDAY = r"\b(?P<weekday>(?:mon|tues|wednes|thurs|fri|satur|sun)day|mon|tues?|wed|thu(?:rs?)?|fri|sat|sun)\b\.?"
_MONTH = r"(?:january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\b\.?"
_DAY = r"\d{1,2}(?:st|nd|rd|th)?(?!\d|:\d)"
_SPAN = rf"{_DAY}(?: ?(?:-|–|to|and|or) ?{_DAY})?"  # also 29-31, and 29 and 30
_YEAR = r"(?:,? (?P<{}>20\d\d)\b)?"
_DATE = rf"(?:(?P<iso>\d{{4}}-\d\d-\d\d)|(?P<m1>{_MONTH}) (?:the )?(?P<d1>{_SPAN}){_YEAR.format('y1')}|(?P<d2>{_SPAN}) (?:of )?(?P<m2>{_MONTH}){_YEAR.format('y2')})"
_CLOCK = r"(?:(?:at |from )?\d{1,2}(?!\d)(?::\d\d)? ?(?:am\b|pm\b)?,? ?(?:utc\b|gmt\b)?,? ?(?:on )?)?"
_FIRST = re.compile(rf"{_WEEKDAY},? ?\(?{_CLOCK}(?:the )?{_DATE}", re.IGNORECASE)  # Wednesday, December 31
_LAST = re.compile(rf"{_DATE}(?: ?\( ?|,? (?:is |was )?an? |,? is |, ){_WEEKDAY}(?=[.,;:!?)]| at\b|$)", re.IGNORECASE)  # December 31, a Wednesday
_ANY_DATE = re.compile(_DATE, re.IGNORECASE)
_WE_WILL = re.compile(r"\b(?:I|we)(?:'ll|’ll| will| shall| am going to| are going to)\b.*\b(?:write|send|contact|mail|email|message|get back|come back|reach out|follow up|check in|reconnect|be in touch)\b", re.IGNORECASE)
_ONLY_A_DAY = re.compile(rf"{_WEEKDAY},? the (?P<day>\d{{1,2}})(?:st|nd|rd|th)\b(?=[.,;:!?)]|$| (?:at|from|between|is|or|and|if|works|suits|would)\b)", re.IGNORECASE)


def wrong(text: str, now: datetime) -> list[str]:
    """What to correct, one line for every weekday that does not fit."""
    text, problems = " ".join(text.split()), []
    for pattern in (_FIRST, _LAST):
        for found in pattern.finditer(text):
            days = _dates(found, now.date())
            if not any(day.weekday() == _number(found["weekday"]) for day in days):
                problems.append(_says(found[0], days))
        text = pattern.sub("\ufffc", text)  # a date belongs to one weekday
    for found in _ONLY_A_DAY.finditer(text):
        days = [day for month in (0, 1, -1) if (day := _day(now.year + (now.month - 1 + month) // 12, (now.month - 1 + month) % 12 + 1, int(found["day"])))]
        if not any(day.weekday() == _number(found["weekday"]) for day in days):
            problems.append(_says(found[0], days))
    return list(dict.fromkeys(problems))


def promised(text: str, now: datetime) -> list[tuple[str, date]]:
    """Each sentence that says that we write or send something on a day to come, with that day."""
    found = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        if _WE_WILL.search(sentence):
            found += [(" ".join(sentence.split()), day) for one in _ANY_DATE.finditer(sentence) for day in _dates(one, now.date())[:1] if day > now.date()]
    return found


def dates_in(text: str, now: datetime) -> list[date]:
    """Every date that a text names."""
    return [day for found in _ANY_DATE.finditer(" ".join(text.split())) for day in _dates(found, now.date())]


def _says(words: str, days: list[date]) -> str:
    fits = f"{days[0]} is a {_DAYS[days[0].weekday()]}" if days else "there is no such day"
    return f"'{words.strip(' (')}' does not fit: {fits}. Correct the weekday or the date"


def _number(weekday: str) -> int:
    return next(n for n, name in enumerate(_DAYS) if name.lower().startswith(weekday.lower()[:3]))


def _dates(found: re.Match, today: date) -> list[date]:
    if found["iso"]:
        year, month, day = map(int, found["iso"].split("-"))
        return [one] if (one := _day(year, month, day)) else []
    month = _MONTHS.index((found["m1"] or found["m2"])[:3].lower()) + 1
    span, year = found["d1"] or found["d2"], found["y1"] or found["y2"]
    days = [int(n) for n in re.findall(r"\d+", span)]
    if len(days) == 2 and re.search(r"-|–|to", span):
        days = list(range(days[0], days[1] + 1))
    years = [int(year)] if year else [today.year - 1, today.year, today.year + 1]
    return [min(near, key=lambda one: abs(one - today)) for day in days if (near := [one for y in years if (one := _day(y, month, day))])]


def _day(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None
