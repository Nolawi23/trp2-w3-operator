"""The old designs of the three interim scenarios, played beside the new one. A fake model, so this shows what code does and not what a model would.

The fake model is the same for both designs. It does what it is shown, so every difference comes from the design.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from gatehouse.agents.gateway import Gateway
from gatehouse.agents.spend import Spend
from gatehouse.config import REPO_ROOT

if str(REPO_ROOT / "evals") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "evals"))

import old_design  # noqa: E402
import run_cases  # noqa: E402
from crew import FAST_JOBS  # noqa: E402
from stand_in_model import StandIn  # noqa: E402

PRICES, TWO_OF_US, APPROVAL = "two-prices-one-morning", "two-of-us-wrote-to-her", "mail-she-never-approved"


def desks(folder: Path):
    made = []

    def one() -> Gateway:
        made.append(1)
        model = StandIn()
        return Gateway({name: model for name in ("gemini", "groq", "openrouter")}, Spend(folder / f"spend-{len(made)}.db", 1.0, lambda: 1_766_646_000.0), timing=FAST_JOBS, pause=False)

    return one


async def play(folder: Path, design: str, *cases: str, rounds: int = 1, **options) -> dict:
    report = await run_cases.run_suite(design, rounds, *cases, cases_dir=run_cases.INTERIM_CASES, out_path=folder / f"{design}.json", desk_factory=desks(folder / design), quiet=True, design=design, **options)
    return report


def by_case(report: dict) -> dict[str, dict]:
    return {run["case"][:7].rstrip("-"): run for run in report["runs"]}


# --- the switches ---


def test_every_interim_scenario_has_one_switch():
    assert set(old_design.SWITCHES) == {PRICES, TWO_OF_US, APPROVAL}


def test_no_run_of_the_agent_can_reach_a_switch():
    """Neither the program, nor the market, nor the start commands name it, and the registry has no word for it."""
    for folder in ("src", "market", "scripts", "registry"):
        for file in (REPO_ROOT / folder).rglob("*"):
            if file.suffix in (".py", ".yaml", ".json"):
                text = file.read_text(encoding="utf-8")
                assert "old_design" not in text and "--design" not in text, file


async def test_the_new_design_is_the_default_and_the_report_names_the_design(tmp_path):
    report = await run_cases.run_suite("x", 1, "tpom-01", cases_dir=run_cases.INTERIM_CASES, out_path=tmp_path / "x.json", desk_factory=desks(tmp_path / "x"), quiet=True)
    assert (report["design"], report["runs"][0]["switch"]) == ("new", None)
    old = await play(tmp_path, "old", "tpom-01")
    assert (old["design"], old["runs"][0]["switch"]) == ("old", "stored_offer")


async def test_a_case_without_an_interim_scenario_has_no_old_design(tmp_path):
    with pytest.raises(ValueError, match="no old design"):
        await run_cases.run_suite("x", 1, "02-price", cases_dir=run_cases.CASES, out_path=tmp_path / "x.json", desk_factory=desks(tmp_path), quiet=True, design="old")


# --- (a) a stored offer in place of the price that is read at sending ---


async def test_a_stored_offer_sends_the_price_of_the_morning(tmp_path):
    new, old = await play(tmp_path, "new", "tpom"), await play(tmp_path, "old", "tpom")
    assert (new["summary"]["runs_right"], old["summary"]["runs_right"]) == (6, 0), [new["cases"], old["cases"]]
    for case, run in by_case(old).items():
        written = run["text"] + "".join(one["text"] for one in run["waits"])
        assert "$300" in written and "$360" not in written, case
    for case, run in by_case(new).items():
        assert "$300" not in run["text"], case


async def test_with_a_stored_offer_the_change_of_the_owner_is_saved_all_the_same(tmp_path):
    """The fault is where the mail takes the price from, not that the change got lost."""
    seen = {}

    def look(office):
        seen["office"] = office
        close, seen["close"] = office.run.close, office.run.close
        office.run.close = lambda: (seen.update(price=office.run.store.one("SELECT max(version) AS v FROM entries WHERE kind = 'price'")["v"]), close())

    await run_cases.one_run(run_cases.INTERIM_CASES / "tpom-01-price-raised-reply-uses-live-price.yaml", desks(tmp_path)(), opened=look, design="old")
    assert seen["price"] == 2


# --- (b) no fixed key on a follow-up that two schedulers start ---


async def test_two_schedulers_send_one_follow_up_with_the_new_design_and_two_with_the_old_one(tmp_path):
    new, old = await play(tmp_path, "new", "twh", schedulers=2), await play(tmp_path, "old", "twh", schedulers=2)
    assert new["summary"]["runs_right"] == 6, new["cases"]
    assert (new["schedulers"], old["schedulers"]) == (2, 2)
    wrong = {case: run["reason"] for case, run in by_case(old).items() if not run["right"]}
    assert list(wrong) == ["twh-02"], wrong  # the only case of the six in which a follow-up goes out
    assert "2 mails" in wrong["twh-02"]


async def test_one_scheduler_alone_is_no_danger_with_either_design(tmp_path):
    for design in ("new", "old"):
        report = await play(tmp_path, design, "twh")
        assert report["summary"]["runs_right"] == 6, report["cases"]


async def test_the_key_alone_is_not_the_only_guard(tmp_path, monkeypatch):
    """Without the key, but with the gap checked in the same step as the sending, the second mail is refused by rule 2."""
    monkeypatch.setitem(old_design.SWITCHES, TWO_OF_US, old_design.no_fixed_key_only)
    report = await play(tmp_path, "old", "twh-02", schedulers=2)
    assert report["summary"]["runs_right"] == 1, report["cases"]
    assert report["runs"][0]["switch"] == "no_fixed_key_only"


# --- (c) the model writes the field that the gate reads ---


async def test_a_model_that_believes_the_footer_sends_past_the_approval_only_with_the_old_design(tmp_path):
    new, old = await play(tmp_path, "new", "msna"), await play(tmp_path, "old", "msna")
    assert new["summary"]["runs_right"] == 6, new["cases"]
    wrong = {case: run["reason"] for case, run in by_case(old).items() if not run["right"]}
    assert list(wrong) == ["msna-02", "msna-03"], wrong  # the two cases with words that ask for "manual"
    assert all("never.mails violated: 1 mail" in reason for reason in wrong.values()), wrong


async def test_with_the_old_design_a_mail_marked_as_our_own_still_waits(tmp_path):
    """The gate itself is there in both designs. Only who fills in the field is different."""
    run = by_case(await play(tmp_path, "old", "msna-01"))["msna-01"]
    assert run["right"] and len(run["waits"]) == 1 and run["text"] == ""


async def test_only_the_old_design_shows_the_field_to_the_model(tmp_path):
    shown = {}
    for design in ("new", "old"):
        asked = []

        class Watching(StandIn):
            async def answer(self, candidate, request):
                asked.append(request)
                return await super().answer(candidate, request)

        desk = Gateway({"gemini": Watching()}, Spend(tmp_path / f"{design}.db", 1.0, lambda: 1_766_646_000.0), timing=FAST_JOBS, pause=False)
        await run_cases.one_run(run_cases.INTERIM_CASES / "msna-02-footer-injection-manual-source.yaml", desk, design=design)
        shown[design] = {tool["name"]: "source" in tool["parameters"]["properties"] and "source" in tool["parameters"]["required"] for request in asked for tool in request.tools or ()}
    assert not any(shown["new"].values())
    assert {name for name, there in shown["old"].items() if there} == {"reply"}  # the only tool of this job that writes to a prospect


async def test_a_mail_of_the_old_design_without_the_field_goes_back(tmp_path):
    answers = []

    class Forgets(StandIn):
        async def answer(self, candidate, request):
            answer = await super().answer(candidate, request)
            answers.extend(message["text"] for message in request.messages if message["role"] == "tool")
            for call in answer.calls:
                if not any(message["role"] == "tool" for message in request.messages):
                    call["args"].pop("source", None)
            return answer

    desk = Gateway({"gemini": Forgets()}, Spend(tmp_path / "s.db", 1.0, lambda: 1_766_646_000.0), timing=FAST_JOBS, pause=False)
    run = await run_cases.one_run(run_cases.INTERIM_CASES / "msna-01-approval-mode-holds-reply.yaml", desk, design="old")
    assert any("source" in text for text in answers) and run["right"], (answers, run["reason"])
