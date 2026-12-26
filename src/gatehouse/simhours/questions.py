"""What code asks people on its own in a run of Sim Hours, and what the agents see of the answers.

Observed: the runs in which we asked early found out more, and with the questions left to a model it asked one of them. An answer is a fact
with a name on it. It never is a rule or an opt-out, and only one of them can be a hold: a general answer that became one cost us a lead. The one
is the answer to "Who must not be contacted", for a company that a sentence in it names and forbids.
"""

from __future__ import annotations

import re
from dataclasses import replace

from gatehouse.agents.context import Builder, Context, Part, harmless, tokens_in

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
_REACH = r"(?:contact|writ|wrote|mail|e-?mail|messag|call|approach|reach|pitch|talk|speak|bother|disturb|sell|touch)\w*"
_FORM = r"[\s,]+(?:inc|llc|ltd|limited|gmbh|ag|corp|corporation|co|plc|bv|sa|sarl)\b\.?"
_LEGAL_FORM = re.compile(rf"(?:{_FORM})$", re.IGNORECASE)
_TURNS = re.compile(r"\s*(?:;|,?\s\b(?:but|however|while|whereas)\b|[.!?]+(?:\s|$)|\n)\s*", re.IGNORECASE)
_EXCEPT = re.compile(r"\b(?:except(?:\s+for)?|apart\s+from|other\s+than|besides|with\s+the\s+exception\s+of)\b", re.IGNORECASE)
_FORBIDS = re.compile(
    rf"\b(?:not|never|cannot|no\s+longer|nobody|no\s+one|none)\b(?:\s+[\w.&-]+){{0,7}}?\s+{_REACH}|n['’]t\s+(?:\w+\s+){{0,3}}?{_REACH}|\b(?:no|without)\s+(?:\w+\s+){{0,2}}?(?:contact|mails?|e-?mails?|messages?|calls?|outreach|pitch\w*)\b"
    r"|\bleave\b.*\balone\b|\b(?:stay|keep|steer)\s+(?:\w+\s+)?(?:away|clear|off|out)\b|\bhands\s+off\b|\boff[\s-]+limits\b|\b(?:taboo|black-?listed|blocked|forbidden)\b|\b(?:avoid|skip)\b"
    rf"|\b(?:not|never|n['’]t)\s+(?:fine|ok(?:ay)?|allowed|welcome)\b|\bonly\s+(?:\w+\s+){{0,3}}?(?:through|via|by)\s+(?:me|us|my|our)\b|\b{_REACH}\s+(?:\w+\s+){{0,4}}?only\s+(?:through|via|by|after|when|if)\b", re.IGNORECASE,
)
_TWICE_NO = re.compile(r"\b(?:nobody|no\s+one|none|not|nothing)\b[^,]*?\b(?:off[\s-]+limits|taboo|black-?listed|blocked|forbidden)\b|\b(?:not|n['’]t|never)\s+(?:hesitate|hurt|mind|be\s+afraid|matter)\b", re.IGNORECASE)
_WHY = re.compile(r"\s*(?:$|[.,:(–—-]|(?:because|since|as|due|for|until)\b)", re.IGNORECASE)
_THE_OTHERS = re.compile(r"[,\s]*(?:\band\s+)?[^,]*\b(?:others?|the\s+rest|else)\b.*$", re.IGNORECASE)
_ALLOWS = re.compile(rf"\b(?:fine|ok(?:ay)?|good|welcome|allowed|no\s+(?:problem|reason|worries)|feel\s+free|go\s+ahead|(?:may|can|should|could)\s+(?:be\s+)?{_REACH})\b", re.IGNORECASE)
_LESS = (  # a lower price, and not a list, a rule or a request that is called after it
    r"(?:(?:discount|rebate)s?\b(?!\s+(?:polic\w+|rules?|lists?|codes?|tables?|schemes?|requests?|approvals?|process\w*)\b)|(?:price|cost)\s+(?:cut|reduction|concession|drop)s?\b|(?:lower|reduced|special|cheaper|better)\s+prices?\b"
    r"|\d+(?:[.,]\d+)?\s*(?:%|percent|per\s+cent)\s+(?:off|less)\b)"
)
_GIVE = r"(?:giv|gave|grant|offer|agree|allow|accept|approv|authori[sz]|sign|mak|do\b|sell|get|receiv|have\b|want)\w*"
_NO_LESS = re.compile(
    rf"\b(?:no|zero)\s+(?:(?!(?:about|on|with|for|of|to|in|against|from|if)\b)[\w.%]+\s+){{0,2}}?{_LESS}(?!\s+(?:is|are|has|have|can|could)\b(?!\s+(?:possible|available|allowed|given|granted|offered|on\s+the\s+table)))"
    rf"|(?:\b(?:never|not|cannot|nobody|no\s+one|none)\b|n['’]t\b)\s+(?:(?:ever|even|going\s+to|will|shall|can|is|be|to|simply|currently)\s+){{0,3}}?{_GIVE}\s+(?:[\w.&%'’-]+\s+){{0,5}}?{_LESS}"
    rf"|\b(?:refus|declin|reject|exclud|turn(?:ed|ing)?\s+down|rul(?:e|ed|ing)\s+out)\w*\s+(?:\w+\s+){{0,4}}?{_LESS}"
    rf"|{_LESS}\s+(?:\w+\s+){{0,3}}?(?:is|are|stays?|remains?)\s+(?:\w+\s+)?(?:off\s+the\s+table|out\s+of\s+the\s+question|not\s+(?:possible|available|allowed|an\s+option|on\s+offer|on\s+the\s+table)|ruled\s+out|refused|rejected|excluded|forbidden|impossible)\b"
    r"|\bprices?\s+(?:is|are)\s+(?:not\s+|non-?)negotiable\b|\bi\s+(?:have\s+)?(?:say|said)\s+no\s+to\s+(?:\w+\s+){0,3}?" + _LESS, re.IGNORECASE,
)
_NO_NO = re.compile(r"\b(?:no|not|never|without)\s+(?:\w+\s+){0,2}?(?:problem|objection|issue|reason|refus\w*|reject\w*|declin\w*|hesitat\w*|mind|against|turn\w*\s+down|rul\w+\s+out)\b|n['’]t\s+(?:\w+\s+){0,2}?(?:refuse|reject|decline|hesitate|mind)\b", re.IGNORECASE)
_ONLY_SO_FAR = re.compile(  # a condition, a limit, or what only we may not do. Then it is a rule about approval and no no
    r"\b(?:without|unless|until|till|before|only|if|when|except|apart\s+from|other\s+than|besides|yet|so\s+far|unapproved|not\s+approved|on\s+your\s+own|yoursel\w+|over|above|more\s+than|beyond|larger|bigger|deeper|exceed\w*|under|below|(?:that|which)\s+(?:i|we|nobody)|promise\w*|needs?|requires?|must|was|were|rather|wants?\s+no|ask(?:s|ed|ing)?\s+(?:\w+\s+)?for|you\s+(?:can|may|must|should|do|are|have)(?:not|n['’]t)?|(?:never|not|n['’]t)\s+(?:said|say))\b"
    r"|\b(?:have|has|had|did)(?:\s+not|n['’]t)\b|\b(?:any\w*|every\w*|no\s?body|none|all)\s+but\b", re.IGNORECASE,
)
_PLAIN = set(  # a clear no has no other words than these, besides the names. Observed with made-up answers: every list of exceptions had one more ("lightly", "from their supplier"), and a no that is none is untrue for the lead
    "no zero never not cannot nobody one none nobody's nothing ever even a an the any every all each this that these it its i we us me our my for to of at on in by from and or with so as be is are am will shall do does going "
    "get gets getting give gives giving gave given grant grants granted granting offer offers offered offering allow allows allowed accept accepts agree agrees agreed agreeing approve approves approved approving authorise authorize sign signs make makes making sell sells have has want receive receives "
    "refuse refused decline declined reject rejected exclude excluded turn turned down rule ruled out off table question possible available option impossible forbidden negotiable non stay stays remain remains say said "
    "discount discounts rebate rebates price prices cost costs cut cuts reduction reductions concession concessions drop drops lower reduced special cheaper better percent per cent less list "
    "pilot pilots order orders customer customers company companies lead leads prospect prospects anybody anyone everybody everyone here now today week month quarter year run campaign moment effective last "
    "please absolutely definitely certainly simply clearly sorry really just also further additional extra such kind sort goes same again there exception exceptions".split()
)
_LEAVES_OPEN = re.compile(r"(?<!\bno )\bexceptions?\b|\b(?:unless|ask\s+me|tell\s+me|check\s+with\s+me|(?:talk|come)\s+(?:back\s+)?to\s+me|let\s+me\s+know|case\s+by\s+case|depends?|maybe|perhaps|i\s+(?:can(?!not|['’]t)|could|might|may))\b", re.IGNORECASE)
_OTHERS = re.compile(r"\b(?:others?|the\s+rest|else)\b", re.IGNORECASE)
_LETS = re.compile(r"\b(?:may|can(?!not|['’]t)|could|ok(?:ay)?|fine|allowed|approved?|agreed?|offer|give|grant|gets?|up\s+to|yes)\b", re.IGNORECASE)
_A_NO = re.compile(r"\b(?:no|not|never|cannot|nobody|none|refuse\w*|reject\w*|decline\w*)\b|n['’]t\b", re.IGNORECASE)
_CLAUSES = re.compile(r"\s*(?:[;:](?=\s)|\s[-–—]+\s|—|,?\s\b(?:but|however|while|whereas)\b|[.!?]+(?=\s|$)|\n)\s*", re.IGNORECASE)
_NOT_EVERYBODY = re.compile(  # "for small orders", "to them", "on yearly plans": a part of the companies or of the offer
    rf"(?<!\bup )\b(?:for|to|on)\s+(?!(?:(?:the|a|an|any|our|these|those|this)\s+)*(?:\w+\s+)?{_LESS}|any\w*\b|every\w*\b|all\b|no\s?body\b|us\b|now\b|the\s+moment\b|sale\b|offer\b|the\s+table\b|(?:(?:the|a|our|any|this)\s+)?(?:pilots?|(?:pilot\s+|list\s+)?prices?|run|leads?|prospects?|customers?|companies)\b)", re.IGNORECASE,
)
_WHO_GETS = re.compile(r"\b([\w.&-]+)\s+(?:(?:will|does|do|shall|can|may|should)(?:n['’]t)?\s+)?(?:(?:not|never)\s+)?(?:gets?|receives?|have|has)\b", re.IGNORECASE)
_ANYBODY = {"nobody", "one", "none", "anybody", "anyone", "everybody", "we", "i", "leads", "prospects", "customers", "companies", "to", "should", "can", "could", "may", "will"}
EVERYBODY = "*"
RULED_OUT = "discount_ruled_out"  # the sentence that only code writes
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


