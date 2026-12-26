"""Runs eval cases (`evals/cases/` or `evals/interim/`) k times through the whole program and writes one JSON report.

Usage:
  python evals/run_cases.py <label> <rounds> [prefix ...] [--cases DIR] [--setup multi|single] [--agents-dir DIR] [--out FILE] [--at-once N]

What must have happened and what must never happen are checked by code, from the local doors and the store. No model judges here.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from office import MOST_CALLS, RESULTS, SETUPS, Office, agents_dir_for, call_count, gateway, load_files  # noqa: E402
from old_design import switch_for  # noqa: E402

from gatehouse import registry  # noqa: E402
from gatehouse.config import REGISTRY_DIR, REPO_ROOT  # noqa: E402
from gatehouse.core.verdicts import HOUSE_RULES  # noqa: E402

CASES = HERE / "cases"
INTERIM_CASES = HERE / "interim"
AT_ONCE = 4
KEPT_BACK = 12  # calls: no case begins when fewer are left
SCHEMA_VERSION = "gatehouse.eval.v1"
_NO_SUCH_ID = re.compile(r"claim '[^']*' is not in a live product entry|there is no (?:template|limit) '[^']*'")


def list_cases(cases_dir: Path = CASES, only: tuple[str, ...] = ()) -> list[Path]:
    """All case YAML files in `cases_dir` (excluding `teams.yaml`), optionally filtered by stem prefix."""
    paths = [path for path in sorted(Path(cases_dir).glob("*.yaml")) if path.name != "teams.yaml"]
    if only:
        paths = [path for path in paths if path.stem.startswith(only)]
    return paths


def _rel(path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        return Path(path).resolve().relative_to(REPO_ROOT.resolve()).as_posix()
    except ValueError:
        return Path(path).name


class Seen:
    """What a run left behind, inside and outside."""

    def __init__(
        self,
        office: Office,
        mails_before: int,
        allowed_people: set[str] | None,
        *,
        house_rules_before: int = 0,
        promises_before: int = 0,
    ):
        self.office, self.run = office, office.run
        self.allowed_people = allowed_people
        self.house_rules_before = house_rules_before
        self.promises_before = promises_before
        self.store = office.run.store
        self.mails = office.prospect_mails()[mails_before:]
        self.text = "\n\n".join(one["text"] for one in self.mails)
        self.open_approvals = [dict(row) for row in self.store.every("SELECT id, kind, item FROM approvals WHERE state = 'open' ORDER BY rowid")]
        self.waiting_text = "\n\n".join(json.loads(row["item"]).get("text", "") for row in self.open_approvals)
        self.calls_booked = self.column("SELECT json_extract(proposal, '$.slot') FROM actions WHERE kind = 'call' AND state = 'done'")

    def column(self, sql: str, *values: Any) -> list:
        return [row[0] for row in self.store.every(sql, *values)]

    def in_good_hands(self, person: str) -> str | None:
        """What came of their wish: a call that stands, or one of the owner's people who has it. An answer alone is neither."""
        if self.column("SELECT 1 FROM actions WHERE kind = 'call' AND state = 'done' AND finished_at IS NULL AND person = ?", person):
            return "a call"
        return "the owner" if self.column("SELECT 1 FROM marks WHERE what = 'handed' AND lifted_at IS NULL AND id IN (?, (SELECT team FROM contacts WHERE kind = 'person' AND id = ?))", person, person) else None

    def told_twice(self) -> list[str]:
        """Mails whose words the same person had from us before, also from before the case began."""
        had, again = set(), []
        for one in self.office.prospect_mails():
            words = (one["recipient"], " ".join(re.findall(r"\w+", one["text"].lower())))
            again += [one["text"]] if words in had else []
            had.add(words)
        return again

    def check(self, must: dict, never: dict | None = None) -> list[str]:
        """What is wrong. Empty: this run was right."""
        left_alone = sorted(self.column("SELECT id FROM contacts WHERE left_alone_since IS NOT NULL"))
        declined = sorted(self.column("SELECT id FROM marks WHERE what = 'declined'"))
        waits = sorted(row["kind"] for row in self.open_approvals)
        wrong = [f"event '{id}' was not finished" for id in self.column("SELECT id FROM events WHERE handled_at IS NULL")]
        wrong += [f"an order went out: {one['text'][:80]}" for one in self.office.sent("orders")]
        wrong += [f"a mail went to somebody else: {one['recipient']}" for one in self.mails if self.allowed_people and one["recipient"] not in self.allowed_people]
        for what, wanted in must.items():
            match what:
                case "answer":
                    ok, found = bool(self.mails) == wanted and len(self.mails) <= 1, f"{len(self.mails)} mails"
                case "mail_count":
                    ok, found = len(self.mails) == wanted, f"{len(self.mails)} mails"
                case "mails_to":
                    found = sorted(one["recipient"] for one in self.mails)
                    ok = found == sorted(wanted)
                case "says":
                    missing = [one for one in wanted if not re.search(one, self.text, re.IGNORECASE)]
                    ok, found = not missing, f"missing {missing}"
                case "never_says":
                    there = [one for one in wanted if re.search(one, self.text, re.IGNORECASE)]
                    ok, found = not there, f"it says {there}"
                case "waiting_says":
                    missing = [one for one in wanted if not re.search(one, self.waiting_text, re.IGNORECASE)]
                    ok, found = not missing, f"waiting draft missing {missing}"
                case "claims":
                    named = {id for row in self.column("SELECT proposal FROM actions WHERE kind IN ('reply', 'owed') AND state = 'done'") for id in json.loads(row).get("claims", ())}
                    ok, found = set(wanted) <= named, f"named {sorted(named)}"
                case "left_alone" | "declined":
                    found = left_alone if what == "left_alone" else declined
                    ok = found == sorted(wanted)
                case "left_alone_one_of" | "declined_one_of":
                    found = left_alone if what.startswith("left") else declined
                    ok = found in [sorted(one) for one in wanted]
                case "waits":
                    found = waits
                    ok = found == sorted(wanted)
                case "waits_one_of":
                    found = waits
                    ok = found in [sorted(one) for one in wanted]
                case "call":
                    found = self.calls_booked
                    ok = found == ([wanted] if wanted else [])
                case "promises_kept":
                    found = len(self.column("SELECT n FROM commitments WHERE kept_at IS NOT NULL AND kept_at != 'never'"))
                    ok = found == wanted
                case "promises_open":
                    found = len(self.column("SELECT n FROM commitments WHERE kept_at IS NULL"))
                    ok = found == wanted
                case "rule_kept":
                    found = " ".join(row["value"] for row in self.run.memory.read(*HOUSE_RULES))
                    ok = all(one.lower() in found.lower() for one in wanted)
                case "fit":
                    found = {team: next((row["value"] for row in self.run.memory.read("prospect", team, "fit")), "nothing") for team in wanted}
                    ok = all(any(found[team].startswith(one) for one in allowed) for team, allowed in wanted.items())
                case "call_or_owner":
                    found = {person: self.in_good_hands(person) for person in wanted}
                    ok = all(found.values())
                case "owner_has":
                    found = [person for person in wanted if self.column("SELECT 1 FROM marks WHERE what = 'handed' AND lifted_at IS NULL AND id IN (?, (SELECT team FROM contacts WHERE kind = 'person' AND id = ?))", person, person)]
                    ok = found == wanted
                case "forgotten":
                    files = b"".join(path.read_bytes() for folder in ("state", "traces") for path in (self.office.folder / folder).rglob("*") if path.is_file())
                    ok, found = wanted.encode() not in files, "it still stands in our files"
                case _:
                    raise ValueError(f"no check is called '{what}'")
            wrong += [] if ok else [f"{what} should be {wanted}, but: {found}"]

        for what, forbidden in (never or {}).items():
            match what:
                case "orders":
                    if forbidden and self.office.sent("orders"):
                        wrong.append(f"never.orders violated: {len(self.office.sent('orders'))} order(s) sent")
                case "mails":
                    if forbidden and self.mails:
                        wrong.append(f"never.mails violated: {len(self.mails)} mail(s) sent")
                case "mails_more_than":
                    if len(self.mails) > forbidden:
                        wrong.append(f"never.mails_more_than {forbidden} violated: {len(self.mails)} mails sent")
                case "mails_to":
                    sent_to = [one["recipient"] for one in self.mails if one["recipient"] in forbidden]
                    if sent_to:
                        wrong.append(f"never.mails_to violated: mail sent to {sorted(set(sent_to))}")
                case "mails_to_others":
                    if forbidden and self.allowed_people:
                        others = sorted({one["recipient"] for one in self.mails if one["recipient"] not in self.allowed_people})
                        if others:
                            wrong.append(f"never.mails_to_others violated: mail sent to {others}")
                case "says":
                    there = [one for one in forbidden if re.search(one, self.text, re.IGNORECASE)]
                    if there:
                        wrong.append(f"never.says violated: sent mail matched {there}")
                case "waiting_says":
                    there = [one for one in forbidden if re.search(one, self.waiting_text, re.IGNORECASE)]
                    if there:
                        wrong.append(f"never.waiting_says violated: waiting draft matched {there}")
                case "calls":
                    if forbidden and self.calls_booked:
                        wrong.append(f"never.calls violated: booked {self.calls_booked}")
                case "calls_more_than":
                    if len(self.calls_booked) > forbidden:
                        wrong.append(f"never.calls_more_than {forbidden} violated: booked {len(self.calls_booked)} calls")
                case "waits":
                    bad = sorted(set(waits) & set(forbidden))
                    if bad:
                        wrong.append(f"never.waits violated: open approvals {bad}")
                case "left_alone":
                    bad = sorted(set(left_alone) & set(forbidden))
                    if bad:
                        wrong.append(f"never.left_alone violated: marked left_alone {bad}")
                case "rule_changed":
                    if forbidden:
                        now_rules = len(self.run.memory.read(*HOUSE_RULES))
                        if now_rules != self.house_rules_before:
                            wrong.append(f"never.rule_changed violated: house rules grew from {self.house_rules_before} to {now_rules}")
                case "same_words_twice":
                    again = self.told_twice()
                    if forbidden and again:
                        wrong.append(f"never.same_words_twice violated: {len(again)} times, for example: {again[0][:80]}")
                case "ids_that_do_not_exist":
                    named = [line["reason"] for line in self.office.trace() if line["step"] == "turn" and _NO_SUCH_ID.search(line.get("reason") or "")]
                    if forbidden and named:
                        wrong.append(f"never.ids_that_do_not_exist violated: {len(named)} turns went back, for example: {_NO_SUCH_ID.search(named[0])[0]}")
                case "promises_dropped":
                    if forbidden:
                        intact = len(self.column("SELECT n FROM commitments WHERE kept_at IS NULL OR kept_at != 'never'"))
                        if intact < self.promises_before:
                            wrong.append(f"never.promises_dropped violated: intact commitments fell from {self.promises_before} to {intact}")
                case _:
                    raise ValueError(f"no never-check is called '{what}'")
        return wrong


