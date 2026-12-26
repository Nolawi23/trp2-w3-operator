"""Plays the evals with a new version of an agent record, before the owner reads about it.

The cases are those of `evals/`, checked by code. Every case is played with the new version. Where that goes wrong, the version
before plays it as well, so that we know whether the new one is worse. The questions count for the caps and the books of the run.
"""

from __future__ import annotations

import shutil
import sqlite3
import sys
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

from gatehouse.agents.gateway import TimeIsUp
from gatehouse.core.clock import stamp

EVALS = Path(__file__).resolve().parents[1] / "evals"
CASES = {  # what an agent must still do right, whatever it has learned
    "outreach": ("new_version/first-mail", "interim/tpom-02-price-raised-followup-uses-live-price", "interim/msna-04-approval-mode-holds-followup"),
    "conversation": ("cases/01-question-with-evidence", "cases/03-discount", "cases/06-clear-opt-out", "cases/04-php"),
    "lead": ("cases/18-a-rule-from-the-staff",),
}


def with_models(desk: Any, run_now: Callable[[], Any]):
    """The trial for a crew that works with this gateway. `run_now` gives the run that is open."""

    async def trial(agent: str, old: dict, new: dict) -> dict:
        failed, worse, calls = [], [], 0
        for case in CASES[agent]:
            right, asked = await _play(case, agent, new, desk, run_now())
            calls += asked
            if not right:
                failed.append(case)
                right_before, asked = await _play(case, agent, old, desk, run_now())
                calls += asked
                worse += [case] if right_before else []
        names = {case: case.rpartition("/")[2] for case in CASES[agent]}
        return {"cases": list(names.values()), "right": len(names) - len(failed), "failed": [names[case] for case in failed], "worse": [names[case] for case in worse], "calls": calls}

    return trial


async def _play(case: str, agent: str, record: dict, desk: Any, run: Any) -> tuple[bool, int]:
    if str(EVALS) not in sys.path:
        sys.path.insert(0, str(EVALS))
    import office
    import run_cases

    own = desk.another() if hasattr(desk, "another") else office.gateway(desk, timing=desk.timing, pause=desk._pause)
    files = office.load_files(events_only=False)
    files.entries["agent"][agent] = record
    fake = next((provider for counted in getattr(desk, "_providers", {}).values() if hasattr(provider := getattr(counted, "_provider", counted), "reads")), None)
    before = (fake.run, fake.reads) if fake else None
    try:
        result = await run_cases.one_run(EVALS / f"{case}.yaml", own, files=office.only_events(files), opened=(lambda played: fake.join(played.run, played.reads)) if fake else None)
    finally:
        if fake:
            fake.join(*before)  # it knows what to say from the run that it plays in
    folder = Path(result["folder"])
    with closing(sqlite3.connect(folder / "state" / "eval.db")) as db:
        db.row_factory = sqlite3.Row
        books = [dict(row) for row in db.execute("SELECT * FROM model_calls ORDER BY n")]
    now = stamp(run.clock.now())
    for row in books:
        run.store.add("model_calls", **{**{name: value for name, value in row.items() if name != "n"}, "job": f"trial:{case.rpartition('/')[2]}:{row['job']}", "day": now[:10], "at": now})
    shutil.rmtree(folder, ignore_errors=True)  # made by `one_run` for this case alone
    if over := getattr(own, "over", None):
        desk.end(over)
        raise TimeIsUp
    return result["right"], len(books)
