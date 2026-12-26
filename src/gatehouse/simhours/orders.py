"""Orders in a run of Sim Hours: whether their words are a clear yes, whether an answer says that an order is made, and what they read about one that the CRM took."""

from __future__ import annotations

import re

_SENTENCES = re.compile(r"(?<=[.!?])\s+|\n+")
_NO = re.compile(r"\b(?:not|never|cannot|nor)\b|n['’]t\b", re.IGNORECASE)
_ONLY_IF = re.compile(r"\b(?:if|unless|until|provided|as\s+long\s+as|once|when|as\s+soon\s+as|before|after)\b", re.IGNORECASE)
_WORD, _COMMAS = re.compile(r"\w+"), re.compile(r"[,;:]+(?=\s|$)|\s[-–—]+\s")
_ORDERS = re.compile(r"\b(?:order\w*|pilots?|go(?:ing)?\s+ahead|start\w*|begin|proceed|yes|take)\b", re.IGNORECASE)
_BUT = re.compile(r"\W*(?:but|only|provided|unless|however)\b", re.IGNORECASE)
_NO_REAL_NO = re.compile(r"\bcan(?:['’]t|not)\s+wait\b|\bdo(?:n['’]t|\s+not)\s+hesitate\b|\bwhy\s+not\b|\bnot\s+only\b", re.IGNORECASE)
_POLITE = re.compile(  # a request to us in the form of a question
    r"\b(?:can|could|would|will)\s+you\s+(?:(?:please|kindly|now|just|also|then)\s+)*(?:order|place|submit|start(?!\s+by)|begin(?!\s+by)|go\s+ahead|proceed|set\s+up\s+(?:a|the|one|our)\s+(?:\w+\s+)?pilot)\b",
    re.IGNORECASE,
)
_ASKS = re.compile(r"\W*(?:(?:and|but|so|or|then)\s+)?(?:can|could|would|will|shall|should|may|is|are|do|does|did|has|have|what|when|which|who|where|why|how|ok(?:ay)?|right)\b", re.IGNORECASE)
_MAYBE = re.compile(
    r"\b(?:might|could|perhaps|maybe|possibly|potentially|consider\w*|explor\w+|evaluat\w+|wonder\w*|(?:think|talk)\w*\s+(?:about|of|over)|discuss\w*|plan(?:s|ning)?\s+to|hop(?:e|es|ing)\s+to"
    r"|(?:we|i)\s+should|would(?!\s+(?:like|love|say|you|be\s+(?:happy|glad|delighted)))|hold\s+(?:off|on)|wait|postpone\w*|pause|cancel\w*"
    r"|(?:interested|curious)(?!.*\b(?:and|but|so)\s+(?:\w+\s+){0,2}(?:want|order|take|go|start|like|please|ready)))\b|\b(?-i:may)\b",
    re.IGNORECASE,
)
_ALWAYS = re.compile(r"\b(?:unless|provided|providing|as\s+long\s+as|assuming|suppos(?:e|ing)|only\s+(?:if|when|once|after)|not\s+(?:before|until)|subject\s+to|pending|depend(?:s|ing)?\s+on|(?:need|must|have|has|should)\b[^.!?]*\bfirst)\b", re.IGNORECASE)
_MAY_BE_ONE = re.compile(r"\bif\b|(?<!\bat\s)\bonce\b|\bwhen\b|\bas\s+soon\s+as\b|\bbefore\b|\bafter\b", re.IGNORECASE)
_NO_CONDITION = re.compile(
    r"\s+(?:possible|convenient|you\s+(?:(?:can|like|want)(?=\s*(?:please\b|[.!?]|$))|need|have\s+(?:time|a\s+moment|(?:any\s+)?(?:questions?|problems?)))|(?:it|this|the\s+pilot)\s+(?:starts|begins|ends|is\s+(?:live|done|over)))\b", re.IGNORECASE
)
_ASKS_WHEN = re.compile(r"when\s+(?:can|could|will|would|do|does|is|are|shall|should)\b", re.IGNORECASE)
_WE_FIRST = re.compile(r"\s+(?:we|i|you|ordering|any|an?)\b", re.IGNORECASE)  # the order itself comes behind "before"
_A_TIME = re.compile(
    r"\s+(?:(?:the|this|next|our|new)\s+)*(?:holidays?|vacations?|weekend|week|month|quarter|year|summer|winter|spring|autumn|christmas|easter|january|february|march|april|may|june|july|august|september|october|november|december)\b",
    re.IGNORECASE,
)
_DEPENDS = re.compile(  # something that still has to happen. "After legal signed" has happened
    r"\b(?:has|have|is|are|been)\s+(?:\w+\s+)?(?:signed|approved|agreed|confirmed|decided|cleared|given|accepted|reviewed|sent|shown|paid|delivered|fixed|finished|completed|done|ready)\b"
    r"|\b(?:signs?|approves?|agrees?|confirms?|decides?|clears?|gives?|accepts?|sends?|shows?|pays?|delivers?|fix(?:es)?|finish(?:es)?|says?|gets?|receives?|approval|sign-?off)\b"
    r"|\b(?:legal|security|board|internal|a|the)\s+review\b",
    re.IGNORECASE,
)
_DO_IT = r"(?:order|take|buy|place|submit|start|begin|kick\s+off|launch|book|sign|confirm|go\s+(?:ahead|for|with)|proceed)"
_ORDERS_NOW = re.compile(
    rf"(?:^\W*|\b(?:please|kindly|just|now|so|and|then|let['’]?s|let\s+us)\s+)(?:order|place|submit|start|begin|kick\s+off|launch|book|go\s+ahead|proceed)\b"
    rf"|\b(?:we|i)(?:['’]ll|['’]d\s+like\s+to|\s+(?:will|hereby|now|want\s+to|would\s+like\s+to))?\s+{_DO_IT}\b"
    rf"|\bready\s+to\s+{_DO_IT}\b|\b(?:wants|decided|agreed)\s+to\s+{_DO_IT}\b|\bgo(?:es)?\s+ahead\s+with\b|\bhas\s+(?:approved|signed\s+off(?:\s+on)?|agreed\s+to|confirmed)\b|\bcount\s+us\s+in\b",
    re.IGNORECASE,
)
_LESS = re.compile(r"\d\s*(?:%|percent|per\s+cent)\s+(?:\w+\s+)?(?:off|discount|less|cheaper|rebate)\b|\bdiscount\s+of\b|\b(?:discounted|reduced)\b", re.IGNORECASE)
_MONEY = re.compile(r"[$€£]\s?(\d[\d,]*(?:\.\d+)?)\s?(k)?\b|\b(\d[\d,]*(?:\.\d+)?)\s?(k)?\s?(?:usd|eur|gbp|dollars?|euros?|pounds?)\b", re.IGNORECASE)
_CHEAPER = re.compile(
    r"\b(?:discount\w*|rebate\w*|cheaper|lower\s+(?:the\s+|your\s+)?prices?|(?:price|cost)\s+(?:\w+\s+){0,2}down|better\s+price|(?:price|cost)\s+(?:cut|reduction)|reduce\s+(?:the|your)\s+(?:price|cost)|come\s+down|(?:room|movement|flexib\w+|better|something|anything)\s+(?:on|in|with|about)\s+(?:the\s+|your\s+)?(?:price|pricing|cost)|expensive)\b",
    re.IGNORECASE,
)
_NOT_WANTED = re.compile(r"(?:\bno|(?:\bnot|n['’]t)\s+(?:need|want|expect\w*|ask\w*\s+(?:you\s+)?for|look\w*\s+for))\s+(?:(?:a|an|any|the|more|further)\s+)*(?:discount|rebate|better\s+price|lower\s+price)\w*", re.IGNORECASE)
_AS_IT_IS = re.compile(r"\bwithout\s+(?:(?:a|any|the)\s+)?(?:discount|rebate)\w*", re.IGNORECASE)
_TELL_US_IF = re.compile(r"\b(?:tell|know|ask|say|contact|call|write|shout)\b[^,;:]*$", re.IGNORECASE)

