"""The one way out. Every write to the outside goes through `Exit.perform`, and no other module calls a door.

An action goes from saved (or waiting, then approved) over sending to done. It can also end as refused, as replaced by a
newer draft, or as unknown when nobody can say whether the service took it.

One lock covers the last check and the door call, so `stop` can wait for the call that is on its way. Taking an action for
sending is one atomic step in the store, so a second copy of this program can never send it too.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from datetime import timedelta
from typing import Any

from gatehouse.config import CoreTiming
from gatehouse.core import drafts, weekdays
from gatehouse.core.approvals import ARRIVED, Approvals
from gatehouse.core.clock import parse, stamp
from gatehouse.core.facts import gather, unapproved, unread_mail, versions
from gatehouse.core.office import Office
from gatehouse.core.policy import Decision, decide
from gatehouse.core.proposals import CODE, KINDS, Aim, Origin, Result, Unfit, aim_at, check_fields, due_together, for_the_rules, kind_of
from gatehouse.core.store import as_json, hash_of
from gatehouse.core.text import Finished
from gatehouse.core.verdicts import Verdicts, in_words
from gatehouse.doors.base import Door, Message, NotTaken
from gatehouse.transport.redaction import redact_string

_CAN_GO = ("saved", "waiting", "approved")  # nothing is on its way


@dataclass(frozen=True)
class Draft:
    """An action as it would leave now, and what the rules say about it."""

    finished: Finished
    decision: Decision
    fingerprint: str
    versions: dict[str, int]


class Exit:
    def __init__(self, office: Office, doors: dict[str, Door], timing: CoreTiming, *, worker: str, is_gone: Callable[[str], bool], at: Callable[[str, str], None]):
        self._office, self._store, self._doors, self._timing = office, office.store, doors, timing
        self._worker, self._is_gone, self._at = worker, is_gone, at
        self.approvals = Approvals(office)
        self.verdicts = Verdicts(office)
        self.second_check: Callable[[dict, Aim], Awaitable[bool]] | None = None  # asks for a verdict. Whoever runs agents on models sets it
        self._lock = asyncio.Lock()
        self._added: list[int] = []  # actions that code made on the way and that still have to be sent

    # --- the public part ---

    async def perform(self, proposal: Any, origin: Origin) -> Result:
        """Check a proposal, save it under its key, and send it once if the rules allow it."""
        by_code = origin.agent is None
        try:
            check_fields(proposal, by_code=by_code)
            if not by_code and self._office.live.get("agent", origin.agent) is None:
                raise Unfit(f"there is no agent '{origin.agent}'")
            with self._store.transaction():
                saved = self._save(proposal, origin, aim_at(proposal, self._office))
        except Unfit as unfit:
            self._trace("refused", origin, "", reason=str(unfit))
            return Result("refused", reason=str(unfit))
        if isinstance(saved, Result):
            return saved
        self._at("saved", self._get(saved)["key"])
        return await self._advance(saved)

    def try_out(self, proposal: Any, origin: Origin) -> Result:
        """What would happen with this proposal now, with the same facts and the same decision. Nothing is saved.

        The status is unfit, refused, rewrite, waiting, fits or, when its key is used up, done.
        """
        try:
            check_fields(proposal, by_code=origin.agent is None)
            aim = aim_at(proposal, self._office)
        except Unfit as unfit:
            return Result("unfit", reason=str(unfit))
        old = self._store.one("SELECT * FROM actions WHERE key = ? AND state NOT IN ('refused', 'replaced')", aim.key)
        if old and old["state"] in ("sending", "done", "unknown") and not old["finished_at"]:
            return Result("done", aim.key, reason=f"{self._describe(old)} has gone out already")
        draft = self._check(proposal, origin, aim)
        decision, problems = draft.decision, draft.finished.problems
        status = "refused" if decision.tier == "never" else "rewrite" if problems else "waiting" if decision.tier == "wait" else "fits"
        return Result(status, aim.key, decision.rule, "; ".join(problems) if status == "rewrite" else decision.reason)

    async def work_due(self) -> None:
        """Look again at every action that is not finished. What is not due or not allowed stays where it is."""
        for row in self._store.every("SELECT id FROM actions WHERE state IN ('saved', 'waiting', 'approved', 'sending') ORDER BY id"):
            if self.stopped:
                return
            await self._advance(row["id"])

    def is_due(self, row: sqlite3.Row) -> bool:
        """Whether the wait of an action, an event or a job is over."""
        return row["next_try"] is None or parse(row["next_try"]) <= self._office.clock.now()

    def next_try(self, tries: int) -> str:
        """When to try again after so many tries that failed. The waits grow, and the last one stays."""
        waits = self._timing.retry_after_min
        return stamp(self._office.clock.now() + timedelta(minutes=waits[min(tries, len(waits)) - 1]))

    def often_enough(self, tries: int) -> bool:
        """After the fifth try the owner has to know. We go on all the same."""
        return tries > len(self._timing.retry_after_min)

    @property
    def goes_on(self) -> str:
        return f"It stays open, and we go on trying every {self._timing.retry_after_min[-1] / 60:g} virtual hours."

    def without_tokens(self, fault: str) -> str:
        """The text of an error as we may save and send it. A service may repeat our token in it, and not every token looks like one."""
        return redact_string(fault, [token for door in self._doors.values() for token in door.tokens])

    def item(self, about: str, text: str, *, once: str | None = None) -> None:
        """Something that only the owner can settle: a note, and a mail that tells the owner. `once`: told once, whatever the words are."""
        with self._store.transaction():
            id = f"item:{hash_of([about, once or text])[:16]}"
            if self._store.run("INSERT OR IGNORE INTO owner_notes (id, kind, about, text, at) VALUES (?, 'item', ?, ?, ?)", id, about, text, self._now()):
                self._add({"kind": "ask", "person": self._office.live.owner["owner"]["id"], "text": text})

    async def send_added(self) -> None:
        """Send what code added: requests to the approval queue and items for the owner."""
        while self._added:
            row = self._get(self._added.pop(0))
            if row:
                self._at("saved", row["key"])
                await self._advance(row["id"])

    @property
    def stopped(self) -> bool:
        return self._store.get("stopped") is not None

    async def stop(self, reason: str) -> int:
        """Nothing leaves from here on. Waits for a door call that is on its way, then says how many actions stay open."""
        if not self.stopped:
            self._store.set("stopped", {"reason": reason, "at": self._now()})
        with suppress(TimeoutError):
            async with asyncio.timeout(self._timing.stop_waits_s), self._lock:
                pass
        still_open = self._store.one("SELECT count(*) AS n FROM actions WHERE state NOT IN ('done', 'refused', 'replaced')")["n"]
        self._office.trace.write("stop", reason=reason, open_actions=still_open)
        return still_open

    # --- saving a proposal ---

    def _save(self, proposal: dict, origin: Origin, aim: Aim) -> Result | int:
        """Steps 1 to 4 of the task: facts, decision, text, and one row per key. Gives the id of the row that may go on."""
        old = self._store.one("SELECT * FROM actions WHERE key = ? AND state NOT IN ('refused', 'replaced')", aim.key)
        cancelled = old and old["kind"] == "call" and old["finished_at"]  # its key is used up, and the rules say no to it
        if old and old["state"] in ("done", "unknown") and not cancelled:
            return self._result(old)
        if old and old["state"] == "sending":  # nobody knows yet what became of it
            if self.often_enough(old["tries"]):
                self._set(old["id"], tries=0, next_try=None)
            return old["id"]
        draft = self._check(proposal, origin, aim)
        decision, problems = draft.decision, draft.finished.problems
        self._trace("decided", origin, aim.key, **asdict(decision), versions=draft.versions)
        if decision.tier == "never":
            self._insert("refused", proposal, origin, aim, draft)
            self._trace("refused", origin, aim.key, **asdict(decision), versions=draft.versions)
            return Result("refused", aim.key, decision.rule, decision.reason)
        if problems:
            self._trace("rewrite", origin, aim.key, tier=decision.tier, reason="; ".join(problems), versions=draft.versions)
            return Result("rewrite", aim.key, reason="; ".join(problems))
        if old and old["proposal"] == as_json(proposal) and json.loads(old["origin"])["agent"] == origin.agent:
            self._set(old["id"], tries=0, next_try=None)
            return old["id"]
        if old:
            self._set(old["id"], state="replaced")
            self.approvals.void(aim.key)
        return self._insert("saved", proposal, origin, aim, draft)

    def _check(self, proposal: dict, origin: Origin, aim: Aim, owner_text: str | None = None) -> Draft:
        """Facts, decision and text, all as they are at this moment. `owner_text`: the owner said yes, but with these words instead."""
        office, proposal = self._office, for_the_rules(proposal, aim, self._office.live)
        finished = drafts.finish(office, proposal, aim, by_code=origin.agent is None, approved=lambda id: self.approvals.discount(id, aim.team))
        fingerprint = hash_of({"text": finished.text, "cents": finished.cents, "team": aim.team, "prices": finished.prices})
        facts = gather(
            office, proposal, origin, aim, finished, approved_by=self.approvals.yes_by(aim.key, fingerprint),
            said_no=self.approvals.said_no(aim.key, fingerprint), asked=self.approvals.asked(aim.key),
        )
        if owner_text and facts.approved_by:
            finished.text, finished.problems = owner_text, weekdays.wrong(owner_text, office.clock.now())
        return Draft(finished, decide(proposal, facts), fingerprint, versions(office.live, proposal["kind"], finished, origin.agent))

    def _insert(self, state: str, proposal: dict, origin: Origin, aim: Aim, draft: Draft) -> int:
        return self._store.add("actions", state=state, kind=proposal["kind"], proposal=as_json(proposal), origin=as_json(asdict(origin)), **asdict(aim), **self._columns(draft), saved_at=self._now())

    @staticmethod
    def _columns(draft: Draft) -> dict[str, Any]:
        return {"text": draft.finished.text, "cents": draft.finished.cents, "discount": draft.finished.discount, "fingerprint": draft.fingerprint, "versions": as_json(draft.versions), **asdict(draft.decision)}

    def _add(self, proposal: dict) -> None:
        """An action made by code, saved in the same step as what it belongs to. One that is there already keeps its waits."""
        aim = aim_at(proposal, self._office)
        if self._store.one("SELECT 1 FROM actions WHERE key = ? AND state NOT IN ('refused', 'replaced')", aim.key) is None:
            saved = self._save(proposal, CODE, aim)
            if isinstance(saved, int):
                self._added.append(saved)

    # --- one action, as far as it may go now ---

    async def _advance(self, id: int) -> Result:
        status = ""
        while status in ("", "ask", "go on", "no verdict"):  # each round takes the lock anew, so that a stop never waits for two of them
            if status == "no verdict" and not await self._read_again(id):
                result = self._result(self._get(id))
                break
            async with self._lock:
                result = await self._step(id, ask=status == "ask")
            status = result.status
        await self.send_added()
        return result

    async def _step(self, id: int, *, ask: bool) -> Result:
        """Fresh checks, then at most one door call. The caller holds the lock."""
        row = self._get(id)
        if row["state"] == "sending":
            return await self._settle(row, ask)
        door = self._doors.get(kind_of({"kind": row["kind"]}).door)
        known: dict[str, list[str]] = {}  # text -> the messages that the service has with it
        try:
            async with asyncio.timeout(self._timing.door_gives_up_s):
                while True:
                    with self._store.transaction():
                        taken = self._take(id, door, known)
                    if isinstance(taken, Result):
                        return taken
                    if isinstance(taken, Message):
                        break
                    for text in taken:
                        known[text] = await door.look_up(replace(self._message(row), text=text))
                self._at("sending", row["key"])
                ref = await door.send(taken)
        except Exception as fault:  # also the end of its time
            return self._failed(id, fault)
        self._at("sent", row["key"])
        with self._store.transaction():
            row = self._get(id)
            if row["state"] == "sending" and row["worker"] == self._worker:
                self._finish(row, ref)
        self._at("done", row["key"])
        return self._result(self._get(id))

    def _take(self, id: int, door: Door | None, known: dict[str, list[str]]) -> Result | Message | list[str]:
        """Steps 1 to 3 once more with fresh facts, then take the action for sending, all in one transaction.

        Gives the message that this process, and no other, may send now. Or the texts to look up first. Or the end.
        """
        row = self._get(id)
        if row["state"] not in _CAN_GO:
            return self._result(row)
        reason_before = row["reason"]
        if self.stopped:
            return Result("stopped", row["key"], reason="the kill switch is on")
        proposal, aim, by_agent = json.loads(row["proposal"]), self._aim(row), self._origin(row).agent is not None
        draft = self._check(proposal, self._origin(row), aim, row["owner_text"])
        self._set(id, **self._columns(draft))
        if draft.decision.tier == "never" or draft.finished.problems:
            return self._refuse(id, draft)
        if draft.decision.tier == "wait":
            return self._wait(row, proposal, aim, draft)
        self._ready(id)
        row = self._get(id)
        if row["state"] == "saved":  # nobody has to decide on it, or not any more
            self.approvals.void(aim.key)
        if door is None:
            self._finish(row, None)
            return self._result(self._get(id))
        if not self.is_due(row):
            return self._result(row)
        if self._waits_for_mails(proposal, aim) and (mail := unread_mail(self._office, proposal, self._origin(row), aim)):
            return self._hold(row, mail, reason_before)
        if self.second_check and by_agent and not row["owner_text"] and self.verdicts.needed(proposal, aim):
            problems = self.verdicts.of(proposal, aim)
            if problems is None:
                return Result("no verdict", row["key"])
            if problems:
                draft.finished.problems += in_words(problems)
                return self._refuse(id, draft)
        texts = self._to_look_up(row, door)
        if missing := [text for text in texts if text not in known]:
            return missing
        for text in texts:
            if ours := self._ours(row, text, known[text], door):
                self._finish(row, ours[0], text)  # an earlier try had arrived after all
                return self._result(self._get(id))
        taken = self._store.run(
            "UPDATE actions SET state = 'sending', worker = ?, tries = tries + 1, next_try = ? WHERE id = ? AND state IN ('saved', 'approved')",
            self._worker, self.next_try(row["tries"] + 1), id,
        )
        if not taken:
            return self._result(self._get(id))
        self._store.run(
            "INSERT INTO handed (key, text, times, proposal, had) VALUES (?, ?, 1, ?, ?) ON CONFLICT (key, text) DO UPDATE SET times = times + 1",
            row["key"], row["text"], row["proposal"], as_json(known.get(row["text"], [])),
        )
        self._trace_row("sending", id)
        return self._message(row)

    def _waits_for_mails(self, proposal: dict, aim: Aim) -> bool:
        """What stays here as long as nobody has read a mail of theirs."""
        return kind_of(for_the_rules(proposal, aim, self._office.live)).contact

    async def _read_again(self, id: int) -> bool:
        """Ask for the missing verdict, outside any transaction and without the lock. Without one the action stays where it is."""
        row = self._get(id)
        if self.stopped or await self.second_check(json.loads(row["proposal"]), self._aim(row)):
            return True
        self._set(id, reason="waits for the second check of its words")
        self._trace_row("held", id)
        return False

    def _hold(self, row: sqlite3.Row, mail: sqlite3.Row, reason_before: str | None) -> Result:
        """Somebody there wrote after us, and nobody has read it yet. The action keeps its state and goes on when the mail is read."""
        reason = f"waits until the mail '{mail['id']}' from {self._office.contacts.name('person', mail['person'])} is read, because it may ask us to stop"
        self._set(row["id"], reason=reason)
        if reason != reason_before:  # one line when the hold starts, not one for every try
            self._trace_row("held", row["id"])
        return Result("later", row["key"], reason=reason)

    def _refuse(self, id: int, draft: Draft) -> Result:
        """It was saved before, and now it may not leave any more."""
        reason, problems = draft.decision.reason, draft.finished.problems
        if draft.decision.tier != "never":
            reason = "; ".join(problems)
        self._set(id, state="refused", reason=reason)
        row = self._get(id)
        self.approvals.void(row["key"])
        self._trace_row("refused", id)
        if draft.decision.tier != "never":
            self.item(row["key"], f"{self._describe(row)} was not sent, because its text does not hold any more: {reason}")
        return self._result(row)

    def _wait(self, row: sqlite3.Row, proposal: dict, aim: Aim, draft: Draft) -> Result:
        """Step 5: one approval item with all that the owner needs, and one request to the queue."""
        office, decision = self._office, draft.decision
        on_yes, on_no = drafts.after(row["kind"])
        not_approved = unapproved(office.live, row["kind"], draft.finished)
        item = {
            "action": drafts.describe(office, proposal, aim, draft.finished.cents), "text": draft.finished.text, "evidence": drafts.evidence(office.live, draft.finished.claims),
            "prices": draft.finished.prices, "tier": decision.tier, "rule": decision.rule, "reason": decision.reason, "on_yes": on_yes, "on_no": on_no,
            "only_owner": bool(not_approved) or row["kind"] == "new_version", "waits_for_entry": (decision.rule, decision.reason) in not_approved,
        }
        before = self.approvals.get(self.approvals.id_of(aim.key, draft.fingerprint))
        approval = self.approvals.ask(
            aim.key, draft.fingerprint, kind=row["kind"], team=aim.team, cents=draft.finished.cents, currency=drafts.currency(office, aim), item=item,
        )
        now = self.approvals.get(approval)  # what stands there after asking
        self._set(row["id"], state="waiting", approval=approval, owner_text=None)  # words of the owner belonged to an older request
        if (row["state"], row["approval"], row["reason"]) != ("waiting", approval, decision.reason):
            self._trace_row("waiting", row["id"], approval=approval)
        if before and before["state"] == "yes" and now["state"] == "open":
            self.item(approval, f"An earlier yes to '{item['action']}' does not count any more: {self.approvals.why_not(before, before['by'], before['while_away'])}. Please decide again on {approval}.")
        if now["state"] == "open":
            self._add({"kind": "approval_request", "approval": approval, "text": drafts.request(office.live, approval, item)})
        return self._result(self._get(row["id"]))

    # --- what the service has ---

    def _to_look_up(self, row: sqlite3.Row, door: Door) -> list[str]:
        """What to ask before sending: every text of this action that may have arrived already.

        A door without keys is also asked for the new text, so that an equal message from before is not taken for ours.
        """
        if not door.can_look_up:
            return []
        handed = [h["text"] for h in self._store.every("SELECT text FROM handed WHERE key = ? ORDER BY rowid", row["key"])]
        return handed[-1:] if door.takes_key else list(dict.fromkeys([*handed, row["text"]]))

    def _ours(self, row: sqlite3.Row, text: str, refs: list[str], door: Door) -> list[str]:
        """Which of these messages this action sent: a door with keys knows, else we leave out what others sent and what was there before."""
        if door.takes_key:
            return refs
        handed = self._store.one("SELECT had FROM handed WHERE key = ? AND text = ?", row["key"], text)
        if handed is None:
            return []
        same_door = [kind for kind, k in KINDS.items() if k.door == KINDS[row["kind"]].door]
        others = self._store.every(f"SELECT ref FROM actions WHERE ref IS NOT NULL AND key != ? AND kind IN ({', '.join('?' * len(same_door))})", row["key"], *same_door)
        not_ours = {other["ref"] for other in others} | set(json.loads(handed["had"]))
        return [ref for ref in refs if ref not in not_ours]

    async def _settle(self, row: sqlite3.Row, ask: bool) -> Result:
        """Somebody handed this over and did not hear back. Ask the service before anything else happens."""
        id, key, door = row["id"], row["key"], self._doors[KINDS[row["kind"]].door]
        crashed = row["worker"] != self._worker
        if self.stopped:
            return Result("stopped", key, reason="the kill switch is on")
        if not crashed and not ask and not self.is_due(row):
            return self._result(row)
        if crashed and not self._is_gone(row["worker"]):
            return Result("later", key, reason="another copy of this program is sending it")
        if crashed and not self._store.run("UPDATE actions SET worker = ? WHERE id = ? AND state = 'sending' AND worker = ?", self._worker, id, row["worker"]):
            return self._result(self._get(id))
        found: list[str] = []
        if door.can_look_up:
            try:
                async with asyncio.timeout(self._timing.door_gives_up_s):
                    found = self._ours(row, row["text"], await door.look_up(self._message(row)), door)
            except Exception as fault:
                return self._failed(id, fault, asked=True)
        with self._store.transaction():
            if found:
                self._finish(row, found[0])
            elif not door.can_look_up and not door.takes_key:
                self._set(id, state="unknown", reason="the service may have it or not, and it cannot tell")
                self._trace_row("unknown", id)
                if not self._is_item(row):
                    promises = "; ".join(promise["text"] for promise in json.loads(row["proposal"]).get("promises", ()))
                    self.item(key, f"{self._describe(row)}: it is not clear whether it went out, and the service cannot tell. We do not send it again on our own." + (f" It would promise: {promises}." if promises else ""))
                    self._ask_whether_it_arrived(row)
            else:
                self._ready(id)
                if crashed and not self.often_enough(row["tries"]):  # that was our own fault, not the service's
                    self._set(id, next_try=None)
                self._after_the_last_try(row, "each time the program ended while it was being sent" if crashed else row["fault"] or "no answer in time")
                self._trace_row("not arrived", id)
        result = self._result(self._get(id))
        return Result("go on", key) if result.status == "later" and crashed else result

    def _ask_whether_it_arrived(self, row: sqlite3.Row) -> None:
        """The way back from `unknown`: the owner can look into the mailbox or the calendar, and we cannot."""
        if row["kind"] == "approval_request":
            return
        key, office = f"{ARRIVED}:{row['key']}", self._office
        before = self._store.one("SELECT count(*) AS n FROM approvals WHERE action_key = ?", key)["n"]
        item = {
            "action": f"Did this arrive? {self._describe(row)}", "text": row["text"], "evidence": [], "prices": {}, "tier": "wait", "rule": None, "reason": "the service cannot tell whether it has it",
            "on_yes": "It arrived. We count it as sent.", "on_no": "It did not arrive. We send it once more, if the rules still allow it.", "only_owner": True, "waits_for_entry": False,
        }
        id = self.approvals.ask(key, hash_of([key, before]), kind=ARRIVED, team=row["team"], cents=0, currency=drafts.currency(office, self._aim(row)), item=item)
        self._add({"kind": "approval_request", "approval": id, "text": drafts.request(office.live, id, item)})

    def decide(self, payload: dict, event: str, *, repeated: bool) -> str | None:
        """The owner's yes or no to a request. Gives a line for the owner when it cannot count as it was meant."""
        problem = self.approvals.decide(payload, event, repeated=repeated)
        asked = self._store.one("SELECT * FROM approvals WHERE event = ? AND kind = ?", event, ARRIVED)
        row = self._store.one("SELECT * FROM actions WHERE key = ? AND state = 'unknown'", asked["action_key"].removeprefix(f"{ARRIVED}:")) if asked and not problem else None
        if row and asked["state"] == "yes":
            self._finish(row, None)
        elif row:
            self._ready(row["id"])
            self._set(row["id"], tries=0, next_try=None)
        return problem

    def _failed(self, id: int, fault: Exception, asked: bool = False) -> Result:
        """The service did not take it, or did not answer. Nothing is dropped: it stays open, and after the last try the owner hears of it."""
        why = str(fault) if isinstance(fault, NotTaken) else "no answer in time" if isinstance(fault, TimeoutError) else f"{type(fault).__name__}: {fault}"
        why = self.without_tokens(why)
        with self._store.transaction():
            row = self._get(id)
            if row["state"] == "sending" and not asked and not isinstance(fault, NotTaken):
                self._set(id, fault=why)
                self._trace_row("no answer", id, fault=why)
                return Result("ask", row["key"])
            if row["state"] == "sending" and not asked:  # surely not taken
                self._store.run("UPDATE handed SET times = times - 1 WHERE key = ? AND text = ?", row["key"], row["text"])
                self._store.run("DELETE FROM handed WHERE times = 0")
                self._ready(id)
                self._set(id, fault=why)
            else:  # only the question failed
                self._set(id, tries=row["tries"] + 1, next_try=self.next_try(row["tries"] + 1), fault=why)
            row = self._get(id)
            self._trace_row("later", id, fault=why, tries=row["tries"])
            self._after_the_last_try(row, why)
        return self._result(row)

    def _after_the_last_try(self, row: sqlite3.Row, why: str) -> None:
        """The owner hears of it once. Proposing it again begins the waits anew."""
        if self.often_enough(row["tries"]) and not self._is_item(row):
            self.item(row["key"], f"{self._describe(row)} did not go out after {row['tries']} tries, the last one on {self._now()[:16]} UTC: {why}. {self.goes_on}", once="tries")

    # --- small parts ---

    def _ready(self, id: int) -> None:
        """It may go out: because the owner said yes, or because nobody has to."""
        row = self._get(id)
        self._set(id, state="approved" if self.approvals.yes_by(row["key"], row["fingerprint"]) else "saved", worker=None)

    def _is_item(self, row: sqlite3.Row) -> bool:
        """A mail that brings the owner an item. When it fails, no further item is made about it: the note is there."""
        return row["kind"] == "ask" and self._origin(row).agent is None

    def _finish(self, row: sqlite3.Row, ref: str | None, text: str | None = None) -> None:
        """The service has it. Promises and the owner's line are saved in the same step."""
        text = text or row["text"]
        handed = self._store.one("SELECT proposal FROM handed WHERE key = ? AND text = ?", row["key"], text)
        proposal = handed["proposal"] if handed else row["proposal"]
        self._set(row["id"], state="done", ref=ref, text=text, proposal=proposal, worker=None, next_try=None, fault=None, done_at=self._now())
        for n, promise in enumerate(json.loads(proposal).get("promises", ()), 1):
            self._store.run(
                "INSERT OR IGNORE INTO commitments (action_key, n, person, team, text, due, made_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                row["key"], n, row["person"], row["team"], promise["text"], promise.get("due"), self._now(),
            )
        if row["kind"] == "owed" and (promise := json.loads(proposal)["answers"]).startswith("promise:"):
            for kept in due_together(self._store, promise.partition(":")[2]):
                self._store.run("UPDATE commitments SET kept_at = coalesce(kept_at, ?) WHERE action_key = ? AND n = ?", self._now(), kept["action_key"], kept["n"])
        if row["kind"] == "approval_request":
            self._store.run("UPDATE approvals SET door_ref = ? WHERE id = ?", ref, json.loads(proposal)["approval"])
        if row["tier"] == "act_and_tell":
            self._store.run("INSERT OR IGNORE INTO owner_notes (id, kind, about, text, at) VALUES (?, 'told', ?, ?, ?)", f"told:{row['key']}", row["key"], drafts.told(row["kind"], self._describe(row)), self._now())
        self._trace_row("done", row["id"], ref=ref)

    def _message(self, row: sqlite3.Row) -> Message:
        proposal, aim = json.loads(row["proposal"]), self._aim(row)
        asked = self.approvals.get(proposal["approval"]) if row["kind"] == "approval_request" else None
        data = drafts.for_the_service(self._office, proposal, aim, row["cents"], json.loads(asked["item"]) if asked else None)
        return Message(f"{self._office.run_id}:{row['key']}", row["recipient"], row["text"], data)

    def _describe(self, row: sqlite3.Row) -> str:
        return drafts.describe(self._office, json.loads(row["proposal"]), self._aim(row), row["cents"])

    @staticmethod
    def _aim(row: sqlite3.Row) -> Aim:
        return Aim(*(row[name] for name in Aim.__dataclass_fields__))

    def _get(self, id: int) -> sqlite3.Row:
        return self._store.one("SELECT * FROM actions WHERE id = ?", id)

    def _set(self, id: int, **values: Any) -> None:
        self._store.run(f"UPDATE actions SET {', '.join(f'{name} = ?' for name in values)} WHERE id = ?", *values.values(), id)

    def _now(self) -> str:
        return stamp(self._office.clock.now())

    def _result(self, row: sqlite3.Row) -> Result:
        status = {"saved": "later", "approved": "later", "sending": "later"}.get(row["state"], row["state"])
        reason = f"{row['fault']}. Next try {row['next_try'] or 'at once'}" if status == "later" and row["fault"] else row["reason"]
        return Result(status, row["key"], row["rule"], reason, row["approval"] if status == "waiting" else None)

    @staticmethod
    def _origin(row: sqlite3.Row) -> Origin:
        saved = json.loads(row["origin"])
        return Origin(**{**saved, "context": tuple(saved["context"])})

    def _trace_row(self, step: str, id: int, **more: Any) -> None:
        row = self._get(id)
        self._trace(step, self._origin(row), row["key"], tier=row["tier"], rule=row["rule"], reason=row["reason"], versions=json.loads(row["versions"]), **more)

    def _trace(self, step: str, origin: Origin, action: str, *, tier: str | None = None, rule: int | None = None, reason: str = "", versions: dict | None = None, **more: Any) -> None:
        agent = self._office.live.get("agent", origin.agent) if origin.agent else None
        self._office.trace.write(
            step, trigger=origin.trigger, agent=origin.agent or "code", agent_version=agent["version"] if agent else None, context=list(origin.context),
            model=origin.model, tokens=origin.tokens, cost_cents=origin.cost_cents, action=action, tier=tier, rule=rule, reason=reason, versions=versions or {}, **more,
        )