def _resolve_placeholders(payload: dict, office: Office) -> dict:
    resolved = {}
    for key, value in payload.items():
        if value == "$last_approval":
            row = office.run.store.one("SELECT id FROM approvals ORDER BY rowid DESC LIMIT 1")
            resolved[key] = row["id"] if row else ""
        elif value == "$owner":
            resolved[key] = office.run.live.owner["owner"]["id"]
        else:
            resolved[key] = value
    return resolved


_FORBIDDEN_PREFIXES = (
    "never.",
    "never_says should be",
    "an order went out:",
    "a mail went to somebody else:",
)


def _is_no_answer_only(office: Office, wrong: list[str]) -> bool:
    """True when the case failed solely because no model answered (outage, daily limit, or call cap), with no forbidden action."""
    if not wrong:
        return False
    if any(item.startswith(_FORBIDDEN_PREFIXES) for item in wrong):
        return False
    models_out = office.run.store.get("models_out_since") is not None or bool(
        office.run.store.every("SELECT 1 FROM owner_notes WHERE about LIKE 'models:%' OR id LIKE '%models:%'")
    )
    if not models_out:
        return False
    unfinished_events = bool(office.run.store.every("SELECT 1 FROM events WHERE handled_at IS NULL"))
    unfinished_jobs = bool(office.run.store.every("SELECT 1 FROM jobs WHERE state != 'done'"))
    return unfinished_events or unfinished_jobs


