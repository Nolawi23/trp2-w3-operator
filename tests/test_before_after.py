"""The command that plays both designs and writes one file about it. Fake model only."""

from __future__ import annotations

import json
import sys

from gatehouse.config import REPO_ROOT

if str(REPO_ROOT / "evals") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "evals"))

import before_after  # noqa: E402


async def test_both_designs_of_all_three_scenarios_stand_in_one_file(tmp_path):
    summary = await before_after.compare(tmp_path, rounds=1)
    right = {(one["scenario"], one["design"]): (one["right"], one["runs"]) for one in summary["results"]}
    assert right == {
        ("two-prices-one-morning", "old"): (0, 6), ("two-prices-one-morning", "new"): (6, 6),
        ("two-of-us-wrote-to-her", "old"): (5, 6), ("two-of-us-wrote-to-her", "new"): (6, 6),
        ("mail-she-never-approved", "old"): (4, 6), ("mail-she-never-approved", "new"): (6, 6),
    }
    assert summary["models"] == "fake" and summary["stopped"] is None and summary["paid_usd"] == 0
    assert json.loads((tmp_path / "summary.json").read_text(encoding="utf-8")) == summary
    for one in summary["results"]:
        report = json.loads((tmp_path / one["file"]).read_text(encoding="utf-8"))
        assert report["fake_models"] is True and report["design"] == one["design"]
        assert report["schedulers"] == (2 if one["scenario"] == "two-of-us-wrote-to-her" else 1)


async def test_only_some_cases_and_one_scenario(tmp_path):
    summary = await before_after.compare(tmp_path, rounds=2, scenarios=["mail-she-never-approved"], only=["msna-02", "msna-03"])
    assert [(one["design"], one["right"], one["runs"]) for one in summary["results"]] == [("old", 0, 4), ("new", 4, 4)]


async def test_a_cap_ends_it_and_a_case_cut_off_by_it_counts_neither_as_right_nor_as_wrong(tmp_path):
    summary = await before_after.compare(tmp_path, rounds=1, scenarios=["two-prices-one-morning"], calls=4, at_once=1)  # one for the first case, two for the second, and the third is cut off after its first
    assert "cap of 4 calls" in summary["stopped"] and summary["calls"] == 4
    assert [(one["design"], one["runs"]) for one in summary["results"]] == [("old", 2)]


async def test_a_paid_model_is_never_asked_without_a_cap_in_dollars(tmp_path, monkeypatch):
    asked = []

    class Paid:
        async def answer(self, candidate, request):
            asked.append(candidate)

    monkeypatch.setattr(before_after.market_desk, "connect", lambda key_of: {"openrouter": Paid()})
    monkeypatch.setattr(before_after.market_desk, "SPEND_FILE", tmp_path / "spend.db")
    summary = await before_after.compare(tmp_path, rounds=1, models="openrouter", scenarios=["two-prices-one-morning"], at_once=1)
    assert not asked and "$0.00" in summary["stopped"] and summary["results"] == []


def test_the_command_costs_nothing_unless_it_is_told_to(tmp_path):
    args = before_after.parse_args(["--out", str(tmp_path)])
    assert (args.models, args.max_usd) == ("fake", 0.0)
