"""No team is forgotten: each one gets a first mail, is closed with a reason, or is with the owner.

Two tries, and then the owner has the team. A try is a job of a writer that ended without a mail, or a plan in which the lead passed the
team over. So a team that is stuck costs a few questions to a model and not one every day.
"""

from __future__ import annotations

from typing import Any

from gatehouse.agents.job import Job
from gatehouse.core.clock import stamp

TRIES = 2


class FirstMails:
    def __init__(self, crew: Any, run: Any):
        self._crew, self._files, self._store, self._office, self._exit = crew, crew.files, run.store, run._office, run._exit

    def _note(self, job: Job, team: str, why: str, person: str | None = None) -> int:
        """One more try that came to nothing. Saved under its job, so a crash cannot count it twice. Gives how many there are."""
        tries = self._files.tries(team)
        if all(one["job"] != job.id for one in tries):
            tries.append({"job": job.id, "person": person, "why": " ".join(why.split())[:300], "at": stamp(self._office.clock.now())})
            self._store.set(f"no_mail:{team}", tries)
        return len(tries)

    def ended(self, job: Job, result: dict) -> None:
        """A job of a writer is over. Without a mail its reason stays, and the lead and the next writer see it."""
        if job.kind != "task" or job.task.get("step") != 1 or self._crew.receiver("plan") is None or self._files.has_first_mail(job.person):
            return
        why = next((one["reason"] for one in result["kept"] if one["tool"] in ("nothing_to_do", "hand_to_owner") and one.get("reason")), None) or f"{result['end']}: {'; '.join(result.get('reasons', ()))}"
        tries = self._note(job, job.team, why, job.person)
        self._office.trace.write("no mail", trigger=job.trigger, agent=job.agent, action=job.id, team=job.team, person=job.person, reason=why[:600], tries=tries)
        if tries >= TRIES and not self._files.in_touch(job.team):
            self._to_the_owner(job, [job.team])

    def planned(self, job: Job, kept: list[dict]) -> None:
        """A plan is over. Whom the lead passed over has lost a try. Who stands behind the last team that got a task did not have its turn yet."""
        order, given = list(self._files.without_a_mail()), {one["team"] for one in kept if one["tool"] == "assign_task"}
        last = max((n for n, team in enumerate(order) if team in given), default=len(order))
        passed = [team for team in order[:last] if team not in given]
        self._to_the_owner(job, [team for team in passed if self._note(job, team, "the lead left them out of the plan") >= TRIES])

    def _to_the_owner(self, job: Job, teams: list[str]) -> None:
        """One message for all of them. They cost nothing more until somebody of the house says what to do."""
        if not teams:
            return
        lines = [f"- {self._office.contacts.name('team', team)}: {'; '.join(dict.fromkeys(one['why'][:120] for one in self._files.tries(team)))}" for team in teams]
        self._exit.item(job.id, "\n".join([
            "No first mail after two tries, so we leave them alone and you have them now:", *lines, f"If we should write all the same, name the team and the product, for example \"{self._office.contacts.name('team', teams[0])} gets {self._files.products[0]}\".",
        ])[:4900], once="two tries")
        for team in teams:
            self._office.contacts.mark("handed", team=team, because="two tries without a first mail", source=job.id)
            self._office.trace.write("to the owner", trigger=job.trigger, agent=job.agent, team=team, reason="two tries without a first mail")

    def passed_over(self) -> list[str]:
        """The names of the teams that were left out of a plan before."""
        return [self._office.contacts.name("team", team) for team in self._files.without_a_mail() if any(one["person"] is None for one in self._files.tries(team))]

    def left(self) -> str | None:
        """For the trace: who has no first mail yet, and whether anything went out since the last plan."""
        teams = self._files.without_a_mail()
        if not teams:
            return None
        last = self._store.one("SELECT done_at FROM jobs WHERE kind = 'plan' AND state = 'done' ORDER BY n DESC LIMIT 1")
        since = self._store.one("SELECT count(*) AS n FROM actions WHERE kind = 'mail' AND json_extract(proposal, '$.step') = 1 AND state = 'done' AND done_at >= ?", last["done_at"])["n"] if last else None
        news = "" if since is None else f" Since the last plan {since or 'no'} first mails went out."
        return f"{len(teams)} teams can get a first mail and have none: {', '.join(teams)}.{news}"