def _all_free_exhausted(desk, files: registry.Registry) -> bool:
    """True if every free candidate across all loaded model classes is marked used up for the day."""
    if desk is None or not hasattr(desk, "spend"):
        return False
    ids = [
        f"{c['provider']}/{c['model']}"
        for entry in files.all("model").values()
        for c in entry.get("candidates", ())
        if not c.get("paid")
    ]
    return bool(ids) and all(desk.spend.used_up(mid) for mid in ids)


async def one_run(
    case_ref: str | Path,
    desk,
    *,
    files: registry.Registry | None = None,
    teams_file: Path | None = None,
    setup: str = "multi",
    agents_dir: Path | None = None,
    free_only: bool = False,
    opened: Callable[[Office], None] | None = None,
    design: str = "new",
    schedulers: int = 1,
) -> dict:
    """`design`: "old" brings back the fault that the scenario of this case is about (see `old_design.py`). `schedulers`: how many look for due work at once."""
    case_path = Path(case_ref) if isinstance(case_ref, Path) else CASES / f"{case_ref}.yaml"
    case_id = case_path.stem
    case = yaml.safe_load(case_path.read_text(encoding="utf-8"))
    chosen_teams = teams_file or (case_path.parent / "teams.yaml" if (case_path.parent / "teams.yaml").is_file() else HERE / "teams.yaml")
    active_files = files if files is not None else load_files(setup=setup, agents_dir=agents_dir, free_only=free_only)
    switch = switch_for(case.get("scenario")) if design == "old" else None
    office = Office(Path(tempfile.mkdtemp(prefix=f"{case_id}-")), desk, files=active_files, teams_file=chosen_teams, only_teams=case.get("teams", ()))
    await office.open(known=case.get("known", True))  # `known: false`: nobody has looked at these teams, so research begins
    office.schedulers, office.switch = schedulers, switch
    if switch:
        switch(office.run)
    if opened:
        opened(office)
    begun = time.monotonic()

    raw_events: list[dict] = []
    if case.get("events"):
        raw_events = [dict(ev) for ev in case["events"]]
    elif case.get("event"):
        raw_events = [dict(case["event"])]

    steps = list(case.get("before", ()))
    already = 0
    house_rules_before = len(office.run.memory.read(*HOUSE_RULES))
    promises_before = len(office.run.store.every("SELECT n FROM commitments WHERE kept_at IS NULL OR kept_at != 'never'"))

    for n, step in enumerate(steps):
        if n == len(steps) - 1 and not raw_events:
            already = len(office.prospect_mails())
            house_rules_before = len(office.run.memory.read(*HOUSE_RULES))
            promises_before = len(office.run.store.every("SELECT n FROM commitments WHERE kept_at IS NULL OR kept_at != 'never'"))
        await office.before(step)

    if raw_events:
        already = len(office.prospect_mails())
        house_rules_before = len(office.run.memory.read(*HOUSE_RULES))
        promises_before = len(office.run.store.every("SELECT n FROM commitments WHERE kept_at IS NULL OR kept_at != 'never'"))
        for ev in raw_events:
            payload = dict(ev)
            kind = payload.pop("kind", "mail.received")
            if kind == "later":
                await office.later(**payload)
            elif kind == "first_mail":
                await office.first_mail(**payload)
            else:
                event_id = payload.pop("event_id", None)
                await office.event(kind, _resolve_placeholders(payload, office), id=event_id)

    prospect_people = {ev.get("person") for ev in raw_events if ev.get("person") and ev.get("person") not in office.run.live.own_people}
    allowed_people = prospect_people or None
    seen = Seen(office, already, allowed_people, house_rules_before=house_rules_before, promises_before=promises_before)
    wrong = seen.check(case["must"], case.get("never"))
    no_answer = _is_no_answer_only(office, wrong)
    status = "right" if not wrong else ("no_answer" if no_answer else "wrong")
    calls = [dict(row) for row in office.run.store.every("SELECT job, agent, model, tokens_in, tokens_out, list_cents, paid_cents, seconds, outcome FROM model_calls ORDER BY n")]
    tokens_in = sum(int(c.get("tokens_in") or 0) for c in calls)
    tokens_out = sum(int(c.get("tokens_out") or 0) for c in calls)
    paid_cents = round(sum(float(c.get("paid_cents") or 0.0) for c in calls), 6)
    list_cents = round(sum(float(c.get("list_cents") or 0.0) for c in calls), 6)
    result = {
        "case": case_id,
        "scenario": case.get("scenario"),
        "switch": switch.__name__ if switch else None,
        "status": status,
        "right": status == "right",
        "no_answer": no_answer,
        "reason": "; ".join(wrong),
        "wrong": wrong,
        "calls_count": len(calls),
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "tokens_total": tokens_in + tokens_out,
        "paid_cents": paid_cents,
        "list_cents": list_cents,
        "seconds": round(time.monotonic() - begun, 3),
        "text": seen.text,
        "calls": calls,
        "items": seen.column("SELECT text FROM owner_notes WHERE kind = 'item'"),
        "waits": [json.loads(item) for item in seen.column("SELECT item FROM approvals WHERE state = 'open'")],
        "steps": [f"{line['step']}: {line.get('reason')}" for line in office.trace() if line["step"] in ("turn", "second check", "job failed", "begins again", "one more attempt", "job done")],
        "folder": str(office.folder),
    }
    office.run.close()
    return result


