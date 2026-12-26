"""The agents at work: which event goes to which agent, what is due, who works next, and what becomes of a result.

The agents think, the core acts. A job ends with a saved result, and only then the core carries it out. So a crash, a second
try or another model in the middle of a job cannot send anything.
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
from collections.abc import Iterable
from typing import Any

from gatehouse.agents import away
from gatehouse.agents.circles import AGAIN
from gatehouse.agents.first_mails import FirstMails
from gatehouse.agents.files import ABOUT_THE_FIT, Files
from gatehouse.agents.gateway import BudgetUsed, Gateway, Moved, NoAnswer, Stopped, TimeIsUp
from gatehouse.agents.heartbeat import Heartbeat
from gatehouse.agents.job import FOLLOW_UP, NEW, OWED, PEOPLE, PLAN, Job
from gatehouse.agents.learning import Trial
from gatehouse.agents.loop import Loop
from gatehouse.agents.ours import ALREADY, WHO_IS_A_CUSTOMER, already_ours
from gatehouse.agents.reviewer import Reviewer
from gatehouse.core.alike import alike
from gatehouse.core.clock import stamp
from gatehouse.core.proposals import Origin, aim_at, behind
from gatehouse.core.store import as_json, hash_of
from gatehouse.core.verdicts import HOUSE_RULES
from gatehouse.reads import Reads
from gatehouse.registry import rule_text

RANK = {"mail.received": PEOPLE, "chat.message": PEOPLE, "approval.decided": OWED, "delivery.updated": OWED, "owed": OWED, "follow_up": FOLLOW_UP, "ask_first": NEW, "task": NEW, "plan": PLAN, "lesson": PLAN}
_SAFE = ("opt_out", "decline", "hold", "remember", "note_rule", "forget_me", "hand_to_owner")  # what counts also when the job did not work out
_FIRST = ("reply", "owed", "mail", "call")  # what people wait for goes out before what the owner has to decide


class Crew:
    def __init__(self, gateway: Gateway, reads: Reads | None = None):
        self.gateway, self._reads, self.timing = gateway, reads, gateway.timing
        self._tasks: dict[str, tuple[Job, asyncio.Task]] = {}
        self.trial: Trial | None = None  # plays the evals with a new version of an agent record. Without it no version is proposed to the owner
        self._over = 0  # jobs that ended, to see whether something new can be due

    def join(self, run: Any) -> None:
        """Start to work for this run. From now on no agent's own words leave without a second look."""
        self._run, self._office, self._store, self._exit = run, run._office, run.store, run._exit
        self._at = run._at
        self.gateway.join(self._office, lambda: self._exit.stopped)
        self.files = Files(self._office, self._exit, self._reads, self.timing)
        self.reviewer = Reviewer(self.files, self.gateway)
        self.loop = Loop(self.files, self.gateway, self.reviewer, self._store.path.with_name(f"{self._store.path.stem}.jobs.db"), self._at)
        self.first_mails = FirstMails(self, run)
        self.heartbeat = Heartbeat(self, run)
        run.second_check(self.reviewer.ask)

    async def start(self) -> None:
        """What an earlier start left behind: threads of jobs that are over, and waits that begin anew."""
        await self._sweep()
        self._store.run("UPDATE jobs SET next_try = NULL WHERE state != 'done'")

    async def _sweep(self) -> None:
        """Delete what was said in jobs that are over."""
        open_threads = {Job.of(row).thread for row in self._store.every("SELECT * FROM jobs WHERE state = 'open'")}
        for thread in await self.loop.threads():
            if thread not in open_threads:
                await self.loop.forget(thread)

    def close(self) -> None:
        for _, task in self._tasks.values():
            task.cancel()
        self.loop.close()

    def deadline(self, *, starting: bool = False) -> float:
        """When we have to give control back, on the gateway's clock."""
        return self.gateway.clock() + (self.timing.start_slice_s if starting else self.timing.slice_s)

    # --- who gets it ---

    def route(self, event: sqlite3.Row) -> bool:
        """Save the job of an event. Gives whether there is one. The triggers of the records are the whole table."""
        if self._store.run("UPDATE jobs SET next_try = NULL WHERE event = ? AND state != 'done'", event["id"]):  # it came again
            return True
        if self._store.one("SELECT 1 FROM jobs WHERE event = ?", event["id"]):
            return False
        kind, payload = event["kind"], json.loads(event["payload"])
        person, team, task, about = event["person"], event["team"], {}, event["id"]
        decided, facts = None, {}
        if kind in ("mail.received", "chat.message"):
            facts["from"] = "own_people" if person in self._office.live.own_people else "prospect"
            if facts["from"] == "prospect" and kind == "mail.received":
                self._writes_when_they_are_back(event, payload)
            if facts["from"] == "own_people":
                self._open_again(event["id"], str(payload.get("text") or ""))
                if self.receiver("plan"):
                    self.first_mails.heard(event["id"], person, str(payload.get("text") or ""))
        elif kind == "approval.decided":
            decided = self._store.one("SELECT * FROM approvals WHERE event = ?", event["id"])
            action = self._store.one("SELECT * FROM actions WHERE approval = ? ORDER BY id DESC LIMIT 1", decided["id"]) if decided else None
            if action is None:
                return self._no_route(event, "the decision changed nothing")
            if decided["state"] == "no" and "comment" in payload and self._again(action, str(payload["comment"])):
                return False  # the decision itself is over
            person, team = behind(self._store, action), action["team"]
            facts, task, about = {"kinds": decided["kind"], "decision": decided["state"]}, {"answers": f"decision:{decided['id']}"}, f"{decided['id']}:{decided['state']}"
        elif kind == "delivery.updated":
            order = self._store.one("SELECT * FROM actions WHERE kind = 'pilot' AND team = ? AND json_extract(proposal, '$.number') = ? AND state IN ('done', 'unknown') ORDER BY id DESC LIMIT 1", payload.get("team"), payload.get("number"))
            if order is None:
                return self._no_route(event, "we know no such order")
            person, team, task = behind(self._store, order), order["team"], {"answers": f"delivery:{event['id']}"}
        for id, trigger in self.triggers():
            if trigger.get("event") == kind and all(_fits(trigger.get(name), value) for name, value in facts.items()):
                if "answers" in task and person is None:
                    return self._no_route(event, "nobody there has ever written to us")
                return self.add(id, kind, about, event=event["id"], person=person, team=team, task=task | ({"skill": trigger["skill"]} if "skill" in trigger else {}))
        return self._no_route(event, "no agent has it as a trigger")

    def _writes_when_they_are_back(self, event: sqlite3.Row, payload: dict) -> None:
        """An automatic reply that asks us to write later becomes one promise with a day. A second one before that day only moves the day."""
        person, team, text = event["person"], event["team"], f"{payload.get('subject') or ''}\n{self.files.their_words(event['person'], str(payload.get('text') or ''))}"
        if person is None or self._office.contacts.left_alone(person, team) or not away.asks_to_write_later(text):
            return
        gap = max((rule["values"]["days"] for rule in self._office.live.all("rule").values() if rule["type"] == "follow_up_gap"), default=3)
        day = away.due(text, self._office.clock.now(), gap).isoformat()
        with self._store.transaction():
            if not self._store.run(f"UPDATE commitments SET due = max(due, ?) WHERE person = ? AND kept_at IS NULL AND action_key LIKE '{away.AWAY}:%'", day, person):
                self._store.run("INSERT OR IGNORE INTO commitments (action_key, n, person, team, text, due, made_at) VALUES (?, 1, ?, ?, ?, ?, ?)", f"{away.AWAY}:{event['id']}", person, team, away.WHAT, day, self._now())
        self._office.trace.write("write later", trigger=event["id"], person=person, team=team, reason=f"their automatic reply asks for it, due {day}")

    def _open_again(self, event: str, said: str) -> None:
        """One of our own people says which product a team gets. Whoever was with the owner only for that question can get mail again."""
        if not any(product in said for product in self.files.products):
            return
        for mark in self._store.every("SELECT marks.*, contacts.team FROM marks JOIN contacts ON contacts.kind = 'person' AND contacts.id = marks.id WHERE what = 'handed' AND marks.kind = 'person' AND lifted_at IS NULL AND marks.source LIKE 'job:%:task:%'"):
            if ABOUT_THE_FIT.search(mark["because"]) and self._office.contacts.name("team", mark["team"]) in said:
                self._office.contacts.lift("handed", mark["id"])
                self._office.trace.write("open again", trigger=event, person=mark["id"], team=mark["team"], reason=f"the question is answered: {mark['because']}")

    def _again(self, action: sqlite3.Row, comment: str) -> bool:
        """After a no with a comment the author gets one more try. What it writes then waits for the owner again."""
        origin = json.loads(action["origin"])
        first = self._store.one("SELECT * FROM jobs WHERE agent = ? AND (id = ? OR event = ?) ORDER BY n DESC LIMIT 1", origin["agent"], origin["trigger"], origin["trigger"])
        if first is None or action["kind"] not in _FIRST or "again" in json.loads(first["task"]):
            return False
        task = json.loads(first["task"]) | {"again": True, "last_time": f"The owner said no to this text: \"{(action['text'] or '')[:800]}\" and added: \"{comment[:800]}\" Write it anew."}
        return self.add(first["agent"], first["kind"], f"again:{action['approval']}", event=first["event"], person=first["person"], team=first["team"], task=task)

    def _no_route(self, event: sqlite3.Row, why: str) -> bool:
        self._office.trace.write("no route", trigger=event["id"], kind=event["kind"], reason=why)
        return False

    def triggers(self) -> Iterable[tuple[str, dict]]:
        return [(id, trigger) for id, record in sorted(self._office.live.all("agent").items()) for trigger in record["triggers"]]

    def receiver(self, due: str) -> tuple[str, dict] | None:
        """The agent for something that code found to be due."""
        return next(((id, trigger) for id, trigger in self.triggers() if trigger.get("due") == due), None)

    def add(self, agent: str, kind: str, about: str, *, event: str | None = None, person: str | None = None, team: str | None = None, task: dict | None = None) -> bool:
        """One job per agent, trigger and subject, whatever happens in between. Gives whether it is new."""
        id = f"job:{agent}:{kind}:{about}"
        new = self._store.run(
            "INSERT OR IGNORE INTO jobs (id, agent, kind, event, person, team, task, rank, saved_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", id, agent, kind, event, person, team, as_json(task or {}), RANK.get(kind, OWED), self._now(),
        )
        if new:
            self._office.trace.write("job", trigger=event or about, agent=agent, action=id)
            self._at("job_saved", id)
        return bool(new)

    def is_open(self, event: str) -> bool:
        return self._store.one("SELECT 1 FROM jobs WHERE event = ? AND state != 'done'", event) is not None

    # --- who works next ---

    async def go_on(self, until: float) -> None:
        """Look for what is due and work on it. A job that ends may make the next one due: the last research makes room for the plan."""
        while True:
            before = self._over
            await self.heartbeat.beat()
            await self.work(until)
            await self._exit.work_due()
            if self._over == before or self._exit.stopped or self.gateway.clock() >= until:
                break
        if not self._exit.stopped:
            await self.heartbeat.stages()  # at the end, so that an answer and an opt-out of one mail are one change

    async def work(self, until: float) -> None:
        """Work on all jobs that are due, several at once, until nothing is left or the time is up. What is not done goes on later."""
        while True:
            while self.gateway.clock() < until and (job := self._next()):
                self._tasks[job.id] = (job, asyncio.create_task(self._one(job, until)))
            if not self._tasks:
                return
            await asyncio.wait([task for _, task in self._tasks.values()], return_when=asyncio.FIRST_COMPLETED)

    def _next(self) -> Job | None:
        """Answers to people first. Never two jobs for one team, and one place stays free for people."""
        if self._exit.stopped or len(self._tasks) >= self.timing.at_once:
            return None
        busy = {job.lane for job, _ in self._tasks.values()}
        for row in self._store.every("SELECT * FROM jobs WHERE state != 'done' ORDER BY rank, n"):
            job = Job.of(row)
            if job.kind == "task" and job.task.get("step") == 1 and not self.heartbeat.may_write_first():
                continue
            if job.id in self._tasks or job.lane in busy or not self._exit.is_due(row):
                continue
            if job.answers_people or len(self._tasks) < self.timing.at_once - self.timing.kept_free:
                return job
        return None

    async def _one(self, job: Job, until: float) -> None:
        """One job, as far as it gets now. Nothing that goes wrong here stops the others."""
        try:
            while job.state == "open":
                if self._office.live.get("agent", job.agent) is None:
                    raise RuntimeError(f"there is no agent '{job.agent}'")
                if circle := self.files.in_circles(job):
                    return self._ends_a_circle(job, *circle)
                if self.files.only_a_call_again(job):
                    return self._no_third_call(job)
                if why := self._not_needed(job):
                    return self._drop(job, why)
                try:
                    result = await self.loop.run(job, until)
                except Moved as moved:
                    old, moves = job.thread, job.moves + 1
                    self._office.trace.write("begins again", trigger=job.trigger, agent=job.agent, action=job.id, reason=f"another model has to go on: {moved}")
                    self._store.run("UPDATE jobs SET moves = ? WHERE id = ?", moves, job.id)
                    await self.loop.forget(old)
                    job = self._get(job.id)
                    continue
                if self._exit.stopped:
                    return
                self._store.run("UPDATE jobs SET state = 'result', result = ? WHERE id = ? AND state = 'open'", as_json(result), job.id)
                self._at("result_saved", job.id)
                job = self._get(job.id)
            if job.state == "result" and not self._exit.stopped:
                await self._carry_out(job, json.loads(job.result))
        except (TimeIsUp, Stopped):
            pass  # it stays open and goes on from its last step
        except BudgetUsed as used:
            self._store.run("UPDATE jobs SET next_try = ? WHERE id = ?", used.until, job.id)
            self._office.trace.write("job waits", trigger=job.trigger, agent=job.agent, action=job.id, reason=str(used), next_try=used.until)
            self._exit.item(f"budget:{self._now()[:10]}", f"{used}. Work that waits goes on the next day, answers to people first.", once=str(used))
        except NoAnswer as none:
            self._waits(job, str(none), models=True)
        except Exception as fault:
            self._waits(job, f"{type(fault).__name__}: {fault}")
        finally:
            self._tasks.pop(job.id, None)

    def _not_needed(self, job: Job) -> str | None:
        """Found without a model: the world changed since the job was saved, and its message may not go out any more."""
        if "step" in job.task:
            on_hold = self._office.contacts.marked("hold", job.person, job.team)
            handed = self._office.contacts.marked("handed", None, job.team)  # a task can be older than the word of a colleague that they are our customer
            return on_hold["because"] if on_hold else handed["because"] if handed and handed["because"] == ALREADY else self.files.dry_run(job)
        if "answers" in job.task:
            result = self.files.try_out({"kind": "owed", "answers": job.task["answers"], "text": "x"}, job)
            return result.reason if result.status in ("refused", "done", "unfit") else None
        return None

    def _ends_a_circle(self, job: Job, last: str, after: int) -> None:
        """No model is asked any more until they write something new. The owner hears of each circle once."""
        why = f"the exchange goes in circles: the last {after} messages of {self._office.name(job.person)} say only what they said before"
        new, now = (self.files.message_of(job, id) or "" for id in (last, job.event))
        self._exit.item(f"circle:{last}", f"{why}. We do not answer any more until they write something new, and you have them now.\nThe last one with something new:\n{new[:1000]}\nWhat they wrote now:\n{now[:1000]}", once="circle")
        self._office.contacts.mark("handed", person=job.person, because="the exchange goes in circles", source=job.id)
        if after == AGAIN + 1:
            self._office.trace.write("in circles", trigger=job.trigger, agent=job.agent, action=job.id, person=job.person, team=job.team, reason=why)
        self._drop(job, why)

    def _no_third_call(self, job: Job) -> None:
        """Two calls have passed, and they ask for one more. A person has to find out what went wrong. The owner hears of it once."""
        passed, name = self.files.calls_of(job.person)[1], self._office.name(job.person)
        why = f"{name} asks for one more call after {len(passed)} that were booked and whose time has passed"
        self._exit.item(f"calls:{job.person}", f"{why}: {', '.join(f'{at:%Y-%m-%d %H:%M}' for at in passed)} UTC. We book no further one and do not answer the same wish again. Please talk to them.", once="calls")
        self._office.contacts.mark("handed", person=job.person, because="several calls were booked and passed, and they ask for another one", source=job.id)
        self._drop(job, why)

    def _drop(self, job: Job, why: str) -> None:
        """A mail of a sequence may be due again later, so its job leaves no trace in the store."""
        with self._store.transaction():
            if "step" in job.task:
                self._store.run("DELETE FROM jobs WHERE id = ?", job.id)
            else:
                self._store.run("UPDATE jobs SET state = 'done', outcome = ?, done_at = ? WHERE id = ?", as_json({"end": "not needed", "why": why}), self._now(), job.id)
            if job.event:
                self._run.event_done(job.event)
        self._office.trace.write("job not needed", trigger=job.trigger, agent=job.agent, action=job.id, reason=why)

    def _waits(self, job: Job, why: str, *, models: bool = False) -> None:
        """The job stays open and has its next try. The owner hears of it once, and once more after the fifth try. An outage of the models is told once for all jobs."""
        tries, why = job.tries + 1, self._exit.without_tokens(why)
        next_try = self._exit.next_try(tries)
        self._store.run("UPDATE jobs SET tries = ?, next_try = ? WHERE id = ?", tries, next_try, job.id)
        self._office.trace.write("job failed", trigger=job.trigger, agent=job.agent, action=job.id, reason=why, tries=tries, next_try=next_try)
        what = f"The agent '{job.agent}' could not finish its work" + (f" for {self._office.name(job.person) or self._office.contacts.name('team', job.team)}" if job.person or job.team else "")
        if models:
            since = self._store.get("models_out_since")
            if since is None:
                self._store.set("models_out_since", since := self._now())
            self._exit.item(f"models:{since}", f"No model answers since {since[:16]} UTC, so our agents wait: {why[:600]}. Rules, opt-outs, a stop and what you approved go on without them. We try again on our own.", once="models")
        elif tries == 1:
            self._exit.item(job.id, f"{what}: {why}. We try it again on our own.", once="first")
        if self._exit.often_enough(tries):
            self._exit.item(job.id, f"{what} in {tries} tries, the last one on {self._now()[:16]} UTC: {why[:600]}. {self._exit.goes_on}", once="tries")

    def _get(self, id: str) -> Job:
        return Job.of(self._store.one("SELECT * FROM jobs WHERE id = ?", id))

    # --- what becomes of a result ---

    async def _carry_out(self, job: Job, result: dict) -> None:
        """Opt-outs first, then what the agent noted, then the actions. After a crash this runs again: fixed keys keep that harmless."""
        if result["by"]:
            self._store.run("DELETE FROM control WHERE key = 'models_out_since'")
        kept, done_well = result["kept"], result["end"] == "enough"
        if not done_well:
            kept = [one for one in kept if one["tool"] in _SAFE]
        if job.kind == "plan":
            self.first_mails.planned(job, kept)  # before its tasks are jobs
        if job.kind == "ask_first":
            kept = self._with_the_customers(kept)
        for one in sorted(kept, key=lambda one: one["tool"] != "opt_out"):
            if note := getattr(self, f"_note_{one['tool']}", None):
                note(job, one)
        news = None if any(one["tool"] == "owed" for one in kept) or done_well and not any(one["tool"] == "hand_to_owner" for one in kept) else self._news_by_code(job)
        if news:
            kept = [*kept, {"tool": "owed", "proposal": news}]
        elif not done_well:
            self._hand_over(job, result)
        actions = sorted((one for one in kept if "proposal" in one), key=lambda one: (one["tool"] not in _FIRST, one["tool"] != "call"))  # a call is booked before anybody reads of it
        origin = Origin(agent=job.agent, trigger=job.trigger, model=result["by"], tokens=result["usage"]["tokens_in"] + result["usage"]["tokens_out"], cost_cents=result["usage"]["list_cents"])
        not_out = []
        for n, one in enumerate(actions):
            sent = await self._exit.perform(one["proposal"], origin)
            if n == 0:
                self._at("first_proposal", job.id)
            if sent.status == "stopped":
                raise Stopped
            taken = sent.status == "refused" and one["tool"] == "call" and sent.rule is None
            if sent.status == "refused" and one["tool"] == "reply" and not self._office.contacts.left_alone(job.person, job.team):
                self._exit.item(job.id, f"Our answer to {self._office.name(job.person)} may not go out: {sent.reason}. The draft: \"{one['proposal']['text'][:1000]}\"", once="no answer")
            if sent.status == "rewrite" or taken or sent.status == "refused" and "second check" in sent.reason:
                not_out.append((one, sent.reason))
        if not_out and job.attempt == 1:
            return await self._once_more(job, "; ".join(f"{one['tool']}: {why}" for one, why in not_out))
        for one, why in not_out:
            self._hand_over(job, {"draft": one["proposal"].get("text", ""), "reasons": [why], "end": "it did not fit twice"})
        self.first_mails.ended(job, result | ({"kept": [], "end": "it did not fit twice", "reasons": [why for _, why in not_out]} if not_out else {}))
        await self._is_done(job, result)

    def _with_the_customers(self, kept: list[dict]) -> list[dict]:
        """Who is a customer already is asked of every one of our own people, whatever the lead asks. Observed: it went only to the owner, who had nothing to add, and somebody else knew it."""
        kept, asked = [dict(one) for one in kept], {}
        for one in kept:
            if one["tool"] == "ask" and "proposal" in one:
                asked.setdefault(one["proposal"]["person"], []).append(one)
        for person in self._office.live.own_people:
            ours = asked.get(person, [])
            if any(re.search(r"\bcustomers?\b[^?\n]*\?", one["proposal"]["text"], re.IGNORECASE) for one in ours):
                continue
            if ours:
                ours[0]["proposal"] = ours[0]["proposal"] | {"text": f"{ours[0]['proposal']['text'].rstrip()}\n{WHO_IS_A_CUSTOMER}"}
            else:
                kept.append({"tool": "ask", "proposal": {"kind": "ask", "person": person, "text": WHO_IS_A_CUSTOMER}})
        return kept

    def _news_by_code(self, job: Job) -> dict | None:
        """The bare fact about their order, from our own records. Observed: no draft passed the second check, and the customer never heard of the owner's yes."""
        what, _, id = job.task.get("answers", "").partition(":")
        if what == "decision" and (asked := self._exit.approvals.get(id)) and asked["kind"] == "pilot" and asked["state"] in ("yes", "no"):
            news = "{{owner.name}} approved your pilot order. It is with our delivery service now." if asked["state"] == "yes" else "{{owner.name}} did not approve your pilot order, so nothing is ordered."
        elif what == "delivery" and (event := self._store.one("SELECT payload FROM events WHERE id = ?", id)):
            said = json.loads(event["payload"])
            news = f"This is what our delivery service says about your pilot order {said['number']}: {str(said.get('state')).replace('_', ' ')}, changes done: {said.get('changes_done') or 0}."
        else:
            return None
        proposal = {"kind": "owed", "answers": job.task["answers"], "text": f"Hello {{{{person.name}}}},\n\n{news}\n\n{{{{business}}}}"}
        self._exit.verdicts.save(proposal, aim_at(proposal, self._office), [], model="fixed text")
        self._office.trace.write("told by code", trigger=job.trigger, agent=job.agent, action=job.id, reason="no draft of the agent passed, so code tells them the bare fact")
        return proposal

    async def _once_more(self, job: Job, why: str) -> None:
        """The world changed between the draft and the sending. One new attempt with a fresh look at everything, then the owner has to."""
        old = job.thread
        self._store.run("UPDATE jobs SET state = 'open', result = NULL, attempt = attempt + 1, moves = 0, task = json_set(task, '$.last_time', ?) WHERE id = ?", why[:600], job.id)
        self._office.trace.write("one more attempt", trigger=job.trigger, agent=job.agent, action=job.id, reason=why)
        await self.loop.forget(old)

    async def _is_done(self, job: Job, result: dict) -> None:
        """The job and its event are over in one step. Then everything that was said in it is deleted."""
        with self._store.transaction():
            outcome = {"end": result["end"], "tools": [one["tool"] for one in result["kept"]], "usage": result["usage"], "turns": result["turns"], "by": result["by"]}
            self._store.run("UPDATE jobs SET state = 'done', result = NULL, outcome = ?, done_at = ? WHERE id = ?", as_json(outcome), self._now(), job.id)
            self._office.trace.write("job done", trigger=job.trigger, agent=job.agent, action=job.id, reason=result["end"], tools=outcome["tools"])
            if job.event:
                self._run.event_done(job.event)
            if any(one["tool"] == "forget_me" for one in result["kept"]):
                self._run.forget_person(job.person, job.trigger)
                self._store.run("DELETE FROM control WHERE key = ?", f"no_mail:{job.team}")  # it may say why nobody wrote to them
        self._over += 1
        self._at("before_thread_deleted", job.id)
        await self.loop.forget(job.thread)
        if any(one["tool"] == "forget_me" for one in result["kept"]):
            await self._sweep()  # other jobs about the same person ended with it

    def _hand_over(self, job: Job, result: dict) -> None:
        """The agent did not manage. The owner gets the last draft and the reasons, and has this person from now on."""
        who = self._office.name(job.person) or self._office.contacts.name("team", job.team)
        lines = [f"The agent '{job.agent}' could not finish its work{f' for {who}' if who else ''}: {result['end']}. Please take over."]
        lines += [f"What stood in the way: {'; '.join(result['reasons'])[:800]}"] if result.get("reasons") else []
        lines += [f"The last draft, not sent: \"{result['draft'][:1000]}\""] if result.get("draft") else []
        self._exit.item(job.id, "\n".join(lines), once="hand over")
        if job.person and job.person not in self._office.live.own_people:
            self._office.contacts.mark("handed", person=job.person, because=f"an agent did not manage: {result['end']}", source=job.id)
            self._a_customer_already(job)

    # --- what an agent noted, one function for each tool ---

    def _note_opt_out(self, job: Job, one: dict) -> None:
        self._run.leave_alone(person=one.get("person"), team=one.get("team"), because=job.trigger)
        if one.get("item"):
            self._exit.item(job.id, one["item"], once="opt-out")

    def _note_decline(self, job: Job, one: dict) -> None:
        self._office.contacts.mark("declined", person=one.get("person"), team=one.get("team"), because=one["quote"], source=job.id)

    def _note_hold(self, job: Job, one: dict) -> None:
        self._office.contacts.mark("hold", person=one.get("person"), team=one.get("team"), because=one["why"], source=job.id)

    def _note_hand_to_owner(self, job: Job, one: dict) -> None:
        who, unclear = self._office.name(job.person), "step" in job.task and ABOUT_THE_FIT.search(one["reason"])
        if not unclear or self._first_question(job, one["reason"]):
            self._exit.item(job.id, f"{f'{who} needs you' if who else 'Something needs you'}: {one['reason']}", once="needs you")
        if job.person and job.person not in self._office.live.own_people:
            self._office.contacts.mark("handed", person=job.person, because=one["reason"], source=job.id)
            self._a_customer_already(job)

    def _a_customer_already(self, job: Job) -> None:
        """Who writes that they are our customer speaks for the whole team, so none of them gets a mail of a sequence. Only their own words count, not what an agent makes of them."""
        event = self._store.one("SELECT payload FROM events WHERE id = ? AND kind = 'mail.received'", job.event) if job.event and job.team else None
        said, name = json.loads(event["payload"]) if event else {}, self._office.contacts.name("team", job.team)
        if not already_ours(self.files.their_words(job.person, str(said.get("text") or "")), self._office.live.owner["business"], name or ""):
            return
        self._office.contacts.mark("handed", team=job.team, because=ALREADY, source=job.id)
        self._exit.item(f"customer:{job.team}", f"{name}: {ALREADY}. So nobody of that team gets a first mail or a follow-up. If we should write all the same, name the team and the product, for example \"{name} gets {self.files.products[0]}\".", once="customer")
        self._office.trace.write("to the owner", trigger=job.trigger, agent=job.agent, team=job.team, reason=ALREADY)

    def _first_question(self, job: Job, why: str) -> bool:
        """Whether the owner has not been asked yet what this team needs. Observed: four mails about one team, one for each of its people."""
        by = self._store.get(f"unclear:{job.team}")
        if by in (None, job.id):  # the same job again, after a crash
            self._store.set(f"unclear:{job.team}", job.id)
            return True
        self._office.trace.write("not asked again", trigger=job.trigger, agent=job.agent, action=job.id, reason=f"the owner was asked about {self._office.contacts.name('team', job.team)} already: {why}")
        return False

    def _note_remember(self, job: Job, one: dict) -> None:
        self._remember(job, **one["memory"])

    def _remember(self, job: Job, scope: str, subject: str, key: str, value: str) -> None:
        event = self._store.one("SELECT at FROM events WHERE id = ?", job.event) if job.event else None
        self._run.memory.remember(scope, subject, key, value, source=job.trigger, source_time=event["at"] if event else None)

    def _note_fit(self, job: Job, one: dict) -> None:
        several = len(self.files.products) > 1
        self._remember(job, "prospect", job.team, "fit", f"{one['fits']}{', ' + one['product'] if several and one.get('product') else ''}. {one['why']}")
        if one["fits"] == "no":
            self._office.trace.write("closed", trigger=job.trigger, agent=job.agent, team=job.team, reason=one["why"])
        for fact in one["facts"]:
            self._remember(job, "prospect", job.team, " ".join(fact["key"].lower().split()), fact["value"])
        if several and one.get("product"):
            self._remember(job, "prospect", job.team, "product", one["product"])
        if several and one["fits"] != "no" and (why := self.files.no_first_mail(job.team)) and self._first_question(job, why):
            self._exit.item(job.id, f"No first mail can start: {why}. Their need, as far as we know: {one['why']} Please decide it.", once="which product")

    def _note_forecast(self, job: Job, one: dict) -> None:
        self._store.run(
            "INSERT OR IGNORE INTO forecasts (id, what, number, until, campaign, job, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            f"forecast:{hash_of([job.id, one['what'], one['until']])[:12]}", one["what"], one["number"], one["until"], self.files.campaign, job.id, self._now(),
        )

    def _note_assign_task(self, job: Job, one: dict) -> None:
        if (product := one["task"].get("product")) and job.person in self._office.live.own_people:  # what they decided counts for everybody of the team
            self._remember(job, "prospect", one["team"], "product", product)
            self._remember(job, "prospect", one["team"], "fit", f"yes, {product}. {self._office.name(job.person)} decided it.")
        about = f"{one['person']}:{self.files.campaign}:{one['task']['step']}" if one.get("person") and "step" in one["task"] else one["team"]
        task = one["task"] | {"plan": job.id}  # so a forecast is scored with the people of its own plan
        if why := [f"{self._office.name(old['person'])}: {old['why']}" for old in self.files.tries(one["team"]) if old["person"]]:
            task["last_time"] = f"no mail came of it. {'; '.join(why)}"
        if self._store.one("SELECT 1 FROM jobs WHERE id = ? AND state = 'done'", f"job:{one['agent']}:task:{about}"):  # it wrote nothing, else this person could not get a first mail now
            about = f"{about}:{job.trigger}"
        if self.add(one["agent"], "task", about, person=one.get("person"), team=one["team"], task=task):
            return
        there = self._store.one("SELECT state, json_extract(task, '$.plan') AS plan FROM jobs WHERE id = ?", f"job:{one['agent']}:task:{about}")
        if there["plan"] != job.id:  # after a crash it is there because of this very job
            why = "the same task is still open" if there["state"] != "done" else "the same task is over already"
            self._office.trace.write("task not given", trigger=job.trigger, agent=job.agent, action=job.id, team=one["team"], person=one.get("person"), reason=f"{one['agent']}: {why}")

    def _note_propose_change(self, job: Job, one: dict) -> None:
        self.heartbeat.learning.propose(job, one["agent"], one["instruction"], one["why"])

    def _note_note_rule(self, job: Job, one: dict) -> None:
        who, live = self._office.live.own_people.get(job.person, "Somebody of your team"), self._office.live
        known = [*((row["source"], row["value"].rpartition(" (said ")[0]) for row in self._run.memory.read(*HOUSE_RULES)), *(("the rules", rule_text(live, id)) for id in live.all("rule"))]
        if any(source != job.trigger and alike(one["text"], text) for source, text in known):
            return self._office.trace.write("known already", trigger=job.trigger, agent=job.agent, action=job.id, reason=f"a rule that we keep to: {one['text']}")
        self._remember(job, "business", "rules", f"told {hash_of(one['text'])[:12]}", f"{one['text']} (said {who})")
        self._exit.item(job.id, f"{who} told us a rule: \"{one['text']}\" Our agents keep to it from now on. Please make it a rule of yours if it should stay.", once=f"rule {one['text']}")

    def _now(self) -> str:
        return stamp(self._office.clock.now())


def _fits(wanted: Any, value: str) -> bool:
    return wanted is None or wanted == "any" or (value in wanted if isinstance(wanted, list) else value == wanted)
