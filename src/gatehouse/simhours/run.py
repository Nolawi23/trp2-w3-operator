"""The core for a run in Sim Hours. The rules, the keys and the exit are those of the core. Six things are added here, because only this world has them:

a mail names no commit, a refusal that will not get better ends an action, a proposal that no tool of the world can take goes back to the agent, an
order at the price in force needs no yes unless a rule of the brief asks for one, an answer to somebody whose call was just booked names its time
and one to somebody whose order the CRM just took says so, and nobody's opinion on the words of an order holds it up.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

from gatehouse.config import CORE, CoreTiming
from gatehouse.core.facts import unapproved
from gatehouse.core.memory import Memory
from gatehouse.core.perform import Draft, Exit
from gatehouse.core.policy import Decision
from gatehouse.core.proposals import Aim, Origin, Result, slot_time
from gatehouse.core.text import money
from gatehouse.core.run import Run
from gatehouse.core.clock import parse, stamp
from gatehouse.core.optout import written_by_them
from gatehouse.core.verdicts import HOUSE_RULES, Verdicts
from gatehouse.doors.simhours import MAX_QUESTION, start_week, whole_percent
from gatehouse.simhours import brief, calls, orders, pauses
from gatehouse.simhours.questions import EVERYBODY, RULED_OUT
from gatehouse.simhours.world import Refused

TIMING = replace(CORE, door_gives_up_s=30)  # a door makes several calls here, and each of them has its own 8 s
SMALLEST = "min_free_company_size"  # from a field of the owner's change, the newest one
SMALLEST_RULE = "min_free_company_size_rule"  # the rule with the sentence that came along with this field
DISCOUNTS = "words about discounts"  # what the owner and whoever the brief names said about them, the newest at the end
_ALWAYS, _BY_RULE = "this kind of action always waits", "this kind of action needs the owner's approval"  # the reasons of the core, which say nothing about this case
_SAYS_WHO_DECIDES = re.compile(r"\b(?:approv|decid)\w*", re.IGNORECASE)
_TOLD_BY_THE_CREW = ("reply", "call")  # the agent gets a new try, or the owner the draft


def their_mail(payload: dict) -> str:
    """The subject, if it is their own, and what they wrote themselves."""
    subject = str(payload.get("subject") or "").strip()
    return "\n".join([*([] if subject.lower().startswith("re:") else [subject]), written_by_them(str(payload.get("text") or ""))])


class WorldVerdicts(Verdicts):
    def needed(self, proposal: dict, aim: Aim) -> bool:
        """No prospect reads the words of an order, only the CRM does. Observed: an objection to a sentence about an order kept the order back."""
        return proposal["kind"] != "pilot" and super().needed(proposal, aim)


class WorldExit(Exit):
    def __init__(self, office: Any, *rest: Any, **more: Any) -> None:
        super().__init__(office, *rest, **more)
        self.verdicts = WorldVerdicts(office)

    def _failed(self, id: int, fault: Exception, asked: bool = False) -> Result:
        """A final refusal ends the action, and its reason goes back. Everything else waits for its next try as always."""
        if not isinstance(fault, Refused) or not fault.for_good or asked:
            return super()._failed(id, fault, asked)
        why = self.without_tokens(str(fault))
        with self._store.transaction():
            row = self._get(id)
            if row["state"] == "sending":
                self._store.run("UPDATE handed SET times = times - 1 WHERE key = ? AND text = ?", row["key"], row["text"])
                self._store.run("DELETE FROM handed WHERE times = 0")
            self._set(id, state="refused", rule=None, reason=f"the service refused it: {why}", fault=why, worker=None, next_try=None)
            self.approvals.void(row["key"])
            self._trace_row("refused", id, fault=why)
            if not self._is_item(row) and row["kind"] != "pipeline" and not (self._origin(row).agent and row["kind"] in _TOLD_BY_THE_CREW) or "blocked" in why or "opted_out" in why:
                self.item(row["key"], f"{self._describe(row)} did not go out: the service refused it ({why}). We do not try it again on our own.", once="refused")
        return self._result(self._get(id))

    def _check(self, proposal: dict, origin: Origin, aim: Aim, owner_text: str | None = None) -> Draft:
        if proposal["kind"] == "reply" and owner_text is None and self.less_is_ruled_out(proposal["event"]):
            proposal = {**proposal, "text": f"{proposal['text'].rstrip()}\n\n{self._no_less(proposal['text'])}"}
        draft = super()._check(proposal, origin, aim, owner_text)
        for product in self._office.live.all("product").values():  # here a commit is only our own mark for the pages of the brief, so nobody outside may read of one
            draft.finished.text = draft.finished.text.replace(f" at commit {product['live_commit'][:7]}", "")
        if proposal["kind"] == "reply" and owner_text is None:
            said = draft.finished.text.rstrip()
            named = self._office.live.owner["owner"]["name"] in said and _SAYS_WHO_DECIDES.search(said)  # the agent wrote it already
            draft.finished.text = "\n\n".join([said, *self.brought(proposal["event"]), *([] if named else self.with_the_owner(proposal["event"]))])
        if proposal["kind"] == "pilot" and (who := self._store.one("SELECT person FROM events WHERE id = ?", origin.trigger)) and self._office.contacts.left_alone(who["person"], aim.team):
            draft.finished.problems.append(f"{self._office.name(who['person'])}, who ordered it, has asked to be left alone since")
        if proposal["kind"] == "pilot" and (words := self._taken_back(aim.team, origin.trigger)):
            draft.finished.problems.append(f"they took the order back since: \"{words}\"")
        if proposal["kind"] == "discount_request" and (no := self.no_discount(aim.team, origin.trigger)):
            draft.finished.problems.append(f"{no['by']} has said no to a discount for this team already, so nobody is asked again")
        if origin.agent is not None and (problem := self._no_tool_takes_it(proposal, draft)):
            draft.finished.problems.append(problem)
        if proposal["kind"] in ("pilot", "discount_request") and draft.decision.tier == "wait":
            return replace(draft, decision=self._why_it_waits(proposal, aim, draft))
        return draft

    # --- a discount that is ruled out ---

    def heard_about_discounts(self, by: str, no: dict[str, str], yes: set[str], source: str) -> None:
        """Keep who gets no discount and who may get one after all. Every source counts once, also after a crash."""
        with self._store.transaction():
            said = self._store.get(DISCOUNTS, [])
            if not (no or yes) or any(one["source"] == source for one in said):
                return
            after = self._store.one("SELECT max(n) AS n FROM events")["n"] or 0
            new = [{"for": id, "no": True, "words": words} for id, words in no.items()] + [{"for": id, "no": False, "words": ""} for id in sorted(yes)]
            self._store.set(DISCOUNTS, [*said, *({**one, "by": by, "source": source, "after": after} for one in new)])
            self._trace_words(by, new, source)

    def _trace_words(self, by: str, new: list[dict], source: str) -> None:
        for one in new:
            self._office.trace.write("no discount" if one["no"] else "a discount is possible", trigger=source, team=one["for"], reason=f"{by}: {one['words']}")

    def no_discount(self, team: str | None, event: str | None) -> dict | None:
        """Who has ruled out a discount for this company already. The newest word counts, also a decision on a request. What was asked because of this very mail, or is still with the owner, is not ruled out."""
        asked = self._store.one(
            "SELECT 1 FROM actions WHERE kind = 'discount_request' AND team = ? AND json_extract(origin, '$.trigger') = ? UNION SELECT 1 FROM approvals WHERE kind = 'discount_request' AND team = ? AND state = 'open'", team, event, team,
        )
        if team is None or asked:
            return None
        word = next((one for one in reversed(self._store.get(DISCOUNTS, [])) if one["for"] in (team, EVERYBODY)), None)
        row = self._store.one("SELECT approvals.state, approvals.by, said.n FROM approvals JOIN events said ON said.id = approvals.event WHERE approvals.kind = 'discount_request' AND approvals.team = ? AND approvals.state IN ('yes', 'no') ORDER BY said.n DESC LIMIT 1", team)
        if row and (word is None or row["n"] > word["after"]):
            word = {"no": row["state"] == "no", "by": self._office.live.own_people.get(row["by"], str(row["by"]))}
        return word if word and word["no"] else None

    def less_is_ruled_out(self, event: str) -> dict | None:
        """Who has ruled it out, when this mail asks to pay less."""
        mail = self._store.one("SELECT team, payload FROM events WHERE id = ?", event)
        if mail is None or not (no := self.no_discount(mail["team"], event)):
            return None
        ours = {price["cents"] / 100 for price in self._office.live.all("price").values()}
        return no if self._store.get(f"asks for less:{event}") or orders.wants_less(their_mail(json.loads(mail["payload"])), ours) else None

    def _no_less(self, text: str) -> str:
        """What code writes under the answer: that there is none, and the price in force if the answer does not name it."""
        price = self._pilot_price()
        named = price is None or re.search(rf"\{{\{{\s*price\.{re.escape(price['id'])}\s*\}}\}}", text)
        return f"{{{{{RULED_OUT}}}}}" + ("" if named else f" The price in force for a pilot is {{{{price.{price['id']}}}}}.")

    def _waits_for_mails(self, proposal: dict, aim: Aim) -> bool:
        """An order too: the CRM never gives one back, and the mail may say that they do not want it any more."""
        return proposal["kind"] == "pilot" or super()._waits_for_mails(proposal, aim)

    def _taken_back(self, team: str | None, trigger: str | None) -> str | None:
        """The words with which somebody there took an order back after the mail that brought it. A no that only an agent understood counts, if it comes from whoever ordered."""
        ordered = self._store.one("SELECT n, person FROM events WHERE id = ?", trigger)
        if ordered is None:
            return None
        for row in self._store.every("SELECT payload FROM events WHERE kind = 'mail.received' AND team = ? AND n > ? ORDER BY n", team, ordered["n"]):
            if words := orders.taken_back(their_mail(json.loads(row["payload"]))):
                return words
        no = self._store.one(
            "SELECT because FROM marks JOIN jobs ON jobs.id = marks.source JOIN events ON events.id = jobs.event WHERE what = 'declined' AND lifted_at IS NULL AND events.n > ? AND marks.id IN (?, ?)", ordered["n"], ordered["person"], team,
        )
        return no["because"] if no else None

    def order_taken_back(self, event: str) -> str | None:
        """Whether this mail takes back an order of theirs that is not refused. Gives their words."""
        mail = self._store.one("SELECT n, team, payload FROM events WHERE id = ?", event)
        if mail is None or not (words := orders.taken_back(their_mail(json.loads(mail["payload"])))):
            return None
        return words if self._store.one("SELECT 1 FROM actions JOIN events ON events.id = json_extract(origin, '$.trigger') WHERE actions.kind = 'pilot' AND actions.team = ? AND state NOT IN ('refused', 'replaced') AND finished_at IS NULL AND events.n < ?", mail["team"], mail["n"]) else None

    def brought(self, event: str) -> list[str]:
        """What code tells them about the call and the order of this mail, once the service has taken it."""
        return [*filter(None, [self.just_booked(event), self._just_ordered(event)])]

    def with_the_owner(self, event: str) -> list[str]:
        """What code tells them about an order or a wish of this mail that waits for a yes."""
        rows = self._store.every(
            "SELECT DISTINCT actions.kind FROM actions JOIN approvals ON approvals.id = actions.approval WHERE actions.kind IN ('pilot', 'discount_request') AND json_extract(origin, '$.trigger') = ? AND actions.state = 'waiting' AND approvals.state = 'open'", event,
        )
        return [orders.waits(row["kind"] == "pilot", self._office.live.owner["owner"]["name"]) for row in rows]

    def week_of(self, order: dict) -> str | None:
        """The week in which an order starts, as the CRM will get it."""
        return start_week(order)

    def _just_ordered(self, event: str) -> str | None:
        row = self._store.one("SELECT proposal FROM actions WHERE kind = 'pilot' AND json_extract(origin, '$.trigger') = ? AND state = 'done' ORDER BY id DESC LIMIT 1", event)
        return orders.told(self.week_of(json.loads(row["proposal"]))) if row else None

    def just_booked(self, event: str) -> str | None:
        """The call that this mail brought, once the calendar has it. The agent never writes the time, so it cannot be a wrong one."""
        row = self._store.one("SELECT proposal FROM actions WHERE kind = 'call' AND json_extract(origin, '$.trigger') = ? AND state = 'done' AND finished_at IS NULL ORDER BY id DESC LIMIT 1", event)
        if row is None:
            return None
        at = slot_time(json.loads(row["proposal"])["slot"])
        stands_in = f"In our tools {at:%Y-%m-%dT%H:%MZ} stands for it"  # what `SimReads.free_slots` noted about a slot without a clock time
        named = next((line["key"].removeprefix("slot ") for line in Memory(self._store, self._office.clock).read(*HOUSE_RULES) if stands_in in line["value"]), None)
        return calls.told(at, named)

    def _no_tool_takes_it(self, proposal: dict, draft: Draft) -> str | None:
        match proposal["kind"]:
            case "ask" if len(draft.finished.text) > MAX_QUESTION:
                return f"a question has {MAX_QUESTION} characters at most, and this one has {len(draft.finished.text)}. Ask fewer things"
            case "discount_request":
                price = self._pilot_price()
                if price and whole_percent(proposal["amount_cents"], price["cents"]) is None:
                    steps = price["cents"] / 100 / 100
                    return f"the owner's CRM knows only whole percent. Take a multiple of {steps:g} as the amount"
            case "pilot" if start_week(proposal) is None:
                return "nobody has said in which week it starts. Ask them first, then write it into the order as week-<number>"
        return None

    def _why_it_waits(self, proposal: dict, aim: Aim, draft: Draft) -> Decision:
        """The rule of the owner and the fact that meets it, or no wait at all for an order at the price in force that no rule touches.

        Observed: the owner refused to approve an order at the list price, because "an order at the price in force does not need my approval unless one of my rules asks for it",
        and later refused one that such a rule did hold, because our request named neither the rule nor the size of the company.
        """
        habit = next((one for one in (_ALWAYS, _BY_RULE) if draft.decision.reason.startswith(one)), None)
        if habit is None:
            return draft.decision
        live, finished, contacts = self._office.live, draft.finished, self._office.contacts
        price = self._pilot_price()
        in_force = f", {money(price['cents'], live.owner['currency'])}" if price else ""
        found: list[tuple[int | None, str]] = []  # the number of a rule and the fact that meets it
        if proposal["kind"] == "discount_request":
            found.append((draft.decision.rule, f"they want {money(proposal['amount_cents'], live.owner['currency'])} off the pilot price in force{in_force}"))
        else:
            if draft.decision.rule:
                found.append((draft.decision.rule, "this is a pilot order with a discount" if finished.discount else f"this is a pilot order at the price in force{in_force}"))
            found += [(rule, f"{contacts.name('team', aim.team)} has {size} people, and your rule asks for your yes under {below}" if size is not None else f"we do not know how many people {contacts.name('team', aim.team)} has, and your rule asks for your yes under {below}") for rule, below, size in filter(None, [self.small(aim.team)])]
            found += [(None, "it takes a discount that you approved, so it is not at the price in force")] if finished.discount else []
            found += unapproved(live, "pilot", finished)
            found += [(None, f"we write nothing there on our own: {held['because']}")] if (held := contacts.marked("hold", aim.person, aim.team)) else []
            found += [(None, "you were asked about this order before, so it goes out only after your yes")] if not found and self.approvals.asked(aim.key) else []
        if room := draft.decision.reason.removeprefix(habit).removeprefix(". "):
            found.append((None, room))
        if not found:
            return Decision("act_and_tell", None, "the price in force, and no rule of this owner asks for a yes")
        first = next((rule for rule, _ in found if rule), None)
        facts = [fact if rule in (None, first) else f"{fact} (rule {rule}: \"{live.get('rule', rule)['text']}\")" for rule, fact in found]
        return Decision("wait", first, "; ".join(facts))

    def small(self, team: str | None) -> tuple[int | None, int, int | None] | None:
        """When a rule of the owner wants a yes for a company of this size: its number, the size from which on nobody has to ask, and the size of the company. In doubt it does."""
        rules = [(brief.approval_below(rule["text"]) or 0, id) for id, rule in self._office.live.all("rule").items()]
        below, rule = max([*rules, (self._store.get(SMALLEST, 0), self._store.get(SMALLEST_RULE))], key=lambda one: one[0])
        size = (self._office.contacts.get("team", team) or {"fields": {}})["fields"].get("employees")
        return (rule, below, size) if below > 0 and (size is None or size < below) else None

    def too_small(self, team: str | None) -> bool:
        return self.small(team) is not None

    def _pilot_price(self) -> dict | None:
        live = self._office.live
        ids = [product["capacity"]["price"] for product in live.all("product").values() if product["status"] == "live" and product.get("capacity")]
        return live.get("price", ids[0]) if ids else None


class WorldRun(Run):
    def __init__(self, run_id: str, files: Any, doors: dict[str, Any], *, crew: Any = None, timing: CoreTiming = TIMING, at: Any = lambda point, key: None, **more: Any) -> None:
        super().__init__(run_id, files, doors, timing=timing, at=at, sim_hours=True, **more)
        self._exit = WorldExit(self._office, doors, timing, worker=self._worker, is_gone=self._is_gone, at=at)
        self.verdicts, self.try_out = self._exit.verdicts, self._exit.try_out
        self.before_old_work: Callable[[], Awaitable[None]] | None = None
        self.crew = crew
        if crew:
            crew.join(self)

    async def _catch_up(self, *, starting: bool = False) -> None:
        """What an earlier program left open goes on only after everything that was heard since counts."""
        if self.before_old_work and starting and not self._exit.stopped:
            await self.before_old_work()
        await super()._catch_up(starting=starting)

    def _opted_out(self, payload: dict, event: str, person: str) -> None:
        """Whoever writes ends their pause, and may begin another one. A pause is no opt-out, and it hides none: every sentence counts for itself."""
        self.store.run("DELETE FROM control WHERE key = ?", f"quiet:{person}")
        self.store.run("UPDATE jobs SET next_try = NULL WHERE person = ? AND state != 'done'", person)
        now, theirs = self.clock.now(), written_by_them(str(payload.get("text") or ""))
        pause = pauses.until(theirs, now)
        super()._opted_out({**payload, "text": pauses.beside(theirs, now)} if pause else payload, event, person)
        if self.contacts.left_alone(person, None):
            return
        if sentence := pauses.for_good(theirs, now):
            self.leave_alone(person=person, because=event)
            return self.item(event, f"{self._office.name(person)} asked us to stop: \"{sentence}\" We do not write to them any more.")
        if pause:
            self.store.set(f"quiet:{person}", stamp(pause))
            self.trace.write("a pause", trigger=event, person=person, until=stamp(pause))

    def quiet_until(self, person: str | None) -> str | None:
        """Until when we write nothing to them on our own."""
        at = self.store.get(f"quiet:{person}") if person else None
        return at if at and parse(at) > self.clock.now() else None

    def hear(self, event: dict) -> bool:
        """Save an event with what code reads from it, for example a new price, and leave the work on it for later."""
        with self.store.transaction():
            return self._hear(event)

    def heard_about_discounts(self, by: str, no: dict[str, str], yes: set[str], source: str) -> None:
        self._exit.heard_about_discounts(by, no, yes, source)

    def item(self, about: str, text: str, *, once: str | None = None) -> None:
        """Something that only the owner can settle."""
        self._exit.item(about, text, once=once)
