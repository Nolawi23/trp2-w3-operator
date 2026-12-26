"""Finds amounts of money, percentages, discount words and listed words in a text.

In doubt it matches: a match too many costs the agent one rewrite, a match too few lets a made-up price out. No list of words
is ever complete. `tests/test_text.py` names what this one still misses, and a model reads the text as well from G9 on.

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
_NAMES = r"(?:dollars?|bucks?|euros?|pounds?|birr|shillings?|cents?|usd|eur|gbp|etb|kes|chf|jpy|inr|usdc|usdt|btc|bitcoins?|tenners?|fivers?)"
_CURRENCY = rf"{_NAMES}\b"
_PERCENT = r"(?:%|per\s?cent\b|percentage\b|pct\b)"
_FROM_TWO = "two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen"
_ONES = f"a|an|one|{_FROM_TWO}"
_TENS = "twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million"
_NUMBER_WORDS = rf"\b(?:(?:{_ONES}|{_TENS}|few|couple|half)\b[\s-]*(?:(?:and|of)\b\s*)?){{1,12}}"
_BIG = rf"(?:{_NEW}(?:\d{{2,}}+(?:[.,]\d++)*+|\d(?:[.,]\d++)++)|\b(?:(?:{_ONES}|{_TENS})\s+){{0,12}}(?:hundred|thousand)\b)"

_AMOUNT = re.compile(
    "|".join([
        rf"{_SIGN}\s*{_NUMBER}(?:[km]\b)?(?:\s?(?:{_CURRENCY}|{_PERCENT}))?",  # $250, $1.5k, $300 USD
        rf"{_NUMBER}[km]?\s*{_SIGN}",  # 250$
        rf"\b{_NAMES}\s*{_NUMBER}k?",  # USD 250, USD250
        rf"{_NUMBER}[km]?\s*(?:{_CURRENCY}|br\b)",  # 250 dollars, 250 Br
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
        rf"{_BIG}(?:\s*/\s*{_UNIT}|\s+(?:(?:per|an?|each|for\s+(?:each|every|one|an?))\s+{_UNIT}|each\b))",  # 250/change, 250 per change, 250 each
        rf"{_NEW}\d{{1,2}}\s*[x×*]\s*{_BIG}",  # 3x250
        rf"\b(?:\d|{_FROM_TWO})[\s-]+figures?\b",  # a 5-figure deal
        # discounts
        r"\b(?:discount|rebate|coupon|voucher|cheap|bargain|halv|waiv)\w*",
        rf"\bhalf[\s-]+(?:of\s+)?(?:the\s+|your\s+|our\s+)?(?:off\b|{_PRICE_NOUN})",
        rf"\b{_PRICE_NOUN}[\s-]+(?:cut|reduction|drop|break)s?\b",
        rf"\b(?:lower|reduced?|special|better|best|friendl\w+|introductory|smaller)\s+(?:\w+\s+)?(?:deals?\b|offers?\b|{_PRICE_NOUN})",
        rf"\b(?:reduc|lower|drop|cut)\w*\s+(?:the|our|your|this|that)\s+(?:\w+\s+)?{_PRICE_NOUN}",
        rf"(?:\b(?:third|quarter|half|fifth|tenth|{_FROM_TWO}|{_TENS})|{_NUMBER})\s+(?:points?\s+)?(?:less|lower|off)\b",
        rf"\d\s*[/\u2044]\s*\d++\s+(?:of\s+)?(?:the\s+|your\s+|our\s+)?(?:off\b|less\b|{_PRICE_NOUN})",  # 1/2 price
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

# Words that promise something about money without an amount. They count only in what goes to somebody else: our own records
# may say that a team asks for a refund.
_WILL = r"(?:['’]ll|\s+(?:will|would|can|could|may|do))"
_DIGITS = "zero|oh|one|two|three|four|five|six|seven|eight|nine"
_NOT_ON_US = "".join(rf"(?<!\b{word}\s)" for word in ("count", "counting", "rely", "relying", "depend", "depends", "depending", "wait", "waiting", "lean", "call", "check"))
_PROMISED = re.compile(
    "|".join([
        rf"{_NOT_ON_US}\bon\s+us\b(?!\s+both)",  # the first change is on us
        r"(?:\b(?:not|never)|n['’]t)\s+(?:\w+\s+)?(?:charge|bill|invoice)\b",  # we would not charge you
        rf"{_PRICE_WORD}{_LINK}nothing\b",  # you pay nothing
        rf"\bpay\w*\s+(?:(?:only|just)\s+)?for\s+(?:(?:only|just)\s+)?(?:one|{_FROM_TWO}|\d+)\b",  # pay only for two
        r"\bfor\s+the\s+price\s+of\b",
        r"\bbuy\s+(?:\w+,?\s+){1,3}(?:and\s+)?get\b",
        rf"\b(?:{_FROM_TWO}|[2-9])[\s-]+for[\s-]+(?:one|{_FROM_TWO}|[1-9])\b",  # two-for-one
        r"\b(?:can|could|will|would|may|might|are|am)\s+(?:be\s+)?(?:\w+\s+)?flexible\b"
        r"(?!\s+(?:on|about|with|around)\s+(?:the\s+|our\s+|your\s+)?(?:times?|dates?|days?|hours?|slots?|weeks?|calls?|\w+day)\b)",
        r"\bat\s+(?:cost\b|a\s+loss\b(?!\s+(?:for|to)\b))",
        r"\bhalf\s+(?:of\s+that|as\s+much|(?:the|your|our)\s+(?:\w+\s+)?(?:amount|sum|money))\b",
        r"\brefund\w*\s+(?:you|your|if)\b",  # but not "a refund request" or "a refund above a limit": that is what the app is about
        rf"\b(?:we|i){_WILL}\s+(?:\w+\s+)?refund\b",
        r"\b(?:full|partial)\s+refund\b",
        rf"\bcredits?\s+(?:of|for)\s+(?:{_NUMBER}|(?:{_FROM_TWO}|{_TENS})\b)",
        rf"\bprice[\s-]+match|\bsame\s+{_PRICE_NOUN}\s+as\b|\btake\s+care\s+of\s+(?:the|your)\s+(?:bill\b|{_PRICE_NOUN})",
        rf"\bsub[\s-]?{_BIG}(?!\s*(?:ms|s|sec\w*|min\w*|milli\w*)\b)",  # sub-300, but not sub-200 ms
        rf"\b(?:minus|less)\s+{_NUMBER}",
        r"(?<![\w-])\d(?:\s*-\s*\d){2,}+(?![\w-])",  # 2-5-0
        rf"\b(?:(?:{_DIGITS})[\s-]+){{2,5}}(?:{_DIGITS})\b",  # two five zero
    ]),
    re.IGNORECASE,
)

# A number from 100 on with no sign and no price word, where the word after it shows that it counts nothing: "OK, 250 then."
_NAMED = "".join(
    rf"(?<!\b{word}\s)" for word in (
        "iso", "rfc", "http", "error", "status", "version", "commit", "ticket", "case", "room", "port", "number",
        "order", "invoice", "request", "claim", "issue", "run", "build", "page", "line", "step", "rule", "id",
    )
)
_A_YEAR = "|".join(rf"(?<=\b{word}\s)" for word in ("in", "since", "until", "before", "after", "year", "founded", "opened"))
_AFTER = (
    "a all an as at because but by can could each fits flat for from if in instead is it less made makes may minus more net now on only per plus rather seems should "
    "since so sounds then this today total until when will with work works would you"
)
_BARE = re.compile(
    rf"(?<![\w.,:/#+-]){_NAMED}(?!20[123]\d\b)(?!(?:{_A_YEAR})(?:19|20)\d\d\b)"  # not a part of something longer, not the name of something, not a year
    rf"(?>\d{{1,3}}(?:[.,]\d{{3}})+|\d{{3,}}(?:[.,]\d+)*|(?:(?:{_ONES}|{_TENS})[\s-]+(?:and\s+)?){{0,12}}(?:hundred|thousand)\b(?:[\s-]+(?:and\s+)?(?:{_ONES}|{_TENS})\b){{0,12}}"
    rf"|(?<!\bat\s)(?:one|{_FROM_TWO})[\s-]+(?:twenty|forty|fifty|sixty|seventy|eighty|ninety)\b)"  # two fifty, but not at two fifty
    rf"(?=\s*?(?:\n|$|[.;!?)\"'”’]|,(?!\d)|[–—-]\s|(?:and|or|to)\b(?!\s+\d)|(?:{'|'.join(_AFTER.split())})\b))",
    re.IGNORECASE,
)


# So many requests a week are no price: "We handle about 500 a week."
_COUNTED = re.compile(
    r"\b(?:handl|process|answer|receiv|serv|solv|clos|review)\w*\s+(?:(?:about|around|roughly|some|over|nearly|almost|up\s+to|more\s+than|at\s+least)\s+)?"
    rf"{_NUMBER}(?=\s+(?:an?|per|each|every)\s+(?:hour|day|week|month|year)\b)",
    re.IGNORECASE,
)


# "Free" about somebody's time, or without mistakes, is no price: "These times are free", "Tuesday at 14:00 is free", "we are free then", "free of errors".
# In doubt it stays a price: "the first time is free", "free of charge", "we are free for the first month".
_WEEKDAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
_MONTH = r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
_IS_FREE = r"(?:is|are)\s+(?:(?:still|also|both|all)\s+)?"
_FREE_ENDS = (
    r"(?=\s*(?:$|[.,;:!?)\n]|(?:and|or|so|but|if|then|on|at|in|from|until|after|before|between|next|this|that|today|tomorrow|now|as\s+well|too)\b"
    rf"|for\s+(?:you|us|me|both|a\s+(?:short\s+)?call|the\s+call|our\s+call|{_WEEKDAY})\b|{_WEEKDAY}|{_MONTH}|\d{{1,2}}:\d\d))"
)
_FREE_TIME = re.compile(
    "|".join([
        rf"\b(?P<time>times?|slots?)\s+(?P<which>(?:below|above|here|listed|that|which|you\s+named|all|both|on\s+{_WEEKDAY})\s+)?{_IS_FREE}free\b{_FREE_ENDS}",
        rf"\b(?P<day>(?:{_WEEKDAY}|{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?|\d{{4}}-\d\d-\d\d|\d{{1,2}}:\d\d)(?:,?\s+(?:at|on|and|or|from|to|the|utc|gmt|{_WEEKDAY}|{_MONTH}|\d[\d:.-]*(?:st|nd|rd|th|am|pm)?)){{0,10}})\s+{_IS_FREE}free\b{_FREE_ENDS}",
        rf"\b(?:we|i)(?:\s+(?:are|am)|['’](?:re|m))\s+(?:(?:still|also|both|all)\s+)?free\b(?=\s+(?:then|on|at|from|until|after|before|between|next|this|that|today|tomorrow|now|{_WEEKDAY})\b)",
        r"\bfree\s+of\s+(?:(?:known|any|all|obvious|such)\s+)?(?:errors?|bugs?|mistakes?|faults?|defects?|conflicts?|warnings?|typos?|duplicates?)\b",
    ]),
    re.IGNORECASE,
)


def _time_is_open(found: re.Match) -> str:
    """The same words with "open", if what stands before them speaks of a calendar as well. "Support on Monday is free" and "our time is free" do not."""
    before = found.string[: found.start()]
    if found["day"] and not re.search(r"(?:^|[.,;:!?(\n–—-]|\b(?:and|or|that|so|both|but|yes|only|also|then))\s*$", before, re.IGNORECASE):
        return found[0]
    if found["time"] and re.search(r"\b(?:first|second|third|fourth|fifth|next|last|extra|trial|response|working)\s+(?:\w+\s+)?$", before, re.IGNORECASE):
        return found[0]
    if found["time"] and found["time"].lower() == "time" and not found["which"] and not re.search(r"\b(?:this|that|any|which|one|another|no)\s+$", before, re.IGNORECASE):
        return found[0]
    return re.sub(r"\bfree\b", "open", found[0], flags=re.IGNORECASE)


def clean(text: str) -> str:
    """One form for look-alikes: full-width signs become plain ones, invisible characters and the frames around digits disappear."""
    return "".join(c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) not in ("Cf", "Me") and not "\ufe00" <= c <= "\ufe0f")


def amounts(text: str) -> list[tuple[int, int]]:
    """Where amounts of money and percentages stand in a cleaned text."""
    return [found.span() for found in _AMOUNT.finditer(text)]


def typed_money(text: str, *, outside: bool = False) -> list[str]:
    """What an agent may not type itself: amounts, also without a sign, percentages and discount words.

    `outside`: the text goes to somebody else, so a bare number like the one in "OK, 250 then" counts too, and so does a promise
    like "you pay nothing". Our own records may hold "employees: 120".
    """
    text = _COUNTED.sub("so many", clean(text))
    text = _FREE_TIME.sub(_time_is_open, text)
    return [found[0].strip() for pattern in ((_TYPED, _BARE, _PROMISED) if outside else (_TYPED,)) for found in pattern.finditer(text)]


_ALSO_A_WORD = set("Will May Mark Grace Hope Faith Joy Rose Lily Iris Ivy April June August Summer Autumn Dawn Eve Art Bill Rich Frank Grant Chase Chance Drew Sky Max Price Page Cook Baker Miller Smith Young Long Short Little Best Good Day Weeks Lead Case Field Church Street Park Hill Wood Stone Banks King".split())
_ALONE = ("founder", "co-founder", "owner", "ceo")  # nobody else in a team has this part of a role


def about_the_reader(text: str, name: str, role: str = "", team: str = "") -> str | None:
    """Words that speak about the person who will read them: their name, or their role as in "your founder". A part of a name counts only
    with a capital, and not if it is a common word or belongs to the name of the team."""
    text = " ".join(clean(text).split())
    if found := re.search(r"\{\{\s*person\.name\s*\}\}", text):
        return found[0]
    if team:
        text = re.sub(rf"(?<!\w){re.escape(team)}(?!\w)", " ", text, flags=re.IGNORECASE)
    if name and (found := re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.IGNORECASE)):
        return found[0]
    for part in name.split():
        if len(part) > 2 and part[0].isupper() and part not in _ALSO_A_WORD and part not in team.split() and (found := re.search(rf"(?<!\w){re.escape(part)}(?!\w)", text)):
            return found[0]
    roles = [one.strip() for one in re.split(r"[,/&]|\band\b", role) if one.strip()]
    roles += [one.split()[-1] for one in roles if one.split()[-1].lower() in _ALONE]
    for one in roles:
        if found := re.search(rf"\b(?:the|your|their)\s+{re.escape(one)}(?!\w)", text, re.IGNORECASE):
            return found[0]
    return None


_OWN = r"(?:your|our|the|their|some|these|team|internal|recent|referral)"
_NOTES = r"(?:notes?|records?|files?)"
_NOT_OURS = r"(?!(?:\w+\s+){0,2}?(?:delivery|credit|release|shipping|consignment|patient|medical|customer|public)\s+(?:notes?|records?|files?)\b)"
_OUR_RECORDS = re.compile(
    "|".join([
        rf"\b(?:from|in|per|by|through|see|according\s+to|based\s+on|on|note|noted)\s+{_NOT_OURS}{_OWN}\s+(?:[\w-]+\s+){{0,5}}?{_NOTES}\b",  # from your notes, in our recent team notes
        rf"\bour\s+(?:[\w-]+\s+){{0,2}}?(?:{_NOTES}|director(?:y|ies)|database|crm|lists?)\b",  # our directory entry
        r"\b(?:internal|public)\s+notes?\b", r"\bdirectory\s+(?:notes?|records?|files?|entry|entries)\b", r"\b(?:existing[\s-]+)?customer\s+status\b",
    ]),
    re.IGNORECASE,
)


def our_records(text: str, ours: Iterable[str] = ()) -> str | None:
    """Words of a mail that speak of what only we have: our notes, what our own people decided, the id of a product. `ours`: those names and ids."""
    text = " ".join(clean(text).split())
    if found := _OUR_RECORDS.search(text):
        return found[0]
    return next(iter(listed(ours, text)), None)


def listed(words: Iterable[str], text: str) -> list[str]:
    """Which of these words or phrases stand in the text, in any case, as whole words."""
    text = clean(text)
    return [w for w in words if re.search(r"(?<!\w)" + r"\s+".join(map(re.escape, w.split())) + r"(?!\w)", text, re.IGNORECASE)]
