"""Plays the cases of the three interim scenarios with the old and with the new design, and writes down how often each was right.

Usage:
  python evals/before_after.py --rounds 3 --out state/evals/before-after
  python evals/before_after.py --models openrouter --max-calls 120 --max-usd 0.25 --rounds 10 --scenario mail-she-never-approved --only msna-02 msna-03 --out <folder>

Without --models a fake model answers and nothing is paid. The old design is a switch of the evals (`old_design.py`).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
for folder in (HERE, HERE.parent / "market"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import desk as market_desk  # noqa: E402
import run_cases  # noqa: E402
import yaml  # noqa: E402
from old_design import SWITCHES  # noqa: E402
from stand_in_model import StandIn  # noqa: E402

from gatehouse.config import ConfigError  # noqa: E402

TWO_SCHEDULERS = "two-of-us-wrote-to-her"  # with one there is no danger, with either design


def _open_desk(models: str, out: Path, calls: int, usd: float) -> market_desk.Desk:
    if models != "fake":
        return market_desk.open_desk(models, out, calls=calls, usd=usd)
    caps = market_desk.Caps(out / "caps.db", calls, usd)
    return market_desk.Desk({"gemini": StandIn()}, market_desk.CappedSpend(out / "fake-spend.db", 0, time.time, caps), caps, pause=False)


async def compare(
    out: Path, *, rounds: int, models: str = "fake", scenarios: list[str] | None = None, only: list[str] | None = None, calls: int = 2000, usd: float = 0.0, at_once: int = run_cases.AT_ONCE,
) -> dict:
    """The old design first, then the new one, with the same cases, the same models and as many schedulers. A cap ends it where it is."""
    out.mkdir(parents=True, exist_ok=True)
    desk, results, stopped = _open_desk(models, out, calls, usd), [], None
    cases: dict[str, list[str]] = {}
    for path in run_cases.list_cases(run_cases.INTERIM_CASES, tuple(only or ())):
        cases.setdefault(yaml.safe_load(path.read_text(encoding="utf-8"))["scenario"], []).append(path.stem)
    for scenario in scenarios or SWITCHES:
        for design in ("old", "new") if cases.get(scenario) and not stopped else ():
            file = f"{scenario}-{design}.json"
            report = await run_cases.run_suite(
                f"{scenario}-{design}", rounds, *cases[scenario], cases_dir=run_cases.INTERIM_CASES, out_path=out / file, desk_factory=desk.another, at_once=at_once,
                fake_models=models == "fake", quiet=True, design=design, schedulers=2 if scenario == TWO_SCHEDULERS else 1,
            )
            stopped = report["stopped"]
            if report["runs"]:
                results.append({
                    "scenario": scenario, "design": design, "switch": report["runs"][0]["switch"], "schedulers": report["schedulers"], "right": report["summary"]["runs_right"], "runs": report["summary"]["runs_total"],
                    "cases": {one["case"]: f"{one['right_count']}/{one['rounds']}" for one in report["cases"]}, "wrong": {one["case"]: one["reason"][:300] for one in report["cases"] if not one["right"]},
                    "calls": report["summary"]["calls"], "file": file,
                })
            if stopped:
                break
    summary = {"models": models, "rounds": rounds, "calls": desk.caps.calls, "paid_usd": round(desk.caps.usd, 6), "stopped": stopped, "results": results}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return summary


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Play the interim cases with the old and with the new design.")
    parser.add_argument("--out", type=Path, required=True, help="Folder for the reports. The caps count over everything that is played into it.")
    parser.add_argument("--rounds", type=int, default=3, help="How often each case is played with each design.")
    parser.add_argument("--models", choices=tuple(market_desk.MODELS), default="fake", help="Who answers. 'fake' asks no model. 'gemini' and 'free' cost nothing, 'openrouter' and 'all' cost real money.")
    parser.add_argument("--scenario", nargs="+", choices=tuple(SWITCHES), default=None, help="Only these scenarios.")
    parser.add_argument("--only", nargs="+", default=None, help="Only cases that begin like this.")
    parser.add_argument("--max-calls", type=int, default=2000, help="Most questions to models.")
    parser.add_argument("--max-usd", type=float, default=0.0, help="Most real money in dollars.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        summary = asyncio.run(compare(args.out, rounds=args.rounds, models=args.models, scenarios=args.scenario, only=args.only, calls=args.max_calls, usd=args.max_usd))
    except (ValueError, ConfigError) as wrong:
        print(f"not possible: {wrong}", file=sys.stderr)
        return 2
    for one in summary["results"]:
        print(f"{one['scenario']:26} {one['design']:4} {one['right']:3} of {one['runs']:3} right   {', '.join(f'{case[:7]} {n}' for case, n in one['cases'].items())}")
    print(f"models: {summary['models']}, calls: {summary['calls']}, paid: ${summary['paid_usd']:.4f}, written to {args.out / 'summary.json'}")
    if summary["stopped"]:
        print(f"NOT COMPLETE: {summary['stopped']}. A case that was cut off is not counted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