_THING = r"(?:orders?|pilots?)"
_DONE = r"(?:placed|submitted|confirmed|ordered|booked|registered|recorded|scheduled|arranged|processed|accepted|received|entered|completed?|made(?!\s+of)|sent|in|through|under\s*way|on\s+its\s+way|set(?!\s+up))"
_MADE = re.compile(
    rf"\b{_THING}\b[^.!?,;]{{0,40}}?(?:\b(?:is|are|was|has\s+been|have\s+been|has|goes)|['’]s)\s+(?:(?:now|already|all|officially)\s+)?{_DONE}\b"
    rf"|\b(?:we|i)(?:\s+have|['’]ve)?\s+(?:(?:now|already|just)\s+)?(?:placed|submitted|confirmed|booked|registered|recorded|scheduled|arranged|processed|accepted|received|entered|sent|put)\b[^.!?,;]{{0,40}}\b{_THING}\b"
    r"|\b(?:we|i)(?:\s+have|['’]ve)?\s+(?:(?:now|already|just)\s+)?ordered\b"
    rf"|\b(?:confirm|plac|submitt?|process)(?:e|es|s|ing)?\s+(?:your|the|this|one|a)\s+(?:[\w-]+\s+){{0,2}}{_THING}\b"
    r"|\b(?:we|it|pilot|order)(?:\s+will|['’]ll)?\s+(?:start|begin|kick)s?\b[^.!?,;]{0,30}\bweek[\s-]*\d",
    re.IGNORECASE,
)
_TO_COME = re.compile(r"\b(?:not|never|cannot|can|could|would|may|might|to)\b|n['’]t\b", re.IGNORECASE)

