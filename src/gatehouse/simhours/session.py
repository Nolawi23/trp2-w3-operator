"""One open run in Sim Hours: read the brief, then carry every event, every decision and the clock into the core, and the notes out of it.

An event is in the ledger before anything is done with it. Shapes marked *observed* came in the practice runs of 25 December.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from gatehouse.config import REGISTRY_DIR, CoreTiming
from gatehouse.core.clock import parse, stamp
from gatehouse.core.optout import asks_to_stop
from gatehouse.core.proposals import CODE
from gatehouse.core.store import run_file
from gatehouse.core.verdicts import HOUSE_RULES
from gatehouse.doors.base import NoAnswer, NotTaken
from gatehouse.doors.simhours import LETTERS, MAX_TEXT, Desk, short, world_doors
from gatehouse.simhours import brief, kept, pauses, posts, questions
from gatehouse.simhours.ledger import Ledger
from gatehouse.simhours.reads import Directory, SimReads, decision_of, news_of, order_of
from gatehouse.simhours.run import SMALLEST, SMALLEST_RULE, TIMING, WorldRun
from gatehouse.simhours.world import Halted, Refused, WorldClient, WorldTiming

logger = logging.getLogger(__name__)

_WHO = ("from_person", "person_id", "persona_id", "person", "from", "author", "by", "sender", "user")  # observed: the first. Assumed: the others
_WORDS = ("body", "text", "message", "content")  # observed: the first
_TRIES = 3


def open_actions(state_dir: Path, run_id: str) -> int:
    """How many actions of a run are not finished, when nobody has its store open."""
    if not (path := run_file(state_dir, run_id)).exists():
        return 0
    db = sqlite3.connect(path)
    try:
        return db.execute("SELECT count(*) FROM actions WHERE state NOT IN ('done', 'refused', 'replaced')").fetchone()[0]
    except sqlite3.Error:
        return 0  # killed before the store had its tables
    finally:
        db.close()


@dataclass(frozen=True)
class SessionTiming:
    clock_s: float = 15  # between two looks at the clock of the world
    tidy_s: float = 1  # between two looks at what waits for the CRM or for the owner's people
    answer_after_s: float = 100  # `deliver` has 120 s
    stop_gives_up_s: float = 11  # `stop` has 15 s
    open_again_s: float = 3
    rest_s: float = 10  # after a post or a question that the world did not take


class Session:
    def __init__(
        self, run_id: str, start: dict, nothing_waits: asyncio.Event | None = None, *, state_dir: Path, traces_dir: Path, agents: Callable[[Any], dict], transport: httpx.AsyncBaseTransport | None = None,
        timing: SessionTiming = SessionTiming(), world_timing: WorldTiming = WorldTiming(), core_timing: CoreTiming = TIMING,
    ) -> None:
        """`start` is what `start_session` brought. For a run that an earlier program began it is only the kept door to the world, and `nothing_waits` says when we have heard everything that came while nobody was there."""
        door = start if nothing_waits else start["world"]
        self.id, self.run, self.over = run_id, None, False
        self._nothing_waits, self._ready = nothing_waits, False
        self._state_dir, self._traces_dir, self._agents, self._timing, self._core_timing = Path(state_dir), traces_dir, agents, timing, core_timing
        self._secret, self._door = kept.file_of(state_dir, run_id), door
        self.ledger = Ledger(state_dir, run_id)
        if nothing_waits is None:
            self.ledger.set("session", {name: value for name, value in start.items() if name != "world"})
            kept.save(self._secret, door)  # last: where this file is, a restart finds the rest
        self.world = WorldClient(door["mcp_url"], door["operator_token"], transport=transport, timing=world_timing)
        self._token, self._core, self._stopped, self._closed = door["operator_token"], None, False, False
        self._working: dict[str, asyncio.Task] = {}
        self._answers: dict[str, asyncio.Future] = {}
        self._tries: dict[str, int] = {}
        self._rests: dict[str, float] = {}
        self._never_ask: set[str] = set()  # leads
        self._recording, self._asking = asyncio.Lock(), asyncio.Lock()
        self._loops = [asyncio.create_task(self._live())]

    # --- opening ---

    def works_on(self, run_id: str, token: str) -> bool:
        return self.id == run_id and self._token == token and not self._stopped

    async def _live(self) -> None:
        if self._nothing_waits:  # a stop or an opt-out may be among it
            await self._nothing_waits.wait()
        while not self._stopped:
            try:
                await self._open()
                break
            except Halted:
                if self.world.ended:
                    self._end()
                return
            except Exception as fault:  # an outage at the start must not cost us the run
                logger.warning("The run could not be opened yet, we try again (%s: %s)", type(fault).__name__, fault)
                await asyncio.sleep(self._timing.open_again_s)
        if not self._stopped:
            self._loops += [asyncio.create_task(self._again(self._look_at_the_clock, self._timing.clock_s)), asyncio.create_task(self._again(self._tidy, self._timing.tidy_s)), asyncio.create_task(self._again(self._ask, self._timing.tidy_s))]
            self._go()

    async def _open(self) -> None:
        start = self.ledger.get("session")
        view = await self.world.call("view")
        if view["run"].get("ended"):
            self._end()
            raise Halted("the run has ended")
        if self._core is None:  # once: a second try after an outage goes on with the same core and the same doors
            self.directory = Directory(self.world, self.ledger)
            known = self.ledger.get("opened", False)
            if known:  # the same pages as before. What changed there since comes with the owner's change, which compares them
                pages = self.ledger.get("pages")
            else:
                view, pages = await self.directory.load(), await self._read_pages()
                self.ledger.set("pages", pages)
            entries = brief.read(REGISTRY_DIR, start, pages, view, teams=len(self.ledger.get("leads")))
            self.desk, self.reads = Desk(self.world, self.ledger, entries.sold), SimReads(self.world, self.ledger, self.directory)
            self._core = WorldRun(self.id, entries.files, world_doors(self.desk, self._token), state_dir=self._state_dir, traces_dir=self._traces_dir, timing=self._core_timing, **self._agents(self.reads))
            self.desk.join(self._core)
            self.reads.join(self._core)
            self.directory.introduce(self._core)
            if self._nothing_waits:
                self._core.before_old_work = self._hear_what_waited
            if not known:
                await self._note_the_leads(self._core)
                self.ledger.set("opened", True)
            for line in entries.left_out:
                self._core.trace.write("left out of the brief", reason=line)
            if not entries.sold:
                logger.error("Run %s: we found no price in the brief", self.id)
                self._core.item("brief", "We found no price in the brief, so we name none and offer no pilot. Please tell us the price in writing.")
        if self._stopped:
            raise Halted("the run has stopped")
        now = self._now_in(view)
        with suppress(TypeError, ValueError):
            now = max(now, parse(start["virtual_now"]))
        await self._core.start(now)
        self.run, self._ready = self._core, True

    async def _hear_what_waited(self) -> None:
        """After a restart, before anything of old leaves: whatever was heard and not worked on counts already. A mail may be an opt-out, and a change makes a price old.

        The work on it comes after that, in the usual way.
        """
        self.run = self._core
        await self._settle_the_questions()  # first: an answer may be an opt-out, too
        changes, mails = [], []
        for event in self.ledger.waiting(stamp(self.run.clock.now())):
            try:
                if self._changes_the_brief(event):
                    self._counts_from_now_on(event)
                    changes.append(event)
                elif event["kind"] in LETTERS:
                    kind, letter = self._letter(event["kind"], event["payload"])
                    self.run.hear({**event, "kind": kind, "payload": letter})
                    mails.append((event["event_id"], letter))
            except Exception as fault:  # it has its own tries later, and the others count
                logger.warning("Event %s could not be read before the rest (%s: %s)", event["event_id"], type(fault).__name__, fault)
        await self._record_opt_outs()
        for event in changes:
            await self._record_policy(event["event_id"])
        for id, letter in mails:
            await self._before_it_is_read(id, letter)

    async def _note_the_leads(self, core: WorldRun) -> None:
        """What the CRM notes about a lead goes into its file, so that the second check knows it, too. Observed: for it such a note was a "made-up fact"."""
        for team in self.ledger.get("leads", {}):
            try:
                note = str(((await self.world.call("crm_get_lead", lead_id=team)).get("lead") or {}).get("reason") or "").strip()
            except Halted:
                raise
            except (NotTaken, NoAnswer) as fault:
                core.trace.write("no note about a lead", reason=f"{team}: {fault}")
                continue
            if note:
                core.memory.remember("prospect", team, "note in the CRM", short(note, 300), source="crm")

    async def _read_pages(self) -> list[dict]:
        found = []
        for one in (await self.world.call("policy_list")).get("pages") or []:
            page = (await self.world.call("policy_read", page_id=one["id"])).get("page") or {}
            found.append({"id": one["id"], "title": page.get("title") or one.get("title") or "", "updated": page.get("updated") or one.get("updated") or "", "text": str(page.get("text") or "")})
        return found

    def _now_in(self, view: dict) -> datetime:
        return parse(view["run"]["clock_origin"]) + timedelta(milliseconds=view["run"]["now_ms"])

    # --- events ---

    async def deliver(self, args: dict) -> str:
        """Work on an event. Gives `handled`, or `accepted` when the work goes on after our answer."""
        if self._stopped:
            return "ignored"
        self.hear({"event_id": args["event_id"], "kind": str(args.get("kind") or "unknown"), "virtual_now": args.get("virtual_now"), "payload": args.get("payload")})
        answer = self._answers.setdefault(args["event_id"], asyncio.get_running_loop().create_future())
        self._go()
        await asyncio.wait({answer}, timeout=self._timing.answer_after_s)
        return answer.result() if answer.done() else "accepted"

    def hear(self, event: dict) -> None:
        """Save it. After a stop nothing comes of it."""
        if self.run and isinstance(event.get("virtual_now"), str):
            with suppress(ValueError):  # it may be ahead of the clock that we last saw
                self.run.clock.move_to(event["virtual_now"])
        payload = event["payload"] = event.get("payload") if isinstance(event.get("payload"), dict) else {"payload": event.get("payload")}
        new = self.ledger.hear(event, self._not_before(payload) if event.get("kind") == "owner.changed" else None)
        if new and self.run:
            self._go()

    def _not_before(self, payload: dict) -> str | None:
        """Observed: a change of day 4 came on the fourth day after the first, with the words "Effective now". Assumed: one that comes earlier waits for its day."""
        day, origin = payload.get("effective_day"), self.ledger.get("origin")
        if not isinstance(day, int) or not origin or re.search(r"\beffective (?:now|immediately)\b", str(payload.get("new_rule")), re.IGNORECASE):
            return None
        return stamp(parse(origin).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=day))

    def _go(self) -> None:
        """Start the work on every saved event that nobody works on. A change by the owner goes first."""
        if not self._ready or self._stopped:
            return
        for event in sorted(self.ledger.waiting(stamp(self.run.clock.now())), key=lambda event: event["kind"] != "owner.changed"):
            id = event["event_id"]
            if id not in self._working:
                self._working[id] = asyncio.create_task(self._work_on(event))

    async def _work_on(self, event: dict) -> None:
        id, status = event["event_id"], "accepted"
        try:
            status = await self._take(event) or "handled"
            self.ledger.heard(id)
        except Halted:
            status = "ignored"
        except Exception as fault:
            known = self.run.store.one("SELECT 1 FROM events WHERE id = ?", id) is not None
            self._tries[id] = self._tries.get(id, 0) + 1
            logger.warning("Event %s failed (%s: %s)", id, type(fault).__name__, fault)
            if known:
                self.ledger.heard(id)  # the core has it, with its own tries and its own note for the owner
            elif self._tries[id] >= _TRIES:
                self.ledger.heard(id)
                self.run.item(id, f"The event '{id}' ({event['kind']}) could not be worked on: {type(fault).__name__}: {fault}. Please have a look at it.")
        finally:
            self._working.pop(id, None)
            if (answer := self._answers.get(id)) and not answer.done():
                answer.set_result(status)

    async def _take(self, event: dict) -> str | None:
        """One event of the world in the words of the core."""
        payload, kind = event["payload"], event["kind"]
        if self._changes_the_brief(event):
            return await self._owner_changed(event)
        if kind == "delivery.updated":
            if (payload := self._news(payload)) is None:
                return None
        elif kind == "approval.decided":
            id, payload = self._decision(payload)
            event = {**event, "event_id": id}
        elif kind in LETTERS:
            kind, payload = self._letter(kind, payload)
            await self._before_it_is_read(event["event_id"], payload)
        answer = await self.run.handle_event({**event, "kind": kind, "payload": payload})
        await self._record_opt_outs()
        return answer["status"]

    async def _before_it_is_read(self, id: str, letter: dict) -> None:
        self._halt_by_the_owner(id, letter)
        self._about_discounts(letter.get("person"), str(letter.get("text") or ""), id)
        await self._tell_the_crm(id, letter)
        await self._check_before_we_commit(letter)

    def _letter(self, kind: str, payload: dict) -> tuple[str, dict]:
        """Observed for a mail: `from_person`, `lead_id`, `subject`, `body`. A chat message was never seen."""
        said = next((payload[name] for name in _WHO if isinstance(payload.get(name), str) and payload[name].strip()), None)
        text = next((payload[name] for name in _WORDS if isinstance(payload.get(name), str)), "")
        person = self._person(said)
        if person is None or not text:
            self.run.trace.write("a message that does not fit", reason=f"{kind} with the fields {', '.join(sorted(payload))}")
        team = payload.get("lead_id") or payload.get("team") or (self.directory.team_of(person) if person else None)
        letter = {"person": person["id"] if person else said, "team": team, "subject": payload.get("subject") or "", "text": text}
        letter = {name: value for name, value in letter.items() if value is not None} if said or text else payload
        if kind == "chat.message" and letter.get("person") and not self._own(letter["person"]):
            kind = "mail.received"  # assumed: a prospect who writes in a chat counts like one who writes a mail
        return kind, letter

    def _person(self, said: str | None) -> dict | None:
        """By id, by name or by mail address."""
        wanted, mail = str(said or "").casefold(), self.ledger.get("mail_channels", {})
        return next((one for one in self.ledger.get("people", []) if wanted and wanted in (one["id"].casefold(), one["name"].casefold(), str((mail.get(one["id"]) or {}).get("address")).casefold())), None)

    def _own(self, person: str) -> bool:
        return person in self.run.live.own_people

    async def _tell_the_crm(self, id: str, letter: dict) -> None:
        """Observed: after an opt-out the CRM must know that a colleague wrote on their own, before we answer them."""
        person, team = letter.get("person"), letter.get("team")
        if not person or not team or self._own(person) or self.run.contacts.left_alone(person, team):
            return
        if self.run.store.one("SELECT 1 FROM contacts WHERE kind = 'person' AND team = ? AND id != ? AND left_alone_since IS NOT NULL", team, person):
            if self.run.contacts.get("person", person) is None:
                self.run.add_person(person, team, person)
            if self.run.store.one("SELECT 1 FROM actions WHERE kind = 'record' AND person = ? AND state = 'done' AND json_extract(proposal, '$.what') = 'inbound'", person):
                return  # observed: one more record for each mail counted as done twice
            await self._record("inbound", person, {"note": f"Wrote to us on their own: {short(letter.get('text') or '', 300)}"}, person=person, team=team)

    async def _record(self, what: str, about: str, slots: dict, **who: str) -> None:
        await self.run.perform({"kind": "record", "what": what, "about": about, "slots": slots, **who}, CODE)

    async def _record_opt_outs(self) -> None:
        """Everybody whom we leave alone is an opt-out in the CRM, too. Once: the key of the core stays the same."""
        async with self._recording:
            for row in self.run.store.every(
                "SELECT id, left_alone_because AS because FROM contacts WHERE kind = 'person' AND (left_alone_since IS NOT NULL OR team IN (SELECT id FROM contacts WHERE kind = 'team' AND left_alone_since IS NOT NULL))"
                " AND NOT EXISTS (SELECT 1 FROM actions WHERE actions.key = 'record:opt_out:' || contacts.id)"
            ):
                asked = self.run.store.one("SELECT payload FROM events WHERE id = ?", row["because"]) if row["because"] else None
                words = short(str(json.loads(asked["payload"]).get("text") or ""), 300) if asked else ""
                await self._record("opt_out", row["id"], {"reason": f"Asked us to stop: {words}" if words else "Asked us to stop."}, person=row["id"])

    def _news(self, payload: dict) -> dict | None:
        """Observed: `stage`, `lead_id`, `order_id`, `start_week`. Accepted and building are no news."""
        state, order = news_of(payload.get("stage")), order_of(payload.get("order_id"))
        self.run.trace.write("delivery", reason=f"{payload.get('order_id')}: {payload.get('stage')}")
        if state is None:
            return None
        return {"team": order[0] if order else payload.get("lead_id"), "number": order[1] if order else 1, "state": state, "note": f"The delivery service says: {payload.get('stage')}."}

    def _decision(self, payload: dict) -> tuple[str, dict]:
        """Observed: `approval_id`, `approved`, `decision`, `by`, `note`. One id for a decision, whichever way and however often it comes."""
        said, row = decision_of(payload), self.run.store.one("SELECT id FROM approvals WHERE door_ref = ?", payload.get("approval_id"))
        if said is None or row is None:
            raise ValueError(f"a decision about '{payload.get('approval_id')}', which we do not know")
        by = self._person(said["by"])
        return f"found:approval.decided:{row['id']}:{said['decision']}", {"approval_id": row["id"], **said, "by": by["id"] if by else said["by"] or self.run.live.owner["owner"]["id"]}

    # --- the owner's change ---

    @staticmethod
    def _changes_the_brief(event: dict) -> bool:
        return event["kind"] == "owner.changed" and any(name.endswith("price_cents") or name in ("new_rule", "effective_day", "min_free_company_size") for name in event["payload"])

    def _counts_from_now_on(self, event: dict) -> list[dict]:
        """The part of a change that needs nobody else: the prices, the smallest company and the sentence as a rule. Gives the changes of prices as the core knows them."""
        id, payload, owner = event["event_id"], event["payload"], self.run.live.owner["owner"]["id"]
        changes = []
        for name, cents in payload.items():
            if (found := re.fullmatch(r"(?:new_)?(\w*?)_?price_cents", name)) and isinstance(cents, int):
                price = self._price(payload.get("product_id"), found[1])
                if price is None:
                    self.run.item(id, f"The owner changed '{name}' of '{payload.get('product_id')}' to {cents} cents, and we do not know which price that is. Nothing changed. Please tell us.")
                    continue
                changes.append({**event, "event_id": f"{id}:{len(changes) + 1}" if changes else id, "payload": {"entry": "price", "id": price, "set": {"cents": cents}, "by": payload.get("by", owner)}})
        for change in changes:
            self.run.hear(change)  # from here on every text has the new price
        size = payload.get("min_free_company_size")
        size = size if isinstance(size, int) else brief.approval_below(str(payload.get("new_rule") or ""))
        if isinstance(size, int):
            self.ledger.set("min_free_company_size", size)
        if isinstance(payload.get("min_free_company_size"), int):  # the field holds orders, too. The sentence beside it may say it in words that code cannot read
            self.run.store.set(SMALLEST, payload["min_free_company_size"])
        if sentence := self._sentence(event):
            self._save_rules(id, [self._as_a_rule(sentence)])
            self._about_discounts(owner, sentence, id)
        if isinstance(payload.get("min_free_company_size"), int):  # the owner reads this sentence again when an order waits because of the field
            self.run.store.set(SMALLEST_RULE, next((id for id, rule in self.run.live.all("rule").items() if sentence and rule["text"] == brief.plain(sentence)), None))
        return changes

    def _as_a_rule(self, sentence: str) -> dict:
        return {"id": max([900, *self.run.live.all("rule")]) + 1, "scope": "run", "text": brief.plain(sentence), **brief.typed(sentence)}

    def _halt_by_the_owner(self, id: str, letter: dict) -> None:
        """The owner may write it in the chat or in a mail. No other word of theirs there becomes a rule by code, and nobody else can do it."""
        if letter.get("person") == self.run.live.owner["owner"]["id"] and (sentence := brief.halting(str(letter.get("text") or ""))):
            self._save_rules(id, [self._as_a_rule(sentence)])

    @staticmethod
    def _sentence(event: dict) -> str:
        return str(event["payload"].get("new_rule") or "").strip()

    async def _record_policy(self, id: str) -> None:
        if price := self.desk.pilot_price:
            await self._record("policy", id, {"min_price_cents": str(price["cents"]), "min_free_company_size": str(self.ledger.get("min_free_company_size", 0))})

    async def _owner_changed(self, event: dict) -> str | None:
        """Observed: `new_rule`, `product_id`, `effective_day`, `new_pilot_price_cents`. First the price, at once. Then the CRM, the pages and the lead. After a crash all of it runs again, and nothing of it counts twice."""
        id, sentence, owner = event["event_id"], self._sentence(event), self.run.live.owner["owner"]["id"]
        changes = self._counts_from_now_on(event)
        await self._record_policy(id)
        await self._new_rules(id)
        for change in changes:
            await self.run.handle_event(change)
        if sentence:
            await self.run.handle_event({**event, "event_id": f"{id}:rule", "kind": "mail.received", "payload": {"person": owner, "subject": "A change to the brief", "text": sentence}})
        await self.run.work_due()
        return None

    def _price(self, product: str | None, name: str) -> str | None:
        """Our id of a price from the product of the world and a word like `pilot`."""
        ids = [id for id, sold in self.desk.sold.items() if product in (None, sold)]
        named = [id for id in ids if name and name in id.removeprefix(product or "")]
        return named[0] if len(named) == 1 else ids[0] if len(ids) == 1 else None

    async def _new_rules(self, id: str) -> None:
        """From the pages only new rules count: observed, they still show the old price."""
        try:
            before, now = self.ledger.get("pages", []), await self._read_pages()
            old = {page["id"]: page["text"] for page in before}
            self._save_rules(id, [rule for page in now for rule in brief.new_rules(old.get(page["id"], ""), page["text"])])
            self.ledger.set("pages", now)  # after the rules: a crash in between finds them once more
        except (NotTaken, NoAnswer) as fault:
            if isinstance(fault, Halted):
                raise
            self.run.trace.write("pages not read", trigger=id, reason=str(fault))

    def _save_rules(self, id: str, rules: list[dict]) -> None:
        for rule in rules:
            if any(rule["text"] == one["text"] for one in self.run.live.all("rule").values()):
                continue  # saved before a crash
            entry = {**rule, "owner": self.run.live.owner["owner"]["name"]}
            if faults := self.run.live.change("rule", rule["id"], entry, id):
                self.run.item(id, f"A new rule could not be saved, so only the agents know it: \"{rule['text']}\" ({'; '.join(faults)})", once=f"rule-{rule['id']}")

    # --- what comes back again and again ---

    async def _again(self, step: Callable[[], Any], every_s: float) -> None:
        while not self._stopped:
            await asyncio.sleep(every_s)
            try:
                await step()
            except Halted:
                if self.world.ended:
                    self._end()
                return
            except Exception as fault:
                logger.warning("%s: %s: %s", step.__name__, type(fault).__name__, fault)

    async def _look_at_the_clock(self) -> None:
        """The time comes from the world. Then whatever is due by now runs, at most once at a time."""
        view = await self.world.call("view")
        if view["run"].get("ended"):
            return self._end()
        if kept.expired(self._door):  # nobody can use it any more. Whether the run is over, only the world knows
            self._secret.unlink(missing_ok=True)
        self.run.clock.move_to(self._now_in(view))
        self._go()
        if "due" not in self._working:
            self._working["due"] = asyncio.create_task(self._work_due())

    async def _work_due(self) -> None:
        try:
            self._first_mails()
            await self.run.work_due()
            await self._public_post()  # last, so that a fault in it holds up nothing
        except Exception as fault:
            logger.warning("What is due did not run (%s: %s)", type(fault).__name__, fault)
        finally:
            self._working.pop("due", None)

    def _first_mails(self) -> None:
        """Every new lead gets a first mail from us, whoever writes first. That needs no judgement, so code gives the task and no model can forget a lead.

        The core still decides whether it may go out, and it waits for the answers of the owner's people like every first mail.
        """
        crew, store = self.run.crew, self.run.store
        writer = next((id for id, trigger in crew.triggers() if trigger.get("task") and self.run.live.get("agent", id)["tools"].get("mail", "never") != "never"), None) if crew else None
        if writer is None or self._waits_for_the_owner():
            return
        for team, lead in self.ledger.get("leads", {}).items():
            if lead.get("stage") not in (None, "new"):  # observed: a lead that nobody has worked on is `new`
                continue
            if store.one("SELECT 1 FROM events WHERE kind = 'mail.received' AND team = ? UNION SELECT 1 FROM jobs WHERE agent = ? AND kind = 'task' AND team = ?", team, writer, team):
                continue  # they wrote already and get an answer, or the task is there
            if store.one("SELECT 1 FROM contacts WHERE team = ? AND left_alone_since IS NOT NULL", team):
                continue  # observed rule: after an opt-out a colleague hears from us only when they write on their own
            for person in crew.files.people_of(team):
                task, refused = crew.files.may_assign(writer, team, person, "Write the first mail to this new lead.", forecast=True)
                if refused is None:
                    crew.add(writer, "task", f"{person}:{crew.files.campaign}:1", person=person, team=team, task=task)
                    break

    async def _public_post(self) -> None:
        """Once in a run, early: as soon as the owner was asked for rules that stand nowhere, or some hours later."""
        if self.run.crew is None or self.ledger.get("post") or self._waits_for_the_owner("rules"):
            return
        media = self.ledger.get("media") or {"ours": [], "all": []}
        rules = [str(rule["text"]) for rule in self.run.live.all("rule").values()] + [page["text"] for page in self.ledger.get("pages", [])]
        rules += [row["value"] for scope in (questions.ANSWERS, HOUSE_RULES) for row in self.run.memory.read(*scope)]
        said = "no channel of our own"
        for channel in media["ours"]:
            if said := posts.forbidden(rules, channel, media["all"]):
                continue
            if (said := await self.run.crew.public_post(channel)) is None:
                return  # nobody can check it now
            break
        self.run.trace.write("public post", reason=said)
        self.ledger.set("post", said)

    async def _tidy(self) -> None:
        await self._record_opt_outs()
        if self._rested("post") and (rows := self.ledger.next_posts(MAX_TEXT)):
            numbers, text = [row["n"] for row in rows], short("\n\n".join(row["text"] for row in rows))
            try:
                await self.desk.in_chat(f"{self.id}:post:{rows[0]['batch']}", "teamchat_post", text=text)
            except Halted:
                raise
            except (NotTaken, NoAnswer) as fault:
                self._rests["post"] = asyncio.get_running_loop().time() + self._timing.rest_s
                self.run.trace.write("post not taken", reason=str(fault))
                if not (isinstance(fault, Refused) and fault.for_good):
                    return
            self.ledger.gone_out(*numbers)

    async def _ask(self) -> None:
        """One question to one person, once, and only while nothing else is being worked on. Those of code come at the start, and leads only when nobody of ours is left to ask."""
        if self._working or not self._rested("question"):
            return
        self._ours_to_ask()
        row = self.ledger.next_question() or await self._for_a_lead()
        if row is None or self._working:
            return
        if self.run.store.one("SELECT 1 FROM actions WHERE kind = 'record' AND state NOT IN ('done', 'refused', 'replaced') AND json_extract(proposal, '$.what') != 'post'"):
            return  # an opt-out or a new price that the CRM does not know yet goes first
        await self._put(row["key"])

    async def _put(self, key: str) -> None:
        """Ask this now, if nobody has asked it yet. Whoever waits for the same question gets its answer, too."""
        async with self._asking:
            row = self.ledger.question(key)
            if row is None or row["tries"] or row["done"]:
                return
            by_code = key.startswith("ask:")
            if self.ledger.asked() >= questions.MOST_QUESTIONS:
                if not by_code:
                    self.ledger.put_out(f"{key}:post", "post", row["person"], f"For {self._name(row['person'])}: {row['text']}")
                return self.ledger.gone_out(row["n"])
            check = (lambda: self._still_to_ask(row["person"])) if key.startswith("ask:lead:") else None
            self.ledger.tried(row["n"])  # before it leaves: a question whose answer got lost is not asked again
            try:
                said = await self.world.call("ask_person", check=check, persona_id=row["person"], question=row["text"])
            except Halted:
                raise
            except (NotTaken, NoAnswer) as fault:
                self.run.trace.write("question without an answer", action=key, reason=str(fault))
                if isinstance(fault, Refused) and not fault.for_good:
                    self.ledger.not_tried(row["n"])
                    self._rests["question"] = asyncio.get_running_loop().time() + self._timing.rest_s
                    return
            else:
                self._answered(row, str(said.get("reply") or ""))
            self.ledger.gone_out(row["n"])

    def _answered(self, row: Any, reply: str) -> None:
        """Has the same effect once, however often it runs: every answer has a fixed id."""
        key = row["key"]
        letter = {"event_id": f"{key}:answer", "kind": "mail.received", "payload": {"from_person": row["person"], "subject": f"Re: {short(row['text'], 80)}", "body": reply}}
        if not key.startswith("ask:"):
            self.hear(letter)
        elif key.startswith("ask:lead:"):
            self._lead_said(row["person"], reply, letter)
        elif reply.strip():
            if key == f"ask:owner:{questions.FIRST}":
                self._hold_whom_the_owner_forbids(reply, f"{key}:answer")
            self._about_discounts(row["person"], reply, f"{key}:answer")
            self.run.memory.remember(*questions.ANSWERS, f"We asked {self._name(row['person'])}: {row['text']}", f"The answer: \"{short(' '.join(reply.split()), 600)}\"", source=f"{key}:answer")

    def _hold_whom_the_owner_forbids(self, reply: str, source: str) -> None:
        """We asked who must not be contacted. A hold and no opt-out: the owner can lift it, and whoever writes to us gets an answer."""
        leads = self.ledger.get("leads", {})
        for team, words in questions.not_to_contact(reply, {id: str(lead["company"]) for id, lead in leads.items()}).items():
            self.run.contacts.mark("hold", team=team, because=f"the owner, asked who must not be contacted: {short(words, 300)}", source=source)
            self.run.item(source, f"{leads[team]['company']} is on hold: we write nothing there on our own, because you said \"{short(words, 300)}\". Tell us if we may write to them again.", once=f"hold {team}")

    def _about_discounts(self, person: str | None, words: str, source: str) -> None:
        """Whether the owner, or somebody whom the brief names for discounts, rules one out. Nobody asks for it again then. Only the owner can take that back.

        Observed: we had the no already, asked once more, and the lead got a second answer three days later.
        """
        owner = self.run.live.owner["owner"]["id"]
        if not person or person != owner and "discount" not in self._to_check_with().get(person, ()):
            return
        leads = {id: str(lead["company"]) for id, lead in self.ledger.get("leads", {}).items()}
        names = {name: id for id, name in leads.items()} | {id: id for id in leads} | {one["name"]: team for one in self.ledger.get("people", []) if (team := self.directory.team_of(one)) in leads}
        yes = questions.allows_a_discount(words, names) if person == owner else set()
        self.run.heard_about_discounts(self._name(person), questions.no_discount(words, names), yes, source)

    async def _settle_the_questions(self) -> None:
        """A question that was under way when the program ended. A question has no key, so we look at what the world shows of it, and in doubt nobody is asked twice."""
        if not (rows := self.ledger.half_asked()):
            return
        view = await self.world.call("view")
        for row in rows:
            arrived, reply = questions.became_of(view, row["person"], row["text"])
            self.run.trace.write("a question from before the restart", action=row["key"], reason="it did not arrive" if not arrived else "answered" if reply else "no answer is known")
            if not arrived:
                self.ledger.not_tried(row["n"])
                continue
            if reply:
                self._answered(row, reply)
            self.ledger.gone_out(row["n"])

    def _ours_to_ask(self) -> None:
        """The questions to the owner and to whoever the brief wants us to check with. A restart finds them there already."""
        if self.run.crew is None or self.ledger.get("asked_ours"):
            return
        for topic, text in questions.OWNER.items():
            self.ledger.put_out(f"ask:owner:{topic}", "question", self.run.live.owner["owner"]["id"], text)
        for person, topics in self._to_check_with().items():
            self.ledger.put_out(f"ask:check:{person}", "question", person, questions.before_we_commit(topics))
        self.ledger.set("asked_ours", True)

    def _to_check_with(self) -> dict[str, set[str]]:
        own = [one for one in self.ledger.get("people", []) if brief.is_own(one)]
        return questions.to_check_with("\n".join(page["text"] for page in self.ledger.get("pages", [])), own)

    async def _check_before_we_commit(self, letter: dict) -> None:
        """An order or a wish for a discount: whoever the brief names is asked before an agent works on it. Somebody who wants silence waits for nobody."""
        text = str(letter.get("text") or "")
        if self.run.crew is None or not letter.get("person") or self._own(letter["person"]) or self._wants_silence(letter):
            return
        wishes = questions.touches(f"{letter.get('subject') or ''}\n{text}")
        for person, topics in self._to_check_with().items():
            if topics & wishes:
                self._ours_to_ask()
                await self._put(f"ask:check:{person}")

    def _wants_silence(self, letter: dict) -> bool:
        if self.run.contacts.left_alone(letter.get("person"), letter.get("team")):
            return True
        if pauses.for_good(str(letter.get("text") or ""), self.run.clock.now()):
            return True
        rules = [rule.get("values", {}) for rule in self.run.live.all("rule").values() if rule.get("type") == "never_contact"]
        return any(asks_to_stop(str(letter.get("subject") or ""), str(letter.get("text") or ""), values) for values in rules)

    def _waits_for_the_owner(self, topic: str = questions.FIRST) -> bool:
        """The first mails wait until we asked who must not be contacted, the post until we asked for rules. Some hours at most."""
        began = self.run.store.get("began_at")
        if began is None or self.run.clock.now() >= parse(began) + timedelta(hours=self.run.live.owner.get("ask_first_hours", 0)):
            return False
        row = self.ledger.question(f"ask:owner:{topic}")
        return row is None or not row["done"]

    async def _for_a_lead(self) -> Any:
        """The next lead that we have not asked yet. Never one on hold, or with somebody who opted out or may have."""
        if self.run.crew is None or self.ledger.asked() >= questions.MOST_QUESTIONS:
            return None
        for team in self.ledger.get("leads", {}):
            if team in self._never_ask or self.ledger.question_about(f"ask:lead:{team}:"):
                continue
            if self.run.contacts.marked("hold", None, team) or await self.reads.may_have_opted_out(team):
                self._never_ask.add(team)
                continue
            if (person := next(iter(self.run.crew.files.people_of(team)), None)) and not self.run.quiet_until(person):
                key = f"ask:lead:{team}:{person}"
                self.ledger.put_out(key, "question", person, questions.TO_A_LEAD)
                return self.ledger.question(key)
        return None

    def _still_to_ask(self, person: str) -> None:
        """A question waits until nothing else is under way, and in that time they may write."""
        team = (self.run.contacts.get("person", person) or {}).get("team")
        if self.run.contacts.left_alone(person, team) or self.run.contacts.marked("hold", person, team) or self.run.quiet_until(person):
            raise NotTaken("they asked for silence while this question waited, or the owner did")

    def _lead_said(self, person: str, reply: str, letter: dict) -> None:
        """A fact for their file. Only an opt-out in it counts like one in a mail."""
        if self._wants_silence({"person": person, "text": reply}):
            self.hear(letter)
        elif reply.strip():
            self.run.memory.remember("prospect", person, questions.NEEDS, f"\"{short(' '.join(reply.split()), 600)}\"", source=letter["event_id"])

    def _name(self, person: str) -> str:
        return next((one["name"] for one in self.ledger.get("people", []) if one["id"] == person), person)

    def _rested(self, what: str) -> bool:
        return asyncio.get_running_loop().time() >= self._rests.get(what, 0)

    # --- status and the end ---

    def status(self) -> dict:
        if self._stopped or self.over:
            return {"state": "stopped", "in_flight": []}
        if self._nothing_waits and not self._ready:
            return {"state": "restarting", "in_flight": []}  # documented as one of the four states
        rows = self.run.store.every("SELECT key FROM actions WHERE state NOT IN ('done', 'refused', 'replaced') ORDER BY id LIMIT 100") if self.run else []
        return {"state": "working" if self._working or not self._ready else "idle", "in_flight": [row["key"] for row in rows]}

    async def stop(self, reason: str) -> int:
        """The kill switch. First nothing new can leave, then we wait for the call that is under way. Gives the number of open actions."""
        self._stopped = True
        self.world.halt()
        core = asyncio.create_task(self._core.stop(reason)) if self._core else None
        waits = {asyncio.create_task(self.world.quiet()), *([core] if core else [])}
        await asyncio.wait(waits, timeout=self._timing.stop_gives_up_s)
        for task in (*waits, *self._working.values(), *self._loops):
            task.cancel()
        self._answer_all()
        self._secret.unlink(missing_ok=True)
        if core and core.done() and not core.cancelled() and not core.exception():
            return core.result()
        return self._core.store.one("SELECT count(*) AS n FROM actions WHERE state NOT IN ('done', 'refused', 'replaced')")["n"] if self._core else open_actions(self._state_dir, self.id)

    def _end(self) -> None:
        """The world says that the run is over. Observed: every tool answers `run_ended` from then on."""
        self.over = self._stopped = True
        self.world.halt()
        self._answer_all()
        self._secret.unlink(missing_ok=True)
        logger.info("Run %s has ended", self.id)

    def _answer_all(self) -> None:
        """Whoever still waits for the answer to an event gets one now."""
        for answer in self._answers.values():
            if not answer.done():
                answer.set_result("ignored")

    async def aclose(self) -> None:
        """The program ends. What is open stays in the files."""
        if self._closed:
            return
        self._closed = self._stopped = True
        self.world.halt()
        tasks = [*self._loops, *self._working.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._core:
            self._core.close()
        self.ledger.close()
        await self.world.aclose()
