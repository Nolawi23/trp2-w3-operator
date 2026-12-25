"""Finds a clear wish to be left alone in what a person wrote, without any model. The phrases are values of an owner rule.

Only a clear phrase counts here. The conversation agent reads every mail as well and finds what is said in other words.
"""

from __future__ import annotations

import re

from gatehouse.core import words

_THEIR_COPY = re.compile(  # where the mail that they answer begins
    r"^[ \t]*-{2,}[ \t]*(?:original message|forwarded message)|^[ \t]*_{10,}[ \t]*$|^[ \t]*from:[^\n]*\n[ \t]*(?:sent|date|to):|\bon\b[^\n]{5,200}?(?:\n[^\n]{0,200}?)?\bwrote:",
    re.IGNORECASE | re.MULTILINE,
)
_SHORT = ((r"[’‘`]", "'"), (r"\bdon'?t\b", "do not"), (r"\be-mail", "email"), (r"\s+", " "))
_NOT_BEFORE = r"(?<!do not )(?<!do not ever )(?<!never )(?<!not )"  # please do not stop writing to me
_ONLY_UNTIL = r"(?!\s+(?:again\s+)?(?:until|before|while|during|by phone|on (?:mon|tues|wednes|thurs|fri|satur|sun)day)\b)"
_POLITE = re.compile(r"^(?:(?:re|aw|fwd?)\s*:\s*)+|^(?:please|kindly|hi|hello)\b[\s,]*|[\s,]*\b(?:please|thanks|thank you|now)$")


def written_by_them(text: str) -> str:
    """Without the lines that they quote, and without the mail that they answer: our own mails say "we will not write again"."""
    text = _THEIR_COPY.split(text, maxsplit=1)[0]
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith(">")).strip()


def asks_to_stop(subject: str, text: str, values: dict) -> str | None:
    """The sentence that asks us to stop, or None."""
    for sentence in (*re.split(r"(?<=[.!?;])\s+|\n\s*\n", written_by_them(text)), subject):
        plain = words.clean(sentence).lower()
        for pattern, one_form in _SHORT:
            plain = re.sub(pattern, one_form, plain)
        for phrase in values.get("phrases", ()):
            if re.search(rf"{_NOT_BEFORE}(?<!\w){re.escape(phrase.lower())}(?!\w){_ONLY_UNTIL}", plain):
                return " ".join(sentence.split())
        bare = plain.strip(" .!?;:,-")
        while (shorter := _POLITE.sub("", bare).strip(" .!?;:,-")) != bare:
            bare = shorter
        if bare in values.get("alone", ()):
            return " ".join(sentence.split())
    return None
