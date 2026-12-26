"""CLI runner for simulated multi-week sales runs.

Usage:
    python scripts/sales_week.py --teams 6 --days 7 --seed 1 --agents stand-in --out <folder>
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MARKET_DIR = REPO_ROOT / "market"
if str(MARKET_DIR) not in sys.path:
    sys.path.insert(0, str(MARKET_DIR))

import runner as market_runner


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run a simulated multi-week sales market in virtual time.")
    parser.add_argument("--teams", type=int, default=6, help="Number of teams to include (up to 30).")
    parser.add_argument("--days", type=int, default=7, help="Virtual days to simulate.")
    parser.add_argument("--seed", type=int, default=1, help="Deterministic random seed.")
    parser.add_argument("--agents", type=str, default="stand-in", help="'stand-in' or path to an agents folder.")
    parser.add_argument("--out", type=Path, required=True, help="Output directory for state, doors, memory snapshots, and score.")
    parser.add_argument("--tick-hours", type=float, default=4.0, help="Virtual hours between heartbeat ticks.")
    parser.add_argument("--start", type=str, default="2026-12-28T09:00:00Z", help="Start virtual timestamp (ISO UTC).")
    parser.add_argument("--door-mode", choices=("key", "lookup", "neither"), default="key", help="Local door mode.")
    parser.add_argument("--no-trouble", action="store_true", help="Disable scripted service faults and restarts.")
    parser.add_argument("--stop-after-days", type=float, default=None, help="Pause cleanly after this many virtual days.")
    parser.add_argument("--resume", action="store_true", help="Resume a paused run in --out.")
    parser.add_argument("--run-id", type=str, default=None, help="Optional run id.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    summary = asyncio.run(
        market_runner.run_simulation(
            teams_count=args.teams,
            days=args.days,
            seed=args.seed,
            agents=args.agents,
            out_dir=args.out,
            tick_hours=args.tick_hours,
            start_iso=args.start,
            door_mode=args.door_mode,
            enable_trouble=not args.no_trouble,
            stop_after_days=args.stop_after_days,
            resume=args.resume,
            run_id=args.run_id,
        )
    )
    print(
        f"run={summary.run_id} teams={summary.teams_count} days={summary.days} seed={summary.seed} "
        f"weeks={summary.weeks_written} restarts={summary.restarts_done} elapsed={summary.elapsed_s:.2f}s"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