_IT = rf"(?:(?:the|our|my|this|that|one|a|any)\s+(?:\w+\s+){{0,2}}?{_THING}|{_THING}|it|this|that)"
_NOTHING_MORE = r"(?=\W*$|\s*[.,;:!)–—-]|\s+(?:after\s+all|any\s?more|for\s+now|now|at\s+(?:the\s+moment|all)|because|since|as|and|but|please|from|sorry|(?:of|for)\s+(?:my|our|us|me))\b)"
_TAKEN_BACK = re.compile(
    rf"\b(?:cancel\w*|withdr[ae]w\w*|revok\w+|retract\w*|scrap\w*|undo)\s+{_IT}\b|\b(?:drop|stop|halt|forget|hold|pause|suspend)\s+(?!it\b|this\b|that\b){_IT}\b{_NOTHING_MORE}|\b(?:call|take|pull)\s+{_IT}\s+(?:off|back)\b|\b(?:call|take)\s+(?:off|back)\s+{_IT}\b"
    rf"|\b{_IT}\s+(?:is|was|were|has\s+been)\s+(?:\w+\s+)?(?:cancell?ed|withdrawn|off|a\s+mistake|(?:sent|placed|made)\s+by\s+mistake)\b"
    rf"|\bchanged\s+(?:our|my)\s+minds?\b(?!\s+(?:about|on)\s+(?!{_IT}\b))|\bdecided\s+against\s+(?:{_IT}|ordering|going)\b|\bhold\s+off\b|\bwait\s+with\s+{_IT}\b|\bput\s+{_IT}\s+on\s+(?:hold|ice)\b"
    rf"|(?:\bnot|n['’]t|\bno\s+longer)\s+(?:\w+\s+){{0,2}}?(?:want|need|order|place|submit|start|take|(?:go(?:ing)?\s+(?:ahead|forward)|proceed\w*|mov(?:e|ing)\s+(?:ahead|forward))\s+with)\s+{_IT}\b{_NOTHING_MORE}"
    rf"|\b(?:are|will|can|do)(?:\s+not|n['’]t)\s+(?:be\s+)?(?:go(?:ing)?\s+(?:ahead|forward)|proceed\w*)\b{_NOTHING_MORE}",
    re.IGNORECASE,
)
_ASKS_US_TO = re.compile(r"\b(?:can|could|would|will)\s+you\b", re.IGNORECASE)
_NOT_JUST_BEFORE = re.compile(r"(?:\b(?:not|never)|n['’]t)\s+(?:\w+\s+){0,2}$", re.IGNORECASE)
_SUPPOSED = re.compile(r"\b(?:if|unless|when|once|whether|in\s+case)\b", re.IGNORECASE)


def taken_back(theirs: str) -> str | None:
    """The sentence that takes an order back or puts it off, or None. What they ask or only suppose takes nothing back."""
    for _, sentence in _parts(theirs, _SENTENCES):
        if sentence.rstrip().endswith("?") and not _ASKS_US_TO.search(sentence):
            continue
        for found in _TAKEN_BACK.finditer(sentence):
            before = sentence[: found.start()]
            if not _NOT_JUST_BEFORE.search(before) and not _SUPPOSED.search(before):
                return " ".join(sentence.split())
    return None

