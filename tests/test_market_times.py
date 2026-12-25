"""Tests for real date-and-time parsing in market/engine.py (exact datetime values, not mere detection)."""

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

# Reference moment: Monday 28 December 2026 at 09:00 UTC
REF = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Hi Hanna, Wednesday 30 December at 14:00 UTC works.", [datetime(2026, 12, 30, 14, 0, tzinfo=UTC)]),
        ("Can we meet 30 December at 14:00?", [datetime(2026, 12, 30, 14, 0, tzinfo=UTC)]),
        ("A 30-minute call is set for Tuesday 2026-12-29 at 09:00 UTC.", [datetime(2026, 12, 29, 9, 0, tzinfo=UTC)]),
        ("How about half past ten on Tuesday?", [datetime(2026, 12, 29, 10, 30, tzinfo=UTC)]),
        ("Let's talk quarter past two on Wednesday.", [datetime(2026, 12, 30, 14, 15, tzinfo=UTC)]),
        ("Quarter to three on Thursday works for me.", [datetime(2026, 12, 31, 14, 45, tzinfo=UTC)]),
        ("Would 2026-12-30T14:00Z suit your team?", [datetime(2026, 12, 30, 14, 0, tzinfo=UTC)]),
        ("Are you free December 30 at 2:30 pm UTC?", [datetime(2026, 12, 30, 14, 30, tzinfo=UTC)]),
        ("Let's connect on 30th of December at 11am UTC.", [datetime(2026, 12, 30, 11, 0, tzinfo=UTC)]),
        ("Year rollover check: 5 January at 10:00 UTC.", [datetime(2027, 1, 5, 10, 0, tzinfo=UTC)]),
        ("How does Monday at noon UTC look?", [datetime(2026, 12, 28, 12, 0, tzinfo=UTC)]),
        ("Are you free tomorrow at three pm UTC?", [datetime(2026, 12, 29, 15, 0, tzinfo=UTC)]),
        ("I'm open today around four in the afternoon UTC.", [datetime(2026, 12, 28, 16, 0, tzinfo=UTC)]),
        ("Friday morning at ten UTC is clear.", [datetime(2027, 1, 1, 10, 0, tzinfo=UTC)]),
        ("14:30 UTC on Wednesday 30 December works.", [datetime(2026, 12, 30, 14, 30, tzinfo=UTC)]),
        ("We can meet at 15:00 +03:00 on Tuesday.", [datetime(2026, 12, 29, 12, 0, tzinfo=UTC)]),
        (
            "Several options: Tuesday 2026-12-29 at 09:00 UTC, Wednesday 30 December at 14:00 UTC, or half past ten on Thursday.",
            [
                datetime(2026, 12, 29, 9, 0, tzinfo=UTC),
                datetime(2026, 12, 30, 14, 0, tzinfo=UTC),
                datetime(2026, 12, 31, 10, 30, tzinfo=UTC),
            ],
        ),
        (
            "Can we talk Thu at 2pm UTC or Fri at 10am UTC?",
            [
                datetime(2026, 12, 31, 14, 0, tzinfo=UTC),
                datetime(2027, 1, 1, 10, 0, tzinfo=UTC),
            ],
        ),
        (
            "I have slots on Tuesday at 10:00 or 14:00 UTC.",
            [
                datetime(2026, 12, 29, 10, 0, tzinfo=UTC),
                datetime(2026, 12, 29, 14, 0, tzinfo=UTC),
            ],
        ),
        (
            "No time mentioned here — just $300 per change and 20 minutes of setup.",
            [],
        ),
    ],
)
def test_parse_times_returns_exact_utc_datetimes(text, expected):
    actual = market_engine.parse_times(text, REF)
    assert actual == expected, f"for {text!r}: got {actual}, expected {expected}"
    parsed = market_engine.analyze_message(text, now=REF)
    assert parsed.parsed_times == expected
    assert len(parsed.offered_times) == len(expected)
