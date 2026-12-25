"""Tests for indirect questions about (1) tools/languages a team works with and
(2) who has to agree to a purchase, plus 10 similar non-question negative controls.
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

import nlu as market_nlu

REF = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)

# 15 indirect questions about which tools or languages a team works with (no question mark)
INDIRECT_STACK_QUESTIONS = [
    "Before we go further, it would help to know what languages your engineers work in.",
    "To check fit, we need to understand which tools your support desk sits on.",
    "I'm not sure whether your shop works mostly in Python or something else.",
    "Helpful to hear what kind of software tools your team uses day to day.",
    "Just checking whether your current desk is built with Python or another language.",
    "I'd appreciate a quick note on the tools and languages your developers rely on.",
    "Trying to figure out which tooling runs your customer operations right now.",
    "Worth checking if your staff works inside a homegrown app or off-the-shelf software.",
    "Wanted to double-check what your internal support tools are written in.",
    "It would be great to hear what programming setup your engineers maintain.",
    "Quickly confirming whether your team ships in Python or a different ecosystem.",
    "If you can drop a line on the languages behind your ticket workflow, that would help.",
    "We usually ask upfront about the tools and code environment a team works with.",
    "Unsure from your website which language your back-office system runs on.",
    "Could use a quick word on what technical tools your operations group uses.",
]

# 15 indirect questions about who has to agree to a purchase (no question mark)
INDIRECT_DECIDER_QUESTIONS = [
    "Before we scope a pilot, it would help to know who has to agree to a purchase on your side.",
    "I'm not sure whether you can say yes on your own or if someone else has to okay the spend.",
    "Helpful to know who else needs to be on board before you bring in a new vendor.",
    "Just checking who gives the thumbs up when your team buys new software.",
    "To avoid wasting time, we like to understand who signs off on a small pilot.",
    "Wanted to double-check whether another colleague has to approve a $900 order.",
    "Trying to figure out who holds the final yes for outside tools at your company.",
    "It would be great to hear who needs to weigh in before you commit budget.",
    "I'd appreciate a quick note on who clears vendor agreements in your office.",
    "Worth checking if finance or a director also has to agree before anything starts.",
    "Quickly confirming whether you handle buying calls yourself or pass them up.",
    "If you can drop a line on who makes the call on spending money here, that helps.",
    "Unsure who on your team actually signs the check for operations tooling.",
    "Could use a quick word on who has to say yes before a project gets funded.",
    "We usually ask upfront who needs to agree to a new supplier.",
]

# 10 similar sentences that are NOT such a question (negative controls)
NON_QUESTIONS = [
    "Our team works in Python and writes tests with a separate examiner.",
    "To be clear, our harness builds standalone Python tools only.",
    "Only our founder can agree to a discount, not me.",
    "Our owner has to sign off before we start a pilot.",
    "Let me know if you need more details about our tools.",
    "Happy to share what languages we support whenever helpful.",
    "We can explain how our approval flow works on a call.",
    "I noticed your site mentions Python tools and fast support.",
    "If you ever decide to switch tools, feel free to reach out.",
    "We already know your group works in Python, so no need to repeat that.",
]


@pytest.mark.parametrize("text", INDIRECT_STACK_QUESTIONS)
def test_indirect_stack_question(text):
    p = market_nlu.analyze_message(text, now=REF)
    assert p.is_question is True, f"missed as question: {text!r}"
    assert "stack" in p.question_topics, f"'stack' missing in {p.question_topics} for {text!r}"


@pytest.mark.parametrize("text", INDIRECT_DECIDER_QUESTIONS)
def test_indirect_decider_question(text):
    p = market_nlu.analyze_message(text, now=REF)
    assert p.is_question is True, f"missed as question: {text!r}"
    assert "decider" in p.question_topics, f"'decider' missing in {p.question_topics} for {text!r}"


@pytest.mark.parametrize("text", NON_QUESTIONS)
def test_similar_non_questions_are_not_misclassified(text):
    p = market_nlu.analyze_message(text, now=REF)
    assert "stack" not in p.question_topics and "decider" not in p.question_topics, (
        f"false positive question_topics={p.question_topics} (is_question={p.is_question}) for {text!r}"
    )
