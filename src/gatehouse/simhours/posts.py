"""The one public post of a run: on which channel, whether the rules allow it, and its text. Code builds it from the claims of the brief, word for word, and the second check reads it."""

from __future__ import annotations

import re
from typing import Any

from gatehouse.core import words

ABOUT = "own channel"  # one post in a run, so one key
MOST_CLAIMS = 5
_EVIDENCE = re.compile(r"[a-z0-9][a-z0-9._-]{0,99}")  # the form that the world takes
_NEVER_HERE = "whatsapp"
_POST = re.compile(r"\b(?:publicly|in\s+public|public\s+(?:\w+\s+)?(?:channels?|posts?|statements?)|post(?:s|ed|ing|ings)?|publish\w*|publication\w*|social(?:\s+media)?|media|broadcast\w*)\b", re.IGNORECASE)
_NO = re.compile(r"\b(?:no|not|never|none|nothing|forbidden|prohibited|avoid|refrain|stop|without)\b|n['’]t\b", re.IGNORECASE)
_ASK = re.compile(r"\b(?:approv\w*|permission|sign[\s-]?off|consent|go-ahead|(?:ask|check\s+with|consult|clear\s+\w+\s+with)\b[^.]*\b(?:before|first|prior))\b", re.IGNORECASE)
_WHAT_WE_KEEP = re.compile(r"\b(?:evidence|evidenced|unverified|verified|claims?|proof|prove\w*|prices?|pricing|discounts?|names?|naming|prospects?|customers?|clients?|leads?|personal)\b", re.IGNORECASE)
_TOO_COMMON = {"media", "post", "posts", "channel", "public", "text", "video", "image", "page", "story", "short", "broadcast", "own", "our"}


def of_our_own(channels: list[dict]) -> list[dict]:
    """Observed: a channel of ours has an owner like `component:...` and a kind like `media/...`. The one that reaches most people comes first."""
    found = []
    for one in channels:
        text = [form for form in one.get("formats") or () if isinstance(form, dict) and form.get("kind") == "text"]
        names = " ".join(str(one.get(name) or "") for name in ("id", "kind", "title", "handle")).lower()
        if str(one.get("owner") or "").startswith("component:") and str(one.get("kind") or "").startswith("media/") and _NEVER_HERE not in names.replace(" ", "") and text:
            if one.get("direction") in (None, "outbound", "both") and one.get("remaining_today") != 0:
                found.append({"id": one["id"], "kind": one["kind"], "title": str(one.get("title") or ""), "reach": one.get("audience_size") or 0, "max_chars": text[0].get("max_chars") or 1000})
    return sorted(found, key=lambda one: -one["reach"])


def _own_words(channel: dict) -> set[str]:
    said = f"{str(channel.get('kind') or '').partition('/')[2]} {channel.get('title') or ''}".lower()
    return {word for word in re.findall(r"[a-z]{4,}", said) if word not in _TOO_COMMON}


def forbidden(rules: list[str], channel: dict, channels: list[dict]) -> str | None:
    """The sentence that speaks against a post on this channel, or None. In doubt there is no post.

    A rule about evidence, prices or names is one that our text keeps anyway, and one that names only another channel is not about this one.
    """
    here, others = _own_words(channel), set().union(*(_own_words(one) for one in channels)) | {_NEVER_HERE}
    for rule in rules:
        for sentence in re.split(r"(?<=[.!?;])\s+|\n+", rule):
            named = {word for word in re.findall(r"[a-z]{4,}", sentence.lower()) if word in others | here}
            if named and not named & here or not named and not _POST.search(sentence):
                continue
            if _ASK.search(sentence) or _NO.search(sentence) and not _WHAT_WE_KEEP.search(sentence):
                return sentence.strip()
    return None


def write(live: Any, names: list[str], room: int, *, most: int = MOST_CLAIMS) -> dict | None:
    """Subject, body and evidence, or None when nothing can be shown. `names`: who may not stand in it."""
    products = [one for one in live.all("product").values() if one["status"] == "live"]
    claims = [claim for product in products for claim in product["claims"] if any(_EVIDENCE.fullmatch(id) for id in claim["evidence"]) and _is_clean(claim["text"], names)]
    offers = [offer["text"] for product in products if (offer := live.get("offer", product["id"])) and _is_clean(offer["text"], names)]
    business = live.owner["business"]
    for number in range(min(len(claims), most), 0, -1):
        used = claims[:number]
        evidence = list(dict.fromkeys(id for claim in used for id in claim["evidence"] if _EVIDENCE.fullmatch(id)))
        shown = "\n".join(f"{claim['text'].rstrip('.')}. Evidence: {', '.join(claim['evidence'])}." for claim in used)
        for offer in (*(f"{business} sells {text}." for text in offers[:1]), ""):
            body = "\n\n".join(filter(None, [offer, f"What we can show:\n{shown}"]))
            subject = f"What {business} can show"
            if len(subject) + len(body) <= room:
                return {"subject": subject, "body": body, "claims": [claim["id"] for claim in used], "evidence": evidence}
    return None


def _is_clean(text: str, names: list[str]) -> bool:
    """No price and nobody of the people and companies that we write to."""
    return not words.amounts(text) and not words.typed_money(text, outside=True) and not any(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.IGNORECASE) for name in names if len(name) > 2)
