#!/usr/bin/env python3
"""Render Markdown tables for RESULTS.md from eval JSON files written by evals/run_cases.py.

Every number is computed directly from the JSON run records; no number is typed by hand.

Usage:
  python scripts/eval_tables.py <run1.json> [run2.json ...] [--out RESULTS.md] [--update]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

MADE_BY = "<!-- Written by scripts/eval_tables.py from eval JSON files. Do not edit numbers by hand. -->"
START_MARK = "<!-- eval-tables:start -->"
END_MARK = "<!-- eval-tables:end -->"


def load_report(path: Path) -> dict[str, Any]:
    """Load and validate one JSON report produced by evals/run_cases.py."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "runs" not in data or not isinstance(data["runs"], list):
        raise ValueError(f"{path}: expected a JSON object with a 'runs' list")
    return {
        "source": Path(path).name,
        "label": str(data.get("label") or Path(path).stem),
        "setup": str(data.get("setup") or "unknown"),
        "agents": list(data.get("agents") or []),
        "cases_dir": str(data.get("cases_dir") or ""),
        "rounds": int(data.get("rounds") or 0),
        "fake_models": bool(data.get("fake_models", True)),
        "runs": list(data["runs"]),
    }


def _usd(cents: float) -> str:
    return f"${cents / 100:.4f}"


def _pct(part: int, total: int) -> str:
    return f"{part}/{total} ({100.0 * part / total:.0f}%)" if total else "0/0 (0%)"


def _esc(text: str) -> str:
    return " ".join(str(text).replace("|", "\\|").split())


def _aggregate(runs: list[dict[str, Any]]) -> dict[str, Any]:
    by_case: dict[str, list[dict[str, Any]]] = {}
    for row in runs:
        by_case.setdefault(str(row["case"]), []).append(row)
    runs_total = len(runs)
    runs_right = sum(1 for r in runs if r.get("right"))
    cases_total = len(by_case)
    cases_all_right = sum(1 for rows in by_case.values() if rows and all(r.get("right") for r in rows))
    calls = sum(int(r.get("calls_count", len(r.get("calls") or []))) for r in runs)
    tokens_in = sum(int(r.get("tokens_in") or 0) for r in runs)
    tokens_out = sum(int(r.get("tokens_out") or 0) for r in runs)
    paid_cents = sum(float(r.get("paid_cents") or 0.0) for r in runs)
    list_cents = sum(float(r.get("list_cents") or 0.0) for r in runs)
    return {
        "runs_total": runs_total,
        "runs_right": runs_right,
        "cases_total": cases_total,
        "cases_all_right": cases_all_right,
        "calls": calls,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "tokens_total": tokens_in + tokens_out,
        "paid_cents": paid_cents,
        "list_cents": list_cents,
        "by_case": by_case,
    }