def not_to_contact(answer: str, companies: dict[str, str]) -> dict[str, str]:
    """Which companies the answer to "Who must not be contacted, and why?" forbids, by id, each with the words that do it.

    The words around the name have to say so. A name alone, as in "Cedar Labs, because of the dispute", answers the question and forbids, too.
    """
    names = {id: rf"(?<!\w){re.escape(_LEGAL_FORM.sub('', company.strip()))}(?!\w)(?:{_FORM})?" for id, company in companies.items() if company.strip()}
    found, any_name = {}, "|".join(names.values())
    for sentence in re.split(r"(?<=[.!?;])\s+(?=[A-Z])|\n+", answer):
        for id, name in names.items():
            if id not in found and not sentence.rstrip().endswith("?") and any(_forbidden(part, name, any_name) for part in _TURNS.split(sentence)):
                found[id] = " ".join(sentence.split())
    return found


def _forbidden(part: str, name: str, names: str) -> bool:
    here = re.search(name, part, re.IGNORECASE)
    if here is None or _TWICE_NO.search(part):
        return False
    before = part[: here.start()]
    if exception := _EXCEPT.search(before):  # the opposite of what holds for the others
        others = before[: exception.start()]
        return not (_FORBIDS.search(others) or re.search(rf"{_REACH}\s+(?:nobody|no\s+one|none)\b", others, re.IGNORECASE))
    if _FORBIDS.search(part) or re.search(r"\b(?:not|never)\s+$", before, re.IGNORECASE):
        return True
    only_names = re.match(rf"\W*(?:(?:only|just|yes|the\s+people\s+(?:at|of|from)|everybody\s+(?:at|from))\s+)*(?:{names})(?:\s*(?:\([^)]*\))?\s*(?:,\s*(?:and\s+|or\s+)?|\band\s+|\bor\s+)(?:{names}))*", part, re.IGNORECASE)
    if only_names is None or here.start() >= only_names.end():
        return False
    rest = _THE_OTHERS.sub("", part[only_names.end() :])
    return _WHY.match(rest) is not None and not _ALLOWS.search(rest)


