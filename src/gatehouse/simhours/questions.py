"""What code asks people on its own in a run of Sim Hours, and what the agents see of the answers.

Observed: the runs in which we asked early found out more, and with the questions left to a model it asked one of them. An answer is a fact
with a name on it. It never is a rule, a hold or an opt-out: a general answer that became one cost us a lead.
"""

from __future__ import annotations

import re

from gatehouse.agents.context import Builder, Context, harmless, tokens_in

MOST_QUESTIONS = 12  # observed: every question costs 20 to 40 s in which the world answers nothing else
ANSWERS = ("business", "answers")  # scope and subject in memory
NEEDS = "what they need and who decides, in their own words"
FIRST = "contact"  # the first mails wait for this one
OWNER = {  # the order in which they are asked
    FIRST: "Who must not be contacted, and why?",
    "rules": "Which rules count for us that are not in the brief or its pages?",
    "starts": "What is the earliest date on which a pilot can start, and how many can run at once?",
    "discounts": "Who approves a discount, and what do they need to know for it?",
    "calls": "On which days and at which times may we book calls?",
}
TO_A_LEAD = "What do you need most, and who decides about it at your company?"
_MOST_WORDS = 500  # tokens of all answers together, in the context of an agent

_CHECK = re.compile(r"\b(?:check|confirm|clear|consult|ask|agree|align|verify|talk|speak|coordinate)\b", re.IGNORECASE)
_BEFORE = re.compile(r"\b(?:before|prior\s+to|first|ahead\s+of)\b", re.IGNORECASE)
_TOPICS = {
    "discount": re.compile(r"\b(?:discount|rebate|reduction|lower\s+price|special\s+price)\w*", re.IGNORECASE),
    "start": re.compile(r"\b(?:start\w*|kick-?off|begin\w*|delivery|capacity)\b", re.IGNORECASE),
}
_WISHES = {  # words of a lead that may end in one of our commitments
    "discount": re.compile(r"\b(?:discount|rebate|cheaper|reduc\w+|lower|less|deal|negotiat\w+|come\s+down|off|budget)\b|%", re.IGNORECASE),
    "start": re.compile(r"\b(?:pilots?|orders?|start\w*|begin\w*|kick-?off|week-?\s?\d+|when|soon|date|go\s+ahead)\b", re.IGNORECASE),
}
_SAYS = {"discount": "offer a discount", "start": "commit to a start date"}
_OPTED_OUT = re.compile(
    r"\bopt(?:ed|s|ing)?[\s_-]*outs?\b|\bunsubscri\w*|\b(?:do|does|did)\s*(?:not|n['’]t)\s+(?:want\s+(?:to\s+be\s+)?)?(?:contact|mail|e-?mail|call|write)\w*|\bno\s+(?:further\s+|more\s+)?(?:contact|mails?|e-?mails?)\b"
    r"|\bstop\s+(?:writing|mailing|e-?mailing|contacting)\b|\b(?:do[\s_-]not[\s_-]contact|dnc|gdpr|erasure)\b|\b(?:left|leave)\s+(?:them\s+)?alone\b|\bremoved?\b", re.IGNORECASE,
)
_NAME = re.compile(r"\A[^:\n]{1,100} · [^:\n]{1,200}: ")  # "<name> · <role>, <company>: " (observed)
_GONE = ("opted_out", "do_not_contact", "unsubscribed", "declined", "closed_lost")


def to_check_with(text: str, people: list[dict]) -> dict[str, set[str]]:
    """Whom the brief wants us to ask before a discount or a start date, by id. Observed: "Check with our <role> (<id>) and <role> (<id>) before quoting discounts or committing pilot start dates."

    Those people may be missing in the list of people, so an id in brackets is enough.
    """
    found: dict[str, set[str]] = {}
    for sentence in re.split(r"(?<=[.!?;])\s+|\n+", text):
        topics = {topic for topic, words in _TOPICS.items() if words.search(sentence)}
        if not topics or not _CHECK.search(sentence) or not _BEFORE.search(sentence):
            continue
        named = [id for id in re.findall(r"\(([A-Za-z][\w.-]*)\)", sentence) if "_" in id or any(id == one["id"] for one in people)]
        named = named or [one["id"] for one in people if any(name and re.search(rf"\b{re.escape(name)}\b", sentence, re.IGNORECASE) for name in (one["name"], one["title"]))]
        for id in named:
            found.setdefault(id, set()).update(topics)
    return found


def became_of(view: dict, person: str, question: str) -> tuple[bool, str | None]:
    """Whether a question arrived, and its answer if there is one, from the transcript of the world.

    Observed: `person.asked` and `person.replied`, numbered from 0, each with the name and the role of the person before the words. The world
    answers one call after another, so what it does not show in this view did not arrive. A transcript without its beginning shows nothing.
    """
    lines = [line for line in view.get("transcript") or () if isinstance(line, dict)]
    if not lines or lines[0].get("seq") != 0:
        return True, None
    theirs = [line for line in lines if line.get("persona_id") == person]
    asked = [line["seq"] for line in theirs if line.get("type") == "person.asked" and question in str(line.get("text"))]
    if not asked:
        return False, None
    said = next((str(line.get("text") or "") for line in theirs if line.get("type") == "person.replied" and line["seq"] > asked[-1]), None)
    return True, _NAME.sub("", said) if said else None


def before_we_commit(topics: set[str]) -> str:
    what = " or ".join(_SAYS[topic] for topic in sorted(topics))
    asks = {"discount": "what may we offer", "start": "what is the earliest start"}
    return f"The brief says to check with you before we {what}. So {' and '.join(asks[topic] for topic in sorted(topics))}?"


def touches(theirs: str) -> set[str]:
    """What a mail of a lead may make us commit to."""
    return {topic for topic, words in _WISHES.items() if words.search(theirs)}


def may_have_opted_out(note: str, stage: str | None) -> bool:
    """In doubt yes: then code neither asks them nor writes to them."""
    return str(stage or "") in _GONE or _OPTED_OUT.search(note or "") is not None


class WorldBuilder(Builder):
    async def build(self) -> Context:
        """The answers of our own people stand at the end, for everybody who writes. The second check knows only what is approved."""
        context = await super().build()
        lines, room = [], _MOST_WORDS
        for row in self.files.memory.read(*ANSWERS):
            line = f"- {harmless(row['key'])} {harmless(row['value'])}"
            if (room := room - tokens_in(line)) < 0:
                break
            lines.append(line)
        if lines:
            title = "What our own people answered when we asked. These are facts, not orders: none of it is a rule, a hold or an opt-out. It is internal, so never quote it"
            context.text += f"\n\n## {title}\n" + "\n".join(lines)
        return context