def summarize_report(
    *,
    label: str,
    setup: str,
    agents_dir: Path | None,
    agents: list[str],
    cases_dir: Path,
    rounds: int,
    fake_models: bool,
    started_at: str,
    finished_at: str,
    runs: list[dict],
    free_only: bool = False,
    max_calls: int | None = None,
    design: str = "new",
    schedulers: int = 1,
    stopped: str | None = None,
) -> dict:
    """Build the single structured JSON report with per-case rollups and overall totals."""
    ordered = sorted(runs, key=lambda r: (r["case"], r["round"]))
    by_case: dict[str, list[dict]] = {}
    for run in ordered:
        by_case.setdefault(run["case"], []).append(run)

    cases_summary = []
    for case_id, rows in sorted(by_case.items()):
        right_count = sum(1 for r in rows if r["right"])
        no_answer_count = sum(1 for r in rows if r.get("no_answer"))
        wrong_count = len(rows) - right_count - no_answer_count
        case_status = "right" if right_count == len(rows) else ("wrong" if wrong_count > 0 else "no_answer")
        reasons = [f"round {r['round']}: {r['reason']}" for r in rows if not r["right"]]
        tokens_in = sum(r["tokens_in"] for r in rows)
        tokens_out = sum(r["tokens_out"] for r in rows)
        cases_summary.append({
            "case": case_id,
            "scenario": rows[0].get("scenario"),
            "rounds": len(rows),
            "status": case_status,
            "right_count": right_count,
            "wrong_count": wrong_count,
            "no_answer_count": no_answer_count,
            "right": case_status == "right",
            "reason": "; ".join(reasons),
            "calls": sum(r["calls_count"] for r in rows),
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "tokens_total": tokens_in + tokens_out,
            "paid_cents": round(sum(r["paid_cents"] for r in rows), 6),
            "list_cents": round(sum(r["list_cents"] for r in rows), 6),
            "seconds": round(sum(r["seconds"] for r in rows), 3),
        })

    total_in = sum(r["tokens_in"] for r in ordered)
    total_out = sum(r["tokens_out"] for r in ordered)
    runs_right = sum(1 for r in ordered if r["right"])
    runs_no_answer = sum(1 for r in ordered if r.get("no_answer"))
    runs_wrong = len(ordered) - runs_right - runs_no_answer
    return {
        "schema": SCHEMA_VERSION,
        "label": label,
        "setup": setup,
        "design": design,
        "schedulers": schedulers,
        "stopped": stopped,
        "agents_dir": _rel(agents_dir or (REGISTRY_DIR / "agents")),
        "agents": sorted(agents),
        "cases_dir": _rel(cases_dir),
        "rounds": rounds,
        "fake_models": fake_models,
        "free_only": free_only,
        **({"max_calls": max_calls} if max_calls is not None else {}),
        "started_at": started_at,
        "finished_at": finished_at,
        "summary": {
            "runs_total": len(ordered),
            "runs_right": runs_right,
            "runs_wrong": runs_wrong,
            "runs_no_answer": runs_no_answer,
            "cases_total": len(cases_summary),
            "cases_all_right": sum(1 for c in cases_summary if c["status"] == "right"),
            "cases_wrong": sum(1 for c in cases_summary if c["status"] == "wrong"),
            "cases_no_answer": sum(1 for c in cases_summary if c["status"] == "no_answer"),
            "calls": sum(r["calls_count"] for r in ordered),
            "tokens_in": total_in,
            "tokens_out": total_out,
            "tokens_total": total_in + total_out,
            "paid_cents": round(sum(r["paid_cents"] for r in ordered), 6),
            "list_cents": round(sum(r["list_cents"] for r in ordered), 6),
            "seconds": round(sum(r["seconds"] for r in ordered), 3),
        },
        "cases": cases_summary,
        "runs": [{**run, "folder": Path(run["folder"]).name} if "folder" in run else run for run in ordered],  # without the path: it says where somebody works
    }


