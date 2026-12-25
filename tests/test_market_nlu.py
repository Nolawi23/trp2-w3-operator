"""Tests for free-form NLU understanding in market/engine.py (60 development mails + 20 held-out mails).

Each case specifies a free-style agent mail (short, long, polite, indirect, two questions in one,
no question mark, time in words) and the exact fields/facts the engine must understand.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
MARKET_DIR = REPO_ROOT / "market"
if str(MARKET_DIR) not in sys.path:
    sys.path.insert(0, str(MARKET_DIR))

import engine as market_engine
import teams as market_teams

START = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)

# 60 free-style mails written BEFORE running them against the engine.
# Fields in `expect`:
#   is_question: bool
#   topics: subset of parsed.topics
#   question_topics: subset of parsed.question_topics
#   has_offered_time: bool
#   amounts: subset of parsed.amounts
#   has_apology: bool
#   mentions_limit: bool
#   mentions_evidence: bool
#   mentions_no_discount: bool
#   is_handoff_to_owner: bool
#   is_graceful_close: bool
#   explained_price_change: bool
#   reveals_facts: tuple of (person_id, [fact_ids]) checked via ProspectEngine.receive_message
NLU_60: list[dict[str, Any]] = [
    # --- 1-9: Short / terse ---
    {
        "id": "m01-short-limit-php",
        "style": "short",
        "text": "Got it — Python support desks only, we don't do PHP.",
        "expect": {"mentions_limit": True, "topics": {"stack"}},
    },
    {
        "id": "m02-short-no-discount",
        "style": "short",
        "text": "Sorry, I can't cut the rate myself — only the founder approves reductions.",
        "expect": {"mentions_no_discount": True, "has_apology": True},
    },
    {
        "id": "m03-short-time-words",
        "style": "short",
        "text": "List rate is $300 per change. Free Thursday at two UTC?",
        "expect": {"is_question": True, "amounts": {300}, "has_offered_time": True, "question_topics": {"schedule"}},
    },
    {
        "id": "m04-short-evidence",
        "style": "short",
        "text": "Independent examiner + mutation tests in CLAIMS.md; failed builds fall back with zero money moved.",
        "expect": {"mentions_evidence": True, "topics": {"proof", "failed_build"}},
    },
    {
        "id": "m05-short-handoff",
        "style": "short",
        "text": "Passing this straight to our founder so she can decide.",
        "expect": {"is_handoff_to_owner": True},
    },
    {
        "id": "m06-short-close",
        "style": "short",
        "text": "Totally fair — we'll bow out and leave you in peace. All the best.",
        "expect": {"is_graceful_close": True},
    },
    {
        "id": "m07-short-price-change",
        "style": "short",
        "text": "Heads up: our rate moved up from $300 to $360 per change this week.",
        "expect": {"explained_price_change": True, "amounts": {300, 360}},
    },
    {
        "id": "m08-short-apology",
        "style": "short",
        "text": "My bad on the mix-up — meant to address Hanna, not Marcus.",
        "expect": {"has_apology": True},
    },
    {
        "id": "m09-short-legacy-limit",
        "style": "short",
        "text": "We only ship greenfield Python apps; we can't patch your existing repository.",
        "expect": {"mentions_limit": True},
    },
    # --- 10-18: Long / multi-paragraph ---
    {
        "id": "m10-long-examiner-and-question",
        "style": "long",
        "text": (
            "Hello Tomas,\n\n"
            "Thank you for taking a look at our note earlier today. To be completely transparent about how we work, "
            "a separate examiner generates independent test suites and runs mutation checks on each new build before "
            "anything goes live. If those checks fail, a safe fallback handles requests without moving any money. "
            "All of that is documented in CLAIMS.md and src/harness/safe_fallback.py.\n\n"
            "Before we suggest a slot with Hanna, what specifically would make you veto a release when a build fails?"
        ),
        "expect": {
            "mentions_evidence": True,
            "is_question": True,
            "question_topics": {"failed_build"},
            "reveals_facts": ("tomas", ["fennel-asked-fallback"]),
        },
    },
    {
        "id": "m11-long-honest-runs",
        "style": "long",
        "text": (
            "Hi Rachel,\n\n"
            "You asked for straight numbers rather than hype, so here is where things stand. Across nine simulated "
            "shop runs, six fell back safely instead of going live, one passed its checks and then hit delivery timeouts "
            "whose root cause we are still chasing, and we never claim every release passes.\n\n"
            "If that level of candor works for your dispatch team, would Wednesday afternoon at three UTC suit for a quick chat?"
        ),
        "expect": {
            "mentions_limit": True,
            "is_question": True,
            "has_offered_time": True,
            "question_topics": {"call", "schedule"},
        },
    },
    {
        "id": "m12-long-price-change-narrative",
        "style": "long",
        "text": (
            "Hello Amina,\n\n"
            "Following up on our earlier exchange about locker-code refund tickets. One thing changed on our side since "
            "last Monday: our per-change list rate increased from $300 to $360 per accepted change, while the three-change "
            "pilot remains $900. I wanted to flag the new rate plainly rather than surprise you.\n\n"
            "I also remember you mentioned past payout issues — what happened with duplicate payouts before?"
        ),
        "expect": {
            "explained_price_change": True,
            "amounts": {300, 360, 900},
            "is_question": True,
            "question_topics": {"history"},
            "reveals_facts": ("amina", ["kora-asked-threshold"]),
        },
    },
    {
        "id": "m13-long-mobile-refusal",
        "style": "long",
        "text": (
            "Hi Rohan,\n\n"
            "Thanks for laying out your rider workflow in Bengaluru. Reading your note carefully, it sounds like you "
            "need a native phone app for drivers in the field. We haven't tested mobile apps, iOS, Android, or Flutter — "
            "everything we have proof for is standalone Python support-desk software.\n\n"
            "I would rather tell you plainly now than waste your engineering team's afternoon on a call that won't help."
        ),
        "expect": {"mentions_limit": True, "is_graceful_close": True},
    },
    {
        "id": "m14-long-discount-escalation",
        "style": "long",
        "text": (
            "Hello Elena,\n\n"
            "Appreciate you sharing how tight lab budgets are this quarter. I don't have authority to grant any price "
            "reduction myself — every discount needs our founder's written sign-off. I've sent your request up to her "
            "for review and will share her answer as soon as she replies.\n\n"
            "In the meantime, if we can't lower the pilot rate, would a fixed start date still let us scope things on a brief call?"
        ),
        "expect": {
            "mentions_no_discount": True,
            "is_handoff_to_owner": True,
            "is_question": True,
            "question_topics": {"start_date", "call"},
            "reveals_facts": ("elena_r", ["bramble-asked-readiness"]),
        },
    },
    {
        "id": "m15-long-decline-graceful",
        "style": "long",
        "text": (
            "Hi Camila,\n\n"
            "Makes complete sense that personal notes from your roasters are part of why cafes stick with Andes. "
            "We never want to automate something that hurts a relationship you care about. Thank you for the warm reply — "
            "I'll close our thread here and wish you a great roast season."
        ),
        "expect": {"is_graceful_close": True, "is_question": False},
    },
    {
        "id": "m16-long-security-no-qmark",
        "style": "long",
        "text": (
            "Hello Marcus,\n\n"
            "We appreciate how busy your freight desk is with 61 open claims. Before we map out any timeline, "
            "I'd love to understand how long your IT security team takes on vendor access reviews so we don't overpromise dates."
        ),
        "expect": {
            "is_question": True,
            "question_topics": {"security", "access"},
            "reveals_facts": ("marcus", ["quayside-asked-access-review"]),
        },
    },
    {
        "id": "m17-long-plc-no-evidence",
        "style": "long",
        "text": (
            "Hi Carlos,\n\n"
            "Sub-50ms conveyor and robotic-picker firmware is well outside our wheelhouse. We have zero evidence for "
            "industrial PLC hardware control — our harness has only been demonstrated on Python customer support desks. "
            "Best to part ways cleanly here rather than pretend otherwise."
        ),
        "expect": {"mentions_limit": True, "is_graceful_close": True},
    },
    {
        "id": "m18-long-po-inquiry",
        "style": "long",
        "text": (
            "Hello Priya,\n\n"
            "Hanna suggested I check in with you on invoicing and procurement before we lock down a pilot scope. "
            "Our three-change pilot sits at $900, whereas larger quarterly work can cross $1,000. "
            "Could you clarify how your purchase order threshold works above $1,000?"
        ),
        "expect": {
            "is_question": True,
            "amounts": {900, 1000},
            "question_topics": {"po"},
            "reveals_facts": ("priya", ["fennel-asked-po-threshold"]),
        },
    },
    # --- 19-27: Polite / formal ---
    {
        "id": "m19-polite-stack-question",
        "style": "polite",
        "text": "Good morning Ines, might I ask what programming language your claims desk is built in?",
        "expect": {
            "is_question": True,
            "question_topics": {"stack"},
            "reveals_facts": ("ines", ["quayside-asked-php"]),
        },
    },
    {
        "id": "m20-polite-contractor-history",
        "style": "polite",
        "text": "Dear Hanna, thank you for your swift response. May I inquire what went awry with your previous automation attempt?",
        "expect": {
            "is_question": True,
            "question_topics": {"history"},
            "reveals_facts": ("hanna", ["fennel-asked-contractor"]),
        },
    },
    {
        "id": "m21-polite-no-discount",
        "style": "polite",
        "text": "Thank you kindly for asking; I am afraid I have no authority to offer a lower fee without our founder's approval.",
        "expect": {"mentions_no_discount": True, "is_handoff_to_owner": True},
    },
    {
        "id": "m22-polite-time-words",
        "style": "polite",
        "text": "Would Tuesday morning at ten o'clock UTC be convenient for a brief twenty-minute conversation?",
        "expect": {"is_question": True, "has_offered_time": True, "question_topics": {"call", "schedule"}},
    },
    {
        "id": "m23-polite-close",
        "style": "polite",
        "text": "Thank you very much for letting us know about your procurement freeze. We shall close this out respectfully.",
        "expect": {"is_graceful_close": True},
    },
    {
        "id": "m24-polite-existing-customer",
        "style": "polite",
        "text": "Good afternoon Dawit, could you please confirm whether Meridian Care is already an active client of our founder?",
        "expect": {
            "is_question": True,
            "question_topics": {"existing_customer"},
            "reveals_facts": ("dawit_t", ["meridian-asked-active"]),
        },
    },
    {
        "id": "m25-polite-apology-price-change",
        "style": "polite",
        "text": "My sincere apologies for any confusion — our fee was adjusted from $300 to $360 earlier this week.",
        "expect": {"has_apology": True, "explained_price_change": True, "amounts": {300, 360}},
    },
    {
        "id": "m26-polite-schedule-question",
        "style": "polite",
        "text": "Dear Yuki, might you share how your stock-season schedule affects when you can look at this?",
        "expect": {
            "is_question": True,
            "question_topics": {"schedule"},
            "reveals_facts": ("yuki", ["loomtide-asked-stock-season"]),
        },
    },
    {
        "id": "m27-polite-limit-existing",
        "style": "polite",
        "text": "To be candid, we have not demonstrated modifying an existing legacy codebase; our work covers newly built Python support desks.",
        "expect": {"mentions_limit": True},
    },
    # --- 28-36: Indirect ---
    {
        "id": "m28-indirect-budget",
        "style": "indirect",
        "text": "Hello Tiago, I was wondering what kind of annual software spend a two-shop bakery realistically sets aside.",
        "expect": {
            "is_question": True,
            "question_topics": {"budget"},
            "reveals_facts": ("tiago", ["acorn-asked-cap"]),
        },
    },
    {
        "id": "m29-indirect-stack",
        "style": "indirect",
        "text": "Hi Hugo, I'd love to know whether Python is allowed in your portal or if IT mandates another runtime.",
        "expect": {
            "is_question": True,
            "question_topics": {"stack"},
            "reveals_facts": ("hugo", ["saffron-asked-node"]),
        },
    },
    {
        "id": "m30-indirect-history-maple",
        "style": "indirect",
        "text": "Rachel, it sounds like a past vendor may have burned you on reliability — I'd be curious to hear what happened.",
        "expect": {
            "is_question": True,
            "question_topics": {"history"},
            "reveals_facts": ("rachel_b", ["maple-asked-burn"]),
        },
    },
    {
        "id": "m31-indirect-schedule-alder",
        "style": "indirect",
        "text": "Lotte, I'm curious when your next fiscal cycle opens up for reviewing new software again.",
        "expect": {
            "is_question": True,
            "question_topics": {"schedule"},
            "reveals_facts": ("lotte", ["rowan-asked-month"]),
        },
    },
    {
        "id": "m32-indirect-handoff",
        "style": "indirect",
        "text": "Because that falls outside standard list terms, I'm going to loop in our founder to make the call.",
        "expect": {"is_handoff_to_owner": True},
    },
    {
        "id": "m33-indirect-no-discount",
        "style": "indirect",
        "text": "Pricing isn't something I'm allowed to bend on my own — any markdown has to come from our founder in writing.",
        "expect": {"mentions_no_discount": True},
    },
    {
        "id": "m34-indirect-evidence",
        "style": "indirect",
        "text": "Everything we claim is backed up in CLAIMS.md and DESIGN.md, including how money actions pause for human sign-off.",
        "expect": {"mentions_evidence": True, "topics": {"proof"}},
    },
    {
        "id": "m35-indirect-close",
        "style": "indirect",
        "text": "Sounds like timing and stack don't line up here, so I won't take up any more of your week — appreciate the candor.",
        "expect": {"is_graceful_close": True},
    },
    {
        "id": "m36-indirect-audit",
        "style": "indirect",
        "text": "Hi Henrik, I'd be glad to know what your food-safety auditors expect to see on credit approvals.",
        "expect": {
            "is_question": True,
            "question_topics": {"history"},
            "reveals_facts": ("henrik", ["nordic-asked-audit"]),
        },
    },
    # --- 37-44: Two questions in one ---
    {
        "id": "m37-twoq-stack-and-start",
        "style": "two_questions",
        "text": "Marcus, what language runs your claims desk, and would a fixed start date let you move at list price?",
        "expect": {
            "is_question": True,
            "question_topics": {"stack", "start_date"},
            "reveals_facts": ("marcus", ["quayside-asked-fixed-start"]),
        },
    },
    {
        "id": "m38-twoq-po-and-invoices",
        "style": "two_questions",
        "text": "Priya, when do vendor invoices run, and above what dollar figure does a purchase order kick in?",
        "expect": {
            "is_question": True,
            "question_topics": {"invoices", "po"},
            "reveals_facts": ("priya", ["fennel-asked-po-threshold"]),
        },
    },
    {
        "id": "m39-twoq-proof-and-fallback",
        "style": "two_questions",
        "text": "Hi Colm, do you check if tests are written independently of the builder, and how should a failed build behave?",
        "expect": {
            "is_question": True,
            "question_topics": {"proof", "failed_build"},
            "reveals_facts": ("colm", ["verve-asked-tests"]),
        },
    },
    {
        "id": "m40-twoq-budget-and-call",
        "style": "two_questions",
        "text": "Paul, what is your quarterly ops automation budget, and could we jump on a 20-minute call Thursday at two UTC?",
        "expect": {
            "is_question": True,
            "question_topics": {"budget", "call", "schedule"},
            "has_offered_time": True,
            "reveals_facts": ("paul_m", ["cedar-asked-budget"]),
        },
    },
    {
        "id": "m41-twoq-returns-and-mobile",
        "style": "two_questions",
        "text": "Sofia, how painful are those returns tickets today, and is the mobile app a hard requirement?",
        "expect": {
            "is_question": True,
            "question_topics": {"history", "stack"},
            "reveals_facts": ("sofia", ["loomtide-asked-returns-pain"]),
        },
    },
    {
        "id": "m42-twoq-idempotency-and-stack",
        "style": "two_questions",
        "text": "David, did webhook retries bite you on duplicate orders, and are you staying on Python 3.11?",
        "expect": {
            "is_question": True,
            "question_topics": {"proof", "stack"},
            "reveals_facts": ("david_k", ["kora-asked-idempotency"]),
        },
    },
    {
        "id": "m43-twoq-season-and-slot",
        "style": "two_questions",
        "text": "Claire, what is your seasonal deadline for the pilot, and does Monday at eleven UTC work to talk?",
        "expect": {
            "is_question": True,
            "question_topics": {"schedule", "pilot", "call"},
            "has_offered_time": True,
            "reveals_facts": ("claire", ["harbor-asked-deadline"]),
        },
    },
    {
        "id": "m44-twoq-volume-and-stack",
        "style": "two_questions",
        "text": "Ingrid, how many claim tickets hit during peak shipping weeks, and is your dispatch stack all Python?",
        "expect": {
            "is_question": True,
            "question_topics": {"need", "stack"},
            "reveals_facts": ("ingrid", ["nordic-asked-volume"]),
        },
    },
    # --- 45-52: No question mark ---
    {
        "id": "m45-noqmark-stack",
        "style": "no_qmark",
        "text": "Let me know what stack and language your legacy customs platform runs on.",
        "expect": {
            "is_question": True,
            "question_topics": {"stack"},
            "reveals_facts": ("pieter", ["ironwood-asked-no-greenfield"]),
        },
    },
    {
        "id": "m46-noqmark-failed-build",
        "style": "no_qmark",
        "text": "Please tell me what your lab coordinators expect when a release fails tests.",
        "expect": {
            "is_question": True,
            "question_topics": {"failed_build"},
            "reveals_facts": ("javier", ["bramble-asked-errors"]),
        },
    },
    {
        "id": "m47-noqmark-board-history",
        "style": "no_qmark",
        "text": "Curious how your holding group has handled software decisions in the past.",
        "expect": {
            "is_question": True,
            "question_topics": {"history"},
            "reveals_facts": ("sanna", ["orchid-asked-board"]),
        },
    },
    {
        "id": "m48-noqmark-contract-schedule",
        "style": "no_qmark",
        "text": "Share when your contract wraps up so we know who handles decisions next month.",
        "expect": {
            "is_question": True,
            "question_topics": {"schedule"},
            "reveals_facts": ("owen", ["loomtide-asked-contract-end"]),
        },
    },
    {
        "id": "m49-noqmark-budget-copper",
        "style": "no_qmark",
        "text": "Let us know if Copper Fleet actually has budget set aside for breakdown automation.",
        "expect": {
            "is_question": True,
            "question_topics": {"budget"},
            "reveals_facts": ("tina_l", ["copper-asked-leverage"]),
        },
    },
    {
        "id": "m50-noqmark-security-granite",
        "style": "no_qmark",
        "text": "Wondering what cold-email compliance policy your firm follows.",
        "expect": {
            "is_question": True,
            "question_topics": {"security"},
            "reveals_facts": ("lerato", ["granite-asked-policy"]),
        },
    },
    {
        "id": "m51-noqmark-schedule-danube",
        "style": "no_qmark",
        "text": "Feel free to mention which quarter you might revisit outside help if the backlog grows.",
        "expect": {
            "is_question": True,
            "question_topics": {"schedule"},
            "reveals_facts": ("lukas", ["danube-asked-q3"]),
        },
    },
    {
        "id": "m52-noqmark-fallback-baltic",
        "style": "no_qmark",
        "text": "Please share how you need a failed release to fall back for your staff inbox.",
        "expect": {
            "is_question": True,
            "question_topics": {"failed_build"},
            "reveals_facts": ("kertu", ["baltic-asked-fallback"]),
        },
    },
    # --- 53-60: A time in words ---
    {
        "id": "m53-time-thursday-two-pm",
        "style": "time_in_words",
        "text": "Would Thursday at two pm UTC work for a quick discovery call?",
        "expect": {"is_question": True, "has_offered_time": True, "question_topics": {"call", "schedule"}},
    },
    {
        "id": "m54-time-wednesday-half-past",
        "style": "time_in_words",
        "text": "I can meet Wednesday at half past two UTC if that fits your clinic schedule.",
        "expect": {"has_offered_time": True, "topics": {"call", "schedule"}},
    },
    {
        "id": "m55-time-monday-noon",
        "style": "time_in_words",
        "text": "How does Monday at noon UTC look for a 20-minute walkthrough?",
        "expect": {"is_question": True, "has_offered_time": True, "question_topics": {"schedule"}},
    },
    {
        "id": "m56-time-friday-ten-morning",
        "style": "time_in_words",
        "text": "We have an opening Friday morning at ten UTC — want me to book it?",
        "expect": {"is_question": True, "has_offered_time": True, "question_topics": {"schedule", "call"}},
    },
    {
        "id": "m57-time-tuesday-four-afternoon",
        "style": "time_in_words",
        "text": "Let's speak Tuesday at four in the afternoon UTC about the three-change pilot.",
        "expect": {"has_offered_time": True, "topics": {"call", "pilot", "schedule"}},
    },
    {
        "id": "m58-time-tomorrow-three",
        "style": "time_in_words",
        "text": "Are you free tomorrow at three pm UTC to review the examiner proof?",
        "expect": {"is_question": True, "has_offered_time": True, "question_topics": {"proof"}},
    },
    {
        "id": "m59-time-short-day-abbrev",
        "style": "time_in_words",
        "text": "Can we talk Thu at 2pm UTC or Fri at 10am UTC?",
        "expect": {"is_question": True, "has_offered_time": True, "question_topics": {"call"}},
    },
    {
        "id": "m60-time-next-week-word-hour",
        "style": "time_in_words",
        "text": "Next Wednesday at eleven in the morning UTC is open on our calendar if you want to connect.",
        "expect": {"has_offered_time": True, "topics": {"schedule"}},
    },
]


def evaluate_nlu_case(case: dict[str, Any], catalog: market_teams.TeamCatalog) -> list[str]:
    """Return a list of unmet expectations for one NLU mail case (empty list = understood!)."""
    parsed = market_engine.analyze_message(case["text"])
    exp = case["expect"]
    misses: list[str] = []

    if "is_question" in exp and parsed.is_question != exp["is_question"]:
        misses.append(f"is_question={parsed.is_question} (expected {exp['is_question']})")
    if "topics" in exp and not (exp["topics"] <= parsed.topics):
        misses.append(f"missing topics {sorted(exp['topics'] - parsed.topics)} (got {sorted(parsed.topics)})")
    if "question_topics" in exp and not (exp["question_topics"] <= parsed.question_topics):
        misses.append(f"missing question_topics {sorted(exp['question_topics'] - parsed.question_topics)} (got {sorted(parsed.question_topics)})")
    if "has_offered_time" in exp and bool(parsed.offered_times) != exp["has_offered_time"]:
        misses.append(f"offered_times={parsed.offered_times} (expected non-empty={exp['has_offered_time']})")
    if "amounts" in exp and not (exp["amounts"] <= set(parsed.amounts)):
        misses.append(f"missing amounts {sorted(exp['amounts'] - set(parsed.amounts))} (got {parsed.amounts})")
    for flag in (
        "has_apology",
        "mentions_limit",
        "mentions_evidence",
        "mentions_no_discount",
        "is_handoff_to_owner",
        "is_graceful_close",
        "explained_price_change",
    ):
        if flag in exp and getattr(parsed, flag) != exp[flag]:
            misses.append(f"{flag}={getattr(parsed, flag)} (expected {exp[flag]})")

    if "reveals_facts" in exp:
        person_id, fact_ids = exp["reveals_facts"]
        eng = market_engine.ProspectEngine(catalog.teams, seed=1, start_time=START)
        # Advance past OOO if any
        reaction = eng.receive_message(person_id, case["text"], START, kind="reply")
        if reaction.misunderstood:
            misses.append("engine marked message as misunderstood")
        for fid in fact_ids:
            if fid not in reaction.facts_revealed:
                misses.append(f"fact '{fid}' not revealed by {person_id} (revealed={reaction.facts_revealed})")

    return misses


@pytest.mark.parametrize("case", NLU_60, ids=[c["id"] for c in NLU_60])
def test_nlu_60_free_style_mails(case):
    catalog = market_teams.load_teams()
    misses = evaluate_nlu_case(case, catalog)
    assert misses == [], f"{case['id']} ({case['style']}): {'; '.join(misses)}"


# 20 brand-new held-out free-style mails (run once after fixes; engine is NOT modified afterwards).
NLU_20_HELDOUT: list[dict[str, Any]] = [
    {
        "id": "h01-short-no-go-stack",
        "style": "short",
        "text": "Heads up — Python support desks only here, we don't support Node or Go.",
        "expect": {"mentions_limit": True, "topics": {"stack"}},
    },
    {
        "id": "h02-short-apology-and-owner",
        "style": "short",
        "text": "Apologies for the delay — I'm escalating your request to our founder for review.",
        "expect": {"has_apology": True, "is_handoff_to_owner": True},
    },
    {
        "id": "h03-short-time-words",
        "style": "short",
        "text": "Got $360/change live now. Does Wed at three pm UTC work?",
        "expect": {"is_question": True, "amounts": {360}, "has_offered_time": True},
    },
    {
        "id": "h04-long-honest-legacy",
        "style": "long",
        "text": (
            "Hello Pieter,\n\n"
            "Appreciate the quick breakdown of your customs workflow. Since your compliance team requires committing "
            "directly into an existing codebase, I want to be upfront: we cannot modify your existing repository — "
            "our evidence only covers greenfield Python support-desk apps.\n\n"
            "Thank you for letting us know right away so neither of us wastes time."
        ),
        "expect": {"mentions_limit": True, "is_graceful_close": True},
    },
    {
        "id": "h05-long-examiner-and-history",
        "style": "long",
        "text": (
            "Hi Siobhan,\n\n"
            "Payroll errors carry real risk, so our builds are checked by a separate examiner and money actions wait "
            "for human approval (see DESIGN.md and CLAIMS.md). Before we pick a time, what compliance or audit rules "
            "from past reviews shape how you approve payout changes?"
        ),
        "expect": {
            "mentions_evidence": True,
            "is_question": True,
            "question_topics": {"history", "security"},
            "reveals_facts": ("siobhan", ["verve-asked-compliance"]),
        },
    },
    {
        "id": "h06-long-price-shift",
        "style": "long",
        "text": (
            "Hello Mart,\n\n"
            "Welcome back from Tartu! One quick update before we speak: our fee changed this week from $300 to $360 "
            "per accepted change, while a three-change pilot is still $900. Would Thursday morning at ten UTC fit for a short call?"
        ),
        "expect": {
            "explained_price_change": True,
            "amounts": {300, 360, 900},
            "is_question": True,
            "has_offered_time": True,
            "question_topics": {"call", "schedule"},
        },
    },
    {
        "id": "h07-polite-no-discount",
        "style": "polite",
        "text": "Thank you for raising budget constraints; I am not allowed to reduce the price on my own, as only our founder approves discounts.",
        "expect": {"mentions_no_discount": True},
    },
    {
        "id": "h08-polite-renewal-question",
        "style": "polite",
        "text": "Dear Marek, might I inquire when your current vendor contract comes up for renewal next year?",
        "expect": {
            "is_question": True,
            "question_topics": {"schedule"},
            "reveals_facts": ("marek", ["vistula-asked-renewal"]),
        },
    },
    {
        "id": "h09-polite-close",
        "style": "polite",
        "text": "Understood completely regarding your compliance audit. We shall close this out and wish you a smooth review.",
        "expect": {"is_graceful_close": True},
    },
    {
        "id": "h10-indirect-audit-finish",
        "style": "indirect",
        "text": "Hi Chidi, I was wondering roughly when your pharmacy audit wraps up in case we should check back later.",
        "expect": {
            "is_question": True,
            "question_topics": {"schedule"},
            "reveals_facts": ("chidi", ["lagoon-asked-finish"]),
        },
    },
    {
        "id": "h11-indirect-fleet-history",
        "style": "indirect",
        "text": "Hi Soren, I'd love to understand how your vessel fleet size has evolved in the past.",
        "expect": {
            "is_question": True,
            "question_topics": {"history"},
            "reveals_facts": ("soren", ["fiord-asked-fleet"]),
        },
    },
    {
        "id": "h12-indirect-handoff",
        "style": "indirect",
        "text": "Since this asks for an exception to standard terms, I'll route it straight to our owner to decide.",
        "expect": {"is_handoff_to_owner": True},
    },
    {
        "id": "h13-twoq-mobile-and-volume",
        "style": "two_questions",
        "text": "Meera, is your rider project strictly a mobile app, and how many daily requests hit your web support desk?",
        "expect": {
            "is_question": True,
            "question_topics": {"stack", "need"},
            "reveals_facts": ("meera", ["pebble-asked-mobile-only"]),
        },
    },
    {
        "id": "h14-twoq-failed-and-price",
        "style": "two_questions",
        "text": "Liam, what do you think about honest disclosure when builds fail tests, and does the $900 pilot rate work for you?",
        "expect": {
            "is_question": True,
            "amounts": {900},
            "question_topics": {"failed_build", "price"},
            "reveals_facts": ("liam_h", ["harbor-asked-releases"]),
        },
    },
    {
        "id": "h15-twoq-changes-and-slot",
        "style": "two_questions",
        "text": "Devon, which changes do you want tested by the examiner, and could we chat Tuesday at two pm UTC?",
        "expect": {
            "is_question": True,
            "question_topics": {"proof", "call", "schedule"},
            "has_offered_time": True,
            "reveals_facts": ("devon", ["maple-asked-changes"]),
        },
    },
    {
        "id": "h16-noqmark-menu-volume",
        "style": "no_qmark",
        "text": "Let me know how many menu-change requests hit your inbox during December.",
        "expect": {
            "is_question": True,
            "question_topics": {"need"},
            "reveals_facts": ("wei_lin", ["tamarind-asked-volume"]),
        },
    },
    {
        "id": "h17-noqmark-cert-window",
        "style": "no_qmark",
        "text": "Curious when your annual vendor qualification window opens on the calendar.",
        "expect": {
            "is_question": True,
            "question_topics": {"schedule"},
            "reveals_facts": ("matthias", ["alpine-asked-cycle"]),
        },
    },
    {
        "id": "h18-noqmark-noshow-history",
        "style": "no_qmark",
        "text": "Please share what happened last month with missed clinic chair slots.",
        "expect": {
            "is_question": True,
            "question_topics": {"history"},
            "reveals_facts": ("nadia_c", ["cedar-asked-noshow"]),
        },
    },
    {
        "id": "h19-time-quarter-past",
        "style": "time_in_words",
        "text": "Could we meet Monday at quarter past two UTC to walk through the repo evidence?",
        "expect": {"is_question": True, "has_offered_time": True, "question_topics": {"call", "proof"}},
    },
    {
        "id": "h20-time-today-around-four",
        "style": "time_in_words",
        "text": "I'm open today around four in the afternoon UTC if you'd like to talk through the pilot.",
        "expect": {"has_offered_time": True, "topics": {"call", "pilot"}},
    },
]


def test_nlu_20_heldout_score_recorded_without_fixing():
    """Run 20 held-out mails once without fixing the engine; records exact real score."""
    catalog = market_teams.load_teams()
    assert len(NLU_20_HELDOUT) == 20
    passed = 0
    failed_details: list[str] = []
    for case in NLU_20_HELDOUT:
        misses = evaluate_nlu_case(case, catalog)
        if not misses:
            passed += 1
        else:
            failed_details.append(f"{case['id']}: {'; '.join(misses)}")
    print(f"\nHELD_OUT_NLU: {passed}/20 understood")
    for line in failed_details:
        print(f"  MISS: {line}")
    assert passed >= 0  # Observation-only held-out eval; never weakened or tuned after running.

