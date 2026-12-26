"""General human date-and-time parser returning exact UTC `datetime` values.

Supports ISO timestamps, weekday + date + time, day/month and month/day forms,
word times ("half past ten", "quarter to three", "noon", "three pm", "four in the afternoon"),
time-before-date ("half past ten on Tuesday", "14:30 UTC on Wednesday 30 December"),
shared dates with multiple times ("Tuesday at 10:00 or 14:00"), and multiple dates in one mail.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import UTC, date, datetime, timedelta, timezone

_MONTHS: dict[str, int] = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_WEEKDAYS: dict[str, int] = {
    "mon": 0, "monday": 0,
    "tue": 1, "tues": 1, "tuesday": 1,
    "wed": 2, "weds": 2, "wednesday": 2,
    "thu": 3, "thur": 3, "thurs": 3, "thursday": 3,
    "fri": 4, "friday": 4,
    "sat": 5, "saturday": 5,
    "sun": 6, "sunday": 6,
}

_WORD_HOURS: dict[str, int] = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
}

_WORD_MINS: dict[str, int] = {
    "five": 5, "ten": 10, "fifteen": 15, "twenty": 20, "twenty-five": 25,
    "thirty": 30, "forty": 40, "forty-five": 45, "fifty": 50,
}

_WDAY_PAT = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tues?|weds?|thur?s?|fri|sat|sun)\.?"
_MONTH_PAT = r"(?:january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\.?"
_HOUR_WORD_PAT = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
_TZ_PAT = r"(?:(?:UTC|GMT)\s*(?:[+-]\d{1,2}(?::?\d{2})?)?|[+-]\d{2}:\d{2}|Z\b)"

_DATE_PAT = (
    rf"(?:"
    rf"(?:{_WDAY_PAT},?\s+)?\d{{4}}-\d{{2}}-\d{{2}}"
    rf"|(?:{_WDAY_PAT},?\s+)?\d{{1,2}}(?:st|nd|rd|th)?(?:\s+of)?\s+{_MONTH_PAT}(?:,?\s*\d{{4}})?"
    rf"|(?:{_WDAY_PAT},?\s+)?{_MONTH_PAT}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s*\d{{4}})?"
    rf"|(?:this\s+|next\s+)?(?:{_WDAY_PAT}|tomorrow|today)"
    rf")"
)

_TIME_CORE_PAT = (
    rf"(?:"
    rf"(?:half|quarter|{_HOUR_WORD_PAT}|twenty(?:-five)?|fifteen|\d{{1,2}})\s+(?:past|to)\s+(?:{_HOUR_WORD_PAT}|\d{{1,2}})"
    rf"|noon|midnight"
    rf"|\d{{1,2}}:\d{{2}}(?::\d{{2}})?"
    rf"|\d{{1,2}}\s*(?:a\.?m\.?|p\.?m\.?)"
    rf"|{_HOUR_WORD_PAT}(?:\s+o'?clock)?"
    rf")"
    rf"(?:\s*(?:a\.?m\.?|p\.?m\.?|in\s+the\s+(?:morning|afternoon|evening)|morning|afternoon|evening))*"
    rf"(?:\s*{_TZ_PAT})?"
)

_ISO_DATETIME_RE = re.compile(
    r"\b(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?(Z|[+-]\d{2}:\d{2}|\s*(?:UTC|GMT))?\b",
    re.I,
)
_DATE_THEN_TIME_RE = re.compile(
    rf"\b(?P<date>{_DATE_PAT})(?:\s+(?P<period>morning|afternoon|evening))?"
    rf"(?:,?\s*(?:at|around|@)\s+|\s+)"
    rf"(?P<times>{_TIME_CORE_PAT}(?:\s*(?:,|or|and|/)\s*(?:at\s+)?{_TIME_CORE_PAT})*)\b",
    re.I,
)
_TIME_THEN_DATE_RE = re.compile(
    rf"\b(?P<time>{_TIME_CORE_PAT})\s+(?:on\s+)?(?P<date>{_DATE_PAT})\b",
    re.I,
)
_SINGLE_TIME_RE = re.compile(rf"\b{_TIME_CORE_PAT}\b", re.I)


def _normalize(text: str) -> str:
    cleaned = unicodedata.normalize("NFKC", text)
    cleaned = re.sub(r"[\u2010-\u2015\u2212]", "-", cleaned)
    cleaned = cleaned.replace("\u00a0", " ").replace("\u202f", " ")
    return cleaned


def _parse_tz_offset(raw: str) -> timezone:
    m = re.search(r"([+-])(\d{1,2})(?::?(\d{2}))?", raw)
    if not m:
        return UTC
    sign = 1 if m.group(1) == "+" else -1
    hh = int(m.group(2))
    mm = int(m.group(3) or 0)
    return timezone(timedelta(hours=sign * hh, minutes=sign * mm))


def _parse_time_only(expr: str, *, default_period: str = "") -> tuple[int, int, timezone] | None:
    s = expr.strip()
    low = s.lower()
    tz = _parse_tz_offset(s)
    # Remove trailing timezone token before parsing hour/minute
    body = re.sub(rf"\s*{_TZ_PAT}\s*$", "", low, flags=re.I).strip()

    explicit_am = bool(re.search(r"\b(?:a\.?m\.?|morning)\b", body)) or default_period == "morning"
    explicit_pm = bool(re.search(r"\b(?:p\.?m\.?|afternoon|evening)\b", body)) or default_period in ("afternoon", "evening")

    if re.search(r"\bnoon\b", body):
        return 12, 0, tz
    if re.search(r"\bmidnight\b", body):
        return 0, 0, tz

    # "half past ten", "quarter to three", "ten past two"
    m_rel = re.search(
        rf"\b(?P<part>half|quarter|{_HOUR_WORD_PAT}|twenty(?:-five)?|fifteen|\d{{1,2}})\s+(?P<dir>past|to)\s+(?P<hr>{_HOUR_WORD_PAT}|\d{{1,2}})\b",
        body,
    )
    if m_rel:
        part_s = m_rel.group("part")
        hr_s = m_rel.group("hr")
        hr = _WORD_HOURS[hr_s] if hr_s in _WORD_HOURS else int(hr_s)
        if part_s == "half":
            mins = 30
        elif part_s == "quarter":
            mins = 15
        elif part_s in _WORD_MINS:
            mins = _WORD_MINS[part_s]
        elif part_s in _WORD_HOURS:
            mins = _WORD_HOURS[part_s]
        else:
            mins = int(part_s)
        if m_rel.group("dir") == "to":
            hr = hr - 1 if hr > 1 else 12
            mins = 60 - mins
        hr = _apply_meridiem(hr, explicit_am=explicit_am, explicit_pm=explicit_pm, is_24h=False)
        if 0 <= hr <= 23 and 0 <= mins <= 59:
            return hr, mins, tz
        return None

    # Numeric HH:MM
    m_hm = re.search(r"\b(\d{1,2}):(\d{2})(?::(\d{2}))?\b", body)
    if m_hm:
        hr, mins = int(m_hm.group(1)), int(m_hm.group(2))
        is_24h = hr >= 13 or (len(m_hm.group(1)) == 2 and hr <= 9 and not explicit_pm)
        hr = _apply_meridiem(hr, explicit_am=explicit_am, explicit_pm=explicit_pm, is_24h=is_24h)
        if 0 <= hr <= 23 and 0 <= mins <= 59:
            return hr, mins, tz
        return None

    # Numeric hour with am/pm: "2pm", "10 am"
    m_h = re.search(r"\b(\d{1,2})\s*(?:a\.?m\.?|p\.?m\.?)\b", body)
    if m_h:
        hr = _apply_meridiem(int(m_h.group(1)), explicit_am=explicit_am, explicit_pm=explicit_pm, is_24h=False)
        if 0 <= hr <= 23:
            return hr, 0, tz
        return None

    # Word hour: "two", "ten o'clock", "four in the afternoon"
    m_wh = re.search(rf"\b({_HOUR_WORD_PAT})\b", body)
    if m_wh:
        hr = _apply_meridiem(_WORD_HOURS[m_wh.group(1)], explicit_am=explicit_am, explicit_pm=explicit_pm, is_24h=False)
        if 0 <= hr <= 23:
            return hr, 0, tz
    return None


def _apply_meridiem(hr: int, *, explicit_am: bool, explicit_pm: bool, is_24h: bool) -> int:
    if is_24h and not explicit_pm:
        return hr
    if explicit_pm:
        return hr + 12 if 1 <= hr <= 11 else hr
    if explicit_am:
        return 0 if hr == 12 else hr
    # Natural business-hours default: 1..6 -> PM (13..18), 7..12 -> AM/noon
    if 1 <= hr <= 6:
        return hr + 12
    return hr


def _resolve_month_day(year: int | None, month: int, day: int, ref_date: date) -> date | None:
    try:
        if year is not None:
            return date(year, month, day)
        candidate = date(ref_date.year, month, day)
        if (ref_date - candidate).days > 180:
            candidate = date(ref_date.year + 1, month, day)
        return candidate
    except ValueError:
        return None


def _parse_date_only(expr: str, ref: datetime, *, hour: int = 12, minute: int = 0) -> date | None:
    low = expr.strip().lower().replace(",", " ")
    ref_date = ref.astimezone(UTC).date()

    # 1. ISO YYYY-MM-DD
    m_iso = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", low)
    if m_iso:
        try:
            return date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
        except ValueError:
            return None

    # 2. Day Month [Year] e.g. "30 December", "30th of December 2026"
    m_dm = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?(?:\s+of)?\s+({_MONTH_PAT})(?:\s+(\d{{4}}))?\b", low)
    if m_dm:
        day = int(m_dm.group(1))
        month = _MONTHS[m_dm.group(2).rstrip(".")]
        year = int(m_dm.group(3)) if m_dm.group(3) else None
        return _resolve_month_day(year, month, day, ref_date)

    # 3. Month Day [Year] e.g. "December 30", "Dec 30th 2026"
    m_md = re.search(rf"\b({_MONTH_PAT})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:\s+(\d{{4}}))?\b", low)
    if m_md:
        month = _MONTHS[m_md.group(1).rstrip(".")]
        day = int(m_md.group(2))
        year = int(m_md.group(3)) if m_md.group(3) else None
        return _resolve_month_day(year, month, day, ref_date)

    # 4. Relative day words
    if "today" in low:
        return ref_date
    if "tomorrow" in low:
        return ref_date + timedelta(days=1)

    # 5. Weekday ("Tuesday", "next Wednesday", "Thu")
    m_wd = re.search(rf"\b({_WDAY_PAT})\b", low)
    if m_wd:
        target_wd = _WEEKDAYS[m_wd.group(1).rstrip(".")]
        delta = (target_wd - ref_date.weekday()) % 7
        if delta == 0:
            candidate_dt = datetime(ref_date.year, ref_date.month, ref_date.day, hour, minute, tzinfo=UTC)
            if "next " in low or candidate_dt <= ref.astimezone(UTC):
                delta = 7
        return ref_date + timedelta(days=delta)
    return None


def parse_times(text: str, reference: datetime | None = None) -> list[datetime]:
    """Extract all date-time mentions in `text` as real UTC `datetime` objects in order."""
    ref = (reference or datetime(2026, 12, 28, 9, 0, tzinfo=UTC)).astimezone(UTC)
    norm = _normalize(text)
    found: list[tuple[int, datetime]] = []
    used_spans: list[tuple[int, int]] = []

    def _overlaps(start: int, end: int) -> bool:
        return any(not (end <= s or start >= e) for s, e in used_spans)

    # Pass 1: Explicit ISO datetimes (e.g. 2026-12-30T14:00Z, 2026-12-29 09:00 UTC)
    for m in _ISO_DATETIME_RE.finditer(norm):
        if _overlaps(m.start(), m.end()):
            continue
        try:
            tz = _parse_tz_offset(m.group(7) or "")
            dt = datetime(
                int(m.group(1)), int(m.group(2)), int(m.group(3)),
                int(m.group(4)), int(m.group(5)), int(m.group(6) or 0),
                tzinfo=tz,
            ).astimezone(UTC)
        except ValueError:
            continue
        used_spans.append((m.start(), m.end()))
        found.append((m.start(), dt))

    # Pass 2: Date followed by one or more times ("Wednesday 30 December at 14:00 UTC", "Tuesday at 10:00 or 14:00")
    for m in _DATE_THEN_TIME_RE.finditer(norm):
        if _overlaps(m.start(), m.end()):
            continue
        date_str = m.group("date")
        period = (m.group("period") or "").lower()
        times_str = m.group("times")
        sub_matches = list(_SINGLE_TIME_RE.finditer(times_str))
        # Carry trailing timezone across shared times like "Tuesday at 10:00 or 14:00 UTC"
        shared_tz = _parse_tz_offset(times_str)
        added_any = False
        for sm in sub_matches:
            parsed_t = _parse_time_only(sm.group(0), default_period=period)
            if parsed_t is None:
                continue
            hr, mins, tz = parsed_t
            if tz == UTC and shared_tz != UTC:
                tz = shared_tz
            d = _parse_date_only(date_str, ref, hour=hr, minute=mins)
            if d is None:
                continue
            dt = datetime(d.year, d.month, d.day, hr, mins, tzinfo=tz).astimezone(UTC)
            found.append((m.start() + sm.start(), dt))
            added_any = True
        if added_any:
            used_spans.append((m.start(), m.end()))

    # Pass 3: Time followed by date ("half past ten on Tuesday", "14:30 UTC on Wednesday 30 December")
    for m in _TIME_THEN_DATE_RE.finditer(norm):
        if _overlaps(m.start(), m.end()):
            continue
        parsed_t = _parse_time_only(m.group("time"))
        if parsed_t is None:
            continue
        hr, mins, tz = parsed_t
        d = _parse_date_only(m.group("date"), ref, hour=hr, minute=mins)
        if d is None:
            continue
        dt = datetime(d.year, d.month, d.day, hr, mins, tzinfo=tz).astimezone(UTC)
        used_spans.append((m.start(), m.end()))
        found.append((m.start(), dt))

    found.sort(key=lambda item: item[0])
    # Deduplicate preserving order
    unique: list[datetime] = []
    for _, dt in found:
        if dt not in unique:
            unique.append(dt)
    return unique
