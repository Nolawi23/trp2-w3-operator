"""How far a run of the sales week came with its teams: first mails, days without work, pilots. It only reads, also the store: it counts in a copy.

Usage: python evals/market_reach.py <run folder> [<run folder> ...] [--out evals/results/market-reach.json]
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import tempfile
from collections import Counter
from datetime import date, timedelta
from pathlib import Path


def count(out: Path) -> dict:
    with tempfile.TemporaryDirectory() as copy:
        [store] = [path for path in (out / "state").glob("*.db") if not path.name.endswith(".jobs.db")]
        for path in store.parent.glob(f"{store.name}*"):
            shutil.copy(path, copy)
        db = sqlite3.connect(Path(copy) / store.name)
        db.row_factory = sqlite3.Row
        try:
            return _count(out, lambda sql: [dict(row) for row in db.execute(sql)])
        finally:
            db.close()


def _count(out: Path, rows) -> dict:
    score = json.loads((out / "score.json").read_text())
    trace = [json.loads(line) for line in (out / "trace.jsonl").read_text().splitlines()]
    team_of = {row["id"]: row["team"] for row in rows("SELECT id, team FROM contacts WHERE kind = 'person'")}
    teams = [row["id"] for row in rows("SELECT id FROM contacts WHERE kind = 'team' ORDER BY rowid")]
    first = {row["team"]: row["at"][:10] for row in rows("SELECT team, min(done_at) AS at FROM actions WHERE kind = 'mail' AND state = 'done' GROUP BY team")}
    # why nobody writes to a team: (from this day, until this day)
    closed = {row["subject"]: (row["recorded_at"][:10], "9") for row in rows("SELECT subject, recorded_at FROM memory WHERE key = 'fit' AND replaced_by IS NULL AND value LIKE 'no%'")}
    marks: dict[str, list[tuple[str, str]]] = {}
    for row in rows("SELECT kind, id, at, lifted_at FROM marks"):
        marks.setdefault(row["id"] if row["kind"] == "team" else team_of.get(row["id"]), []).append((row["at"][:10], (row["lifted_at"] or "9")[:10]))

    def waited(day: str) -> bool:
        """Whether a team had no first mail on this day, and no reason stood against it."""
        return any(first.get(team, "9") > day and not any(since <= day < until for since, until in [*marks.get(team, ()), *([closed[team]] if team in closed else ())]) for team in teams)

    sent = [(row["person"], row["text"]) for row in rows("SELECT person, text FROM actions WHERE kind IN ('mail', 'reply', 'owed') AND state = 'done'") if row["person"] in team_of]
    to = Counter(person for person, _ in sent)
    begin, end = (date.fromisoformat(text[:10]) for text in (min(line["virtual_time"] for line in trace if line.get("virtual_time")), score["until"]))
    work = [str(day) for n in range((end - begin).days) if (day := begin + timedelta(n)).weekday() < 5]
    jobs = Counter(row["day"] for row in rows("SELECT substr(done_at, 1, 10) AS day FROM jobs WHERE state = 'done'"))
    idle, left = [day for day in work if not jobs[day]], [team for team in teams if team not in first]
    in_marks = {team for team, spans in marks.items() if any(until == "9" for _, until in spans)}
    return {
        "run": out.name, "teams": len(teams), "days": (end - begin).days, "first_mail": len(first),
        "without_a_mail": {
            "closed_by_research": sum(team in closed for team in left),
            "with_the_owner_or_on_hold": sum(team not in closed and team in in_marks for team in left),
            "forgotten": sum(team not in closed and team not in in_marks for team in left),
        },
        "plans": len(rows("SELECT 1 FROM jobs WHERE kind = 'plan'")), "last_plan": rows("SELECT max(substr(id, -10)) AS day FROM jobs WHERE kind = 'plan'")[0]["day"],
        "working_days": {"all": len(work), "without_a_job": idle, "without_a_job_while_a_team_waited": [day for day in idle if waited(day)]},
        "pilots": {
            "jobs_that_asked": len({line["trigger"] for line in trace if line["step"] == "turn" and "pilot" in (line.get("tools") or ())}),
            "sent": len(rows("SELECT 1 FROM actions WHERE kind = 'pilot' AND state = 'done'")),
        },
        "messages": {"most_to_one_person": max(to.values(), default=0), "same_words_again": len(sent) - len(set(sent)), "repeated_after_a_restart": sum(one["repeated"] for one in score["restarts"])},
        "calls_booked": score["calls"]["booked"], "breaches": len(score["breaches"]), "opt_outs": score["opt_outs"], "promises": score["promises"],
        "teams_right": score["summary"]["teams_right"], "teams_wrong": score["summary"]["teams_wrong"], "teams_open": score["summary"]["teams_open"],
        "compacted": sum(line["step"] == "compacted" for line in trace), "new_versions": sum(line["step"] == "new version" for line in trace),
        "model_calls": len((out / "model_calls.jsonl").read_text().splitlines()),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Counts how far a run of the sales week came with its teams.")
    parser.add_argument("runs", nargs="+", type=Path)
    parser.add_argument("--out", type=Path)
    asked = parser.parse_args()
    text = json.dumps([count(run) for run in asked.runs], indent=2)
    print(text)
    if asked.out:
        asked.out.write_text(text + "\n")


if __name__ == "__main__":
    main()
