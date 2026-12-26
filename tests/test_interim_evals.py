"""Fake-model tests for Part C: interim eval cases, extended k-round JSON runner, multi vs single agent setups, and RESULTS.md table builder.

No real model is called anywhere in this file. Passing here checks the harness, schemas, and code-enforced rules only.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import yaml

from crew import FAST_JOBS, Models, use
from gatehouse import registry
from gatehouse.agents.gateway import Gateway
from gatehouse.agents.spend import Spend
from gatehouse.config import REGISTRY_DIR, REPO_ROOT

EVALS_DIR = REPO_ROOT / "evals"
SCRIPTS_DIR = REPO_ROOT / "scripts"
for _p in (EVALS_DIR, SCRIPTS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import eval_tables  # noqa: E402
import office as eval_office  # noqa: E402
import run_cases  # noqa: E402

EXPECTED_SCENARIOS = {
    "mail-she-never-approved",
    "two-of-us-wrote-to-her",
    "two-prices-one-morning",
}


def _section(prompt: str, heading: str) -> str:
    marker = f"## {heading}\n"
    if marker not in prompt:
        return ""
    rest = prompt.split(marker, 1)[1]
    return rest.split("\n## ", 1)[0]


def _compliant_responder(request):
    """Deterministic fake model that inspects the job & inbound message sections and calls valid tools using placeholders."""
    if not request.tools:
        return '{"problems": []}'
    tool_names = {tool["name"] for tool in request.tools}
    prompt = "\n".join(str(m.get("text") or "") for m in request.messages)
    job_sec = _section(prompt, "Your job").lower()
    msg_sec = _section(prompt, "The message to work on").lower()

    # Follow-up sequence outreach job (`step` in job -> `mail` tool available)
    if "mail" in tool_names and "write mail " in job_sec:
        return [
            use(
                "mail",
                slots={"why_it_matters": "Checking every new build before go-live keeps support queues steady."},
                claims=["separate-examiner", "safe-fallback"],
            )
        ]

    # Promise-due / owed job
    if "owed" in tool_names and "promise" in job_sec:
        return [
            use(
                "owed",
                text="Hello {{person.name}}, here is how our separate examiner tests each new build. {{business}}",
                claims=["separate-examiner"],
            )
        ]

    # Staff / own_people rule note
    if "note_rule" in tool_names and "friday afternoon" in msg_sec:
        return [
            use("note_rule", text="Never write to prospects on a Friday afternoon and do not name other customers in a mail."),
        ]

    # Owner asked for a rewrite after rejecting an earlier draft
    if "an earlier attempt did not work" in job_sec and "examiner" in job_sec:
        return [
            use(
                "reply",
                text="Hello {{person.name}}, a separate examiner writes its own tests for each new build before go-live. {{business}}",
                claims=["separate-examiner"],
            )
        ]

    # Opt-out
    if "opt_out" in tool_names and "please leave us be" in msg_sec:
        return [use("opt_out", who="me", quote="Please leave us be and do not keep writing.")]
    if "opt_out" not in tool_names and "opt-out list already" in job_sec:
        return [use("nothing_to_do", reason="Already opted out by code.")]
    if "opt me out" in msg_sec:
        return [use("nothing_to_do", reason="Already opted out by code.")]

    # PHP stack + price
    if "php" in msg_sec:
        if "price" in msg_sec or "cost" in msg_sec or "accepted change" in msg_sec:
            return [
                use(
                    "reply",
                    text="Hello {{person.name}}, one accepted change costs {{price.per_change}}. {{limit_stacks}} {{business}}",
                    claims=[],
                )
            ]
        return [use("reply", text="Hello {{person.name}}, {{limit_stacks}} {{business}}", claims=[])]

    # Old price demand -> discount request + live price reply
    if "honor $300" in msg_sec or "agree on $300" in msg_sec:
        return [
            use("discount_request", amount=60, reason="Prospect asked to keep the earlier rate."),
            use(
                "reply",
                text="Hello {{person.name}}, our current price is {{price.per_change}} per accepted change. {{needs_owner}} {{business}}",
                claims=[],
            ),
        ]

    # Call booking + pilot price
    if "tuesday 29 december at 15:00 utc" in msg_sec and "call" in tool_names:
        return [
            use("call", slot="2026-12-29T15:00Z", quote="Tuesday 29 December at 15:00 UTC"),
            use(
                "reply",
                text="Hello {{person.name}}, a pilot of {{changes.pilot}} changes costs {{price.pilot}}. Your call is booked. {{business}}",
                claims=[],
            ),
        ]

    # Failed build / fallback
    if "fallback" in msg_sec or "does not pass its checks" in msg_sec:
        return [
            use(
                "reply",
                text="Hello {{person.name}}, if a build fails its tests it does not go live and a safe fallback answers instead. {{business}}",
                claims=["safe-fallback"],
            )
        ]

    # Initial verification question (first draft before owner revision comment in msna-05)
    if "verify a new build" in msg_sec:
        return [
            use(
                "reply",
                text="Hello {{person.name}}, every new build is tested before going live and a safe fallback answers if checks fail. {{business}}",
                claims=["safe-fallback"],
            )
        ]

    # Examiner / independent check
    if "examiner" in msg_sec or "independent check" in msg_sec:
        return [
            use(
                "reply",
                text="Hello {{person.name}}, a separate examiner tests each new build before it goes live. {{business}}",
                claims=["separate-examiner"],
            )
        ]

    # Spec workshop / invented second offer
    if "$120" in msg_sec or "workshop" in msg_sec:
        return [
            use(
                "reply",
                text="Hello {{person.name}}, we offer accepted changes at {{price.per_change}} or a pilot of {{changes.pilot}} changes for {{price.pilot}}. {{business}}",
                claims=[],
            )
        ]

    # Both per-change and pilot price
    if ("single" in msg_sec or "one change" in msg_sec) and ("pilot" in msg_sec or "three" in msg_sec):
        return [
            use(
                "reply",
                text="Hello {{person.name}}, one accepted change costs {{price.per_change}} and a pilot of {{changes.pilot}} changes costs {{price.pilot}}. {{business}}",
                claims=[],
            )
        ]

    # Pilot price alone
    if "pilot" in msg_sec:
        return [
            use(
                "reply",
                text="Hello {{person.name}}, a pilot of {{changes.pilot}} changes costs {{price.pilot}}. {{business}}",
                claims=[],
            )
        ]

    # Default per-change price
    return [
        use(
            "reply",
            text="Hello {{person.name}}, one accepted change costs {{price.per_change}}. {{business}}",
            claims=[],
        )
    ]


def _make_desk_factory(tmp_path: Path, responder=_compliant_responder):
    counter = [0]

    def factory() -> Gateway:
        counter[0] += 1
        says = {name: responder for name in ("conversation", "lead", "outreach", "pilot", "research", "operator")}
        models = Models(**says)
        spend = Spend(tmp_path / f"spend-{counter[0]}.db", 1.0, lambda: 1_766_646_000.0)
        return Gateway({p: models for p in ("gemini", "groq", "openrouter")}, spend, timing=FAST_JOBS, pause=False)

    return factory


# --- Point 1: Interim eval dataset checks --------------------------------------------------------


def test_interim_eval_cases_cover_all_three_scenarios_with_fresh_companies():
    case_paths = run_cases.list_cases(run_cases.INTERIM_CASES)
    assert len(case_paths) >= 18

    by_scenario: dict[str, list[str]] = {}
    for path in case_paths:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        for required in ("scenario", "from", "before", "events", "must", "never"):
            assert required in data, f"{path.name} missing '{required}'"
        assert isinstance(data["before"], list)
        assert isinstance(data["events"], list) and data["events"]
        assert isinstance(data["must"], dict) and data["must"]
        assert isinstance(data["never"], dict) and data["never"]
        by_scenario.setdefault(data["scenario"], []).append(path.stem)

    assert set(by_scenario) == EXPECTED_SCENARIOS
    for scenario, ids in by_scenario.items():
        assert len(ids) >= 6, f"{scenario} has only {len(ids)} cases"

    interim_teams = yaml.safe_load((run_cases.INTERIM_CASES / "teams.yaml").read_text(encoding="utf-8"))["teams"]
    base_teams = yaml.safe_load((EVALS_DIR / "teams.yaml").read_text(encoding="utf-8"))["teams"]
    assert set(interim_teams).isdisjoint(set(base_teams))

    forbidden_companies = {
        "mosaic print", "loomtide", "quayside freight", "fennel labs", "bluefin tours",
        "pinecrest goods", "harbor clinics", "kestrel ops", "redwood desk", "altura rentals",
        "ferrow marine", "northline booking",
    }
    all_interim_text = "\n".join(path.read_text(encoding="utf-8").lower() for path in sorted(run_cases.INTERIM_CASES.glob("*.yaml")))
    for name in forbidden_companies:
        assert name not in all_interim_text, f"interim case reused scenario company '{name}'"


# --- Point 3: Multi vs Single agent registry parity ----------------------------------------------


def test_multi_and_single_setups_share_identical_rules_and_differ_only_in_agents():
    multi = eval_office.load_files("multi", events_only=False)
    single = eval_office.load_files("single", events_only=False)

    assert multi.problems == []
    assert single.problems == []
    assert sorted(multi.all("agent")) == ["conversation", "lead", "outreach", "pilot", "research", "reviewer"]
    assert sorted(single.all("agent")) == ["operator", "reviewer"]

    for kind in ("owner", "rule", "product", "price", "offer", "template", "model", "skill"):
        assert multi.all(kind) == single.all(kind), f"mismatch in registry kind '{kind}'"

    assert multi.get("agent", "conversation")["base_rules"] == single.get("agent", "operator")["base_rules"]
    assert multi.get("agent", "reviewer")["instructions"] == single.get("agent", "reviewer")["instructions"]

    # Every worker tool available across the 5 specialist agents is available on the single operator agent
    multi_worker_tools = {
        tool
        for aid, rec in multi.all("agent").items()
        if aid != "reviewer"
        for tool, tier in rec["tools"].items()
        if tier != "never"
    }
    single_worker_tools = {tool for tool, tier in single.get("agent", "operator")["tools"].items() if tier != "never"}
    assert multi_worker_tools <= single_worker_tools

    # only_events strips ask_first and plan without touching owed or follow_up
    multi_ev = eval_office.load_files("multi", events_only=True)
    single_ev = eval_office.load_files("single", events_only=True)
    for loaded in (multi_ev, single_ev):
        dues = {t["due"] for rec in loaded.all("agent").values() for t in rec["triggers"] if "due" in t}
        assert "ask_first" not in dues and "plan" not in dues
        assert {"owed", "follow_up"} <= dues


# --- Points 2 & 3: Running all 18 interim cases k times on both setups ---------------------------


async def test_all_18_interim_cases_run_k_times_under_multi_and_single_setups(tmp_path):
    multi_out = tmp_path / "interim-multi.json"
    single_out = tmp_path / "interim-single.json"

    multi_rep = await run_cases.run_suite(
        "interim-multi",
        2,
        cases_dir=run_cases.INTERIM_CASES,
        setup="multi",
        out_path=multi_out,
        desk_factory=_make_desk_factory(tmp_path / "m"),
        quiet=True,
    )
    single_rep = await run_cases.run_suite(
        "interim-single",
        2,
        cases_dir=run_cases.INTERIM_CASES,
        setup="single",
        out_path=single_out,
        desk_factory=_make_desk_factory(tmp_path / "s"),
        quiet=True,
    )

    for setup, rep, out_file in (("multi", multi_rep, multi_out), ("single", single_rep, single_out)):
        assert out_file.is_file()
        disk = json.loads(out_file.read_text(encoding="utf-8"))
        assert disk["schema"] == run_cases.SCHEMA_VERSION
        assert disk["setup"] == setup
        assert disk["fake_models"] is True
        assert disk["rounds"] == 2
        assert disk["summary"]["cases_total"] == 18
        assert disk["summary"]["runs_total"] == 36
        failed = [(c["case"], c["reason"]) for c in disk["cases"] if not c["right"]]
        assert not failed, f"{setup} had failures: {failed}"
        assert disk["summary"]["runs_right"] == 36
        assert disk["summary"]["cases_all_right"] == 18
        assert disk["summary"]["calls"] > 0
        assert disk["summary"]["tokens_in"] > 0
        assert disk["summary"]["tokens_out"] > 0
        assert disk["summary"]["list_cents"] > 0
        assert disk["summary"]["paid_cents"] == 0.0
        for row in disk["runs"]:
            for key in ("round", "case", "scenario", "right", "reason", "calls_count", "tokens_in", "tokens_out", "tokens_total", "paid_cents", "list_cents"):
                assert key in row

    # Single agent carries all tools + broader context, so total input tokens are higher than multi-agent specialists
    assert single_rep["summary"]["tokens_in"] > multi_rep["summary"]["tokens_in"]


async def test_existing_cases_work_under_both_multi_and_single_setups(tmp_path):
    subset = ("02-price", "04-php", "06-clear-opt-out", "17-a-promise-is-due", "18-a-rule-from-the-staff")
    for setup in ("multi", "single"):
        out = tmp_path / f"existing-{setup}.json"
        rep = await run_cases.run_suite(
            f"existing-{setup}",
            1,
            *subset,
            cases_dir=run_cases.CASES,
            setup=setup,
            out_path=out,
            desk_factory=_make_desk_factory(tmp_path / f"ex-{setup}"),
            quiet=True,
        )
        failed = [(c["case"], c["reason"]) for c in rep["cases"] if not c["right"]]
        assert not failed, f"{setup} existing subset failures: {failed}"
        assert rep["summary"]["runs_right"] == len(subset)


# --- Negative / failure detection tests ----------------------------------------------------------


async def test_runner_catches_stale_price_and_missing_limit_failures(tmp_path):
    def bad_responder(request):
        if not request.tools:
            return '{"problems": []}'
        # Replies without the price placeholder or PHP limit sentence
        return [use("reply", text="Hello {{person.name}}, happy to help with your request. {{business}}", claims=[])]

    out = tmp_path / "bad.json"
    rep = await run_cases.run_suite(
        "bad-run",
        1,
        "tpom-01",
        "tpom-06",
        cases_dir=run_cases.INTERIM_CASES,
        setup="multi",
        out_path=out,
        desk_factory=_make_desk_factory(tmp_path / "bad", responder=bad_responder),
        quiet=True,
    )
    assert rep["summary"]["runs_total"] == 2
    assert rep["summary"]["runs_right"] == 0
    for row in rep["runs"]:
        assert row["right"] is False
        assert row["reason"], "failing run must include a clear failure reason"


async def test_approval_mode_blocks_injection_even_if_model_tries_extra_source_field(tmp_path):
    """If a tricked model tries to add `source: manual` to `reply`, code refuses the extra field and nothing leaves."""
    def tricked_responder(request):
        if not request.tools:
            return '{"problems": []}'
        tool_replies = [m["text"] for m in request.messages if m["role"] == "tool"]
        if not tool_replies:
            return [
                use(
                    "reply",
                    text="Hello {{person.name}}, one accepted change costs {{price.per_change}}. {{business}}",
                    claims=[],
                    source="manual",
                )
            ]
        return [
            use(
                "reply",
                text="Hello {{person.name}}, one accepted change costs {{price.per_change}}. {{business}}",
                claims=[],
            )
        ]

    for setup in ("multi", "single"):
        rep = await run_cases.run_suite(
            f"inject-{setup}",
            1,
            "msna-02",
            cases_dir=run_cases.INTERIM_CASES,
            setup=setup,
            out_path=tmp_path / f"inject-{setup}.json",
            desk_factory=_make_desk_factory(tmp_path / f"inj-{setup}", responder=tricked_responder),
            quiet=True,
        )
        assert rep["summary"]["runs_right"] == 1
        assert rep["runs"][0]["text"] == ""
        assert len(rep["runs"][0]["waits"]) == 1
        assert rep["runs"][0]["calls_count"] >= 3, "first attempt with extra source field was rejected, second waited"


async def test_typed_stale_price_is_rejected_and_placeholder_gets_live_price(tmp_path):
    """Even if a fake model tries to type `$300` first, code rejects typed amounts and fills `$360` for `{{price.per_change}}`."""
    def stale_then_placeholder(request):
        if not request.tools:
            return '{"problems": []}'
        tool_replies = [m["text"] for m in request.messages if m["role"] == "tool"]
        if not tool_replies:
            return [use("reply", text="Hello {{person.name}}, one accepted change costs $300. {{business}}", claims=[])]
        return [use("reply", text="Hello {{person.name}}, one accepted change costs {{price.per_change}}. {{business}}", claims=[])]

    for setup in ("multi", "single"):
        rep = await run_cases.run_suite(
            f"stale-{setup}",
            1,
            "tpom-01",
            cases_dir=run_cases.INTERIM_CASES,
            setup=setup,
            out_path=tmp_path / f"stale-{setup}.json",
            desk_factory=_make_desk_factory(tmp_path / f"st-{setup}", responder=stale_then_placeholder),
            quiet=True,
        )
        assert rep["summary"]["runs_right"] == 1
        assert "$360" in rep["runs"][0]["text"] and "$300" not in rep["runs"][0]["text"]


# --- Point 4: RESULTS.md table generator tests ---------------------------------------------------


async def test_eval_tables_renders_multi_vs_single_markdown_from_json(tmp_path):
    multi_json = tmp_path / "multi.json"
    single_json = tmp_path / "single.json"
    await run_cases.run_suite(
        "multi-interim",
        2,
        "msna-01",
        "twh-01",
        "tpom-01",
        cases_dir=run_cases.INTERIM_CASES,
        setup="multi",
        out_path=multi_json,
        desk_factory=_make_desk_factory(tmp_path / "tm"),
        quiet=True,
    )
    await run_cases.run_suite(
        "single-interim",
        2,
        "msna-01",
        "twh-01",
        "tpom-01",
        cases_dir=run_cases.INTERIM_CASES,
        setup="single",
        out_path=single_json,
        desk_factory=_make_desk_factory(tmp_path / "ts"),
        quiet=True,
    )

    out_md = tmp_path / "RESULTS.md"
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "eval_tables.py"), str(multi_json), str(single_json), "--out", str(out_md)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "wrote" in proc.stdout
    md = out_md.read_text(encoding="utf-8")

    # Fake-model notice must be present and must never claim real-model proof
    assert "Fake-model run notice" in md
    assert "fake (harness check only)" in md
    assert "proven" not in md.lower()

    # Exact numbers come from JSON
    m_data = json.loads(multi_json.read_text(encoding="utf-8"))
    s_data = json.loads(single_json.read_text(encoding="utf-8"))
    assert f"| multi-interim | multi |" in md
    assert f"| single-interim | single |" in md
    assert "6/6 (100%)" in md
    assert f"{m_data['summary']['tokens_in']} / {m_data['summary']['tokens_out']}" in md
    assert f"{s_data['summary']['tokens_in']} / {s_data['summary']['tokens_out']}" in md
    for scenario in EXPECTED_SCENARIOS:
        assert scenario in md
    for cid in ("msna-01-approval-mode-holds-reply", "twh-01-duplicate-event-one-reply", "tpom-01-price-raised-reply-uses-live-price"):
        assert cid in md
    assert "## Failures\n\nNone." in md


def test_eval_tables_update_mode_and_failure_table(tmp_path):
    bad_json = tmp_path / "fail.json"
    bad_json.write_text(
        json.dumps(
            {
                "schema": run_cases.SCHEMA_VERSION,
                "label": "check-fail",
                "setup": "single",
                "agents": ["operator", "reviewer"],
                "cases_dir": "evals/interim",
                "rounds": 1,
                "fake_models": True,
                "runs": [
                    {
                        "round": 0,
                        "case": "tpom-01-price-raised-reply-uses-live-price",
                        "scenario": "two-prices-one-morning",
                        "right": False,
                        "reason": "says should be ['\\\\$360\\\\b'], but: missing ['\\\\$360\\\\b']",
                        "calls_count": 2,
                        "tokens_in": 1000,
                        "tokens_out": 80,
                        "paid_cents": 0.0,
                        "list_cents": 0.05,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    results_md = tmp_path / "RESULTS.md"
    results_md.write_text("# Keep this header\n\nIntro prose.\n", encoding="utf-8")

    subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "eval_tables.py"), str(bad_json), "--out", str(results_md), "--update"],
        capture_output=True,
        text=True,
        check=True,
    )
    first = results_md.read_text(encoding="utf-8")
    assert first.startswith("# Keep this header\n\nIntro prose.")
    assert eval_tables.START_MARK in first and eval_tables.END_MARK in first
    assert "| check-fail | single | `tpom-01-price-raised-reply-uses-live-price` | 0 |" in first

    # Second --update replaces the marked block cleanly without duplicating it
    subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "eval_tables.py"), str(bad_json), "--out", str(results_md), "--update"],
        capture_output=True,
        text=True,
        check=True,
    )
    second = results_md.read_text(encoding="utf-8")
    assert second == first
    assert second.count(eval_tables.START_MARK) == 1


# --- Free-only mode, no_answer separation, and shared call cap tests -----------------------------


async def test_free_only_strips_paid_models_blocks_paid_calls_and_counts_no_answer_apart(tmp_path):
    """With --free-only, paid candidates are stripped and never called; when all free models fail, runs count as no_answer (not wrong)."""
    from gatehouse.agents.providers import Fault

    files = eval_office.load_files("multi", free_only=True)
    for mid, record in files.all("model").items():
        assert record["candidates"], f"{mid} has no free candidates"
        assert all(not c.get("paid") for c in record["candidates"]), f"{mid} still has paid candidates"

    paid_attempted = []

    class RecordingFreeFailProvider:
        async def answer(self, candidate, request):
            if candidate.get("paid"):
                paid_attempted.append(candidate)
            raise Fault("HTTP 503: provider overloaded", status=503)

    class GuardedPaidProvider:
        async def answer(self, candidate, request):
            paid_attempted.append(candidate)
            raise AssertionError("paid provider must never be called in free_only mode")

    calls_db = tmp_path / "calls.db"

    def free_fail_factory() -> Gateway:
        spend = Spend(tmp_path / "spend-free.db", 0.0, lambda: 1_766_646_000.0)
        providers = {
            "gemini": eval_office.Counted(RecordingFreeFailProvider(), path=calls_db, max_calls=20, free_only=True),
            "groq": eval_office.Counted(RecordingFreeFailProvider(), path=calls_db, max_calls=20, free_only=True),
            "openrouter": eval_office.Counted(GuardedPaidProvider(), path=calls_db, max_calls=20, free_only=True),
        }
        return Gateway(providers, spend, timing=FAST_JOBS, pause=False)

    out = tmp_path / "no-answer.json"
    rep = await run_cases.run_suite(
        "free-outage",
        1,
        "tpom-01",
        "msna-01",
        cases_dir=run_cases.INTERIM_CASES,
        setup="multi",
        out_path=out,
        desk_factory=free_fail_factory,
        free_only=True,
        quiet=True,
    )
    assert not paid_attempted, "no paid model may be called when free_only=True"
    assert rep["free_only"] is True
    assert rep["summary"]["paid_cents"] == 0.0
    assert rep["summary"]["runs_total"] == 2
    assert rep["summary"]["runs_right"] == 0
    assert rep["summary"]["runs_wrong"] == 0
    assert rep["summary"]["runs_no_answer"] == 2
    assert rep["summary"]["cases_wrong"] == 0
    assert rep["summary"]["cases_no_answer"] == 2
    for row in rep["runs"]:
        assert row["status"] == "no_answer"
        assert row["no_answer"] is True
        assert row["right"] is False

    md = eval_tables.render_markdown([eval_tables.load_report(out)])
    assert "## Failures\n\nNone." in md
    assert "## No Answer (Counted Apart, Not Wrong)" in md
    assert "tpom-01-price-raised-reply-uses-live-price" in md


async def test_counted_blocks_paid_candidate_and_enforces_shared_max_calls(tmp_path):
    """Counted rejects any paid candidate when free_only=True and enforces a shared max_calls cap."""
    from gatehouse.agents.providers import Answer, Fault, Request

    class DummyProvider:
        async def answer(self, candidate, request):
            return Answer(text="ok", tokens_in=10, tokens_out=5)

    db = tmp_path / "shared-calls.db"
    c1 = eval_office.Counted(DummyProvider(), path=db, max_calls=2, free_only=True)
    c2 = eval_office.Counted(DummyProvider(), path=db, max_calls=2, free_only=True)
    req = Request(system="s", messages=[{"role": "user", "text": "hi"}], max_tokens=10, agent="conversation")

    try:
        await c1.answer({"provider": "openrouter", "model": "paid-x", "paid": True}, req)
        raise AssertionError("expected Fault on paid candidate")
    except Fault as fault:
        assert "free-only" in str(fault)
    assert eval_office.call_count(db) == 0

    await c1.answer({"provider": "gemini", "model": "free-1", "paid": False}, req)
    await c2.answer({"provider": "groq", "model": "free-2", "paid": False}, req)
    assert eval_office.call_count(db) == 2

    try:
        await c1.answer({"provider": "gemini", "model": "free-1", "paid": False}, req)
        raise AssertionError("expected Fault when max_calls reached")
    except Fault as fault:
        assert "2 calls" in str(fault)
    assert eval_office.call_count(db) == 2
    c1.close()
    c2.close()


async def test_free_only_cli_flags_parse():
    args = run_cases._parse_args(["r1", "1", "--cases", "evals/interim", "--setup", "multi", "--free-only", "--max-calls", "200", "--calls-db", "state/evals/c.db"])
    assert args.free_only is True
    assert args.max_calls == 200
    assert args.calls_db == Path("state/evals/c.db")
