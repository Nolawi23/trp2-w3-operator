"""Finds a clear wish to be left alone in what a person wrote, without any model. The phrases are values of an owner rule.

Only a clear phrase counts here. The conversation agent reads every mail as well and finds what is said in other words.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from functools import cache

from gatehouse.core import words

_THEIR_COPY = re.compile(  # where the mail that they answer begins
    r"^[ \t]*-{2,}[ \t]*(?:original message|forwarded message)|^[ \t]*_{10,}[ \t]*$|^[ \t]*from:[^\n]*\n[ \t]*(?:sent|date|to):|\bon\b[^\n]{5,200}?(?:\n[^\n]{0,200}?)?\bwrote:",
    re.IGNORECASE | re.MULTILINE,
)
_SHORT = ((r"[’‘`]", "'"), (r"[“”„«»]", '"'), (r"\bdon'?t\b", "do not"), (r"\bcan'?t\b|\bcannot\b", "can not"), (r"\b(i|we)'d\b", r"\1 would"), (r"\bi'm\b", "i am"), (r"\bwe're\b", "we are"), (r"\be-mail", "email"), (r"\s+", " "))
_NOT_BEFORE = r"(?<!do not )(?<!do not ever )(?<!never )(?<!not )"  # please do not stop writing to me
_HOLDS_ONLY = (  # for a time, for one channel, or it is about something else than our mails
    r"(?!\s+(?:\w+\s+){0,3}?(?:until|before|while|during)\b|\s+(?:today|tomorrow|this week|next week|in the next|on weekends|on (?:mon|tues|wednes|thurs|fri|satur|sun)day)\b"
    r"|\s+(?:by|over|via|on)\s+(?:the\s+|my\s+|our\s+)?(?:phone|telephone|mobile|cell|whatsapp|sms|text|post|letter|slack|linkedin)\b|\s+at\s+(?:this|that|the|my|our)\b"
    r"|\s+(?:of|from)\s+(?!(?:you|your|gatehouse|this|these|all|any|further|future|now|here|the (?:mailing|email|list))\b))"
)
_ENDS = r"(?=\s*(?:$|[,;:.!?)\"]|(?:please|thanks|thank you|again|any ?more|at all|and|so)\b|(?:from|by|to|for)\s+(?:you|your|gatehouse|me|us)\b))"
_POLITE = re.compile(r"^(?:(?:re|aw|fwd?)\s*:\s*)+|^(?:please|kindly|hi|hello)\b[\s,]*|[\s,]*\b(?:please|thanks|thank you|now)$")
_ABOUT_OTHERS = re.compile(  # in the same part of the sentence, before the phrase: it tells what others do, or asks what a product can do
    r"\b(?:customers?|users?|clients?|subscribers?|shoppers?|buyers?|visitors?|somebody|someone|they|he|she)\b"
    r"|\b(?:can|could|does|do|did|will|would|should|how)\s+(?:it|they|(?:the|your|this|that|our)\s+(?:\w+\s+)?(?:app|tool|bot|harness|agent|assistant|system|software|product))\b"
)
_NEW_PART = re.compile(r"[,;]|\s[–—-]\s|\b(?:so|and|but|because|then)\b")
_QUOTED = re.compile(r"(?<!\w)([\"'])(?=\w)[^\"\n]{1,300}?\1(?!\w)")


@cache
def matcher(phrase: str) -> re.Pattern:
    """The notation of the rule. `stop/end writing [to] me`: one of the words with / between them, and [to] may be left out. `do_not` is two words in one choice.

    A dot at the end: this part of the sentence is over, or "from you" follows. Everything else stands for itself, so no entry can break the search.
    """
    parts = phrase.lower().split()
    ends = parts[-1:] == ["."]
    pattern, begun = "", False
    for part in parts[:-1] if ends else parts:
        optional = part.startswith("[") and part.endswith("]") and len(part) > 2
        choices = "|".join(re.escape(choice).replace("_", r"\s+") for choice in (part[1:-1] if optional else part).split("/") if choice)
        if optional:
            pattern += rf"(?:\s+(?:{choices}))?" if begun else rf"(?:(?:{choices})\s+)?"
        else:
            pattern += (r"\s+" if begun else "") + f"(?:{choices})"
            begun = True
    return re.compile(rf"(?<!\w){pattern}(?!\w){_ENDS if ends else ''}" if begun else r"(?!)")


def written_by_them(text: str, ours: Iterable[str] = ()) -> str:
    """Without the lines that they quote, and without the mail that they answer: our own mails say "we will not write again".

    What they wrote below that mail counts too. We see where it ends by its > marks or, without marks, by the last line of one of `ours`.
    Without either nobody can tell their words from our own, so the rest is left out.
    """
    found = _THEIR_COPY.search(text)
    if found is None:
        return _unmarked(text)
    above, below = _unmarked(text[: found.start()]), text[found.end() :]
    if below.lstrip().startswith(">"):
        below = below.lstrip()
        return "\n\n".join(filter(None, [above, written_by_them(_unmarked(below))]))
    ends = [match.end() for mail in ours if (match := _last_line_of(mail, below))]
    return "\n\n".join(filter(None, [above, written_by_them(below[max(ends) :], ours) if ends else ""]))


def _last_line_of(mail: str, text: str) -> re.Match | None:
    """Where our mail ends in the copy. Its first line has to stand there too, because a name alone may be a signature of theirs."""
    lines = [re.findall(r"\w+", line) for line in mail.splitlines() if re.search(r"\w", line)]
    if not lines:
        return None
    first, last = (re.compile(r"\b" + r"\W+".join(map(re.escape, line)) + r"\b[^\w\n]*") for line in (lines[0], lines[-1]))
    begins = first.search(text)
    if begins is None:
        return None
    return begins if len(lines) == 1 else last.search(text, begins.end())


def _unmarked(text: str) -> str:
    """Without the lines that begin with >. Some programs break a long quoted line and mark only its beginning: the rest is a quote as well."""
    kept, quoted = [], ""
    for line in text.splitlines():
        if line.lstrip().startswith(">"):
            quoted = line.strip()
            continue
        goes_on = quoted.strip("> ") and quoted[-1] not in ".!?:" and line.strip() and (len(quoted) >= 60 or line.lstrip()[0].islower())
        quoted = ""
        if not goes_on:
            kept.append(line)
    return "\n".join(kept).strip()


def asks_to_stop(subject: str, text: str, values: dict, ours: Iterable[str] = ()) -> str | None:
    """The sentence that asks us to stop, or None."""
    alone = [matcher(phrase) for phrase in values.get("alone", ())]
    for sentence in (*re.split(r"(?<=[.!?;])\s+|\n\s*\n|\n(?=[A-Z])|(?<=,)\n", _own_voice(written_by_them(text, ours))), _own_voice(subject)):
        plain = _one_form(sentence)
        for phrase in values.get("phrases", ()):
            for found in matcher(phrase).finditer(plain):
                before = plain[: found.start()]
                if re.search(rf"{_NOT_BEFORE}$", before) and re.match(_HOLDS_ONLY, plain[found.end() :]) and not _ABOUT_OTHERS.search(_NEW_PART.split(before)[-1]):
                    return " ".join(sentence.split())
        bare = plain.strip(" .!?;:,-")
        while (shorter := _POLITE.sub("", bare).strip(" .!?;:,-")) != bare:
            bare = shorter
        bare = bare.strip("\"'")
        if any(one.fullmatch(bare) for one in alone):
            return " ".join(sentence.split())
    return None


def _one_form(text: str) -> str:
    plain = words.clean(text).lower()
    for pattern, one_form in _SHORT:
        plain = re.sub(pattern, one_form, plain)
    return re.sub(r"\bif you do not (?=stop|cease|quit)", "", plain)  # a threat, and no wish that we go on


def _own_voice(text: str) -> str:
    """Without the words that they quote inside a sentence: 'unsubscribe me' may be what somebody else wrote. A line that is one quote stays."""
    lines = []
    for line in re.sub(r"[’‘]", "'", re.sub(r"[“”„«»]", '"', text)).split("\n"):
        without = _QUOTED.sub("...", line)
        lines.append(without if re.search(r"\w", without) else line)
    return "\n".join(lines)
