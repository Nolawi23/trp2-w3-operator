"""What we learn from being wrong. Code scores every forecast against what happened. Once a week the lead sees the score and says
what it expects next. When it was wrong, it proposes one new instruction for one agent, the evals play the new version, and the
owner decides. Only then it counts.

A lesson changes the instructions of a record and nothing else: no tool, no tier, no limit, no budget and no rule. The agent of
the second check is never changed, because it is there to stop the others.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

from gatehouse.agents.gateway import TimeIsUp
from gatehouse.core.clock import parse, stamp
from gatehouse.core.memory import EDITS
from gatehouse.core.proposals import CODE
from gatehouse.core.store import as_json

MEASURES = ("answers", "calls", "pilots")  # what a forecast can be about: what code can count
_WEEK = timedelta(days=7)  # of this run. A forecast ends with its week at the latest, so that the review can use it
_OFF, _SHARE = 2, 0.5  # wrong: so many apart, and so large a part of the larger number
_KEPT = 3  # lessons in one record

Trial = Callable[[str, dict, dict], Awaitable[dict]]  # agent, old record, new record -> {cases, right, failed, worse, calls}


def weeks_gone(store: Any, at: datetime) -> int:
    return max(0, (at - parse(store.get("began_at") or at)) // _WEEK)


def week_ends(store: Any, at: datetime) -> datetime:
    """The moment of the next review."""
    return parse(store.get("began_at") or at) + (weeks_gone(store, at) + 1) * _WEEK


def with_lesson(first: dict, now: dict, instruction: str) -> dict:
    """The record with one more lesson. `first`: the record in its file. What it says always stays, and of the lessons the last ones."""
    learned = [line for line in now["instructions"] if line not in first["instructions"]]
    return {**now, "instructions": [*(line for line in now["instructions"] if line not in learned), *[*learned, instruction][-_KEPT:]]}


class Learning:
    def __init__(self, crew: Any, run: Any):
        self._crew, self._run, self._store, self._office = crew, run, run.store, run._office

    async def beat(self) -> int:
        """Gives how much there was to do."""
        return self._score() + self._decided() + self._review() + await self._test()

    # --- were we right? ---

    def _score(self) -> int:
        now, found = self._office.clock.now(), 0
        for row in self._store.every("SELECT rowid, * FROM forecasts WHERE scored_at IS NULL ORDER BY rowid"):
            ends = min(parse(row["until"]) + timedelta(days=1), week_ends(self._store, parse(row["at"])))
            if row["what"] not in MEASURES or now < ends:
                continue
            came = self._came(row, stamp(ends))
            self._store.run("UPDATE forecasts SET came_true = ?, scored_at = ? WHERE id = ?", came, stamp(now), row["id"])
            self._office.trace.write("forecast scored", trigger=row["job"], reason=f"expected {row['number']:g} {row['what']} until {row['until']}, {came} came")
            found += 1
        return found

    def _came(self, forecast: Any, ends: str) -> int:
        """For a plan: counted among those whom it chose, and nobody else. For a review: among everybody."""
        everybody = self._store.one("SELECT 1 FROM jobs WHERE id = ? AND kind = 'lesson'", forecast["job"])
        sql = "SELECT id AS person, team FROM contacts WHERE kind = 'person' AND ? IS NOT NULL" if everybody else "SELECT person, team FROM jobs WHERE kind = 'task' AND json_extract(task, '$.plan') = ?"
        chosen = self._store.every(sql, forecast["job"])
        what, among = ("team", {row["team"] for row in chosen}) if forecast["what"] == "pilots" else ("person", {row["person"] for row in chosen})
        sql = {
            "answers": "SELECT person AS who FROM events WHERE kind = 'mail.received' AND at >= ? AND at < ?",
            "calls": "SELECT person AS who FROM actions WHERE kind = 'call' AND state = 'done' AND done_at >= ? AND done_at < ?",
            "pilots": "SELECT team AS who FROM actions WHERE kind = 'pilot' AND state = 'done' AND done_at >= ? AND done_at < ?",
        }[forecast["what"]]
        return len({row["who"] for row in self._store.every(sql, forecast["at"], ends)} & among)

    def summary(self, since: str = "") -> list[dict]:
        """Expected and come, for each measure, of what was scored after this moment."""
        rows = self._store.every("SELECT what, sum(number) AS expected, sum(came_true) AS came, min(at) AS begins FROM forecasts WHERE scored_at > ? GROUP BY what ORDER BY what", since)
        return [dict(row) for row in rows]

    # --- the lesson ---

    def _review(self) -> int:
        """Once at the end of every week but the last one, when somebody has heard from us."""
        receiver, now = self._crew.receiver("lesson"), self._office.clock.now()
        week = weeks_gone(self._store, now)
        if receiver is None or not 1 <= week < self._office.live.owner["goal"]["weeks"] or self._store.one("SELECT 1 FROM jobs WHERE id = ?", f"job:{receiver[0]}:lesson:week-{week}"):
            return 0
        if self._store.one("SELECT 1 FROM actions WHERE kind = 'mail' AND state = 'done'") is None:
            return 0
        last = self._store.one("SELECT saved_at FROM jobs WHERE kind = 'lesson' ORDER BY n DESC LIMIT 1")
        scored = self.summary(last["saved_at"] if last else "")
        so_far = self._crew.files.store.one("SELECT (SELECT count(DISTINCT person) FROM events WHERE kind = 'mail.received' AND team IS NOT NULL) AS answers, (SELECT count(*) FROM actions WHERE kind = 'call' AND state = 'done') AS calls, (SELECT count(*) FROM actions WHERE kind = 'pilot' AND state = 'done') AS pilots")
        lines = [
            f"Week {week} is over. Save with one `forecast` what you expect in the next seven days from everybody whom we know, whoever begins. So far, since the start: " + ", ".join(f"{so_far[what]} {what}" for what in MEASURES) + ".",
            *(f"You had expected {one['expected']:g} {one['what']}, and {one['came']:g} came." for one in scored),
        ]
        open_one = self._store.one("SELECT 1 FROM lessons WHERE state IN ('proposed', 'asked')")
        wrong = [one for one in scored if abs(one["expected"] - one["came"]) >= max(_OFF, _SHARE * max(one["expected"], one["came"]))]
        if not wrong or open_one:
            return self._crew.add(receiver[0], "lesson", f"week-{week}", task={"what": "\n".join(lines)})
        told = "; ".join(f"from {one['begins'][:10]} on we expected {one['expected']:g} {one['what']} and {one['came']:g} came" for one in wrong)
        lines = ["\n".join(lines), "That was wrong by a lot. Find the most likely reason in what you see. Then propose with one `propose_change` one instruction for one agent that would do better. If it was only chance, use `nothing_to_do` for that part."]
        for id in self._crew.files.can_learn():
            lines.append(f"What the agent '{id}' is told now:\n" + "\n".join(f"- {line}" for line in self._office.live.get("agent", id)["instructions"]))
        if edits := self._run.memory.read(*EDITS)[-5:]:
            lines.append("What the owner changed or refused:\n" + "\n".join(f"- {row['value'][:400]}" for row in edits))
        lines += [self.earlier()] if self.earlier() else []
        return self._crew.add(receiver[0], "lesson", f"week-{week}", task={"what": "\n\n".join(lines), "wrong": told})

    def earlier(self) -> str:
        """What was proposed before and what became of it, so that nobody proposes it again."""
        became = {"failed": "it did not pass the evals", "approved": "the owner approved it", "refused": "the owner said no"}
        rows = [row for row in self._store.every("SELECT * FROM lessons ORDER BY n DESC LIMIT 5") if row["state"] in became]
        return "Proposed before:\n" + "\n".join(f"- For '{row['agent']}': \"{row['instruction']}\" ({became[row['state']]}{': ' + row['comment'] if row['comment'] else ''})" for row in rows) if rows else ""

    def propose(self, job: Any, agent: str, instruction: str, why: str) -> None:
        """Saved with its job as the key, so a crash cannot propose it twice."""
        self._store.run(
            "INSERT OR IGNORE INTO lessons (job, agent, instruction, why, wrong, state, at) VALUES (?, ?, ?, ?, ?, 'proposed', ?)", job.id, agent, instruction, why, job.task.get("wrong", ""), stamp(self._office.clock.now()),
        )

    def _new(self, agent: str, instruction: str) -> tuple[dict, dict]:
        now = self._office.live.get("agent", agent)
        return now, with_lesson(self._office.live.files.get("agent", agent) or now, now, instruction)

    async def _test(self) -> int:
        """The evals play the new version. One that does worse than the old one ends here."""
        row = self._store.one("SELECT * FROM lessons WHERE state = 'proposed' ORDER BY n LIMIT 1")
        if row is None or self._crew.trial is None:
            return 0
        old, new = self._new(row["agent"], row["instruction"])
        try:
            result = await self._crew.trial(row["agent"], old, new)
        except TimeIsUp:
            return 0  # the models had no time or no money left. It is played again
        except Exception as fault:  # the evals broke. That says nothing about the version, but without a test nobody gets it, and the run goes on
            why = self._run._exit.without_tokens(f"the evals broke: {type(fault).__name__}: {fault}")[:300]
            self._office.trace.write("new version tested", trigger=row["job"], agent=row["agent"], agent_version=old["version"] + 1, reason=why)
            self._store.run("UPDATE lessons SET state = 'failed', comment = ?, trial = ? WHERE n = ?", why, as_json({"cases": [], "right": 0, "failed": [], "worse": [], "calls": 0}), row["n"])
            return 1
        worse = bool(result["worse"])  # what the version before does right
        self._office.trace.write("new version tested", trigger=row["job"], agent=row["agent"], agent_version=old["version"] + 1, reason=f"{result['right']} of {len(result['cases'])} cases right", failed=result["failed"], worse=result["worse"])
        self._store.run("UPDATE lessons SET state = ?, trial = ? WHERE n = ?", "failed" if worse else "asked", as_json(result), row["n"])
        if not worse:
            await self._run.perform(self._request(row, old["version"] + 1, result), CODE)
        return 1

    @staticmethod
    def _request(row: Any, version: int, result: dict) -> dict:
        failed = f" Not right, and with the version before not right either: {', '.join(result['failed'])}." if result["failed"] else ""
        text = (
            f"The agent '{row['agent']}' would get one more instruction:\n\"{row['instruction']}\"\n\nWhy: {row['wrong']}. {row['why']}\n\n"
            f"Tested before you read this: {result['right']} of {len(result['cases'])} eval cases right ({', '.join(result['cases'])}).{failed}\nNothing else in its record changes."
        )
        return {"kind": "new_version", "about": row["agent"], "number": version, "text": text}

    def _decided(self) -> int:
        """The owner's answer. A yes makes the new version, and it counts from the next job on."""
        row = self._store.one("SELECT * FROM lessons WHERE state = 'asked' ORDER BY n LIMIT 1")
        asked = self._store.one("SELECT approvals.* FROM approvals WHERE kind = 'new_version' AND instr(json_extract(item, '$.text'), ?) ORDER BY rowid DESC LIMIT 1", row["instruction"]) if row else None
        if asked is None or asked["state"] not in ("yes", "no"):
            return 0
        event = self._store.one("SELECT payload FROM events WHERE id = ?", asked["event"])
        comment, state = str(json.loads(event["payload"]).get("comment") or "") if event else "", "refused"
        if asked["state"] == "yes":
            old, new = self._new(row["agent"], row["instruction"])
            lineage = {"from": f"{row['agent']} v{old['version']}", "change": f"Learned: {row['wrong']}. Approved by the owner in {asked['id']}."}
            faults = self._office.live.change("agent", row["agent"], {"instructions": new["instructions"], "lineage": lineage}, asked["id"])
            state = "failed" if faults else "approved"
            self._office.trace.write("new version", trigger=asked["event"], agent=row["agent"], agent_version=None if faults else old["version"] + 1, reason="; ".join(faults) or row["instruction"])
        self._store.run("UPDATE lessons SET state = ?, comment = ?, decided_at = ? WHERE n = ?", state, comment, stamp(self._office.clock.now()), row["n"])
        return 1