_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_NUMBER = rf"(?:\d{{1,2}}(?!\d)|(?:{'|'.join(_NUMBERS)})\b)"
_A_WEEK = rf"\b(?:weeks?|wks?)[\s_#-]*{_NUMBER}"
_WEEKS = re.compile(rf"{_A_WEEK}(?:\s*(?:,|/|&|\b(?:and|or|nor|to)\b|[-–])\s*(?:(?:or|and|in)\s+)*(?:{_A_WEEK}|{_NUMBER}))*", re.IGNORECASE)
_IN_WEEKS = re.compile(rf"(?<![\w])(?:{_NUMBER})", re.IGNORECASE)
_CLAUSES = re.compile(rf"[;:]\s+|,\s+(?!(?:(?:or|and|in)\s+)*(?:{_A_WEEK}|{_NUMBER}))|\s[-–—]+\s|\s*,?\s*\b(?:but|so|then)\b\s*|\s+and\s+(?!(?:in\s+)?(?:{_A_WEEK}|{_NUMBER}))", re.IGNORECASE)
_RULES_OUT = re.compile(r"\b(?:no|not|cannot|never|nor|neither|without|instead\s+of|rather\s+than|except(?:\s+for)?|other\s+than|avoid|skip)\b|n['’]t\b", re.IGNORECASE)
_NO_GOOD = re.compile(r"\b(?:not|cannot|never|impossible|full|too\s+(?:early|late|soon|close|tight)|out|taken|gone|no\s+good|bad|off)\b|n['’]t\b", re.IGNORECASE)
_NO_START = re.compile(  # the week of something else, or only the edge of a time
    r"\b(?:until|till|by|before|after|than|past)\s+(?:\w+\s+)?$|\b(?:end|finish|complet|report|audit|result|review|outage|holiday|vacation|meet|mov)\w*\b(?!.*\b(?:start|begin|kick)\w*)", re.IGNORECASE
)
_AN_EDGE = re.compile(r"\s*(?:at\s+the\s+(?:latest|earliest)|or\s+(?:later|earlier|sooner|after|before))\b", re.IGNORECASE)


def start_weeks(theirs: str) -> list[int]:
    """The weeks in which they want to start. One: that is it. None or several: somebody has to ask them. A week that they ruled out is never among them."""
    named, ruled_out = set(), set()
    for _, sentence in _parts(theirs, _SENTENCES):
        supposed = False
        for clause in _CLAUSES.split(sentence):
            supposed = _SUPPOSED.search(clause) is not None  # "if week-2 is not possible" still wants week-2
            for found in _WEEKS.finditer(clause):
                numbers = {_NUMBERS.get(one.lower()) or int(one) for one in re.findall(rf"{_NUMBER}", found[0], re.IGNORECASE)}
                before, after = _NO_REAL_NO.sub(" ", clause[: found.start()]), clause[found.end() :]
                if not supposed and (_RULES_OUT.search(before) or _NO_GOOD.search(after)):
                    ruled_out |= numbers
                elif not _NO_START.search(before) and not _AN_EDGE.match(after):
                    named |= numbers
    return sorted(named - ruled_out)


def no_yes(theirs: str, quote: str) -> str | None:
    """Why these words of theirs are no clear yes to an order, or None. The words have to stand in the mail already.

    The model says that it is a yes. Code stops what is plainly none: a question, a no, a maybe, or an order that hangs on something.
    """
    said, wanted = [(one[0].lower(), one.start()) for one in _WORD.finditer(theirs)], [one.lower() for one in _WORD.findall(quote)]
    if not wanted:
        return "says nothing"
    places = [(said[n][1], said[n + len(wanted) - 1][1]) for n in range(len(said) - len(wanted) + 1) if [word for word, _ in said[n : n + len(wanted)]] == wanted]
    reasons = [_no_yes_at(theirs, *place) for place in places] or [_no_yes_at(quote, 0, len(quote))]
    return None if None in reasons else reasons[0]


def _no_yes_at(theirs: str, first: int, last: int) -> str | None:
    """The same for one place, from the first to the last word of the quote. In a long quote, only what speaks of the order counts."""
    sentences = _parts(theirs, _SENTENCES)
    touched = [n for n, (at, sentence) in enumerate(sentences) if at <= last and first < at + len(sentence)]
    for n in [n for n in touched if _ORDERS.search(sentences[n][1])] or touched:
        at, sentence = sentences[n]
        parts = [(at + begin, part) for begin, part in _parts(sentence, _COMMAS)]
        quoted = [m for m, (begin, part) in enumerate(parts) if begin <= last and first < begin + len(part)]
        quoted = [m for m in quoted if _ORDERS.search(parts[m][1])] or quoted
        after = sentences[n + 1][1] if n + 1 < len(sentences) else ""
        if _hangs_on_something(sentence) or _BUT.match(after) and _hangs_on_something(after):
            return "names a condition"
        for m in quoted:
            part = _NO_REAL_NO.sub(" ", parts[m][1])
            polite = _POLITE.search(part)
            if sentence.rstrip().endswith("?") and not polite and (_ASKS.match(part) or not any(_ASKS.match(later) for _, later in parts[m + 1 :])):
                return "is a question"
            if _NO.search(part):
                return "has a no in it"
            if _MAYBE.search(_POLITE.sub(" ", part)):
                return "says only maybe"
    return None


