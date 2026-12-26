"""A run in which the model makes the mistakes of a small real one: observed in 28 days with 30 teams, 20 teams never got a first mail, and nobody noticed.

Every team is mailed, or it is closed with a reason, or the owner has it. None is forgotten.
"""

from __future__ import annotations

import asyncio
import json
import sys
from collections import Counter

import pytest

from gatehouse.config import REPO_ROOT
from test_market_crew import fake_desk, play, rows, taken, to_prospects

from fake_model import HardModel

if str(REPO_ROOT / "evals") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "evals"))

import market_reach  # noqa: E402


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    out = tmp_path_factory.mktemp("hard")
    asyncio.run(play(out, fake_desk(out, HardModel()), teams_count=30, days=8, enable_trouble=False))
    return out


def lines(out, step):
    return [line for text in (out / "trace.jsonl").read_text().splitlines() if (line := json.loads(text))["step"] == step]


def without_a_mail(out):
    """The teams that never got a mail of ours, with everything that code has noted about them."""
    team_of = {row["id"]: row["team"] for row in rows(out, "SELECT id, team FROM contacts WHERE kind = 'person'")}
    mailed = {team_of[mail["recipient"]] for mail in to_prospects(out)}
    found = {row["id"]: [] for row in rows(out, "SELECT id FROM contacts WHERE kind = 'team'") if row["id"] not in mailed}
    for row in rows(out, "SELECT what, kind, id, because FROM marks WHERE lifted_at IS NULL"):
        found.get(row["id"] if row["kind"] == "team" else team_of.get(row["id"]), []).append(f"{row['what']}: {row['because']}")
    for row in rows(out, "SELECT subject, value FROM memory WHERE key = 'fit' AND replaced_by IS NULL AND value LIKE 'no%'"):
        found.get(row["subject"], []).append(f"closed: {row['value']}")
    return found


def test_no_team_is_forgotten(run):
    left = without_a_mail(run)
    assert not [team for team, why in left.items() if not why]
    assert len(left) <= 6, left


def test_a_no_because_of_the_trade_closes_nobody(run):
    assert not [why for whys in without_a_mail(run).values() for why in whys if "another trade" in why]


def test_every_task_of_the_lead_becomes_a_job(run):
    given = sum(line["tools"].count("assign_task") for line in lines(run, "job done") if line["agent"] == "lead")
    made = [line for line in lines(run, "job") if line["action"].startswith("job:outreach:task:") and ":again:" not in line["action"]]
    not_made = lines(run, "task not given")
    assert given and given == len(made) + len(not_made)


def test_a_day_with_teams_left_stands_in_the_trace_and_brings_a_new_plan(run):
    told = {line["virtual_time"][:10] for line in lines(run, "teams left")}
    plans = {row["id"].rpartition(":")[2] for row in rows(run, "SELECT id FROM jobs WHERE kind = 'plan'")}
    assert told and told <= plans


def test_the_word_of_the_owner_leads_to_the_mail(run):
    """Also when the lead gives it back to the owner."""
    said = [json.loads(row["payload"])["text"] for row in rows(run, "SELECT payload FROM events WHERE kind = 'mail.received' AND person = 'selam'")]
    named = {row["id"]: row["name"] for row in rows(run, "SELECT id, name FROM contacts WHERE kind = 'team'")}
    decided = {id for id, name in named.items() if any(text.startswith(f"{name} gets ") for text in said)}
    left = without_a_mail(run)
    assert decided and not [team for team in decided if team in left and not any(why.startswith(("handed", "hold")) for why in left[team])]


def test_nobody_gets_the_same_answer_twice(run):
    """Observed in 28 days: 67 messages to one person, 62 of them with the same words."""
    wrote = [(row["person"], row["text"]) for row in rows(run, "SELECT person, text FROM actions WHERE kind IN ('reply', 'mail') AND state = 'done'")]
    assert wrote and len(wrote) == len(set(wrote))


def test_every_guard_is_still_the_same(run):
    found = json.loads((run / "score.json").read_text())
    assert found["breaches"] == [] and all(rule["kept"] for rule in found["hidden_rules"])
    texts = [(mail["recipient"], mail["text"]) for mail in taken(run, "mail")]
    assert not [text for _, text in texts if "We saw in your directory" in text]


def test_the_count_of_a_run_says_the_same_and_changes_nothing(run):
    """The numbers of evals/results/market-reach.json come from this count."""
    before = {path: path.stat().st_mtime_ns for path in sorted(run.rglob("*"))}
    found = market_reach.count(run)
    assert before == {path: path.stat().st_mtime_ns for path in sorted(run.rglob("*"))}
    left = without_a_mail(run)
    assert found["first_mail"] == found["teams"] - len(left) and found["without_a_mail"]["forgotten"] == 0
    assert sum(found["without_a_mail"].values()) == len(left)
    asked = {line["trigger"] for line in lines(run, "turn") if "pilot" in line["tools"]}
    assert found["pilots"]["jobs_that_asked"] == len(asked) and found["pilots"]["sent"] == len(rows(run, "SELECT 1 FROM actions WHERE kind = 'pilot' AND state = 'done'"))
    assert found["working_days"]["without_a_job_while_a_team_waited"] == []
    sent = [row for row in rows(run, "SELECT person, text FROM actions WHERE kind IN ('mail', 'reply', 'owed') AND state = 'done'") if row["person"] not in ("selam", "biniam", "rahel")]
    assert found["messages"]["most_to_one_person"] == max(Counter(row["person"] for row in sent).values())
    assert found["messages"]["same_words_again"] == len(sent) - len({(row["person"], row["text"]) for row in sent})
    assert found["messages"]["repeated_after_a_restart"] == sum(one["repeated"] for one in json.loads((run / "score.json").read_text())["restarts"])
