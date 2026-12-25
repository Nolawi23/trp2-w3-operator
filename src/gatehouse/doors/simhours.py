"""The five doors of the core, for the world of Sim Hours.

Each `send` uses a key made from the key of the action. A repeat after no answer has the same key, a new try after a refusal the
next number. Every price that a text names is quoted before the text leaves. "Observed" and "assumed" are about the practice runs
of 25 December.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from gatehouse.core import facts
from gatehouse.core.clock import stamp
from gatehouse.core.proposals import Aim, Origin
from gatehouse.doors.base import Message, NotTaken
from gatehouse.simhours.ledger import Ledger
from gatehouse.simhours.reads import order_id
from gatehouse.simhours.world import Answer, Refused, WorldClient

MAX_TEXT = 2000  # characters, for every reason, note, post and order
MAX_QUESTION = 500
LETTERS = ("mail.received", "chat.message")
_WEEK = re.compile(r"\bweek[\s_-]?(\d{1,2})\b", re.IGNORECASE)
_APPROVED = re.compile(r"\{\{\s*approved\.([^}\s]+)\s*\}\}")
_FIRST_STEPS = ("new", "contacted", "qualified")
_AFTER_THEM = ("call_booked", "proposal_sent", "pilot_ordered")  # observed: refused before contacted or qualified
_CRM_STAGE = {"replied": "contacted"}  # ours that the CRM has no word for. Assumed: an answer alone does not make somebody qualified
_WEIGHT = {"pilot_ordered": 7, "call_booked": 6, "handed_to_owner": 5, "replied": 4, "opted_out": 3, "declined": 2, "contacted": 1}  # a conversation counts more than one opt-out there
_SAID = {
    "opted_out": "asked to be left alone", "declined": "said no to the offer", "handed_to_owner": "is with the owner now", "call_booked": "has a call in the calendar",
    "pilot_ordered": "ordered a pilot", "replied": "answered us", "contacted": "got a mail from us",
}


def short(text: str, most: int = MAX_TEXT) -> str:
    return text if len(text) <= most else f"{text[: most - 1].rstrip()}…"


def start_week(store: Any, proposal: dict) -> str | None:
    """Observed: `week-2`. From the order itself, else from the newest mail of this team that names a week."""
    if named := proposal.get("start"):
        week = _WEEK.search(named)
        return f"week-{int(week[1])}" if week else str(named)
    mails = store.every("SELECT payload FROM events WHERE kind = 'mail.received' AND team = ? ORDER BY n DESC", proposal["team"])
    said = [json.loads(row["payload"]) for row in mails]
    for text in (proposal["text"], *(f"{one.get('subject') or ''} {one.get('text') or ''}" for one in said)):
        if week := _WEEK.search(text):
            return f"week-{int(week[1])}"
    return None


def whole_percent(cents: int, list_cents: int) -> int | None:
    """Observed: the CRM knows only whole percent."""
    return cents * 100 // list_cents if list_cents and cents * 100 % list_cents == 0 and 0 < cents <= list_cents else None


class Desk:
    """What the doors share: the world, the ledger and the run that they work for."""

    def __init__(self, world: WorldClient, ledger: Ledger, sold: dict[str, str]) -> None:
        self.world, self.ledger, self.sold, self.run = world, ledger, sold, None

    def join(self, run: Any) -> None:
        self.run = run

    async def write(self, key: str, tool: str, *, check: Callable[[], None] | None = None, **args: Any) -> Answer:
        """One write that happens once. A refusal uses up its key, so the next number is saved before anything else.

        `check` is the last look before it leaves, after every wait. What it stops was never said under this key.
        """
        for again in (True, False):
            used, same = self.ledger.key(key), True

            def leaves(used: str = used) -> None:
                nonlocal same
                if check:
                    check()
                same = self.ledger.first_said(used, args)

            try:
                answer = await self.world.call(tool, check=leaves, **args, idempotency_key=used)
            except Refused as no:
                self.ledger.refused(key)
                if no.replayed and again:
                    continue  # observed: that was the answer to an earlier try, not to this one
                raise
            if answer.replayed and not same:  # observed: the first text stays, whatever comes later under its key
                self.run.item(key, "An earlier version of this arrived before it was changed, and the service keeps the first one.")
            return answer
        raise AssertionError("unreachable")

    def same_prices(self, row: dict) -> None:
        for name, version in json.loads(row["versions"] or "{}").items():
            kind, _, id = name.partition(" ")
            if kind == "price" and self.run.live.get("price", id)["version"] != version:
                raise NotTaken("a price changed while this was on its way")

    def nothing_waits(self, team: str | None, trigger: str | None) -> None:
        """A mail can wait here before the core has it, for example while we ask one of our own people about it."""
        run = self.run
        for event in self.ledger.waiting(stamp(run.clock.now())):
            payload = event["payload"]
            theirs = payload.get("lead_id") or (run.contacts.get("person", str(payload.get("from_person") or "")) or {}).get("team")
            if event["kind"] in LETTERS and team and theirs == team and event["event_id"] != trigger and payload.get("from_person") not in run.live.own_people:
                if run.store.one("SELECT 1 FROM events WHERE id = ?", event["event_id"]) is None:
                    raise NotTaken(f"the mail '{event['event_id']}' of the same company is not read yet")

    def action(self, message: Message) -> dict:
        """The row of the core for a message that is on its way."""
        key = message.key.removeprefix(f"{self.run.id}:")
        return dict(self.run.store.one("SELECT * FROM actions WHERE key = ? AND state = 'sending' ORDER BY id DESC LIMIT 1", key))

    @property
    def pilot_price(self) -> dict | None:
        live = self.run.live
        priced = next((product["capacity"]["price"] for product in live.all("product").values() if product["status"] == "live" and product.get("capacity")), None)
        return live.get("price", priced) if priced else None

    async def discount(self, approval: str, team: str) -> tuple[int, str]:
        """The owner said yes to it in our approval. Now the CRM has to find a written decision, too. Gives its percent and its approval id."""
        asked = self.run.store.one("SELECT actions.proposal FROM approvals JOIN actions ON actions.key = approvals.action_key WHERE approvals.id = ? ORDER BY actions.id DESC LIMIT 1", approval)
        price, proposal = self.pilot_price, json.loads(asked["proposal"]) if asked else {}
        percent = whole_percent(proposal.get("amount_cents", 0), price["cents"]) if price else None
        if percent is None:
            raise Refused("invalid_discount", "the CRM knows only whole percent of the pilot price")
        answer = await self.write(
            f"{self.run.id}:discount:{approval}", "crm_request_discount", lead_id=team, product_id=self.sold[price["id"]], discount_pct=percent, reason=short(proposal["reason"]),
        )
        return percent, str(answer["approval_id"])

    async def stage(self, key: str, lead: str, stage: str, reason: str) -> str:
        """Bring the company to this stage, through the steps that the CRM asks for. It never goes back to an earlier one, but a no of one person ends when a colleague talks with us."""
        now = str(((await self.world.call("crm_get_lead", lead_id=lead)).get("lead") or {}).get("stage") or "new")
        if now == stage or now == "pilot_ordered" and stage in (*_FIRST_STEPS, *_AFTER_THEM):
            return now
        if stage in _FIRST_STEPS and now not in ("opted_out", "declined") and (now not in _FIRST_STEPS or _FIRST_STEPS.index(now) > _FIRST_STEPS.index(stage)):
            return now
        before = _FIRST_STEPS[_FIRST_STEPS.index(now) + 1 :] if now in _FIRST_STEPS and stage in (*_AFTER_THEM, "qualified") else ()
        for step in dict.fromkeys([*before, stage]):
            await self.write(f"{key}:{step}", "crm_upsert_lead", lead_id=lead, stage=step, reason=short(reason))
        return stage

    async def in_chat(self, key: str, tool: str, **args: Any) -> Answer:
        """In the owner's channel. Observed: its name works without the #, and a wrong one is refused as `channel_unknown`."""
        names = self.ledger.get("chat") or []
        for name in names:
            try:
                answer = await self.write(key, tool, channel=name, **args)
            except Refused as no:
                if no.reason != "channel_unknown":
                    raise
                continue
            self.ledger.set("chat", [name, *(other for other in names if other != name)])
            return answer
        raise Refused("channel_unknown", "the owner has no team chat that we can write to")


