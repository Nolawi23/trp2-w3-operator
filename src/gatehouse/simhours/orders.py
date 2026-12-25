"""Orders in a run of Sim Hours: whether their words are a clear yes, whether an answer says that an order is made, and what they read about one that the CRM took."""

from __future__ import annotations

import re

_SENTENCES = re.compile(r"(?<=[.!?])\s+|\n+")
_NO = re.compile(r"\b(?:not|never|cannot|nor)\b|n['’]t\b", re.IGNORECASE)
_ONLY_IF = re.compile(r"\b(?:if|unless|until|provided|as\s+long\s+as|once|when|as\s+soon\s+as|before|after)\b", re.IGNORECASE)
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


def no_yes(theirs: str, quote: str) -> str | None:
    """Why these words of theirs are no clear yes to an order, or None. The words have to stand in the mail already."""
    found = [(sentence, sentence.lower().find(quote.lower())) for sentence in _SENTENCES.split(theirs)]
    found = [(sentence, at) for sentence, at in found if at >= 0] or [(quote, 0)]  # a quote may go over two sentences
    why = None
    for sentence, at in found:
        until, rest = sentence[: at + len(quote)], re.split(r"[,;:]", sentence[at + len(quote) :])[0]
        condition = _ONLY_IF.search(rest)
        if sentence.rstrip().endswith("?"):
            why = "is a question"
        elif _NO.search(re.split(r"[,;:]", sentence[:at])[-1] + sentence[at : at + len(quote)]):
            why = "has a no in it"
        elif _ONLY_IF.search(until) or condition and not _TELL_US_IF.search(f"{quote}{rest[: condition.start()]}"):
            why = "names a condition"
        else:
            return None
    return why


def says_it_is_made(text: str) -> bool:
    """An answer of ours that says that an order is placed, confirmed or begins. A question, or what comes after a yes, says no such thing."""
    for sentence in _SENTENCES.split(text):
        for found in _MADE.finditer(sentence):
            before = sentence[: found.start()]
            if not sentence.rstrip().endswith("?") and not _ONLY_IF.search(sentence[: found.end()]) and not _TO_COME.search(re.split(r"[,;:]", before)[-1]):
                return True
    return False


def told(week: str | None) -> str:
    """What code writes under our answer once the CRM has the order."""
    return f"Your order for one pilot is in{f', and it starts in {week}' if week else ''}. If something is not as you expected, please tell me."
