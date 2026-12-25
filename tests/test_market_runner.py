"""Tests for the virtual-time market runner: Test 3 (determinism & seeds), weekly snapshots, stop/resume, trouble, and CLI."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
MARKET_DIR = REPO_ROOT / "market"
if str(MARKET_DIR) not in sys.path:
    sys.path.insert(0, str(MARKET_DIR))

import runner as market_runner


def _door_messages(out_dir: Path, name: str) -> list[dict]:
    db = sqlite3.connect(out_dir / "doors" / f"{name}.db")
    db.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in db.execute("SELECT key, recipient, text, data FROM taken ORDER BY n").fetchall()]
    finally:
        db.close()


def _events(out_dir: Path, run_id: str) -> list[dict]:
    db = sqlite3.connect(out_dir / "state" / f"{run_id}.db")
    db.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in db.execute("SELECT id, kind, person, team, at, payload FROM events ORDER BY n").fetchall()]
    finally:
        db.close()


async def test_same_seed_gives_identical_run_and_different_seed_differs(tmp_path):
    """Test 3: same seed -> identical run twice; another seed -> different times and wordings."""
    out1 = tmp_path / "run_s1_a"
    out2 = tmp_path / "run_s1_b"
    out3 = tmp_path / "run_s2"

    s1a = await market_runner.run_simulation(teams_count=6, days=7, seed=1, agents="stand-in", out_dir=out1, run_id="det-run")
    s1b = await market_runner.run_simulation(teams_count=6, days=7, seed=1, agents="stand-in", out_dir=out2, run_id="det-run")
    s2 = await market_runner.run_simulation(teams_count=6, days=7, seed=2, agents="stand-in", out_dir=out3, run_id="det-run")

    # Identical outbound messages and inbound events for same seed
    assert _door_messages(out1, "mail") == _door_messages(out2, "mail")
    assert _door_messages(out1, "calendar") == _door_messages(out2, "calendar")
    assert _events(out1, "det-run") == _events(out2, "det-run")
    assert s1a.weeks_written == s1b.weeks_written == [1]

    # Different seed produces different reply timestamps and wordings
    ev1 = [(e["at"], e["payload"]) for e in _events(out1, "det-run") if e["kind"] == "mail.received"]
    ev3 = [(e["at"], e["payload"]) for e in _events(out3, "det-run") if e["kind"] == "mail.received"]
    assert ev1 and ev3
    assert [t for t, _ in ev1] != [t for t, _ in ev3], "expected different virtual reply times on another seed"
    assert [p for _, p in ev1] != [p for _, p in ev3], "expected different reply wordings on another seed"


async def test_runner_can_stop_mid_run_and_resume_later(tmp_path):
    out = tmp_path / "resumable"
    part1 = await market_runner.run_simulation(
        teams_count=6, days=8, seed=1, agents="stand-in", out_dir=out, stop_after_days=3.0, run_id="resume-run"
    )
    assert part1.stopped_early is True
    assert (out / "runner_state.json").exists()

    part2 = await market_runner.run_simulation(
        teams_count=6, days=8, seed=1, agents="stand-in", out_dir=out, resume=True, run_id="resume-run"
    )
    assert part2.stopped_early is False
    assert 1 in part2.weeks_written
    week1 = out / "memory" / "week-1"
    for fname in ("memory.json", "promises.json", "opt_outs.json", "stages.json", "trace.jsonl"):
        assert (week1 / fname).exists(), f"missing {fname} in memory/week-1"
    assert (out / "trace.jsonl").exists()


def test_sales_week_cli_runs_and_writes_weekly_outputs(tmp_path):
    out = tmp_path / "cli_out"
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "sales_week.py"),
            "--teams", "6",
            "--days", "7",
            "--seed", "1",
            "--agents", "stand-in",
            "--out", str(out),
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (out / "memory" / "week-1" / "memory.json").exists()
    assert (out / "memory" / "week-1" / "stages.json").exists()
    assert (out / "trace.jsonl").exists()
