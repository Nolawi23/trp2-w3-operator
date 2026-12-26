"""What a run leaves behind for a reader: the memory of every week, and one line for every action with everything that led to it."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from gatehouse.core.run import Run


def _write(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _lines(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


def read_trace(out_dir: Path, run: Run) -> list[dict[str, Any]]:
    path = Path(out_dir) / "traces" / f"{run._file.stem}.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def write_week(out_dir: Path, week: int, run: Run, stages: dict[str, Any], begins: str, ends: str) -> None:
    """The memory at the end of this week, with every version: what counts, what was replaced and by what, and what was forgotten.

    A forgotten entry has its times and no value. The older weeks lose the value too, else it would live on in a file of ours.
    """
    folder = Path(out_dir) / "memory" / f"week-{week}"
    folder.mkdir(parents=True, exist_ok=True)
    every = run.store.every
    memory = [dict(row) for row in every("SELECT id, scope, subject, key, value, source, source_time, recorded_at, replaced_by, forgotten_at FROM memory ORDER BY id")]
    for entry in memory:
        entry["state"] = "forgotten" if entry["forgotten_at"] else "replaced" if entry["replaced_by"] else "current"
        if entry["forgotten_at"]:
            entry["value"] = None
    _write(folder / "memory.json", memory)
    _write(folder / "promises.json", [dict(row) for row in every("SELECT * FROM commitments ORDER BY action_key, n")])
    _write(folder / "opt_outs.json", [dict(row) for row in every("SELECT kind, id, team, name, address, left_alone_since, left_alone_because FROM contacts WHERE left_alone_since IS NOT NULL ORDER BY left_alone_since")])
    _write(folder / "stages.json", stages)
    _write(folder / "marks.json", [dict(row) for row in every("SELECT * FROM marks ORDER BY n")])
    _write(folder / "forecasts.json", [dict(row) for row in every("SELECT * FROM forecasts ORDER BY at, id")])
    _write(folder / "lessons.json", [{**dict(row), "trial": json.loads(row["trial"] or "null")} for row in every("SELECT * FROM lessons ORDER BY n")])
    _write(folder / "agents.json", {id: {name: record[name] for name in ("version", "instructions", "lineage")} for id, record in sorted(run.live.all("agent").items())})
    _lines(folder / "trace.jsonl", (line for line in read_trace(out_dir, run) if begins <= line["virtual_time"] < ends))
    forgotten = {entry["id"] for entry in memory if entry["forgotten_at"]}
    for older in sorted(Path(out_dir).glob("memory/week-*/memory.json")):
        entries = json.loads(older.read_text(encoding="utf-8"))
        if any(entry["id"] in forgotten and entry["value"] is not None for entry in entries):
            _write(older, [{**entry, "value": None, "state": "forgotten", "forgotten_at": next(now["forgotten_at"] for now in memory if now["id"] == entry["id"])} if entry["id"] in forgotten else entry for entry in entries])


def write_actions(out_dir: Path, run: Run) -> None:
    """`actions.jsonl`: trigger, agent, what entered its context, model, tokens, cost, action and reason. `model_calls.jsonl`: every question to a model."""
    seen: dict[tuple, dict[str, Any]] = {}
    for line in read_trace(out_dir, run):
        if line["step"] == "context":
            seen[line["trigger"], line["agent"]] = line  # the last attempt is the one that wrote the action
    rows = []
    for action in run.store.every("SELECT * FROM actions ORDER BY id"):
        origin = json.loads(action["origin"])
        context = seen.get((origin["trigger"], origin["agent"]), {})
        rows.append({
            "action": action["key"], "kind": action["kind"], "state": action["state"], "saved_at": action["saved_at"], "done_at": action["done_at"], "person": action["person"], "team": action["team"], "product": action["product"],
            "trigger": origin["trigger"], "agent": origin["agent"], "agent_version": context.get("agent_version"), "context": context.get("context") or [],
            "model": origin["model"], "tokens": origin["tokens"], "cost_cents": origin["cost_cents"],
            "tier": action["tier"], "rule": action["rule"], "reason": action["reason"], "approval": action["approval"], "versions": json.loads(action["versions"] or "{}"),
        })
    _lines(Path(out_dir) / "actions.jsonl", rows)
    _lines(Path(out_dir) / "model_calls.jsonl", (dict(row) for row in run.store.every("SELECT * FROM model_calls ORDER BY n")))
