#!/usr/bin/env python3
"""Measure word rules (market/nlu.py) against the small-model reader (market/reader.py) on a file of mails.

Supports YAML or JSON files containing a list of cases:
  - id: case-1
    text: "..."
    expected:
      is_question: true
      question_topics: ["stack"]
      topics: ["stack", "price"]
      amounts: [300]
      mentions_limit: false

Always enforces a hard `--max-calls` cap on gateway model calls.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
MARKET_DIR = REPO_ROOT / "market"
for _p in (REPO_ROOT / "src", MARKET_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import nlu as market_nlu
import reader as market_reader

DEFAULT_REF = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)


def _load_cases(path: Path) -> list[dict[str, Any]]:
    raw = path.read_text(encoding="utf-8")
    data = json.loads(raw) if path.suffix.lower() == ".json" else yaml.safe_load(raw)
    if isinstance(data, dict) and "cases" in data:
        data = data["cases"]
    if not isinstance(data, list):
        raise ValueError(f"{path} must contain a list of mail cases")
    cases: list[dict[str, Any]] = []
    for idx, item in enumerate(data, start=1):
        if not isinstance(item, dict) or "text" not in item:
            raise ValueError(f"case #{idx} in {path} is missing 'text'")
        cases.append(
            {
                "id": str(item.get("id") or f"case-{idx:03d}"),
                "text": str(item["text"]),
                "expected": dict(item.get("expected") or item.get("expect") or {}),
            }
        )
    return cases


def _check_parsed(parsed: market_nlu.ParsedMessage, expected: dict[str, Any]) -> list[str]:
    misses: list[str] = []
    if "topics" in expected:
        want = set(expected["topics"])
        if not (want <= parsed.topics):
            misses.append(f"missing topics {sorted(want - parsed.topics)}")
    if "question_topics" in expected:
        want = set(expected["question_topics"])
        if not (want <= parsed.question_topics):
            misses.append(f"missing question_topics {sorted(want - parsed.question_topics)}")
    if "forbidden_question_topics" in expected:
        bad = set(expected["forbidden_question_topics"]) & parsed.question_topics
        if bad:
            misses.append(f"unexpected question_topics {sorted(bad)}")
    if "amounts" in expected:
        want = set(expected["amounts"])
        if not (want <= set(parsed.amounts)):
            misses.append(f"missing amounts {sorted(want - set(parsed.amounts))}")
    if "has_offered_time" in expected and bool(parsed.offered_times) != bool(expected["has_offered_time"]):
        misses.append(f"has_offered_time={bool(parsed.offered_times)} (expected {expected['has_offered_time']})")
    for flag in market_reader.BOOL_FIELDS:
        if flag in expected and getattr(parsed, flag) != bool(expected[flag]):
            misses.append(f"{flag}={getattr(parsed, flag)} (expected {expected[flag]})")
    return misses


async def measure_file(
    path: Path,
    *,
    gateway: Any | None,
    max_calls: int,
    cache_path: Path | None = None,
    instructions_version: str = market_reader.INSTRUCTIONS_VERSION,
    ref_now: datetime = DEFAULT_REF,
) -> dict[str, Any]:
    """Compare word rules vs MailReader on every case in `path`, honoring `max_calls`."""
    if max_calls < 0:
        raise ValueError("max_calls must be >= 0")
    cases = _load_cases(Path(path))
    rdr = market_reader.MailReader(
        gateway,
        cache_path=cache_path,
        instructions_version=instructions_version,
        max_calls=max_calls,
    )

    word_passed = 0
    reader_passed = 0
    per_case: list[dict[str, Any]] = []

    for case in cases:
        w_parsed = market_nlu.analyze_message(case["text"], now=ref_now)
        w_misses = _check_parsed(w_parsed, case["expected"])
        if not w_misses:
            word_passed += 1

        r_res = await rdr.read(case["text"], now=ref_now)
        r_misses = _check_parsed(r_res.parsed, case["expected"])
        if not r_misses:
            reader_passed += 1

        per_case.append(
            {
                "id": case["id"],
                "word_ok": not w_misses,
                "word_misses": w_misses,
                "reader_ok": not r_misses,
                "reader_misses": r_misses,
                "reader_source": r_res.source,
                "fallback_reason": r_res.fallback_reason,
                "dropped_quotes": r_res.dropped_quotes,
            }
        )

    return {
        "file": str(path),
        "total": len(cases),
        "max_calls": max_calls,
        "instructions_version": instructions_version,
        "word_rules": {"passed": word_passed, "total": len(cases)},
        "reader": {
            "passed": reader_passed,
            "total": len(cases),
            "calls_made": rdr.calls_made,
            "cache_hits": rdr.cache_hits,
            "fallbacks": rdr.fallback_count,
            "dropped_quotes": rdr.dropped_quotes_count,
        },
        "cases": per_case,
    }


def _format_report(report: dict[str, Any]) -> str:
    w = report["word_rules"]
    r = report["reader"]
    lines = [
        f"File: {report['file']} ({report['total']} mails, max_calls={report['max_calls']}, version={report['instructions_version']})",
        f"Word rules: {w['passed']}/{w['total']} passed",
        f"Reader:     {r['passed']}/{r['total']} passed "
        f"(calls={r['calls_made']}, cache_hits={r['cache_hits']}, fallbacks={r['fallbacks']}, dropped_quotes={r['dropped_quotes']})",
    ]
    for item in report["cases"]:
        if item["word_ok"] != item["reader_ok"] or not item["reader_ok"]:
            lines.append(
                f"  - {item['id']}: word={'ok' if item['word_ok'] else 'MISS'} "
                f"| reader={'ok' if item['reader_ok'] else 'MISS'} [{item['reader_source']}]"
            )
    return "\n".join(lines)


async def _run_cli(args: argparse.Namespace) -> int:
    from gatehouse import registry
    from gatehouse.agents.gateway import Gateway
    from gatehouse.agents.providers import connect
    from gatehouse.agents.spend import Spend
    from gatehouse.config import PAID_CAP_USD, REGISTRY_DIR
    from gatehouse.core.clock import Clock
    from gatehouse.core.office import Office
    from gatehouse.core.store import Store
    from gatehouse.core.trace import Trace

    files = registry.load(REGISTRY_DIR)
    if files.problems:
        raise SystemExit(f"Registry problems: {'; '.join(files.problems)}")

    with tempfile.TemporaryDirectory(prefix="measure-reader-") as tmp:
        tmp_dir = Path(tmp)
        store = Store(tmp_dir / "measure.db")
        trace = Trace(tmp_dir / "trace.jsonl")
        clock = Clock(DEFAULT_REF)
        office = Office(store, files, clock, trace, run_id="measure-reader")
        spend = Spend(tmp_dir / "spend.db", PAID_CAP_USD, time.time)
        providers = connect(os.environ.get)
        gateway = Gateway(providers, spend, pause=True)
        gateway.join(office, lambda: False)
        try:
            report = await measure_file(
                Path(args.mails_file),
                gateway=gateway,
                max_calls=args.max_calls,
                cache_path=Path(args.cache) if args.cache else None,
            )
        finally:
            spend.close()
            store.close()

    print(_format_report(report))
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure word rules vs small-model MailReader on a file of mails.")
    parser.add_argument("mails_file", help="Path to YAML or JSON file of labeled mail cases.")
    parser.add_argument("--max-calls", type=int, default=10, help="Hard cap on gateway model calls (default: 10).")
    parser.add_argument("--cache", default=None, help="Optional SQLite cache path shared across runs.")
    parser.add_argument("--json-out", default=None, help="Optional path to write full JSON comparison report.")
    args = parser.parse_args(argv)
    return asyncio.run(_run_cli(args))


if __name__ == "__main__":
    raise SystemExit(main())
