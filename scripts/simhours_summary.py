#!/usr/bin/env python3
"""Summarize local Sim Hours SQLite run stores into one privacy-clean JSON file.

Reads state/*.db files read-only and outputs aggregate counts only (no run IDs,
no names, no mail text, no keys). External five-axis debrief scores are not stored
in local SQLite files and are marked accordingly.

Usage:
  python scripts/simhours_summary.py --state-dir <dir> [--state-dir <dir> ...] \
      [--commit "Practice 5=3f912dd" ...] --out evals/results/simhours-runs.json
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REQUIRED_TABLES = {"model_calls", "contacts", "actions", "events"}


def _read_run_db(path: Path) -> dict[str, Any] | None:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if not REQUIRED_TABLES <= tables:
            return None
        mc = con.execute(
            """
            SELECT count(*) AS calls,
                   sum(CASE WHEN outcome != 'answered' THEN 1 ELSE 0 END) AS failed_calls,
                   coalesce(sum(tokens_in), 0) AS tokens_in,
                   coalesce(sum(tokens_out), 0) AS tokens_out,
                   round(coalesce(sum(paid_cents), 0), 4) AS paid_cents,
                   round(coalesce(sum(list_cents), 0), 4) AS list_cents,
                   round(coalesce(max(seconds), 0), 3) AS slowest_seconds
            FROM model_calls
            """
        ).fetchone()
        if not mc["calls"]:
            return None
        teams = con.execute("SELECT count(*) FROM contacts WHERE kind = 'team'").fetchone()[0]
        events = con.execute("SELECT count(*) FROM events").fetchone()[0]
        actions_done = con.execute("SELECT count(*) FROM actions WHERE state = 'done'").fetchone()[0]
        opt_outs = con.execute("SELECT count(*) FROM contacts WHERE left_alone_since IS NOT NULL").fetchone()[0]
        sent_after = con.execute(
            """
            SELECT count(DISTINCT a.id)
            FROM actions a
            LEFT JOIN contacts cp ON cp.kind = 'person' AND a.person = cp.id
            LEFT JOIN contacts ct ON ct.kind = 'team' AND ct.id = coalesce(a.team, cp.team)
            WHERE a.state = 'done'
              AND a.kind IN ('mail', 'reply', 'owed', 'call')
              AND (
                (cp.left_alone_since IS NOT NULL AND a.done_at > cp.left_alone_since)
                OR (ct.left_alone_since IS NOT NULL AND a.done_at > ct.left_alone_since)
              )
            """
        ).fetchone()[0]
        mtime = path.stat().st_mtime
        return {
            "mtime": mtime,
            "date": datetime.fromtimestamp(mtime, tz=timezone.utc).strftime("%Y-%m-%d"),
            "counts": {
                "teams": int(teams),
                "events": int(events),
                "actions_done": int(actions_done),
                "calls": int(mc["calls"]),
                "failed_calls": int(mc["failed_calls"] or 0),
                "tokens_in": int(mc["tokens_in"] or 0),
                "tokens_out": int(mc["tokens_out"] or 0),
                "paid_cents": round(float(mc["paid_cents"] or 0.0), 2),
                "list_cents": round(float(mc["list_cents"] or 0.0), 2),
                "opt_outs": int(opt_outs),
                "sent_after_opt_out": int(sent_after),
                "slowest_seconds": float(mc["slowest_seconds"] or 0.0),
            },
        }
    finally:
        con.close()


def collect(state_dirs: list[Path], commits: dict[str, str], practice_start: int = 4) -> dict[str, Any]:
    found: list[dict[str, Any]] = []
    for folder in state_dirs:
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.db")):
            if path.name.endswith(".jobs.db") or path.name == "spend.db":
                continue
            row = _read_run_db(path)
            if row is not None:
                found.append(row)

    found.sort(key=lambda item: item["mtime"])
    practice_n, graded_n = practice_start, 1
    runs: list[dict[str, Any]] = []
    for item in found:
        if item["counts"]["teams"] <= 3:
            label = f"Practice {practice_n}"
            practice_n += 1
        else:
            label = f"Graded {graded_n}"
            graded_n += 1
        runs.append(
            {
                "label": label,
                "date": item["date"],
                "commit": commits.get(label),
                "score": "seen on the run page, no file",
                "counts": item["counts"],
            }
        )

    return {
        "schema": "gatehouse.simhours_summary.v1",
        "note": (
            "Aggregate counts read from local SQLite run stores. Commits were given by hand, "
            "labels follow the chronological order of the runs and team count, and five-axis "
            "scores are external run-page values with no local file."
        ),
        "runs": runs,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write privacy-clean summary JSON for local Sim Hours run stores.")
    parser.add_argument("--state-dir", action="append", type=Path, required=True, help="Local state/ folder to scan read-only.")
    parser.add_argument("--commit", action="append", default=[], help="Optional 'Label=commit' metadata (repeatable).")
    parser.add_argument("--practice-start", type=int, default=4, help="Starting number for practice runs (default: 4).")
    parser.add_argument("--out", type=Path, required=True, help="Output JSON file path.")
    args = parser.parse_args(argv)

    commits: dict[str, str] = {}
    for entry in args.commit:
        label, sep, commit = entry.partition("=")
        if not sep:
            raise SystemExit(f"expected Label=commit, got {entry!r}")
        commits[label.strip()] = commit.strip()

    report = collect(args.state_dir, commits, practice_start=args.practice_start)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {args.out} ({len(report['runs'])} runs)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
