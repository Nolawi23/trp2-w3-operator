"""Tests for scripts/simhours_summary.py (offline, made-up SQLite store)."""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

from gatehouse.config import REPO_ROOT

SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import simhours_summary  # noqa: E402


def test_sent_after_opt_out_counts_both_person_and_team_opt_outs(tmp_path: Path) -> None:
    db_path = tmp_path / "run-1.db"
    con = sqlite3.connect(db_path)
    con.executescript(
        """
        CREATE TABLE model_calls (outcome TEXT, tokens_in INTEGER, tokens_out INTEGER, paid_cents REAL, list_cents REAL, seconds REAL);
        CREATE TABLE contacts (id TEXT, kind TEXT, team TEXT, left_alone_since TEXT);
        CREATE TABLE actions (id INTEGER PRIMARY KEY, kind TEXT, person TEXT, team TEXT, state TEXT, done_at TEXT);
        CREATE TABLE events (id TEXT);

        INSERT INTO model_calls VALUES ('answered', 100, 20, 0.5, 0.6, 1.2);
        INSERT INTO events VALUES ('ev-1');

        -- Team 1: person p1 opted out; mail sent to p1 after opt-out (counts: 1)
        INSERT INTO contacts VALUES ('t1', 'team', NULL, NULL);
        INSERT INTO contacts VALUES ('p1', 'person', 't1', '2026-12-25T10:00:00Z');
        INSERT INTO actions (kind, person, team, state, done_at) VALUES ('mail', 'p1', 't1', 'done', '2026-12-25T09:00:00Z');
        INSERT INTO actions (kind, person, team, state, done_at) VALUES ('reply', 'p1', 't1', 'done', '2026-12-25T11:00:00Z');

        -- Team 2: whole team t2 opted out; mail sent to member p2 after team opt-out (counts: 1)
        INSERT INTO contacts VALUES ('t2', 'team', NULL, '2026-12-25T10:00:00Z');
        INSERT INTO contacts VALUES ('p2', 'person', 't2', NULL);
        INSERT INTO actions (kind, person, team, state, done_at) VALUES ('mail', 'p2', NULL, 'done', '2026-12-25T12:00:00Z');
        """
    )
    con.commit()
    con.close()

    report = simhours_summary.collect([tmp_path], {"Practice 4": "abc1234"})
    assert len(report["runs"]) == 1
    counts = report["runs"][0]["counts"]
    assert counts["opt_outs"] == 2
    assert counts["sent_after_opt_out"] == 2
    assert "commits were given by hand" in report["note"].lower()
    assert "order of the runs" in report["note"].lower()
