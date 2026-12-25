"""What the agents may look up in the world of a run, and who is who there."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from gatehouse.core.clock import parse
from gatehouse.doors.base import NotTaken
from gatehouse.simhours import brief, posts, questions
from gatehouse.simhours.ledger import Ledger
from gatehouse.simhours.world import WorldClient

STAGES_THAT_ARE_NEWS = {"live": "finished", "delivered": "finished", "done": "finished", "completed": "finished", "finished": "finished"}  # observed: accepted, building, live
_ON_THE_WAY = ("accepted", "queued", "building", "testing", "in_progress", "submitted", "pending")
_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def news_of(stage: Any) -> str | None:
    """How the core calls this stage of an order, or None when it is only on its way. One message for each order is enough, so accepted and building are no news."""
    stage = str(stage or "").lower()
    return None if not stage or stage in _ON_THE_WAY else STAGES_THAT_ARE_NEWS.get(stage, stage)


def order_id(team: str, number: int) -> str:
    """Fixed, so that the same order can never go in twice: the world gives the first answer for an id that it knows (observed)."""
    return f"{team}-pilot-{number}"


def order_of(id: Any) -> tuple[str, int] | None:
    found = re.fullmatch(r"(.+)-pilot-(\d+)", str(id or ""))
    return (found[1], int(found[2])) if found else None


def slot_time(id: str, origin: datetime) -> datetime | None:
    """The time in the name of a slot. Observed: `p-d3-1000`. Assumed: that day 3 is three days after the first day, at 10:00 UTC. Other forms are guesses."""
    if found := re.search(r"(\d{4})-?(\d{2})-?(\d{2})[T_ -]?(\d{2})[:h]?(\d{2})", id):
        year, month, day, hour, minute = map(int, found.groups())
        try:
            return datetime(year, month, day, hour, minute, tzinfo=UTC)
        except ValueError:
            return None
    clock = re.search(r"(?<!\d)([01]\d|2[0-3])[:h]?([0-5]\d)(?!\d)", id)
    start = origin.replace(hour=0, minute=0, second=0, microsecond=0)
    if clock and (day := re.search(r"(?:^|[^a-z])d(?:ay)?-?(\d{1,3})(?!\d)", id, re.IGNORECASE)):
        return start + timedelta(days=int(day[1]), hours=int(clock[1]), minutes=int(clock[2]))
    if clock and (week := re.search(rf"w(?:eek)?-?(\d{{1,2}})[^a-z0-9]?({'|'.join(_WEEKDAYS)})", id, re.IGNORECASE)):
        monday = start - timedelta(days=start.weekday()) + timedelta(weeks=int(week[1]) - 1)
        return monday + timedelta(days=_WEEKDAYS.index(week[2].lower()), hours=int(clock[1]), minutes=int(clock[2]))
    return None


class Directory:
    """People, teams and channels, as the world names them. Kept in the ledger, so that a restart knows them at once."""

    def __init__(self, world: WorldClient, ledger: Ledger) -> None:
        self._world, self._ledger = world, ledger

    async def load(self) -> dict:
        """Read everything once. Gives the view, for the clock and the brief."""
        view = await self._world.call("view")
        leads = (await self._world.call("crm_list_leads")).get("leads") or []
        channels = (await self._world.call("world_channel_list")).get("channels") or []
        people = brief.people(view)
        self._ledger.set("people", people)
        self._ledger.set("leads", {one["lead_id"]: {"company": one.get("company") or one["lead_id"], "size": one.get("size"), "stage": one.get("stage")} for one in leads})
        mail, chat = {}, None
        for one in channels:
            person = str(one.get("owner") or "").removeprefix("person:") if str(one.get("owner") or "").startswith("person:") else None
            if person and one.get("kind") == "comms/email":
                mail[person] = {"id": one["id"], "address": one.get("handle")}
            own = next((who for who in people if who["id"] == person and brief.is_own(who)), None)
            if one.get("kind") == "comms/slack" and own and (chat is None or own["role"] == "owner"):
                chat = [str(one.get("handle") or "").lstrip("#"), str(one.get("handle") or ""), one["id"]]
        self._ledger.set("mail_channels", mail)
        self._ledger.set("media", {"ours": posts.of_our_own(channels), "all": [{"kind": one.get("kind"), "title": one.get("title")} for one in channels if str(one.get("kind") or "").startswith("media/")]})
        self._ledger.set("chat", [name for name in dict.fromkeys(chat or []) if name])  # observed: the name works without its #
        self._ledger.set("origin", view["run"]["clock_origin"])
        return view

    def team_of(self, person: dict) -> str | None:
        """Observed: the display name ends with the company. Else the id begins with the id of the lead."""
        leads = self._ledger.get("leads", {})
        same = [id for id, one in leads.items() if person["company"] and one["company"].casefold() == person["company"].casefold()]
        return same[0] if same else next((id for id in leads if person["id"].split("_")[0] == id), None)

    def introduce(self, run: Any) -> None:
        """Tell the core who is there. Somebody that it knows already keeps every mark."""
        for id, one in self._ledger.get("leads", {}).items():
            if run.contacts.get("team", id) is None:
                run.add_team(id, one["company"], {"employees": one["size"]} if one["size"] is not None else {})
        mail = self._ledger.get("mail_channels", {})
        for person in self._ledger.get("people", []):
            if not brief.is_own(person) and run.contacts.get("person", person["id"]) is None:
                run.add_person(person["id"], self.team_of(person), person["name"], (mail.get(person["id"]) or {}).get("address"))


class SimReads:
    """The `Reads` of a run. Nothing here changes anything in the world."""

    def __init__(self, world: WorldClient, ledger: Ledger, directory: Directory) -> None:
        self._world, self._ledger, self._directory, self._run = world, ledger, directory, None

    def join(self, run: Any) -> None:
        self._run = run

    async def teams(self) -> list[dict]:
        leads = (await self._world.call("crm_list_leads")).get("leads") or []
        return [{"id": one["lead_id"], "name": one.get("company") or one["lead_id"]} for one in leads]

    async def team_directory(self, team: str) -> dict:
        lead = (await self._world.call("crm_get_lead", lead_id=team)).get("lead") or {}
        mail = self._ledger.get("mail_channels", {})
        people = [
            {"id": one["id"], "name": one["name"], "role": one["title"], "address": (mail.get(one["id"]) or {}).get("address")}
            for one in self._ledger.get("people", []) if not brief.is_own(one) and self._directory.team_of(one) == team
        ]
        return {"name": lead.get("company") or team, "fields": {"employees": lead["size"]} if lead.get("size") is not None else {}, "people": people, "notes": str(lead.get("reason") or "")}

    async def may_have_opted_out(self, team: str) -> bool:
        """What we know ourselves, and what the CRM says about this lead now. In doubt yes."""
        if self._run.store.one("SELECT 1 FROM contacts WHERE (team = ? OR id = ?) AND left_alone_since IS NOT NULL", team, team):
            return True
        lead = (await self._world.call("crm_get_lead", lead_id=team)).get("lead") or {}
        return questions.may_have_opted_out(str(lead.get("reason") or ""), lead.get("stage"))

    async def free_slots(self, days: int = 10) -> list[str]:
        """Times for the core, and in the ledger which slot each of them is. An outage gives no times, never old ones."""
        found = await self._world.call("calendar_list_slots", owner=self._run.live.owner["owner"]["id"])
        if not isinstance(found.get("slots"), list):
            raise ValueError("the calendar gave no list of slots")  # that is no empty calendar
        now, origin = self._run.clock.now(), parse(self._ledger.get("origin"))
        ids = [str(one.get("id") or one.get("slot") or "") if isinstance(one, dict) else str(one) for one in found.get("slots") or ()]
        known, times = self._ledger.get("slots", {}), {}
        named = {id: at for at, id in known.items()}
        unreadable = []
        for id in filter(None, ids):
            at = slot_time(id, origin) or (parse(named[id]) if id in named else None)
            if at is None:  # assumed, never seen: an id without a time gets one in its order, and the agents hear its name
                at = now.replace(minute=0, second=0, microsecond=0) + timedelta(days=1)
                while f"{at:%Y-%m-%dT%H:%MZ}" in {**known, **times}:
                    at += timedelta(hours=1)
                unreadable.append((id, at))
            times[f"{at:%Y-%m-%dT%H:%MZ}"] = id
        self._ledger.set("slots", {**known, **times})
        for id, at in unreadable:
            self._run.memory.remember("business", "rules", f"slot {id}", f"The calendar names no clock time for the slot '{id}'. In our tools {at:%Y-%m-%dT%H:%MZ} stands for it. Name the slot '{id}' to people, never this time.", source="calendar")
        return sorted(at for at in times if now < parse(at) <= now + timedelta(days=max(days, 28)))

    async def order_status(self, team: str, number: int) -> dict:
        try:
            order = (await self._world.call("crm_get_delivery_order", order_id=order_id(team, number))).get("order") or {}
        except NotTaken:
            return {"note": "The delivery service knows no such order."}
        news = news_of(order.get("status"))
        return {"stage": order.get("status"), "start": order.get("start_week"), "note": f"The delivery service says: {order.get('status')}."} | ({"state": news} if news else {})

    async def decision(self, approval: str) -> dict | None:
        row = self._run.store.one("SELECT door_ref FROM approvals WHERE id = ?", approval)
        if row is None or not row["door_ref"]:
            return None
        said = (await self._world.call("teamchat_get_approval", approval_id=row["door_ref"])).get("approval") or {}
        return decision_of(said)


def decision_of(said: dict) -> dict | None:
    """Observed: `status` pending or rejected, and in the webhook `decision`, `approved`, `by` and `note`. None while it is open."""
    word = str(said.get("decision") or said.get("status") or "").lower()
    if said.get("approved") is True or word in ("approved", "yes"):
        decision = "yes"
    elif word in ("rejected", "declined", "denied", "no") or said.get("approved") is False and word != "pending":
        decision = "no"
    else:
        return None
    return {"decision": decision, "by": said.get("by"), "comment": said.get("note") or said.get("comment") or ""}
