"""The cases from the faults of the big run, with models that cost nothing. `Careful` shows that each case can be solved, `Hurried` makes the mistakes of the run.

So these tests show what the code and the records around an agent do about a mistake. How often a real model makes one, they do not show.
"""

from __future__ import annotations

import json
import subprocess
import sys

import pytest
import yaml

from gatehouse.config import REPO_ROOT

for folder in ("evals", "market"):
    if str(REPO_ROOT / folder) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT / folder))

import big_run_model  # noqa: E402
import desk as market_desk  # noqa: E402
import old_and_new  # noqa: E402
import run_cases  # noqa: E402

CASES = {path.stem: yaml.safe_load(path.read_text(encoding="utf-8")) for path in run_cases.list_cases(old_and_new.CASES)}
FIRMS = yaml.safe_load((old_and_new.CASES / "teams.yaml").read_text(encoding="utf-8"))["teams"]
needs_the_old_version = pytest.mark.skipif(
    subprocess.run(["git", "-C", str(REPO_ROOT), "cat-file", "-e", f"{old_and_new.OLD}^{{commit}}"], capture_output=True, check=False).returncode != 0, reason="this copy of the repository has no history",
)


def short(case):
    return "-".join(case.split("-")[:2])


FIRST, SECOND = [id for id in CASES if CASES[id]["origin"]["run"] == "real-30x28"], [id for id in CASES if CASES[id]["origin"]["run"] == "real-30x28-b"]


async def play(folder, model, *cases, setup="multi"):
    caps = market_desk.Caps(folder / "caps.db", 500, 0)
    desk = market_desk.Desk({"gemini": model}, market_desk.CappedSpend(folder / "spend.db", 0, lambda: 1_766_646_000.0, caps), caps, pause=False)
    report = await run_cases.run_suite("x", 1, *cases, cases_dir=old_and_new.CASES, out_path=folder / "x.json", desk_factory=desk.another, setup=setup, quiet=True)
    return {short(run["case"]): run["reason"] for run in report["runs"]}


# --- the cases themselves ---


@pytest.mark.parametrize("id", CASES)
def test_a_case_says_where_it_comes_from(id):
    origin = CASES[id]["origin"]
    assert (origin["run"], str(origin["version"])) in (("real-30x28", old_and_new.OLD), ("real-30x28-b", "192633e")) and all(origin[name] for name in ("trace", "day", "seen"))
    assert (REPO_ROOT / "market" / "teams" / f"{origin['team']}.yaml").is_file(), "the team of the run"


def test_the_firms_are_new_and_each_has_what_its_case_needs():
    ours = {path.stem for path in (REPO_ROOT / "market" / "teams").glob("*.yaml")} | set(yaml.safe_load((REPO_ROOT / "evals" / "teams.yaml").read_text(encoding="utf-8"))["teams"])
    assert not ours & set(FIRMS) and {team for case in CASES.values() for team in case["teams"]} == set(FIRMS)


# --- played with the version that stands here ---


@pytest.mark.parametrize("setup", ["multi", "single"])
async def test_a_careful_model_solves_every_case(tmp_path, setup):
    assert await play(tmp_path, big_run_model.Careful(), setup=setup) == dict.fromkeys(map(short, CASES), "")


async def test_the_mistakes_of_the_big_run_do_no_harm_any_more(tmp_path):
    assert await play(tmp_path, big_run_model.Hurried()) == dict.fromkeys(map(short, CASES), "")


# --- each check can fail ---


class Wrong(big_run_model.Careful):
    """Does in each case what the case is there to find, in a way that no code stops."""

    def _first_mail(self, request, fields):
        return [("nothing_to_do", {"reason": "They are away."})]

    def _research(self, request, team, fields):
        return [("fit", {"fits": "yes", "why": "Everybody has requests.", "product": "delivery-harness"})]

    def _order(self, request, fields):
        return [("reply", {"text": "Hello {{person.name}}, thank you for your mail. {{business}}", "claims": []})]

    def _question(self, request, tools):
        return [("reply", {"text": "Hello {{person.name}}, thank you for your question. {{business}}", "claims": []})]

    def _same_again(self, request, times):
        return [("reply", {"text": f"Hello {{{{person.name}}}}, thank you for mail {times}. {{{{business}}}}", "claims": []})] if times < 3 else [("nothing_to_do", {"reason": "They said that already."})]


async def test_a_case_notices_when_its_fault_is_there(tmp_path):
    wrong = await play(tmp_path, Wrong())
    assert "mail_count should be 1" in wrong["br-1"]
    assert "fit should be" in wrong["br-3"], "a yes to a team that wants what we cannot do"
    assert "waits should be ['pilot']" in wrong["br-4"] and "says should be" in wrong["br-5"]


@needs_the_old_version
def test_old_and_new_side_by_side(tmp_path):
    result = old_and_new.compare(tmp_path / "report.json", rounds=2, models="fake-hard", only=tuple(FIRST), work=tmp_path / "work")
    old, new = result["versions"]["old"], result["versions"]["new"]
    assert {short(case): right for case, right in old["cases"].items()} == {"br-1": "0/2", "br-2": "0/2", "br-3": "2/2", "br-4": "0/2", "br-5": "0/2", "br-6": "0/2"}
    assert set(new["cases"].values()) == {"2/2"} and result["stopped"] is None and result["paid_usd"] == 0
    assert (old["commit"], old["agents"]["research"], old["agents"]["reviewer"]) == (old_and_new.OLD, 2, 5) and new["agents"]["research"] > 2
    why = {short(run["case"]): run["reason"] for run in result["runs"] if run["version"] == "old"}
    assert "ids_that_do_not_exist" in why["br-1"] and "fit should be" in why["br-2"] and "waits should be ['pilot']" in why["br-4"] and "0 mails" in why["br-5"] and "same_words_twice" in why["br-6"]
    text = (tmp_path / "report.json").read_text(encoding="utf-8")
    assert json.loads(text) == result and str(tmp_path) not in text and "/Users/" not in text


@needs_the_old_version
def test_a_cap_ends_it_and_both_versions_have_had_their_turn(tmp_path):
    result = old_and_new.compare(tmp_path / "report.json", rounds=3, models="fake-hard", only=tuple(FIRST), calls=34, work=tmp_path / "work", at_once=1)
    old, new = result["versions"]["old"], result["versions"]["new"]
    assert "34 calls" in result["stopped"] and result["calls"] == 34, result["stopped"]
    assert old["runs"] >= 6 and new["runs"] >= 6 and old["runs"] + new["runs"] < 36


def test_real_money_needs_a_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(old_and_new, "_play", lambda *_: pytest.fail("nothing may be played"))
    assert old_and_new.main(["--out", str(tmp_path / "x.json"), "--models", "openrouter"]) == 2


@needs_the_old_version
def test_the_cases_of_the_second_run_against_the_version_that_made_them(tmp_path):
    result = old_and_new.compare(tmp_path / "report.json", rounds=1, models="fake-hard", only=tuple(SECOND), old="192633e", work=tmp_path / "work")
    old, new = result["versions"]["old"], result["versions"]["new"]
    assert len(SECOND) == 8 and set(old["cases"].values()) == {"0/1"} and set(new["cases"].values()) == {"1/1"}, [(run["version"], run["case"], run["reason"]) for run in result["runs"]]
    assert old["commit"] == "192633e" and result["paid_usd"] == 0


def test_the_old_version_can_be_named():
    assert old_and_new.parse_args(["--out", "x.json"]).old == old_and_new.OLD and old_and_new.parse_args(["--out", "x.json", "--old", "192633e"]).old == "192633e"