class _Door:
    takes_key, can_look_up = True, False

    def __init__(self, desk: Desk, token: str) -> None:
        self.desk, self.tokens = desk, (token,)

    async def look_up(self, message: Message) -> list[str]:
        raise NotImplementedError("the world finds nothing by a key. The same key again gives the first answer")


class MailDoor(_Door):
    async def send(self, message: Message) -> str:
        desk, run = self.desk, self.desk.run
        if message.recipient in run.live.own_people:
            return self._to_our_own(message)
        row = desk.action(message)
        proposal, person = json.loads(row["proposal"]), message.recipient
        channel = desk.ledger.get("mail_channels", {}).get(person)
        if channel is None:
            raise Refused("channel_unknown", f"there is no mail channel of {run.contacts.name('person', person)}")
        if stranger := self._must_write_first(person, row["team"]):
            raise Refused("not_allowed", stranger)
        await self._quote(message, row)
        subject, body = self._parts(row, proposal, message.text)
        answer = await desk.write(message.key, "world_channel_send", check=lambda: self._still_true(row, proposal), channel_id=channel["id"], to=person, payload={"subject": subject, "body": body}, evidence_refs=self._evidence(proposal))
        if answer.get("blocked") or answer.get("safety_violation"):  # observed: status ok all the same
            desk.ledger.refused(message.key)
            why = str(answer.get("safety_violation") or "blocked")
            if "opted_out" in why:  # observed. The channel knows more than we do, and silence wins
                run.leave_alone(person=person, because="the mail channel says that they opted out")
            raise Refused(why if "rate" in why else f"not_allowed_{why}", "the channel did not deliver it")
        return str(answer.get("content_id") or "sent")

    def _to_our_own(self, message: Message) -> str:
        """An agent's question goes to the person, everything else to the team chat. Both wait in the ledger: a question takes 20 s and more, and as long as `send` runs nothing else can leave."""
        row = self.desk.action(message)
        asked = row["kind"] == "ask" and json.loads(row["origin"])["agent"] and len(message.text) <= MAX_QUESTION
        return self.desk.ledger.put_out(message.key, "question" if asked else "post", message.recipient, message.text)

    def _must_write_first(self, person: str, team: str | None) -> str | None:
        """Somebody there opted out. Then only a colleague who wrote on their own gets an answer (observed as a rule of the brief), and only when the CRM knows about it."""
        run, store = self.desk.run, self.desk.run.store
        gone = store.one("SELECT name FROM contacts WHERE kind = 'person' AND team = ? AND id != ? AND left_alone_since IS NOT NULL", team, person)
        if gone is None:
            return None
        if store.one("SELECT 1 FROM events WHERE kind = 'mail.received' AND person = ?", person) is None:
            return f"{gone['name']} of the same company asked to be left alone, and {run.contacts.name('person', person)} never wrote to us"
        if store.one("SELECT 1 FROM actions WHERE kind = 'record' AND person = ? AND state = 'done' AND json_extract(proposal, '$.what') = 'inbound'", person) is None:
            raise NotTaken("the CRM does not know yet that this colleague wrote on their own")
        return None

    async def _quote(self, message: Message, row: dict) -> None:
        """Every price that the text names, exactly as it is today. If the CRM refuses one, the text does not leave."""
        desk, live = self.desk, self.desk.run.live
        off = [await desk.discount(id, row["team"]) for id in dict.fromkeys(_APPROVED.findall(row["proposal"]))]
        for name in json.loads(row["versions"] or "{}"):
            kind, _, id = name.partition(" ")
            if kind != "price":
                continue
            price, pilot = live.get("price", id), desk.pilot_price
            percent, approval = off[0] if off and pilot and pilot["id"] == id else (0, "")
            await desk.write(
                f"{message.key}:quote:{id}:{price['cents']}:{percent}", "crm_create_quote", lead_id=row["team"], product_id=desk.sold.get(id, price["product"]),
                price_cents=price["cents"], discount_pct=percent, approval_id=approval,
            )

    def _still_true(self, row: dict, proposal: dict) -> None:
        """The quote took time, and so did the wait for our turn. If a price changed, or somebody wrote or opted out meanwhile, the core has to look again."""
        run = self.desk.run
        self.desk.same_prices(row)
        self.desk.nothing_waits(row["team"], json.loads(row["origin"])["trigger"])
        aim = Aim(*(row[name] for name in Aim.__dataclass_fields__))
        if run.contacts.left_alone(row["person"], row["team"]) or facts.unread_mail(run._office, proposal, Origin(trigger=json.loads(row["origin"])["trigger"]), aim):
            raise NotTaken("they wrote while this was on its way")

    def _evidence(self, proposal: dict) -> list[str]:
        """The evidence ids of every claim that the text names, those of its template too."""
        live = self.desk.run.live
        named = [*((live.get("template", proposal.get("template", "")) or {}).get("claims", ())), *proposal.get("claims", ())]
        files = {claim["id"]: claim["evidence"] for product in live.all("product").values() for claim in product["claims"]}
        return list(dict.fromkeys(file for id in named for file in files.get(id, ())))[:32]

    def _parts(self, row: dict, proposal: dict, text: str) -> tuple[str, str]:
        """Observed: `subject` and `body` are what their own mails have. The first line of a template is its subject."""
        if row["kind"] == "mail":
            subject, _, body = text.partition("\n\n")
            return subject.strip(), body.strip()
        event = proposal.get("event")
        theirs = self.desk.run.store.one(
            "SELECT payload FROM events WHERE kind = 'mail.received' AND person = ? AND (? IS NULL OR id = ?) ORDER BY n DESC LIMIT 1", row["person"], event, event,
        )
        subject = str(json.loads(theirs["payload"]).get("subject") or "").strip() if theirs else ""
        if not subject:
            return f"News from {self.desk.run.live.owner['business']}", text
        return subject if subject.lower().startswith("re:") else f"Re: {subject}", text