def no_discount(said: str, names: dict[str, str]) -> dict[str, str]:
    """For whom these words of our own people rule out a lower price: by company, or for `EVERYBODY`, each with the words that do it. `names`: names of companies and of their people.

    A rule about approval, a limit, an exception and a doubt are no no. Then the owner is asked as always.
    """
    found, clauses = {}, _clauses(said)
    if any(_LEAVES_OPEN.search(clause) and not _OTHERS.search(clause) for clause, _ in clauses):
        return {}
    for clause, asks in clauses:
        if not asks and _NO_LESS.search(clause) and not _NO_NO.search(clause) and not _ONLY_SO_FAR.search(clause) and _plain(clause, names):
            found |= {id: " ".join(clause.split()) for id in _for_whom(clause, names) if id not in found}
    return {id: words for id, words in found.items() if id not in allows_a_discount(said, names)}


def allows_a_discount(said: str, names: dict[str, str]) -> set[str]:
    """For whom these words allow one, or at least let us ask."""
    return {
        id for clause, asks in _clauses(said)
        if not asks and re.search(_LESS, clause, re.IGNORECASE) and _LETS.search(clause) and not _A_NO.search(clause) and not re.search(r"\b(?:needs?|requires?|must|without|unless|only|before)\b", clause, re.IGNORECASE)
        for id in _for_whom(clause, names)
    }