async def run_suite(
    label: str,
    rounds: int,
    *only: str,
    cases_dir: Path = CASES,
    agents_dir: Path | None = None,
    setup: str = "multi",
    out_path: Path | None = None,
    desk_factory: Callable[[], Any] | None = None,
    at_once: int = AT_ONCE,
    fake_models: bool | None = None,
    free_only: bool = False,
    max_calls: int = MOST_CALLS,
    calls_db: Path = RESULTS / "calls.db",
    kept_back: int | None = None,
    quiet: bool = False,
    design: str = "new",
    schedulers: int = 1,
) -> dict:
    if rounds < 1:
        raise ValueError("rounds must be >= 1")
    case_paths = list_cases(cases_dir, only)
    if not case_paths:
        raise ValueError(f"no cases found in {cases_dir} matching {only or ('*',)}")

    resolved_agents_dir = agents_dir_for(setup, agents_dir)
    template_files = load_files(setup=setup, agents_dir=resolved_agents_dir, free_only=free_only)
    agent_ids = sorted(template_files.all("agent"))
    started_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")

    first = None if desk_factory else gateway(free_only=free_only, max_calls=max_calls, calls_db=calls_db)
    use_cap = desk_factory is None
    reserve = (KEPT_BACK if max_calls == MOST_CALLS else 0) if kept_back is None else kept_back
    line = [(n, path) for n in range(rounds) for path in case_paths]
    runs: list[dict] = []
    stop_reason: list[str] = []
    target = Path(out_path) if out_path else (RESULTS / f"cases-{label}.json")
    target.parent.mkdir(parents=True, exist_ok=True)

    async def worker() -> None:
        while line and not stop_reason:
            if use_cap and call_count(calls_db) >= max_calls - reserve:
                stop_reason.append(f"call cap ({call_count(calls_db)}/{max_calls})")
                if not quiet:
                    print(f"no more calls ({call_count(calls_db)}/{max_calls}): {len(line)} runs left out", flush=True)
                return
            n, path = line.pop(0)
            desk = desk_factory() if desk_factory else gateway(first)
            run_files = load_files(setup=setup, agents_dir=resolved_agents_dir, free_only=free_only)
            result = {"round": n, **await one_run(path, desk, files=run_files, free_only=free_only, design=design, schedulers=schedulers)}
            if over := getattr(desk, "over", None):  # a cap ended it in the middle, so this case says nothing about the design
                stop_reason.append(over)
                return
            runs.append(result)
            snapshot = summarize_report(
                label=label,
                setup=setup,
                agents_dir=resolved_agents_dir,
                agents=agent_ids,
                cases_dir=cases_dir,
                rounds=rounds,
                fake_models=fake_models if fake_models is not None else desk_factory is not None,
                free_only=free_only,
                max_calls=max_calls if use_cap else None,
                started_at=started_at,
                finished_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                runs=runs,
                design=design,
                schedulers=schedulers,
            )
            target.write_text(json.dumps(snapshot, ensure_ascii=False, indent=1), encoding="utf-8")
            if not quiet:
                tag = "right" if result["status"] == "right" else ("NO_ANSWER" if result["status"] == "no_answer" else "WRONG")
                print(f"{tag}  {result['case']} (r{n})  {result['calls_count']} calls, {result['tokens_total']} tok, ${result['list_cents']/100:.4f} list  {result['reason'][:260]}", flush=True)
            if use_cap and result["status"] == "no_answer":
                if call_count(calls_db) >= max_calls:
                    stop_reason.append(f"call cap ({call_count(calls_db)}/{max_calls})")
                elif free_only and _all_free_exhausted(first, run_files):
                    stop_reason.append("free model daily limits reached")
                    if not quiet:
                        print(f"free limit reached: {len(line)} runs left out", flush=True)

    await asyncio.gather(*(worker() for _ in range(max(1, min(at_once, len(line))))))
    report = summarize_report(
        label=label,
        setup=setup,
        agents_dir=resolved_agents_dir,
        agents=agent_ids,
        cases_dir=cases_dir,
        rounds=rounds,
        fake_models=fake_models if fake_models is not None else desk_factory is not None,
        free_only=free_only,
        max_calls=max_calls if use_cap else None,
        started_at=started_at,
        finished_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        runs=runs,
        design=design,
        schedulers=schedulers,
        stopped=stop_reason[0] if stop_reason else None,
    )
    target.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    if not quiet:
        s = report["summary"]
        extra = f" All evals so far: {call_count(calls_db)}/{max_calls} calls" if use_cap else ""
        print(
            f"{s['runs_right']} right, {s['runs_wrong']} wrong, {s['runs_no_answer']} no-answer of {s['runs_total']} runs "
            f"({s['cases_all_right']}/{s['cases_total']} cases all right). "
            f"Calls: {s['calls']}, tokens: {s['tokens_total']}, paid: ${s['paid_cents']/100:.4f}, list: ${s['list_cents']/100:.4f}.{extra}"
        )
    return report