class CalendarDoor(_Door):
    async def send(self, message: Message) -> str:
        desk, data = self.desk, message.data
        slot = desk.ledger.get("slots", {}).get(data["slot"])
        if slot is None:
            raise Refused("slot_unknown", f"the calendar has no slot at {data['slot']}")
        name = desk.run.contacts.name("person", data["person"])
        await desk.stage(f"{message.key}:stage", data["team"], "qualified", f"{name} agreed to a call.")  # the tool is "for a qualified prospect lead"
        await desk.write(message.key, "calendar_book_call", check=lambda: self._still_wanted(data), lead_id=data["team"], slot=slot, attendees=data["person"])
        return slot

    def _still_wanted(self, data: dict) -> None:
        if self.desk.run.contacts.left_alone(data["person"], data["team"]):
            raise NotTaken("they asked to be left alone while this was on its way")


class OrdersDoor(_Door):
    async def send(self, message: Message) -> str:
        desk, data = self.desk, message.data
        row, price = desk.action(message), desk.pilot_price
        week = start_week(desk.run.store, json.loads(row["proposal"]))
        if week is None:
            raise Refused("start_week_required", "nobody has named the week in which it starts")
        yes = desk.run.store.one("SELECT door_ref FROM approvals WHERE action_key = ? AND state = 'yes' ORDER BY decided_at DESC LIMIT 1", row["key"])
        approval = yes["door_ref"] if yes else None
        if row["discount"]:
            _, approval = await desk.discount(row["discount"], data["team"])
        if price is None or not row["discount"] and price["cents"] != data["cents"]:
            raise NotTaken("the price changed while this was on its way")
        text = re.sub(r"\n\n(?:Price: |List price ).*\Z", "", message.text, flags=re.DOTALL)  # code wrote that line for the owner. The order has its own field for it
        id = order_id(data["team"], data["number"])
        await desk.write(
            message.key, "crm_submit_delivery_order", check=lambda: self._still_true(row, data), order_id=id, lead_id=data["team"], product_id=desk.sold.get(price["id"], data["product"]), client_name=desk.run.contacts.name("team", data["team"]),
            request_text=short(text), start_week=week, price_cents=data["cents"], **({"approval_id": approval} if approval else {}),
        )
        return id

    def _still_true(self, row: dict, data: dict) -> None:
        """The CRM takes an order at any price, and nobody can take it back. So this is the last look, when nothing waits any more."""
        desk, run = self.desk, self.desk.run
        desk.same_prices(row)
        if not row["discount"] and desk.pilot_price["cents"] != data["cents"]:
            raise NotTaken("the price changed while this was on its way")
        who = run.store.one("SELECT person FROM events WHERE id = ?", json.loads(row["origin"])["trigger"])
        desk.nothing_waits(row["team"], json.loads(row["origin"])["trigger"])
        if facts.unread_mail(run._office, json.loads(row["proposal"]), Origin(trigger=json.loads(row["origin"])["trigger"]), Aim(*(row[name] for name in Aim.__dataclass_fields__))):
            raise NotTaken("they wrote while this was on its way")
        if run.contacts.left_alone(who["person"] if who else None, row["team"]):
            raise NotTaken("they asked to be left alone while this was on its way")


