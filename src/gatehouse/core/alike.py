"""Whether two short sentences say the same. A small difference in the words is none, but a name, a number or a "not" is.

In doubt they are different: a question or a rule too many costs a minute, one that is dropped is lost.
"""

from __future__ import annotations

import re

_NOT = {"not", "no", "never", "nobody", "nothing", "only", "except", "unless", "without", "all", "every", "always", "dont"}
_ALIKE = 0.7  # so much of all their words has to stand in both


def alike(one: str, other: str) -> bool:
    (a, names_a), (b, names_b) = _words(one), _words(other)
    return bool(a) and names_a == names_b and not (a ^ b) & _NOT and len(a & b) >= _ALIKE * len(a | b)


def _words(text: str) -> tuple[set[str], set[str]]:
    """All words, and those of them that name something: with a digit, or with a capital that no sentence begins with."""
    text = re.sub(r"[^\w\s.?!:]", " ", text.replace("’", "").replace("'", ""))
    named = {word.lower().strip(".:?!") for word in re.findall(r"(?<=[^\s.?!:])\s+([A-Z]\w*)|(\w*\d[\w:]*)", text) for word in word if word}
    return {word for word in re.findall(r"\w+", text.lower())}, named