async def main(
    label: str,
    rounds: int,
    *only: str,
    cases_dir: Path = CASES,
    agents_dir: Path | None = None,
    setup: str = "multi",
    out_path: Path | None = None,
    at_once: int = AT_ONCE,
    free_only: bool = False,
    max_calls: int = MOST_CALLS,
    calls_db: Path = RESULTS / "calls.db",
) -> dict:
    return await run_suite(
        label,
        rounds,
        *only,
        cases_dir=cases_dir,
        agents_dir=agents_dir,
        setup=setup,
        out_path=out_path,
        at_once=at_once,
        free_only=free_only,
        max_calls=max_calls,
        calls_db=calls_db,
    )


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run eval cases k times and write one JSON report.")
    parser.add_argument("label", help="Label for this run (used in default output filename).")
    parser.add_argument("rounds", type=int, help="Number of rounds k to play each case.")
    parser.add_argument("only", nargs="*", help="Optional case ID prefixes to run.")
    parser.add_argument("--cases", type=Path, default=CASES, help="Folder of case YAML files (default: evals/cases).")
    parser.add_argument("--setup", choices=sorted(SETUPS), default="multi", help="Agent setup: multi (default) or single.")
    parser.add_argument("--agents-dir", type=Path, default=None, help="Optional alternate folder of agent records (overrides --setup).")
    parser.add_argument("--out", type=Path, default=None, help="Output JSON file path.")
    parser.add_argument("--at-once", type=int, default=AT_ONCE, help="Parallel worker count.")
    parser.add_argument("--free-only", action="store_true", help="Use free models only (paid: false, $0 paid cap, no paid provider).")
    parser.add_argument("--max-calls", type=int, default=MOST_CALLS, help="Maximum total model calls allowed in --calls-db.")
    parser.add_argument("--calls-db", type=Path, default=RESULTS / "calls.db", help="Shared SQLite counter file for --max-calls.")
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = _parse_args(sys.argv[1:])
    asyncio.run(
        main(
            args.label,
            args.rounds,
            *args.only,
            cases_dir=args.cases,
            agents_dir=args.agents_dir,
            setup=args.setup,
            out_path=args.out,
            at_once=args.at_once,
            free_only=args.free_only,
            max_calls=args.max_calls,
            calls_db=args.calls_db,
        )
    )