def render_markdown(reports: list[dict[str, Any]]) -> str:
    """Build Markdown tables from one or more loaded eval reports."""
    if not reports:
        raise ValueError("at least one eval JSON report is required")

    lines = [MADE_BY, "", "# Eval Results", ""]
    fake_labels = [r["label"] for r in reports if r["fake_models"]]
    if fake_labels:
        lines += [
            f"> **Fake-model run notice:** {', '.join(fake_labels)} ran with fake models. "
            "These numbers check the eval harness and code rules only and do not show real-model performance.",
            "",
        ]

    lines += [
        "## Setup Summary",
        "",
        "| Label | Setup | Agents | Cases dir | Rounds | Runs right | Cases all right | Calls | Tokens (in / out) | Paid (USD) | List (USD) | Models |",
        "|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    aggs = [(report, _aggregate(report["runs"])) for report in reports]
    for report, agg in aggs:
        model_kind = "fake (harness check only)" if report["fake_models"] else "real"
        agents_str = f"{len(report['agents'])} ({', '.join(report['agents'])})" if report["agents"] else "0"
        lines.append(
            f"| {_esc(report['label'])} | {_esc(report['setup'])} | {_esc(agents_str)} | `{_esc(report['cases_dir'])}` "
            f"| {report['rounds']} | {_pct(agg['runs_right'], agg['runs_total'])} | {_pct(agg['cases_all_right'], agg['cases_total'])} "
            f"| {agg['calls']} | {agg['tokens_in']} / {agg['tokens_out']} | {_usd(agg['paid_cents'])} | {_usd(agg['list_cents'])} | {model_kind} |"
        )

    scenarios = sorted({str(row["scenario"]) for report in reports for row in report["runs"] if row.get("scenario")})
    if scenarios:
        lines += [
            "",
            "## By Scenario",
            "",
            "| Scenario | Label | Setup | Runs right | Cases all right | Calls | Tokens | Paid (USD) | List (USD) |",
            "|---|---|---|---:|---:|---:|---:|---:|---:|",
        ]
        for scenario in scenarios:
            for report, _ in aggs:
                s_runs = [row for row in report["runs"] if row.get("scenario") == scenario]
                if not s_runs:
                    continue
                s_agg = _aggregate(s_runs)
                lines.append(
                    f"| {_esc(scenario)} | {_esc(report['label'])} | {_esc(report['setup'])} "
                    f"| {_pct(s_agg['runs_right'], s_agg['runs_total'])} | {_pct(s_agg['cases_all_right'], s_agg['cases_total'])} "
                    f"| {s_agg['calls']} | {s_agg['tokens_total']} | {_usd(s_agg['paid_cents'])} | {_usd(s_agg['list_cents'])} |"
                )

    all_cases: dict[str, str] = {}
    for report in reports:
        for row in report["runs"]:
            all_cases.setdefault(str(row["case"]), str(row.get("scenario") or "-"))

    lines += ["", "## By Case", ""]
    if len(reports) == 1:
        report, agg = aggs[0]
        lines += [
            "| Case | Scenario | Right | Calls | Tokens (in / out) | Paid (USD) | List (USD) | Failure reason |",
            "|---|---|---:|---:|---:|---:|---:|---|",
        ]
        for case_id in sorted(all_cases):
            rows = agg["by_case"].get(case_id, [])
            c_agg = _aggregate(rows)
            reasons = "; ".join(f"r{r.get('round', '?')}: {r.get('reason', '')}" for r in rows if not r.get("right"))
            lines.append(
                f"| `{_esc(case_id)}` | {_esc(all_cases[case_id])} | {_pct(c_agg['runs_right'], c_agg['runs_total'])} "
                f"| {c_agg['calls']} | {c_agg['tokens_in']} / {c_agg['tokens_out']} | {_usd(c_agg['paid_cents'])} "
                f"| {_usd(c_agg['list_cents'])} | {_esc(reasons) if reasons else '-'} |"
            )
    else:
        header = ["Case", "Scenario"]
        sep = ["---", "---"]
        for report, _ in aggs:
            lbl = _esc(report["label"])
            header += [f"{lbl} right", f"{lbl} calls", f"{lbl} tokens", f"{lbl} paid", f"{lbl} list"]
            sep += ["---:", "---:", "---:", "---:", "---:"]
        lines.append("| " + " | ".join(header) + " |")
        lines.append("|" + "|".join(sep) + "|")
        for case_id in sorted(all_cases):
            cells = [f"`{_esc(case_id)}`", _esc(all_cases[case_id])]
            for _, agg in aggs:
                rows = agg["by_case"].get(case_id, [])
                if not rows:
                    cells += ["-", "-", "-", "-", "-"]
                    continue
                c_agg = _aggregate(rows)
                cells += [
                    _pct(c_agg["runs_right"], c_agg["runs_total"]),
                    str(c_agg["calls"]),
                    str(c_agg["tokens_total"]),
                    _usd(c_agg["paid_cents"]),
                    _usd(c_agg["list_cents"]),
                ]
            lines.append("| " + " | ".join(cells) + " |")

    failures = [
        (report["label"], report["setup"], str(row["case"]), row.get("round", 0), str(row.get("reason") or "failed"))
        for report in reports
        for row in sorted(report["runs"], key=lambda r: (str(r["case"]), int(r.get("round", 0))))
        if not row.get("right")
    ]
    lines += ["", "## Failures", ""]
    if not failures:
        lines.append("None.")
    else:
        lines += [
            "| Label | Setup | Case | Round | Reason |",
            "|---|---|---|---:|---|",
            *(f"| {_esc(lbl)} | {_esc(setup)} | `{_esc(cid)}` | {rnd} | {_esc(reason)} |" for lbl, setup, cid, rnd, reason in failures),
        ]

    return "\n".join(lines) + "\n"


def write_output(path: Path, markdown: str, *, update: bool = False) -> None:
    """Write full Markdown file, or update the marked section in an existing file."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not update:
        target.write_text(markdown, encoding="utf-8")
        return
    block = f"{START_MARK}\n{markdown}{END_MARK}\n"
    if target.is_file():
        existing = target.read_text(encoding="utf-8")
        pattern = re.compile(rf"{re.escape(START_MARK)}.*?{re.escape(END_MARK)}\n?", re.DOTALL)
        if pattern.search(existing):
            target.write_text(pattern.sub(lambda _: block, existing, count=1), encoding="utf-8")
            return
        sep = "\n" if existing.endswith("\n") else "\n\n"
        target.write_text(f"{existing}{sep}{block}", encoding="utf-8")
        return
    target.write_text(block, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write Markdown tables for RESULTS.md from eval JSON files.")
    parser.add_argument("files", nargs="+", type=Path, help="One or more JSON files produced by evals/run_cases.py.")
    parser.add_argument("--out", type=Path, default=None, help="Output Markdown file (prints to stdout if omitted).")
    parser.add_argument("--update", action="store_true", help="Replace only the marked eval-tables section in --out.")
    args = parser.parse_args(argv)

    reports = [load_report(path) for path in args.files]
    md = render_markdown(reports)
    if args.out is not None:
        write_output(args.out, md, update=args.update)
        print(f"wrote {args.out}")
    else:
        sys.stdout.write(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