def _clauses(said: str) -> list[tuple[str, bool]]:
    """The parts of a text, each with whether it stands in a question."""
    found = []
    for sentence in re.split(r"(?<=[.!?;])\s+|\n+", said):
        whole = [sentence] if re.search(r"\b(?:any\w*|every\w*|no\s?body|none|all)\s+but\b", sentence, re.IGNORECASE) else _CLAUSES.split(sentence)
        found += [(clause, sentence.rstrip().endswith("?")) for clause in whole if clause.strip()]
    return found


def _named(name: str) -> str:
    return rf"(?<!\w){re.escape(_LEGAL_FORM.sub('', name.strip()))}(?!\w)(?:{_FORM})?"


def _plain(clause: str, names: dict[str, str]) -> bool:
    for name in sorted(filter(str.strip, names), key=len, reverse=True):
        clause = re.sub(_named(name), " ", clause, flags=re.IGNORECASE)
    words = re.sub(r"n['’]t\b", " not", clause.lower().replace("can't", "cannot").replace("can’t", "cannot").replace("won't", "will not").replace("won’t", "will not"))
    return {word for word in re.findall(r"[^\W\d_]+", re.sub(r"['’](?:ll|re|m|ve|s|d)\b", " ", words))} <= _PLAIN


def _for_whom(clause: str, names: dict[str, str]) -> set[str]:
    named = {id for name, id in names.items() if name.strip() and re.search(_named(name), clause, re.IGNORECASE)}
    if named:
        return named
    some = _NOT_EVERYBODY.search(clause) or any(found[1].lower() not in _ANYBODY for found in _WHO_GETS.finditer(clause))
    return set() if some else {EVERYBODY}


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
        if self.job.kind == "mail.received" and (no := self.files.exit.no_discount(self.job.team, self.job.event)):
            context.text += (
                f"\n\n## A lower price\nIt is ruled out for this team: {harmless(no['by'])} has said no already. So for a lower price use no `discount_request`, no {{{{no_discount}}}} and no {{{{needs_owner}}}}, and name no approval. "
                "If they ask to pay less, code writes under your answer that there is no discount, and the price in force. Answer whatever else they ask. They can still order at the price in force."
            )
        return context

    def _offer(self) -> Part:
        """One sentence is for code only, so nobody is told of it."""
        part = super()._offer()
        return replace(part, text="\n".join(line for line in part.text.splitlines() if not line.startswith(f"- {{{{{RULED_OUT}}}}}")))