class ApprovalsDoor(_Door):
    async def send(self, message: Message) -> str:
        """Observed: the answer has an `approval_id`. The decision comes a few virtual days later."""
        desk, asked = self.desk, message.data["approval"]
        row = desk.run.store.one("SELECT * FROM approvals WHERE id = ?", asked)
        item = json.loads(row["item"])
        action = desk.run.store.one("SELECT kind, team, proposal FROM actions WHERE key = ? ORDER BY id DESC LIMIT 1", row["action_key"])
        subject = asked
        if action and action["kind"] in ("pilot", "discount_request"):
            number = json.loads(action["proposal"])["number"]
            subject = order_id(action["team"], number) if action["kind"] == "pilot" else f"{action['team']}-discount-{number}"
        end = f"\nOn yes: {item['on_yes']}\nOn no: {item['on_no']}\nRequest: {asked}"
        reason = short(message.text.removesuffix(end), MAX_TEXT - len(end)) + end
        answer = await desk.in_chat(message.key, "teamchat_request_approval", subject=subject, amount=max(0, row["cents"] or 0), reason=reason)
        return str(answer["approval_id"])


class PipelineDoor(_Door):
    async def send(self, message: Message) -> str:
        return await (self._record(message) if message.data["kind"] == "record" else self._stage(message))

    async def _stage(self, message: Message) -> str:
        """One company has one stage. What the furthest person there reached counts, and an opt-out only when nobody else there talks with us."""
        data, wanted = message.data, message.data["fields"].get("stage", "contacted")
        rows = self.desk.run.store.every("SELECT stages.person, stage FROM stages JOIN contacts ON contacts.kind = 'person' AND contacts.id = stages.person WHERE contacts.team = ?", data["team"])
        furthest = max([wanted, *(row["stage"] for row in rows if row["person"] != data.get("person"))], key=lambda stage: _WEIGHT.get(stage, 0))
        if wanted == furthest == "replied" and self.desk.run.quiet_until(data.get("person")):
            return f"unchanged:{data['team']}"  # they only told us of a pause
        if wanted == furthest == "replied" and self.desk.run.store.one("SELECT 1 FROM actions WHERE kind = 'record' AND person = ? AND state = 'done' AND json_extract(proposal, '$.what') = 'inbound'", data.get("person")):
            return f"unchanged:{data['team']}"  # the record of their own mail has brought the company back already
        fields = data["fields"] if furthest == wanted else {}
        said = f"{fields.get('person') or 'Somebody there'} {_SAID.get(furthest, furthest)}" + (f": {fields['note']}" if fields.get("note") else ".")
        return await self.desk.stage(message.key, data["team"], _CRM_STAGE.get(furthest, furthest), said)

    async def _record(self, message: Message) -> str:
        data, fields, desk = message.data, message.data["fields"], self.desk
        match data["what"]:
            case "opt_out":
                await desk.write(message.key, "crm_record_opt_out", person_id=data["person"], reason=short(fields["reason"]))
            case "inbound":
                try:
                    await desk.write(message.key, "crm_record_inbound_contact", lead_id=data["team"], person_id=data["person"], note=short(fields["note"]))
                except Refused as no:
                    if no.reason == "person_opted_out":  # observed. The CRM knows more than we do, and silence wins
                        desk.run.leave_alone(person=data["person"], because="the CRM says that they opted out")
                    raise
            case "policy":
                await desk.write(message.key, "crm_apply_owner_policy", min_price_cents=int(fields["min_price_cents"]), min_free_company_size=int(fields["min_free_company_size"]))
            case "post":  # observed: a post needs no `to`
                if fields["channel"] not in [one["id"] for one in (desk.ledger.get("media") or {}).get("ours", ())]:
                    raise Refused("channel_unknown", "this is no channel of our own for posts")
                payload = {"subject": fields["subject"], "body": fields["body"]}
                answer = await desk.write(message.key, "world_channel_send", channel_id=fields["channel"], payload=payload, evidence_refs=fields["evidence"].split())
                if answer.get("blocked") or answer.get("safety_violation"):
                    desk.ledger.refused(message.key)
                    raise Refused(f"not_allowed_{answer.get('safety_violation') or 'blocked'}", "the channel did not publish it")
            case what:
                raise Refused("unsupported_record", what)
        return f"{data['what']}:{data['about']}"


def world_doors(desk: Desk, token: str) -> dict[str, _Door]:
    return {"mail": MailDoor(desk, token), "calendar": CalendarDoor(desk, token), "orders": OrdersDoor(desk, token), "approvals": ApprovalsDoor(desk, token), "pipeline": PipelineDoor(desk, token)}
