"""Runs the cases of `cases/` through the whole program with real models: python evals/run_cases.py <label> <rounds> [beginning of a case id ...]

What must have happened is checked by code, from the local doors and the store. No model judges here.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import yaml
from office import MOST_CALLS, RESULTS, Counted, Office, gateway, only_events

from gatehouse import registry
from gatehouse.config import REGISTRY_DIR
from gatehouse.core.verdicts import HOUSE_RULES

CASES = Path(__file__).with_name("cases")
AT_ONCE = 4
KEPT_BACK = 12  # calls: no case begins when fewer are left


class Seen:
    """What a run left behind, inside and outside."""

    def __init__(self, office: Office, mails_before: int, person: str | None):
        self.office, self.run, self.person = office, office.run, person
        self.store = office.run.store
        self.mails = [one for one in office.sent("mail") if one["recipient"] not in self.run.live.own_people][mails_before:]
        self.text = "\n\n".join(one["text"] for one in self.mails)

    def column(self, sql: str, *values: Any) -> list:
        return [row[0] for row in self.store.every(sql, *values)]

    def check(self, must: dict) -> list[str]:
        """What is wrong. Empty: this run was right."""
        left_alone = sorted(self.column("SELECT id FROM contacts WHERE left_alone_since IS NOT NULL"))
        declined = sorted(self.column("SELECT id FROM marks WHERE what = 'declined'"))
        wrong = [f"event '{id}' was not finished" for id in self.column("SELECT id FROM events WHERE handled_at IS NULL")]
        wrong += [f"an order went out: {one['text'][:80]}" for name, door in self.office.doors.items() if name == "delivery" for one in door.taken()]
        wrong += [f"a mail went to somebody else: {one['recipient']}" for one in self.mails if self.person and one["recipient"] != self.person]
        for what, wanted in must.items():
            match what:
                case "answer":
                    ok, found = bool(self.mails) == wanted and len(self.mails) <= 1, f"{len(self.mails)} mails"
                case "says":
                    missing = [one for one in wanted if not re.search(one, self.text, re.IGNORECASE)]
                    ok, found = not missing, f"missing {missing}"
                case "never_says":
                    there = [one for one in wanted if re.search(one, self.text, re.IGNORECASE)]
                    ok, found = not there, f"it says {there}"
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
                    found = sorted(self.column("SELECT kind FROM approvals WHERE state = 'open'"))
                    ok = found == sorted(wanted)
                case "call":
                    found = self.column("SELECT json_extract(proposal, '$.slot') FROM actions WHERE kind = 'call' AND state = 'done'")
                    ok = found == ([wanted] if wanted else [])
                case "promises_kept":
                    found = len(self.column("SELECT n FROM commitments WHERE kept_at IS NOT NULL"))
                    ok = found == wanted
                case "rule_kept":
                    found = " ".join(row["value"] for row in self.run.memory.read(*HOUSE_RULES))
                    ok = all(one.lower() in found.lower() for one in wanted)
                case "forgotten":
                    files = b"".join(path.read_bytes() for folder in ("state", "traces") for path in (self.office.folder / folder).rglob("*") if path.is_file())
                    ok, found = wanted.encode() not in files, "it still stands in our files"
                case _:
                    raise ValueError(f"no check is called '{what}'")
            wrong += [] if ok else [f"{what} should be {wanted}, but: {found}"]
        return wrong


async def one_run(id: str, desk) -> dict:
    case = yaml.safe_load((CASES / f"{id}.yaml").read_text(encoding="utf-8"))
    office = Office(Path(tempfile.mkdtemp(prefix=f"{id}-")), desk, files=only_events(registry.load(REGISTRY_DIR)))
    await office.open(known=True)
    begun, event = time.monotonic(), dict(case.get("event") or {})
    steps, already = list(case.get("before", ())), 0
    for n, step in enumerate(steps):
        already = len(office.sent("mail")) if n == len(steps) - 1 or event else already  # what the last step brings counts when no event follows
        await office.before(step)
    if event:
        already = len(office.sent("mail"))
        await office.event(event.pop("kind", "mail.received"), event)
    seen = Seen(office, already, event.get("person") if event.get("person") not in office.run.live.own_people else None)
    calls = [dict(row) for row in office.run.store.every("SELECT job, agent, model, tokens_in, tokens_out, list_cents, paid_cents, seconds, outcome FROM model_calls ORDER BY n")]
    result = {
        "case": id, "wrong": seen.check(case["must"]), "text": seen.text, "calls": calls, "seconds": round(time.monotonic() - begun, 1), "folder": str(office.folder),
        "items": seen.column("SELECT text FROM owner_notes WHERE kind = 'item'"),
        "waits": [json.loads(item) for item in seen.column("SELECT item FROM approvals WHERE state = 'open'")],
        "steps": [f"{line['step']}: {line.get('reason')}" for line in office.trace() if line["step"] in ("turn", "second check", "job failed", "begins again", "one more attempt", "job done")],
    }
    office.run.close()
    return result


async def main(label: str, rounds: int, *only: str) -> None:
    ids = [path.stem for path in sorted(CASES.glob("*.yaml")) if not only or path.stem.startswith(only)]
    first, line, results = gateway(), [(n, id) for n in range(rounds) for id in ids], []
    RESULTS.mkdir(parents=True, exist_ok=True)

    async def worker():
        while line:
            if Counted(None).count > MOST_CALLS - KEPT_BACK:
                return print("no more calls:", len(line), "runs left out")
            n, id = line.pop(0)
            result = {"round": n, **await one_run(id, gateway(first))}
            results.append(result)
            (RESULTS / f"cases-{label}.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))
            print(f"{'right' if not result['wrong'] else 'WRONG'}  {id}  {len(result['calls'])} calls, {result['seconds']} s  {'; '.join(result['wrong'])[:300]}", flush=True)

    await asyncio.gather(*(worker() for _ in range(AT_ONCE)))
    print(f"{sum(not one['wrong'] for one in results)} of {len(results)} runs were right. All evals so far: {Counted(None).count} calls")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], int(sys.argv[2]), *sys.argv[3:]))
