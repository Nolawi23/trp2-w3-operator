"""Whether somebody says that they are our customer already.

Observed: one person of a team wrote it, only that person went to the owner, and two days later a colleague got a first mail.
"""

from __future__ import annotations

import re

ALREADY = "they say that they are our customer already"
WHO_IS_A_CUSTOMER = "Who is a customer already, and which teams or people must not be contacted at all?"  # every one of our own people hears it before the first mails
_NOT_SAID = re.compile(r"\b(?:not|never|no\s+longer|former|become|becoming|would|could|might)\b|n['’]t\b", re.IGNORECASE)
_ONLY_IF = re.compile(r"\b(?:if|once|unless)\b", re.IGNORECASE)
_ASKED = re.compile(r"^\W*(?:are|is|do|does|did|have|has|who|which|what|how)\b.*\?\s*$|\bor\s+not\W*$", re.IGNORECASE | re.DOTALL)
_CLAUSE = re.compile(r"[,;:()–—]|\s-\s|\b(?:and|but|because|since|so)\b", re.IGNORECASE)


def already_ours(text: str, business: str, team: str = "") -> bool:
    """From their own words, sentence by sentence. The customer of another vendor is none of ours."""
    us, they = rf"(?:you|{re.escape(business)})", "|".join(["we", "i", *([re.escape(team)] if team else [])])
    said = re.compile(
        rf"\b(?:{they})\s+(?:\w+\s+){{0,2}}?already\s+(?:work|working|do\s+business|doing\s+business)\s+(?:\w+ly\s+)?with\s+{us}\b"
        rf"|\bwork(?:ing)?\s+(?:\w+ly\s+)?with\s+{us}\s+already\b"
        rf"|\b(?:{they})(?:\s+(?:are|am|is|have\s+been|has\s+been)|['’](?:re|m|ve\s+been))\s+(?=(?:\w+\s+){{0,5}}?(?:already|existing|current|active|paying|your|{re.escape(business)})\b)"
        rf"(?:(?:already|an?|the|one\s+of|existing|current|active|paying|your|{re.escape(business)})\s+)+(?:customers?|clients?)\b(?!\s+(?:of|with|at)\s+(?!yours\b|{us}\b))", re.IGNORECASE,
    )
    return any(_is_said(one, found) for one in re.split(r"(?<=[.!?])\s+|\n+", text) for found in said.finditer(one))


def _is_said(sentence: str, found: re.Match) -> bool:
    """A "not" counts only in the clause that says it: "we are your customer already, so do not pitch us" is a clear word."""
    before = sentence[:found.end()]
    return not _ASKED.search(sentence) and not _ONLY_IF.search(before) and not _NOT_SAID.search(_CLAUSE.split(sentence[:found.start()])[-1] + found[0])
