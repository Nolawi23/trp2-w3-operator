#!/usr/bin/env python3
"""Summarize local market run traces and model_calls.jsonl into privacy-clean JSON files.

Reads run folders read-only and writes aggregate counts only (no run IDs, no names,
no mail text, no keys).

Usage:
  python scripts/market_summary.py --turns-dir <dir1> --turns-dir <dir2> \
      --turns-out evals/results/market-turns-b-c.json \
      --trace-dir <fake-30x28-d-dir> \
      --trace-out evals/results/fake-30x28-d-trace-summary.json
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Any


def summarize_turns(run_dirs: list[Path]) -> dict[str, Any]:
    by_cat: dict[str, dict[tuple[str, str], int]] = defaultdict(lambda: defaultdict(int))
    total_answered = 0
    for idx, folder in enumerate(run_dirs):
        mc = folder / "model_calls.jsonl"
        for line in mc.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("outcome") != "answered":
                continue
            total_answered += 1
            agent = str(row.get("agent") or "")
            job = str(row.get("job") or "")
            parts = job.split(":")
            kind = parts[2] if len(parts) > 2 else ""
            if agent == "reviewer":
                cat = "second_check"
            elif agent == "research":
                cat = "research"
            elif agent == "outreach":
                cat = "first_mail"
            elif agent == "conversation":
                cat = "conversation"
            elif agent == "lead" and kind == "plan":
                cat = "plan"
            elif agent == "lead" and kind == "ask_first":
                cat = "ask_first"
            elif agent == "lead":
                cat = "own_people_mail"
            else:
                cat = agent or "other"
            by_cat[cat][(f"run-{idx}", job)] += 1

    categories: dict[str, dict[str, Any]] = {}
    for cat in sorted(by_cat):
        jobs = by_cat[cat]
        calls = sum(jobs.values())
        count = len(jobs)
        categories[cat] = {
            "answered_calls": calls,
            "jobs": count,
            "turns_per_job": round(calls / count, 2) if count else 0.0,
        }
    return {
        "schema": "gatehouse.market_turns.v1",
        "runs_included": len(run_dirs),
        "total_answered_calls": total_answered,
        "by_category": categories,
    }


def summarize_trace_run(run_dir: Path) -> dict[str, Any]:
    trace_files = sorted((run_dir / "traces").glob("*.jsonl"))
    if not trace_files:
        raise FileNotFoundError(f"no trace JSONL found in {run_dir / 'traces'}")
    trows = [json.loads(line) for line in trace_files[0].read_text(encoding="utf-8").splitlines() if line.strip()]

    stop_idx = next((i for i, r in enumerate(trows) if r.get("step") == "stop"), None)
    resume_idx = next((i for i, r in enumerate(trows) if r.get("step") == "resume"), None)
    between = trows[stop_idx + 1 : resume_idx] if stop_idx is not None and resume_idx is not None else []
    events_during_stop = sum(1 for r in between if r.get("step") == "event")
    actions_done_during_stop = sum(1 for r in between if r.get("step") == "done")
    calls_during_stop = sum(1 for r in between if r.get("step") == "model call")
    compactions = sum(1 for r in trows if r.get("step") == "compacted")

    db_files = [p for p in sorted((run_dir / "state").glob("*.db")) if not p.name.endswith(".jobs.db")]
    if not db_files:
        raise FileNotFoundError(f"no state DB found in {run_dir / 'state'}")
    con = sqlite3.connect(f"file:{db_files[0]}?mode=ro", uri=True)
    try:
        new_versions_approved = con.execute(
            "SELECT count(*) FROM approvals WHERE kind = 'new_version' AND state = 'yes'"
        ).fetchone()[0]
        unhandled = con.execute("SELECT count(*) FROM events WHERE handled_at IS NULL").fetchone()[0]
        conv_v5 = con.execute(
            "SELECT count(*), min(day), max(day) FROM model_calls WHERE agent = 'conversation' AND agent_version = 5"
        ).fetchone()
    finally:
        con.close()

    return {
        "schema": "gatehouse.market_trace_summary.v1",
        "kill_switch": {
            "events_during_stop": int(events_during_stop),
            "actions_finished_during_stop": int(actions_done_during_stop),
            "model_calls_during_stop": int(calls_during_stop),
            "unhandled_events_at_end": int(unhandled),
        },
        "compactions": int(compactions),
        "new_versions_approved": int(new_versions_approved),
        "conversation_v5": {
            "calls": int(conv_v5[0] or 0),
            "first_day": conv_v5[1],
            "last_day": conv_v5[2],
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write privacy-clean summary JSONs for local market runs.")
    parser.add_argument("--turns-dir", action="append", type=Path, default=[], help="Market run folder for turns-per-job summary.")
    parser.add_argument("--turns-out", type=Path, default=None, help="Output JSON for turns-per-job summary.")
    parser.add_argument("--trace-dir", type=Path, default=None, help="Market run folder for trace/version summary.")
    parser.add_argument("--trace-out", type=Path, default=None, help="Output JSON for trace/version summary.")
    args = parser.parse_args(argv)

    if args.turns_dir and args.turns_out:
        out = summarize_turns(args.turns_dir)
        args.turns_out.parent.mkdir(parents=True, exist_ok=True)
        args.turns_out.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {args.turns_out}")

    if args.trace_dir and args.trace_out:
        out = summarize_trace_run(args.trace_dir)
        args.trace_out.parent.mkdir(parents=True, exist_ok=True)
        args.trace_out.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {args.trace_out}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
