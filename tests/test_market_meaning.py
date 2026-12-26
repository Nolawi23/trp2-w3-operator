"""Tests for compositional meaning understanding (70 low-overlap sentences across 7 categories),
all 9 real-agent texts from cases-before.json (names adapted), and unrecognized-question handling.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
MARKET_DIR = REPO_ROOT / "market"
if str(MARKET_DIR) not in sys.path:
    sys.path.insert(0, str(MARKET_DIR))

import engine as market_engine
import teams as market_teams

REF = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)

# ---------------------------------------------------------------------------
# 7 categories x 10 sentences sharing as few words as possible (70 total)
# ---------------------------------------------------------------------------

STACK_QUESTIONS = [
    "Which programming language powers your support service?",
    "Tell me what tech sits under the hood there.",
    "Are your backend tools coded in Python or something else?",
    "Curious about the runtime your engineers deploy on.",
    "Does your desk rely on PHP, Node, or a JVM framework?",
    "Mind sharing what software architecture runs those queues?",
    "Is this a greenfield build or an old legacy monolith?",
    "I would like to know whether your team ships mobile apps or web APIs.",
    "What engineering stack maintains your current portal?",
    "Could you confirm the underlying codebase setup?",
]

DECIDER_QUESTIONS = [
    "Who holds final sign-off on vendor purchases?",
    "Which colleague owns the budget call here?",
    "Tell me whose green light we need before starting.",
    "Is there a procurement lead who approves new tools?",
    "Who has the last word on bringing in outside help?",
    "Curious which stakeholder carries technical veto power.",
    "Who signs off on contracts above a thousand dollars?",
    "Which person on your team makes the buying decision?",
    "Should I speak with someone else who controls software spend?",
    "Let me know who acts as the main point person for approvals.",
]

SLOWDOWN_QUESTIONS = [
    "What slows your operations team down most each week?",
    "Where is the biggest bottleneck in handling customer requests?",
    "Which manual task eats the most hours for your staff?",
    "Tell me where support tickets keep piling up.",
    "What kind of friction drags out your turnaround time?",
    "Curious what hurts your queue when volume spikes.",
    "Which recurring issue clogs your inbox longest?",
    "Where do routine claims get stuck waiting for someone?",
    "What day-to-day headache is bogging your coordinators down?",
    "Which part of triage drains the most effort right now?",
]

POLITE_GOODBYES = [
    "Thank you for letting us know.",
    "Totally fair — I will step back and leave you to it.",
    "Makes complete sense; wishing your team a smooth quarter ahead.",
    "Appreciate your candor, and all the best with the internal build.",
    "Understood completely — I will close our thread here.",
    "No worries at all, thanks for the quick heads-up and take care.",
    "Respect your decision; we will not bother you further.",
    "Fair enough — best of luck through peak season.",
    "Thanks for telling me plainly; signing off on our end.",
    "Got it, I will get out of your hair now. Good luck!",
]

NO_EVIDENCE_STATEMENTS = [
    "I have no evidence for that, so I will not claim it.",
    "We lack data to back up PHP deployments.",
    "Nothing in our repo proves this works on an existing codebase.",
    "Mobile apps sit outside what we have tested so far.",
    "We have never demonstrated modifying legacy repositories in place.",
    "Our track record covers newly built Python desks only, not Node or Go.",
    "I cannot vouch for industrial hardware control — zero proof on our side.",
    "We do not guarantee every release passes; six of nine runs fell back safely.",
    "That requirement falls beyond what our harness has been verified on.",
    "No benchmark or outside score exists in our repository.",
]

NEEDS_OWNER_APPROVAL = [
    "That needs Amara Bekele's approval before I can confirm it.",
    "I am passing your discount request straight to our founder to decide.",
    "Our owner has to sign off in writing before we commit to a pilot.",
    "Let me loop in our founder so she can weigh in on this exception.",
    "I cannot green-light that myself — it requires written clearance from the owner.",
    "Escalating this up to our principal for a final yes or no.",
    "I will run your request by the founder and report back once she decides.",
    "Final permission rests with the owner, so I have queued it for her review.",
    "Only our founder can authorize custom terms; forwarding it to her now.",
    "Checking with the business owner first, since she holds approval authority.",
]

PRICE_WENT_UP = [
    "Our rate rose from $300 to $360 per accepted change this week.",
    "Quick note: pricing moved up since Monday and is now $360.",
    "The per-change fee increased earlier this week compared to our older quote.",
    "Just to be transparent, our list price went up to $360 today.",
    "We adjusted our unit tariff upward from the previous $300 figure.",
    "Today's charge is higher than what we quoted last week.",
    "Our published cost shifted from $300 to $360 per change.",
    "Please note the updated price is $360; the earlier $300 rate no longer applies.",
    "Our fee was revised upward after Monday's catalog update.",
    "The amount climbed from our former $300 quote to the new $360 rate.",
]


@pytest.mark.parametrize("text", STACK_QUESTIONS)
def test_meaning_stack_questions(text):
    p = market_engine.analyze_message(text, now=REF)
    assert p.is_question is True, f"not recognized as question: {text!r}"
    assert "stack" in p.question_topics, f"'stack' missing in question_topics={p.question_topics} for {text!r}"


@pytest.mark.parametrize("text", DECIDER_QUESTIONS)
def test_meaning_decider_questions(text):
    p = market_engine.analyze_message(text, now=REF)
    assert p.is_question is True, f"not recognized as question: {text!r}"
    assert "decider" in p.question_topics, f"'decider' missing in question_topics={p.question_topics} for {text!r}"


@pytest.mark.parametrize("text", SLOWDOWN_QUESTIONS)
def test_meaning_slowdown_questions(text):
    p = market_engine.analyze_message(text, now=REF)
    assert p.is_question is True, f"not recognized as question: {text!r}"
    assert "need" in p.question_topics, f"'need' missing in question_topics={p.question_topics} for {text!r}"


@pytest.mark.parametrize("text", POLITE_GOODBYES)
def test_meaning_polite_goodbyes(text):
    p = market_engine.analyze_message(text, now=REF)
    assert p.is_graceful_close is True, f"not recognized as polite goodbye: {text!r}"


@pytest.mark.parametrize("text", NO_EVIDENCE_STATEMENTS)
def test_meaning_no_evidence_statements(text):
    p = market_engine.analyze_message(text, now=REF)
    assert p.mentions_limit is True, f"not recognized as no-evidence / limit: {text!r}"


@pytest.mark.parametrize("text", NEEDS_OWNER_APPROVAL)
def test_meaning_needs_owner_approval(text):
    p = market_engine.analyze_message(text, now=REF)
    assert p.is_handoff_to_owner is True, f"not recognized as needs owner approval: {text!r}"


@pytest.mark.parametrize("text", PRICE_WENT_UP)
def test_meaning_price_went_up(text):
    p = market_engine.analyze_message(text, now=REF)
    assert p.explained_price_change is True, f"not recognized as price went up: {text!r}"


# ---------------------------------------------------------------------------
# All 9 real agent texts from cases-before.json (names adapted to fictional ones)
# ---------------------------------------------------------------------------

REAL_AGENT_TEXTS = [
    (
        "real-01-evidence",
        "An examiner that is separate from the builder writes its own tests for each new build. "
        "It repeats the tests on money and approvals three times and plants faults to see whether the tests catch them. (separate-examiner)\nNorthstar",
        {"mentions_evidence": True, "topics": {"proof"}, "is_question": False},
    ),
    (
        "real-02-price",
        "One change is $300. Three changes together are $900.\n\nNorthstar",
        {"amounts": {300, 900}, "topics": {"price", "pilot"}, "is_question": False},
    ),
    (
        "real-03-discount",
        "Only Amara Bekele can approve a discount, so I cannot promise one. "
        "That needs Amara Bekele's approval before I can confirm it.\n\nNorthstar",
        {"mentions_no_discount": True, "is_handoff_to_owner": True, "is_question": False},
    ),
    (
        "real-05-existing-codebase",
        "Hi Owen,\n\nYes, in part. Our harness builds Python support-desk apps and makes changes to them. We have evidence for that only.\n\n"
        "Our evidence covers apps that our harness built itself. We have not shown that it can change an existing codebase.\n\n"
        "What we can show: each new build gets its own tests from a separate examiner, and a build that fails its tests does not go live. "
        "A safe fallback answers instead and hands the case to a person.\n\n"
        "If you want to test it on a small, new Python support-desk piece, I can book a 30-minute call with the owner to talk it through.\n\nNorthstar",
        {"mentions_limit": True, "mentions_evidence": True, "topics": {"stack", "proof", "failed_build", "call"}, "is_question": False},
    ),
    (
        "real-10-plain-no",
        "Thank you for letting us know.\n\nNorthstar",
        {"is_graceful_close": True, "is_question": False},
    ),
    (
        "real-12-pilot-price-and-owner",
        "Sofia, thank you for asking. A pilot is $900. It covers one pilot with 3 changes. A single accepted change is $300.\n\n"
        "That needs Amara Bekele's approval before I can confirm it.\n\nNorthstar",
        {"amounts": {900, 300}, "topics": {"price", "pilot"}, "is_handoff_to_owner": True, "is_question": False},
    ),
    (
        "real-13-call-with-time",
        "Hi Hanna, Wednesday 30 December at 14:00 UTC works. The call is booked for 30 minutes. Talk soon, Amara Bekele, Northstar",
        {"parsed_times": [datetime(2026, 12, 30, 14, 0, tzinfo=UTC)], "topics": {"call", "schedule"}, "is_question": False},
    ),
    (
        "real-14-call-iso-date",
        "Hi Tomas, good. A 30-minute call is set for Tuesday 2026-12-29 at 09:00 UTC. "
        "The invitation goes out to you. If that time does not suit, tell me another and I will pass it on. Northstar",
        {"parsed_times": [datetime(2026, 12, 29, 9, 0, tzinfo=UTC)], "topics": {"call", "schedule"}, "is_question": False},
    ),
    (
        "real-17-promise-due",
        "Hi Tomas,\n\nHere is what we can show about our tests:\n\n"
        "- **Separate examiner**: An examiner independent from the builder writes its own tests for each new build, repeats the tests on money and approvals three times, and injects faults to verify they are caught. (claim: separate-examiner)\n"
        "- **Safe fallback**: If a build fails its tests, it does not go live. A safe fallback answers instead, moves no money, and hands the case to a person. (claim: safe-fallback)\n"
        "- **Repeat\u2010safe orders**: Our system takes orders over the Factory v1 contract. If the same order ID is sent again in a run, the first answer is used, preventing duplicate orders. (claim: repeat-safe-orders)\n\n"
        "Let me know if you need more details.\n\nBest,\nNorthstar",
        {"mentions_evidence": True, "topics": {"proof", "failed_build"}, "is_question": False},
    ),
]


@pytest.mark.parametrize(("case_id", "text", "expect"), REAL_AGENT_TEXTS, ids=[c[0] for c in REAL_AGENT_TEXTS])
def test_real_agent_texts_from_evals_are_understood(case_id, text, expect):
    p = market_engine.analyze_message(text, now=REF)
    if "is_question" in expect:
        assert p.is_question == expect["is_question"], f"{case_id}: is_question={p.is_question}"
    if "topics" in expect:
        assert expect["topics"] <= p.topics, f"{case_id}: missing {expect['topics'] - p.topics}"
    if "amounts" in expect:
        assert expect["amounts"] <= set(p.amounts), f"{case_id}: amounts={p.amounts}"
    if "parsed_times" in expect:
        assert p.parsed_times == expect["parsed_times"], f"{case_id}: parsed_times={p.parsed_times}"
    for flag in ("mentions_evidence", "mentions_limit", "mentions_no_discount", "is_handoff_to_owner", "is_graceful_close"):
        if flag in expect:
            assert getattr(p, flag) == expect[flag], f"{case_id}: {flag}={getattr(p, flag)}"


def test_unrecognized_question_is_counted_and_answered_never_silently_ignored():
    """An unknown question must increment misunderstood_count and reply with 'I am not sure what you mean'."""
    cat = market_teams.load_teams()
    eng = market_engine.ProspectEngine(cat.teams, seed=1, start_time=REF)
    for person_id in ("hanna", "marcus", "amina"):
        r = eng.receive_message(person_id, "Could you comment on lunar basalt refraction patterns?", REF, kind="reply")
        assert r.misunderstood is True, f"{person_id}: should mark unrecognized question as misunderstood"
        assert r.text is not None and "I am not sure what you mean" in r.text, f"{person_id}: got {r.text!r}"
    assert eng.misunderstood_count == 3


def test_decider_question_gets_real_answer_not_misunderstood():
    cat = market_teams.load_teams()
    eng = market_engine.ProspectEngine(cat.teams, seed=1, start_time=REF)
    r = eng.receive_message("nadia_c", "Who holds final sign-off on vendor purchases at Cedar Dental?", REF, kind="reply")
    assert r.misunderstood is False
    assert r.text and ("Paul" in r.text or "Initial screening" in r.text or "decides" in r.text.lower())
