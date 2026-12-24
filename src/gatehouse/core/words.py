"""Finds amounts of money, percentages, discount words and listed words in a text.

In doubt it matches: a match too many costs the agent one rewrite, a match too few lets a made-up price out.

Nothing else runs while a text is checked. So no pattern may start again inside a number that it has already read, and a
number in words has twelve words at most: the time then grows with the length of the text and not with its square.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

_SIGN = "[" + "".join(chr(c) for c in range(0x10000) if unicodedata.category(chr(c)) == "Sc") + "]"
_NEW = r"(?<!\d)(?<!\d[.,])"  # not in the middle of a number
_NUMBER = rf"{_NEW}\d++(?:[.,]\d++)*+"
_NAMES = r"(?:dollars?|bucks?|euros?|pounds?|birr|shillings?|cents?|usd|eur|gbp|etb|kes|chf|jpy|inr)"
_CURRENCY = rf"{_NAMES}\b"
_PERCENT = r"(?:%|per\s?cent\b|percentage\b|pct\b)"
_ONES = "a|an|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen"
_TENS = "twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million"
_NUMBER_WORDS = rf"\b(?:(?:{_ONES}|{_TENS}|few|couple|half)\b[\s-]*(?:(?:and|of)\b\s*)?){{1,12}}"
_BIG = rf"(?:{_NEW}(?:\d{{2,}}+(?:[.,]\d++)*+|\d(?:[.,]\d++)++)|\b(?:(?:{_ONES}|{_TENS})\s+){{0,12}}(?:hundred|thousand)\b)"

_AMOUNT = re.compile(
    "|".join([
        rf"{_SIGN}\s*{_NUMBER}(?:[km]\b)?(?:\s?(?:{_CURRENCY}|{_PERCENT}))?",  # $250, $1.5k, $300 USD
        rf"{_NUMBER}[km]?\s*{_SIGN}",  # 250$
        rf"\b{_NAMES}\s*{_NUMBER}k?",  # USD 250, USD250
        rf"{_NUMBER}[km]?\s*{_CURRENCY}",  # 250 dollars
        rf"{_NUMBER}\s*{_PERCENT}",  # 10%
        rf"{_NUMBER}\s?k\b",  # 2K
        rf"(?:{_NUMBER}\s*|{_NUMBER_WORDS})(?:grand\b|{_CURRENCY}|{_PERCENT})",  # two hundred dollars, ten percent, two grand
    ]),
    re.IGNORECASE,
)

_PRICE_WORD = r"\b(?:pric(?:e|es|ed|ing)|cost(?:s|ing)?|fees?|rates?|charg(?:e|es|ed|ing)|pa(?:y|ys|id|ying)|quot(?:e|es|ed)|budget)\b"
_LINK = r"(?:[\s:=,]|\b(?:is|are|was|of|at|be|will|would|only|just|about|around|you|us|them|to|from|now|under|below|roughly)\b)*"
_UNIT = r"(?:accepted\s+)?(?:change|pilot|order|build|release|call|month|year|user|seat|hour|day)s?\b"
_PRICE_NOUN = r"(?:prices?|costs?|rates?|fees?)\b"
_NOT_A_TIME = r"(?!\s+(?:on|at|to|in|from|until|after|before|next|this|tomorrow|today|now)\b)"  # free on Tuesday
_TYPED = re.compile(
    "|".join([
        _AMOUNT.pattern,
        _SIGN,
        rf"\b{_CURRENCY}",
        _PERCENT,
        rf"{_PRICE_WORD}{_LINK}{_BIG}",  # the price is 250
        rf"{_BIG}\s+(?:(?:per|an?|each|for\s+(?:each|every|one|an?))\s+{_UNIT}|each\b)",  # 250 per change, 250 each
        # discounts
        r"\b(?:discount|rebate|coupon|voucher|cheap|bargain|halv|waiv)\w*",
        rf"\bhalf[\s-]+(?:of\s+)?(?:the\s+|your\s+|our\s+)?(?:off\b|{_PRICE_NOUN})",
        rf"\b{_PRICE_NOUN}[\s-]+(?:cut|reduction|drop|break)s?\b",
        rf"\b(?:lower|reduced?|special|better|best|friendl\w+|introductory|smaller)\s+(?:\w+\s+)?(?:deals?\b|offers?\b|{_PRICE_NOUN})",
        rf"\b(?:reduc|lower|drop|cut)\w*\s+(?:the|our|your|this|that)\s+(?:\w+\s+)?{_PRICE_NOUN}",
        rf"(?:\b(?:third|quarter|half)|{_NUMBER})\s+(?:less|lower|off)\b",
        rf"\b(?:flexib\w+|room|leeway|(?:come|go)\s+(?:down|lower))\s+(?:on|with|in)\s+(?:the\s+|our\s+)?{_PRICE_NOUN}",
        rf"\bmatch\w*\s+(?:\w+\s+){{1,2}}(?:offers?\b|quotes?\b|{_PRICE_NOUN})",
        r"\b(?:(?:go|do|offer)\s+lower|gratis|two\s+for\s+one|for\s+nothing(?!\s+but))\b",
        r"\b(?:knock|take|shave|cut|get)\s+(?:\w+\s+){1,4}off\b",
        r"\b(?:for\s+free|free\s+of\s+(?:charge|cost)|on\s+the\s+house|complimentary|money\s+(?:off|back))\b",
        r"\bfree[\s-]+(?:first\s+|extra\s+)?(?:pilot|trial|change|month|build|sample|order|version|work)s?\b",
        rf"(?<!you )\b(?:is|are|be|comes?)\s+(?:\w+ly\s+)?free\b{_NOT_A_TIME}",
        rf"\b(?:one|first|next|last|change|pilot|month)\s+free\b{_NOT_A_TIME}",
        r"\b(?:no|without|zero)\s+(?:any\s+|extra\s+|additional\s+)?(?:cost|charge|fee)s?\b",
    ]),
    re.IGNORECASE,
)

# A number from 100 on with no sign and no price word, where the word after it shows that it counts nothing: "OK, 250 then."
_NAMED = "".join(rf"(?<!\b{word}\s)" for word in ("iso", "rfc", "http", "error", "status", "version", "commit", "ticket", "case", "room", "port", "number"))
_AFTER = (
    "a all an as at because but by can could each fits flat for from if in instead is it less made makes may minus more net now on only per plus rather seems should "
    "since so sounds then this today total until when will with work works would you"
)
_BARE = re.compile(
    rf"(?<![\w.,:/#+-]){_NAMED}(?!20[123]\d\b)"  # not a part of something longer, not the name of something, not a year
    rf"(?>\d{{1,3}}(?:[.,]\d{{3}})+|\d{{3,}}(?:[.,]\d+)*|(?:(?:{_ONES}|{_TENS})[\s-]+(?:and\s+)?){{0,12}}(?:hundred|thousand)\b(?:[\s-]+(?:and\s+)?(?:{_ONES}|{_TENS})\b){{0,12}})"
    rf"(?=\s*?(?:\n|$|[.;!?)\"'”’]|,(?!\d)|[–—-]\s|(?:and|or|to)\b(?!\s+\d)|(?:{'|'.join(_AFTER.split())})\b))",
    re.IGNORECASE,
)


def clean(text: str) -> str:
    """One form for look-alikes: full-width signs become plain ones, invisible characters disappear."""
    return "".join(c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf")


def amounts(text: str) -> list[tuple[int, int]]:
    """Where amounts of money and percentages stand in a cleaned text."""
    return [found.span() for found in _AMOUNT.finditer(text)]


def typed_money(text: str, *, outside: bool = False) -> list[str]:
    """What an agent may not type itself: amounts, also without a sign, percentages and discount words.

    `outside`: the text goes to somebody else, so a bare number like the one in "OK, 250 then" counts too. Our own records
    may hold "employees: 120".
    """
    text = clean(text)
    return [found[0].strip() for pattern in ((_TYPED, _BARE) if outside else (_TYPED,)) for found in pattern.finditer(text)]


def listed(words: Iterable[str], text: str) -> list[str]:
    """Which of these words or phrases stand in the text, in any case, as whole words."""
    text = clean(text)
    return [w for w in words if re.search(r"(?<!\w)" + r"\s+".join(map(re.escape, w.split())) + r"(?!\w)", text, re.IGNORECASE)]