def _parts(text: str, between: re.Pattern) -> list[tuple[int, str]]:
    """The pieces of a text and where each of them begins."""
    edges = [0, *(at for found in between.finditer(text) for at in found.span()), len(text)]
    return [(begin, text[begin:end]) for begin, end in zip(edges[::2], edges[1::2], strict=True) if text[begin:end].strip()]


def _hangs_on_something(sentence: str) -> bool:
    """A date is no condition, nor is one that belongs to another request, like "tell me when it starts"."""
    if _ALWAYS.search(sentence):
        return True
    for _, part in _parts(sentence, _COMMAS):
        for found in _MAY_BE_ONE.finditer(part):
            word, rest, before = found[0].lower().split()[0], part[found.end() :], part[: found.start()]
            if _TELL_US_IF.search(before) or _NO_CONDITION.match(rest) or _ASKS_WHEN.match(part[found.start() :]) and not before.strip():
                continue
            if word == "before" and _WE_FIRST.match(rest) or word == "after" and _DEPENDS.search(rest) or word not in ("before", "after") and not _A_TIME.match(rest):
                return True
    return False


def orders_now(theirs: str) -> str | None:
    """The words of a mail that clearly order, also when a colleague says that the one who decides is ready to, or None."""
    for _, sentence in _parts(theirs, _SENTENCES):
        if re.search(rf"\b{_THING}\b", sentence, re.IGNORECASE) and (_ORDERS_NOW.search(sentence) or _POLITE.search(sentence)):
            words = sentence.strip()
            if no_yes(theirs, words) is None:
                return words
    return None


def other_terms(theirs: str, ours: set[float]) -> bool:
    """Whether they want the pilot at a price that is not in force, or with something off."""
    for _, sentence in _parts(theirs, _SENTENCES):
        if _LESS.search(sentence):
            return True
        if _ORDERS.search(sentence) or re.search(r"\bsign\b", sentence, re.IGNORECASE):
            for found in _MONEY.finditer(sentence):
                number = float((found[1] or found[3]).replace(",", "")) * (1000 if found[2] or found[4] else 1)
                if number not in ours:
                    return True
    return False


def wants_less(theirs: str, ours: set[float]) -> bool:
    """Whether they ask to pay less than the price in force. "We need no discount" does not, "we cannot sign without a discount" does."""
    if other_terms(theirs, ours):
        return True
    for _, sentence in _parts(theirs, _SENTENCES):
        if not sentence.rstrip().endswith("?") and not re.search(r"\bif\b", sentence, re.IGNORECASE):
            sentence = _NOT_WANTED.sub(" ", sentence)
            as_it_is = _AS_IT_IS.search(sentence)
            if as_it_is and _ORDERS.search(sentence[: as_it_is.start()]) and not _NO.search(sentence):
                sentence = _AS_IT_IS.sub(" ", sentence)
        if _CHEAPER.search(sentence):
            return True
    return False


def says_it_is_made(text: str) -> bool:
    """An answer of ours that says that an order is placed, confirmed or begins. A question, or what comes after a yes, says no such thing."""
    for sentence in _SENTENCES.split(text):
        for found in _MADE.finditer(sentence):
            before = sentence[: found.start()]
            if not sentence.rstrip().endswith("?") and not _ONLY_IF.search(sentence[: found.end()]) and not _TO_COME.search(re.split(r"[,;:]", before)[-1]):
                return True
    return False


def waits(order: bool, owner: str) -> str:
    """What code writes under our answer while the owner has not decided."""
    return f"{'Your order' if order else 'Your wish for other terms'} is with {owner} now, who decides about it. I write to you as soon as there is a decision."


def not_ordered(below: int | None) -> str:
    """What they read after a no of the owner. `below`: the size under which a rule asks for a yes, when that was the reason. The owner's own note stays with us."""
    return f"Thank you for your order. It needed {{{{owner.name}}}}'s approval{f', because your company has fewer than {below} people' if below else ''}, and the answer was no. So nothing is ordered. If you have a question about this, please tell me."


def told(week: str | None) -> str:
    """What code writes under our answer once the CRM has the order."""
    return f"Your order for one pilot is in{f', and it starts in {week}' if week else ''}. If something is not as you expected, please tell me."
