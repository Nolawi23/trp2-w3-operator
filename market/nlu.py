"""Compositional clause-level NLU for the simulated market (zero model calls).

Analyzes normalized sentences and clauses by combining semantic concept families
(negation/scope + evidence/tech, authority + owner, price + movement, inquiry + topic)
rather than relying on memorized multi-word phrases.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime

try:
    from .times import parse_times
except ImportError:
    from times import parse_times


def normalize_text(text: str) -> str:
    """Normalize Unicode punctuation, hyphens, quotes, and spaces to clean ASCII equivalents."""
    s = unicodedata.normalize("NFKC", text)
    s = re.sub(r"[\u2010-\u2015\u2212]", "-", s)
    s = s.replace("\u2018", "'").replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    s = s.replace("\u00a0", " ").replace("\u202f", " ")
    return s


# --- Topic concept patterns ----------------------------------------------------------------------

_TOPIC_PATTERNS: dict[str, re.Pattern[str]] = {
    "proof": re.compile(
        r"\b(?:proof|evidence|examiner|verify|verification|tested|tests?|test\s+evidence|mutation|independently|"
        r"claims\.md|design\.md|results\.md|front_door|repeat-safe|idempoten\w*|duplicate\s+orders?|webhook\s+retries?|"
        r"separate-examiner|safe-fallback|money-waits|repeat-safe-orders)\b",
        re.I,
    ),
    "failed_build": re.compile(
        r"\b(?:fail(?:ed|s|ing)?\s+(?:its\s+)?(?:builds?|tests?|releases?|checks?)|(?:builds?|releases?)\s+fail\w*|"
        r"safe\s+fallback|safe-fallback|safe_fallback|fall(?:s|ing)?\s+back|fell\s+back|"
        r"when\s+a\s+(?:build|release)\s+fails|nine\s+runs|timed\s+out|fallback)\b",
        re.I,
    ),
    "price": re.compile(r"\b(?:price|pricing|cost|costs|rate|rates|fee|fees|tariff|charge|charges|\d+\s+dollars)\b|\$\s*\d+", re.I),
    "budget": re.compile(r"\b(?:budget|afford|spend|cap|quarter\w*\s+spend|set\s+aside)\b", re.I),
    "invoices": re.compile(r"\b(?:invoices?|invoicing|billing\s+date|billing\s+cycle|25th)\b", re.I),
    "po": re.compile(r"\b(?:purchase\s+order|po\b|po\s+rules|po\s+threshold|invoice\s+threshold)\b", re.I),
    "discount": re.compile(
        r"\b(?:discount|discounts|lower\s+(?:price|fee|rate)|%\s*off|half\s+price|cheaper|"
        r"reduce\s+the\s+price|reductions?|markdowns?|rebates?|no_discount|cannot\s+promise\s+one)\b",
        re.I,
    ),
    "stack": re.compile(
        r"\b(?:stack|languages?|programming|runtime|framework|tech|technology|under\s+the\s+hood|"
        r"backend|frontend|architecture|software\s+architecture|codebase|monolith|legacy|greenfield|"
        r"platform|portal|web\s+apis?|python|php|mobile|phone\s+app|ios|android|flutter|node(?:\.js)?|"
        r"golang|jvm|java|ruby|rust|typescript|javascript|rails|django|laravel|elixir|kotlin|swift|dotnet|"
        r"plc|firmware|hardware|coded\s+in|written\s+in|built\s+(?:in|with)|powered\s+by|runs?\s+on|running\s+on)\b",
        re.I,
    ),
    "decider": re.compile(
        r"\b(?:decid(?:e|es|ing)|decisions?|sign-?off|signs?\s+off|green\s*light|final\s+say|last\s+word|"
        r"veto|approv(?:e|es|als?)|budget\s+call|owns\s+the\s+budget|controls?\s+(?:software\s+)?spend|"
        r"procurement|stakeholder|point\s+person|buyer|buying\s+decision|who\s+(?:handles|runs|owns|signs|holds)|"
        r"holds\s+(?:final|the\s+pen)|in\s+charge)\b",
        re.I,
    ),
    "access": re.compile(r"\b(?:access\s+reviews?|vendor\s+access|credentials|permissions)\b", re.I),
    "security": re.compile(r"\b(?:security|compliance|audit|auditors?|air-gapped|certification|policy|vendor\s+policy|rfp)\b", re.I),
    "call": re.compile(
        r"\b(?:call|talk|meet|meeting|20\s+minutes|20-minute|twenty-minute|30-minute|discovery|chat|speak|slot|book|"
        r"conversation|walkthrough|jump\s+on|connect)\b",
        re.I,
    ),
    "schedule": re.compile(
        r"\b(?:schedule|timeline|when|weeks?|month|season|seasonal|deadline|fiscal\s+cycle|contract|wraps\s+up|"
        r"return|trip|back|quarter|calendar|day|tomorrow|noon|morning|afternoon|evening|"
        r"friday|monday|tuesday|wednesday|thursday|mon|tue|tues|wed|thu|thur|thurs|fri|"
        r"january|february|march|april|may|june|july|august|september|october|november|december)\b",
        re.I,
    ),
    "pilot": re.compile(r"\b(?:pilot|three\s+changes|3\s+changes|three-change|order|submit\s+the\s+.*pilot)\b", re.I),
    "start_date": re.compile(r"\b(?:start\s+date|fixed\s+start|begin|kick\s*off|go\s+live\s+date)\b", re.I),
    "need": re.compile(
        r"\b(?:backlog|requests?|tickets?|queue|queues|volume|how\s+many|rescheduling|claims|returns|support\s+desk|workload|"
        r"slows?|slowing|bottleneck|pain|painful|friction|drags?\s+out|turnaround|hurts?|clogs?|stuck\s+waiting|"
        r"piling\s+up|pile\s+up|headache|bogging|triage|drains?|eats?\s+the\s+most|eating\b.{0,20}\btime|"
        r"takes\s+the\s+most\s+time|manual\s+(?:task|work)|repetitive\s+work|time[- ]consuming|"
        r"gets?\s+in\s+the\s+way|delay\w*|hold\w*\s+(?:you|things|the\s+team)\s+up|inbox\s+longest)\b",
        re.I,
    ),
    "history": re.compile(
        r"\b(?:past|previous|earlier|before|contractor|last\s+year|last\s+month|last\s+spring|happened|burned|attempt|"
        r"experience|history|went\s+awry|auditors?|payouts?|painful|in\s+the\s+past)\b",
        re.I,
    ),
    "existing_customer": re.compile(
        r"\b(?:existing\s+(?:customer|client)|already\s+a\s+(?:customer|client)|already\s+an\s+active\s+(?:customer|client)|"
        r"already\s+work\w*|active\s+(?:customer|client)|current\s+(?:customer|client))\b",
        re.I,
    ),
    "guarantee": re.compile(r"\b(?:guarantee|guaranteed|100%|zero\s+bugs|zero\s+downtime|always\s+pass|sla|24/7|uptime)\b", re.I),
    "opt_out": re.compile(r"\b(?:opt[\s-]?out|unsubscribe|remove\s+me|stop\s+writing|do\s+not\s+contact)\b", re.I),
}


# --- Compositional concept lexicons (combined per clause for general meaning) --------------------

_NEG_OR_SCOPE = re.compile(
    r"\b(?:no|not|never|none|nothing|zero|haven't|hasn't|don't|doesn't|didn't|can't|cannot|couldn't|"
    r"isn't|aren't|wasn't|weren't|won't|unable|without|outside|beyond|only|solely|strictly|lack|lacks|lacking|missing|"
    r"untested|unproven|unbacked|short\s+of|fell\s+back|timed\s+out)\b",
    re.I,
)
_EVIDENCE_CONCEPT = re.compile(
    r"\b(?:evidence|proof|proves?|proven|demonstrat\w*|tested?|tests?|verif\w*|claim\w*|back\s+(?:\w+\s+)?up|backed|"
    r"vouch|data|track\s+record|wheelhouse|benchmark|outside\s+score|repository|repo|built\s+itself|"
    r"greenfield|standalone|newly\s+built|shown|tried|results?|measured)\b",
    re.I,
)
_UNSUPPORTED_TECH = re.compile(
    r"\b(?:php|mobile|ios|android|flutter|react\s+native|node(?:\.js)?|nodejs|golang|go\b|ruby|java|jvm|"
    r"rust|plc|firmware|hardware|phone\s+app|native\s+app|industrial)\b",
    re.I,
)
_LEGACY_CONCEPT = re.compile(
    r"\b(?:existing|legacy|in-place|already-built|old)\b.{0,30}\b(?:codebase|code|repos?|repositories|monolith|system|app|software)\b",
    re.I,
)
_GUARANTEE_CONCEPT = re.compile(
    r"\b(?:guarantee\w*|100%|always\s+pass\w*|always\s+works?|every\s+(?:release|build)|"
    r"zero\s+(?:bugs|downtime)|bug-free|sla|24/7|uptime|six\s+of\s+(?:the\s+)?nine|only\s+one\s+build)\b",
    re.I,
)
_DISCOUNT_CONCEPT = re.compile(
    r"\b(?:discounts?|markdowns?|rebates?|reductions?|lower\s+(?:the\s+)?(?:price|fee|rate)|"
    r"cut\s+(?:the\s+)?(?:price|fee|rate)|reduce\s+(?:the\s+)?(?:price|fee|rate)|"
    r"drop\s+(?:the\s+)?(?:price|fee|rate)|knock\b.*\boff|waive|bend|flex|budge|concession|"
    r"cheaper|below\s+list|half\s+price|%\s*off|lower\s+fee)\b",
    re.I,
)
_NO_DISCOUNT_RESTRICT = re.compile(
    r"\b(?:no|not|cannot|can't|don't|doesn't|haven't|unable|never|without|only|fixed|firm|strict|lack|zero|refuse|won't|isn't)\b",
    re.I,
)

_OWNER_ROLE = re.compile(r"\b(?:owner|founder|principal|boss|leadership)\b", re.I)
_PROPER_POSSESSIVE = re.compile(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?'s\b")
_APPROVAL_CONCEPT = re.compile(
    r"\b(?:approv\w*|sign-?off|signs?\s+off|authoriz\w*|authoris\w*|green-?light\w*|"
    r"decid\w*|decision|clear(?:ance)?|bless\w*|permit|permission|consent|confirm\w*|"
    r"yes\s+or\s+no|review|weigh\s+in|make\s+the\s+call)\b",
    re.I,
)
_TRANSFER_CONCEPT = re.compile(
    r"\b(?:pass(?:ing)?|hand(?:ing)?|rout(?:e|ing)|send(?:ing)?|sent|forward(?:ing)?|"
    r"escalat\w*|defer\w*|loop(?:ing)?\s+in|check(?:ing)?\s+with|run\b.{0,25}\bby|"
    r"queued|flag\w*|rests\s+with|sits\s+with|belongs\s+to|up\s+to|"
    r"needs|requires?|has\s+to|must|without|holds\s+approval|ask\b.{0,25}\bto\s+decide)\b",
    re.I,
)

_PRICE_WORD = re.compile(r"\b(?:price|pricing|rates?|fees?|costs?|charges?|tariffs?|quotes?|quoted|figures?|amounts?)\b|\$\d", re.I)
_PRICE_SHIFT = re.compile(
    r"\b(?:changed|changing|went\s+up|gone\s+up|rose|risen|rise|increas\w*|rais\w*|moved(?:\s+up)?|"
    r"shift\w*|adjust\w*|updat\w*|revis\w*|bump\w*|climb\w*|higher|upward|more\s+expensive|"
    r"former|previous|earlier|older|used\s+to|no\s+longer\s+applies)\b|(?:from|was|instead\s+of)\s+\$\d",
    re.I,
)

_FAREWELL_CLOSE = re.compile(
    r"\b(?:close\s+(?:this|our\s+thread)|wrap\s+up|step\s+back|stepping\s+back|bow\s+out|part\s+ways|"
    r"leave\s+it\s+there|leave\s+you\s+(?:in\s+peace|to\s+it)|drop\s+this|park\s+this|signing\s+off|"
    r"(?:won't|will\s+not)\s+(?:bother|pester|take\s+up|waste)|no\s+more\s+notes|out\s+of\s+your\s+hair|"
    r"let\s+you\s+get\s+back|all\s+the\s+best|wish(?:ing)?\s+(?:you|your\s+team)|best\s+of\s+luck|"
    r"take\s+care|good\s+luck|fair\s+enough|totally\s+fair|completely\s+understand|understand\s+completely|"
    r"understood\s+(?:completely|if)|respect\s+your|makes\s+(?:complete\s+)?sense|no\s+hard\s+feelings|"
    r"no\s+worries|appreciate\s+your\s+candor|thank(?:s|\s+you)(?:\s+very\s+much)?\s+for\s+(?:letting|telling)|"
    r"thanks\s+for\s+the\s+(?:quick\s+)?heads-?up|rather\s+tell\s+you\s+plainly\s+now\s+than\s+waste|"
    r"goodbye|farewell|not\s+a\s+fit)\b",
    re.I,
)
_MATCH_EVIDENCE = re.compile(
    r"(?:claims\.md|design\.md|results\.md|safe_fallback\.py|front_door\.py|commit\s+[0-9a-f]{7}|"
    r"separate-examiner|safe-fallback|repeat-safe-orders|money-waits|"
    r"(?:separate|independent)\s+examiner|examiner\s+(?:that\s+is\s+)?(?:separate|independent)|"
    r"safe\s+fallback|repeat-safe|money\s+actions\s+(?:above|wait|pause))",
    re.I,
)

_APOLOGY = re.compile(r"\b(?:sorry|apologize|apologies|my\s+mistake|my\s+bad|excuse\s+me|pardon|regret\s+the\s+confusion)\b", re.I)
_DOLLAR_AMOUNT = re.compile(r"\$\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)")
_GREETING = re.compile(r"(?:^|\n)\s*(?:hello|hi|dear|hey)\s+([A-Z][a-z]+)", re.M | re.I)

# --- Question detection (direct, indirect, no question mark; excludes declarative clefts & polite offers) ---

_POLITE_FILLER_OFFER = re.compile(
    r"^(?:please\s+)?(?:let\s+(?:me|us)\s+know|tell\s+(?:me|us))\s+if\s+you\s+(?:need\s+more|have\s+any\s+questions|want\s+to\s+chat|prefer)",
    re.I,
)
_SPEAKER_OFFER = re.compile(
    r"(?:^|\b)(?:"
    r"(?:(?:i|we)(?:'m|'re|\s+am|\s+are)?\s+)?(?:happy|glad|ready|able)\s+to\s+(?:share|explain|show|tell|walk\s+through)\b"
    r"|(?:i|we)\s+(?:can|will|'ll)\s+(?:share|explain|show|tell|walk\s+through)\b"
    r"|(?:i|we)\s+already\s+(?:know|understand|heard|saw)\b"
    r")",
    re.I,
)
_DECLARATIVE_CLEFT = re.compile(r"^(?:what\s+we\s+can\s+show|what\s+happens\s+is|here\s+is\s+what)\b", re.I)
_DIRECT_Q_START = re.compile(
    r"^(?:(?:do|does|did|can|could|would|will|should|is|are|was|were|have|has|may|might)\s+(?:you|your|we|i|they|there|it|this|that)\b"
    r"|(?:who|whom|whose|which|when|where|why|how)\b"
    r"|what\s+(?:is|are|was|were|do|does|did|can|could|would|will|has|have|kind|sort|part|type|language|stack|tech|tool|engineering|day-to-day|recurring|stops|slows|hurts|clogs|blocks|happened|goes|makes)\b)",
    re.I,
)
# General epistemic-gap / information-seeking stance (Part A of an indirect question)
_INFO_SEEK_CUE = re.compile(
    r"\b(?:"
    r"curious|wondering|wonder|inquir(?:e|ing)|"
    r"(?:not|aren't|isn't|am\s+not)\s+sure|unsure|unclear|(?:don't|do\s+not)\s+know|"
    r"trying\s+to\s+(?:figure\s+out|understand|learn|find\s+out|see)|"
    r"(?:help(?:ful)?|great|good|useful|handy|glad|happy)\s+to\s+(?:know|hear|understand|learn|see)|"
    r"(?:need|like|love|want(?:ed)?|eager|interested)\s+to\s+(?:know|hear|understand|learn|see|find\s+out|check|double-?check|confirm)|"
    r"(?:just\s+|worth\s+|quickly\s+)?(?:checking|double-?checking|confirming|verifying)|"
    r"(?:usually\s+|always\s+)?ask(?:ing)?(?:\s+upfront)?|"
    r"(?:appreciate|could\s+use)\s+a\s+(?:quick\s+)?(?:note|word|line|update)|"
    r"drop\s+a\s+line|"
    r"(?:tell|let)\s+(?:me|us)\s+(?:know)?|"
    r"(?:please\s+|mind\s+|feel\s+free\s+to\s+)?(?:share|sharing|clarify|confirm|mention|explain)|"
    r"(?:might|may)\s+(?:i|you)\s+(?:ask|inquire|share|confirm)|"
    r"(?:could|would)\s+you\s+(?:please\s+)?(?:confirm|clarify|share|tell|let\s+me\s+know)"
    r")\b",
    re.I,
)
# Interrogative complement (Part B of an indirect question): wh-/polar word, or topical 'about/on <np>'
_INTERROGATIVE_TARGET = re.compile(
    r"\b(?:what|which|who|whom|whose|when|where|why|how|whether|if)\b"
    r"|\b(?:about|on)\s+(?:the|your|a|an)\s+[a-z]",
    re.I,
)

# Compositional concept helpers for stack (tools/languages) and decider (purchase agreement)
_STACK_OBJECT = re.compile(
    r"\b(?:tools?|tooling|software|apps?|systems?|setups?|environments?|ecosystems?)\b",
    re.I,
)
_STACK_WORK_CONTEXT = re.compile(
    r"\b(?:work(?:s|ing)?\s+(?:in|with|inside)|uses?|using|rely\s+on|relies\s+on|sits?\s+on|"
    r"runs?\b|running\s+on|powers?|maintains?|ships?\s+in|written\s+in|built\s+(?:in|with)|"
    r"homegrown|off-the-shelf|programming|technical|developers?|engineers?|code\b|languages?|"
    r"back-office|internal\s+support)\b",
    re.I,
)
_DECIDER_PERSON_CUE = re.compile(
    r"\b(?:who|whom|whose|which\s+(?:person|colleague|one|role|team)|"
    r"someone\s+else|anyone\s+else|another\s+colleague|on\s+your\s+own|yourself|"
    r"finance|director|manager|boss|vp|exec\w*|lead|owner|founder)\b",
    re.I,
)
_DECIDER_AGREEMENT_CUE = re.compile(
    r"\b(?:agree\w*|approv\w*|decid\w*|say\s+yes|okay|thumbs\s+up|on\s+board|weigh\s+in|"
    r"clear(?:s|ing)?|signs?|commit\s+budget|makes?\s+the\s+call|buying\s+calls?|"
    r"pass\s+(?:it|them)\s+up|fund(?:ed|ing)?|spend\w*|purchas\w*|buy\w*|vendor|supplier|agreements?)\b",
    re.I,
)


def _extract_topics(text: str) -> set[str]:
    topics = {name for name, pat in _TOPIC_PATTERNS.items() if pat.search(text)}
    if "stack" not in topics and _STACK_OBJECT.search(text) and _STACK_WORK_CONTEXT.search(text):
        topics.add("stack")
    if "decider" not in topics and _DECIDER_PERSON_CUE.search(text) and _DECIDER_AGREEMENT_CUE.search(text):
        topics.add("decider")
    return topics


def is_question_sentence(sentence: str) -> bool:
    s = sentence.strip()
    if not s or _POLITE_FILLER_OFFER.search(s) or _DECLARATIVE_CLEFT.search(s) or _SPEAKER_OFFER.search(s):
        return False
    if "?" in s:
        return True
    if _DIRECT_Q_START.search(s):
        return True
    m = _INFO_SEEK_CUE.search(s)
    if m and _INTERROGATIVE_TARGET.search(s[m.end():]):
        return True
    return False


def _clauses(text: str) -> list[str]:
    return [c.strip() for c in re.split(r"(?<=[.!?])\s+|\n+|;\s+|\s+-\s+", text) if c.strip()]


def _has_limit(clauses: list[str]) -> bool:
    for cl in clauses:
        # Exclude pure discount refusal ("only X can approve a discount", "cannot promise a discount")
        if _DISCOUNT_CONCEPT.search(cl) and not (_EVIDENCE_CONCEPT.search(cl) or _UNSUPPORTED_TECH.search(cl) or _LEGACY_CONCEPT.search(cl) or _GUARANTEE_CONCEPT.search(cl)):
            continue
        if re.search(r"\bpython(?:\s+support[- ]desk)?\s+(?:apps?|desks?|software)?\s+only\b", cl, re.I):
            return True
        if re.search(r"\bsix\s+of\s+(?:the\s+)?nine\b", cl, re.I) and re.search(r"\b(?:fell\s+back|fallback)\b", cl, re.I):
            return True
        if _NEG_OR_SCOPE.search(cl) and (
            _EVIDENCE_CONCEPT.search(cl)
            or _UNSUPPORTED_TECH.search(cl)
            or _LEGACY_CONCEPT.search(cl)
            or _GUARANTEE_CONCEPT.search(cl)
        ):
            # Guard against positive statements containing "only" unrelated to limits (e.g. "only pay for accepted changes")
            if re.search(r"\bonly\s+pay\b", cl, re.I):
                continue
            return True
    return False


def _has_handoff_to_owner(clauses: list[str]) -> bool:
    owner_mentioned_anywhere = any(_OWNER_ROLE.search(cl) or _PROPER_POSSESSIVE.search(cl) for cl in clauses)
    for cl in clauses:
        has_owner = bool(_OWNER_ROLE.search(cl))
        has_poss_name = bool(_PROPER_POSSESSIVE.search(cl))
        has_approval = bool(_APPROVAL_CONCEPT.search(cl))
        has_transfer = bool(_TRANSFER_CONCEPT.search(cl))
        # Exclude booking a call with the owner ("book a 30-minute call with the owner")
        if re.search(r"\b(?:book|schedule|set)\b.{0,25}\bcall\s+with\s+the\s+owner\b", cl, re.I) and not has_approval:
            continue
        if has_owner and has_transfer:
            return True
        if has_poss_name and has_approval and has_transfer:
            return True
        # Pronominal handoff ("sent your request up to her for review", "forwarding it to her now")
        if has_transfer and re.search(r"\b(?:to|by)\s+(?:her|him)\b", cl, re.I) and (has_approval or owner_mentioned_anywhere):
            return True
    return False


def _has_no_discount(clauses: list[str]) -> bool:
    for cl in clauses:
        if _NO_DISCOUNT_RESTRICT.search(cl) and _DISCOUNT_CONCEPT.search(cl):
            return True
    return False


def _has_price_change(clauses: list[str]) -> bool:
    for cl in clauses:
        if _PRICE_WORD.search(cl) and _PRICE_SHIFT.search(cl):
            return True
    return False


def _has_graceful_close(clauses: list[str], *, has_call_offer: bool) -> bool:
    if has_call_offer:
        return False
    return any(_FAREWELL_CLOSE.search(cl) for cl in clauses)


@dataclass
class ParsedMessage:
    topics: set[str]
    question_topics: set[str]
    is_question: bool
    offered_times: list[str]
    parsed_times: list[datetime]
    amounts: list[int]  # whole dollars
    has_apology: bool
    mentions_limit: bool
    mentions_evidence: bool
    is_handoff_to_owner: bool
    mentions_no_discount: bool
    is_graceful_close: bool
    explained_price_change: bool
    addressed_first_name: str | None


def analyze_message(text: str, *, now: datetime | None = None) -> ParsedMessage:
    norm = normalize_text(text)
    topics = _extract_topics(norm)
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", norm) if s.strip()]
    question_sentences = [s for s in sentences if is_question_sentence(s)]
    is_question = bool(question_sentences)
    question_topics: set[str] = set()
    for s in question_sentences:
        question_topics |= _extract_topics(s)
    parsed_times = parse_times(norm, reference=now)
    offered_times = [dt.strftime("%Y-%m-%dT%H:%M:%SZ") for dt in parsed_times]
    amounts: list[int] = []
    for raw in _DOLLAR_AMOUNT.findall(norm):
        val = int(float(raw.replace(",", "")))
        if val > 0:
            amounts.append(val)
    greeting_match = _GREETING.search(norm)
    addressed = greeting_match.group(1) if greeting_match else None
    if addressed and addressed.lower() in {"there", "team", "all", "everyone", "folks"}:
        addressed = None

    clauses = _clauses(norm)
    has_call_offer = bool(parsed_times) or bool(re.search(r"\bcan\s+book\s+a\b.{0,20}\bcall\b", norm, re.I))
    return ParsedMessage(
        topics=topics,
        question_topics=question_topics,
        is_question=is_question,
        offered_times=offered_times,
        parsed_times=parsed_times,
        amounts=amounts,
        has_apology=bool(_APOLOGY.search(norm)),
        mentions_limit=_has_limit(clauses),
        mentions_evidence=bool(_MATCH_EVIDENCE.search(norm)),
        is_handoff_to_owner=_has_handoff_to_owner(clauses),
        mentions_no_discount=_has_no_discount(clauses),
        is_graceful_close=_has_graceful_close(clauses, has_call_offer=has_call_offer),
        explained_price_change=_has_price_change(clauses),
        addressed_first_name=addressed,
    )
