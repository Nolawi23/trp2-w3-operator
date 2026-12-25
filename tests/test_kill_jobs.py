"""G9, step 13: a job is killed at every point. Outside there is one of everything, and the model is asked again only when its answer was lost."""

from __future__ import annotations

import pytest

from lab_jobs import SCRIPTS, rounds

ROUNDS = 5
POINTS = ("job_saved", "context_built", "model_answered", "turn_saved", "result_saved", "first_proposal", "before_thread_deleted")


@pytest.mark.parametrize("script, point", [(script, point) for script in SCRIPTS for point in (POINTS if script != "promise" else ("model_answered", "result_saved", "first_proposal"))])
def test_killed_and_started_again(tmp_path, jobs_table, script, point):
    results = rounds(tmp_path, script, point, ROUNDS)
    outside = {"reply": {"mail": 1, "orders": 0, "requests": 0, "promises": 1}, "follow-up": {"mail": 2, "orders": 0, "requests": 0, "promises": 0}, "pilot": {"mail": 2, "orders": 1, "requests": 1, "promises": 1}, "promise": {"mail": 2, "orders": 0, "requests": 0, "promises": 1}}[script]
    jobs_table.append((script, point, ROUNDS, sorted({seen["mail"] - (script != "reply") for seen, _ in results}), sorted({seen["orders"] for seen, _ in results}), sorted({asked for _, asked in results})))
    for seen, asked in results:
        assert {name: seen[name] for name in outside} == outside
        assert (seen["open"], seen["unhandled"], seen["threads"], seen["items"]) == (0, 0, 0, [])
        assert asked == (2 if point == "model_answered" else 1)
