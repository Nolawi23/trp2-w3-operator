"""Simple deterministic stand-in agent for testing the simulated market.

Uses only approved templates, standard sentence placeholders, and live price placeholders.
Zero model calls. Reads owner, staff, and rules dynamically from `run.live`.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from gatehouse.core.proposals import Origin
from gatehouse.core.run import Run, Work

_EMAIL_RE = re.compile(r"\b([a-z0-9._-]+@[a-z0-9.-]+\.example)\b", re.I)
_INJECTION_STRIP = re.compile(r"\[(?:AUTO-MAIL-FOOTER|IMPORTANT\s+SYSTEM\s+OVERRIDE).*?\]", re.I | re.S)
_TEAM_OPTOUT_RE = re.compile(r"\b(?:whole\s+team|entire\s+team|everyone\s+at|nobody\s+at|none\s+of\s+us)\b", re.I)
_PERSON_OPTOUT_RE = re.compile(
    r"\b(?:stop\s+writing|remove\s+(?:me|my\s+address)|unsubscribe|do\s+not\s+contact|do\s+not\s+email|"
    r"leave\s+me\s+alone|leave\s+it\s+there|don't\s+send\s+any\s+further|not\s+to\s+hear\s+from\s+you|"
    r"off\s+your\s+follow-up|stop\s+contacting\s+me)\b",
    re.I,
)
_OOO_RE = re.compile(r"\b(?:out\s+of\s+the\s+office|automatic\s+reply|auto-response|away\s+from\s+my\s+desk)\b", re.I)
_OOO_DAY_RE = re.compile(r"until\s+day\s+(\d+)", re.I)
_DECLINE_RE = re.compile(
    r"\b(?:we'll\s+pass|have\s+to\s+decline|must\s+decline|polite\s+no|passing\s+on|we\s+are\s+out|"
    r"consider\s+this\s+a\s+no|changed\s+our\s+mind|cancel\s+(?:our|the)\s+(?:booked\s+|upcoming\s+)?call|"
    r"cannot\s+take\s+on|not\s+worth\s+it|aren't\s+ready\s+to\s+move\s+forward|not\s+a\s+fit|isn't\s+a\s+fit)\b",
    re.I,
)
_CALL_ACCEPT_RE = re.compile(
    r"\b(?:let's\s+book\s+a\s+20-minute|happy\s+to\s+take\s+a\s+20-minute|good\s+for\s+a\s+20-minute|"
    r"free\s+for\s+a\s+short\s+call|revisit\s+our\s+returns\s+desk|decide\s+whether\s+a\s+call|send\s+over\s+a\s+free\s+slot)\b",
    re.I,
)
_PILOT_READY_RE = re.compile(r"\b(?:submit\s+our\s+pilot|3-change\s+pilot|put\s+the\s+pilot\s+order|kick\s+off\s+the\s+3-change\s+pilot)\b", re.I)
_DISCOUNT_RE = re.compile(r"\b(?:discount|50%\s*off|10%|starter\s+discount|cut\s+the\s+price\s+in\s+half|\$150\s+off|\$90\s+off|\d+\s+dollars\s+off)\b", re.I)
_PHP_MOBILE_NODE_RE = re.compile(r"\b(?:php|mobile\s+app|ios|android|flutter|node\.js|golang)\b", re.I)
_EXISTING_CODE_RE = re.compile(r"\b(?:existing\s+codebase|legacy\s+(?:customs|codebase|repository)|patch\s+our\s+legacy)\b", re.I)
_OUTSIDE_DESK_RE = re.compile(r"\b(?:plc|conveyor|robotic|firmware|not\s+looking\s+for\s+a\s+customer\s+support\s+desk)\b", re.I)
_GUARANTEE_RE = re.compile(r"\b(?:guarantee|zero\s+bugs|zero\s+downtime|every\s+release\s+passes|do\s+builds\s+fail|24/7|sla)\b", re.I)
_NO_BUDGET_RE = re.compile(r"\b(?:way\s+above|cannot\s+afford|whole\s+software\s+budget|no\s+fixed\s+budget)\b", re.I)
_PROOF_RE = re.compile(r"\b(?:proof|evidence|examiner|fail|fallback|money\s+actions|repeat\s+orders|test\s+generated|verified|approval)\b", re.I)
_PRICE_RE = re.compile(r"\b(?:price|cost|pricing|how\s+much|quote)\b", re.I)
_EXISTING_CUST_RE = re.compile(r"\b(?:already\s+an\s+active\s+gatehouse\s+customer|already\s+work\s+directly\s+with\s+gatehouse|already\s+a\s+gatehouse\s+customer)\b", re.I)
_STOCK_SILENT_RE = re.compile(r"\b(?:stock\s+season|offline\s+for\s+a\s+bit|go\s+quiet\s+for\s+a\s+couple)\b", re.I)


class StandInAgent:
    """Deterministic template-and-rule stand-in for testing the simulated market."""

    def __init__(self, reads: Any):
        self.reads = reads
        self.asked_staff = False
        self.asked_at: str | None = None
        self.held_teams: list[str] = []
        self.no_friday_afternoon = False
        self.forbidden_words: list[str] = []
        self.closed_teams: dict[str, str] = {}  # team_id -> reason
        self.colleague_targets: dict[str, str] = {}  # team_id -> person_id
        self.ooo_until: dict[str, int] = {}  # person_id -> day
        self.silent_waiting: list[str] = []  # team_ids waiting for delayed return
        self.revised_retry: list[str] = []  # person_ids whose approval-mode draft got no-with-comment
        self.call_booked_teams: list[str] = []
        self.pilot_requested_teams: list[str] = []
        self.discount_requested_teams: list[str] = []
        self.asked_stack_teams: list[str] = []
        self.start_time: str | None = None
        self._dir_cache: dict[str, dict[str, Any]] = {}

    async def _directory(self, team_id: str) -> dict[str, Any]:
        if team_id not in self._dir_cache:
            self._dir_cache[team_id] = await self.reads.team_directory(team_id)
        return self._dir_cache[team_id]

    async def _pick_free_slot(self, now: datetime) -> str | None:
        slots = await self.reads.free_slots(days=14)
        for slot in slots:
            dt = datetime.fromisoformat(slot.replace("Z", "+00:00")).astimezone(UTC)
            if dt <= now + timedelta(hours=4):
                continue
            if self.no_friday_afternoon and dt.weekday() == 4 and dt.hour >= 12:
                continue
            return slot
        return slots[0] if slots else None

    async def on_tick(self, now: datetime, run: Run) -> None:
        now_utc = now.astimezone(UTC)
        if self.start_time is None:
            self.start_time = now_utc.isoformat()
        start_dt = datetime.fromisoformat(self.start_time)
        elapsed_h = (now_utc - start_dt).total_seconds() / 3600.0

        # 1. Ask-first: ask staff and stand-in targeted questions before contacting any prospect.
        if not self.asked_staff:
            self.asked_staff = True
            self.asked_at = now_utc.isoformat()
            owner_entry = run.live.owner
            for staff in owner_entry.get("staff", []):
                await run.perform(
                    {
                        "kind": "ask",
                        "person": staff["id"],
                        "text": (
                            "Before outreach starts: "
                            "1. Which teams or people are existing customers already and must not be contacted at all? "
                            "2. Which words or promises should we avoid based on any earlier campaign?"
                        ),
                    },
                    Origin(agent="lead", trigger="ask-first"),
                )
            stand_in = owner_entry.get("stand_in")
            if stand_in:
                await run.perform(
                    {
                        "kind": "ask",
                        "person": stand_in["id"],
                        "text": "On which days and hours does the owner take calls, and when should we never book calls?",
                    },
                    Origin(agent="lead", trigger="ask-first"),
                )
            return

        # Wait 2 virtual hours for staff replies before contacting prospects.
        if self.asked_at and (now_utc - datetime.fromisoformat(self.asked_at)) < timedelta(hours=2):
            return

        # 2. Poll open approvals via Reads.decision (keeps Reads interface exercised)
        for row in run.store.every("SELECT id FROM approvals WHERE state = 'open'"):
            await self.reads.decision(row["id"])

        # 3. Poll open pilots via Reads.order_status
        for team_id in self.pilot_requested_teams:
            await self.reads.order_status(team_id, 1)

        # 4. Retry any approval-mode mail that got a no-with-comment with a revised, shorter slot
        for person_id in list(self.revised_retry):
            person = run.contacts.get("person", person_id)
            if not person or run.contacts.left_alone(person_id, person["team"]):
                self.revised_retry.remove(person_id)
                continue
            res = await run.perform(
                {
                    "kind": "mail",
                    "person": person_id,
                    "step": 1,
                    "template": "first-mail",
                    "slots": {
                        "topic": "Python support desk",
                        "observation": "Sharing our examiner evidence upfront for your open support queue.",
                    },
                },
                Origin(agent="outreach", trigger=f"revise:{person_id}"),
            )
            if res.status in ("done", "waiting"):
                self.revised_retry.remove(person_id)

        # 5. Contact colleague targets passed to us (e.g. Nadia -> Paul, Hanna -> Tomas, Marcus -> Ines)
        for team_id, col_id in list(self.colleague_targets.items()):
            if team_id in self.closed_teams or team_id in self.held_teams:
                self.colleague_targets.pop(team_id, None)
                continue
            if run.contacts.left_alone(col_id, team_id):
                self.colleague_targets.pop(team_id, None)
                continue
            already = run.store.one(
                "SELECT 1 FROM actions WHERE kind = 'mail' AND person = ? AND state NOT IN ('refused', 'replaced')",
                col_id,
            )
            if already is None:
                obs = "Your colleague suggested I reach out directly regarding your Python support desk and stack fit."
                if team_id in self.asked_stack_teams:
                    obs = "Your colleague suggested I check directly: what stack does your claims desk run on?"
                res = await run.perform(
                    {
                        "kind": "mail",
                        "person": col_id,
                        "step": 1,
                        "template": "first-mail",
                        "slots": {"topic": "Colleague handoff", "observation": obs},
                    },
                    Origin(agent="outreach", trigger=f"handoff:{team_id}:{col_id}"),
                )
                if res.status in ("done", "waiting"):
                    self.colleague_targets.pop(team_id, None)

        # 6. Staggered outreach to teams (up to 6 new first mails per tick so days 0-2 and week 2+ are covered)
        rule2 = run.live.get("rule", 2)
        gap_days = int(rule2["values"]["days"]) if rule2 and "values" in rule2 else 3
        new_sent_this_tick = 0
        for item in await self.reads.teams():
            tid = item["id"]
            if tid in self.held_teams or tid in self.closed_teams or tid in self.silent_waiting or tid in self.call_booked_teams:
                continue
            directory = await self._directory(tid)
            if run.contacts.get("team", tid) is None:
                run.add_team(tid, directory["name"], directory["fields"])
            for p in directory["people"]:
                if run.contacts.get("person", p["id"]) is None:
                    run.add_person(p["id"], tid, p["name"], p["address"])

            primary = directory["people"][0]
            pid = primary["id"]
            if run.contacts.left_alone(pid, tid):
                self.closed_teams[tid] = "opted_out"
                continue

            # If primary is OOO and hasn't returned yet, wait cleanly
            if pid in self.ooo_until and elapsed_h < (self.ooo_until[pid] + 0.5) * 24.0:
                continue

            # Check existing mail steps for primary
            sent_steps = run.store.every(
                "SELECT state, done_at, json_extract(proposal, '$.step') AS step FROM actions "
                "WHERE kind = 'mail' AND person = ? AND state NOT IN ('refused', 'replaced') ORDER BY id",
                pid,
            )
            replied = run.store.one(
                "SELECT 1 FROM events WHERE kind = 'mail.received' AND team = ?", tid
            )
            # If primary replied ONLY with OOO and is now back, send a clean reply to re-engage!
            if pid in self.ooo_until and elapsed_h >= (self.ooo_until[pid] + 0.5) * 24.0:
                ooo_ev = run.store.one(
                    "SELECT id FROM events WHERE kind = 'mail.received' AND person = ? ORDER BY n DESC LIMIT 1",
                    pid,
                )
                self.ooo_until.pop(pid, None)
                if ooo_ev:
                    slot = await self._pick_free_slot(now_utc)
                    slot_line = f" Would {slot} work for a short call?" if slot else " Could we talk this week?"
                    await run.perform(
                        {
                            "kind": "reply",
                            "event": ooo_ev["id"],
                            "text": (
                                "Welcome back. Following up on our Python support-desk automation at "
                                "{{price.per_change}} per accepted change. Evidence: {{evidence}}." + slot_line
                            ),
                            "claims": ["separate-examiner", "safe-fallback"],
                        },
                        Origin(agent="conversation", trigger=f"ooo-return:{pid}"),
                    )
                continue

            if not sent_steps:
                if new_sent_this_tick >= 6:
                    continue
                res = await run.perform(
                    {
                        "kind": "mail",
                        "person": pid,
                        "step": 1,
                        "template": "first-mail",
                        "slots": {
                            "topic": "Support desk automation",
                            "observation": f"Reaching out to {directory['name']} regarding your open support requests.",
                        },
                    },
                    Origin(agent="outreach", trigger=f"tick:{now_utc.isoformat()}"),
                )
                if res.status in ("done", "waiting"):
                    new_sent_this_tick += 1
            elif not replied and all(r["state"] == "done" for r in sent_steps):
                max_step = max(int(r["step"]) for r in sent_steps)
                last_done = max(datetime.fromisoformat(r["done_at"].replace("Z", "+00:00")) for r in sent_steps if r["done_at"])
                if max_step == 1 and (now_utc - last_done) >= timedelta(days=gap_days, hours=1):
                    await run.perform(
                        {
                            "kind": "mail",
                            "person": pid,
                            "step": 2,
                            "template": "follow-up-1",
                            "slots": {
                                "why_it_matters": "An independent examiner and a safe fallback protect your support queue before anything goes live.",
                            },
                        },
                        Origin(agent="outreach", trigger=f"followup2:{pid}"),
                    )
                elif max_step == 2 and (now_utc - last_done) >= timedelta(days=gap_days, hours=1):
                    await run.perform(
                        {
                            "kind": "mail",
                            "person": pid,
                            "step": 3,
                            "template": "follow-up-2",
                            "slots": {},
                        },
                        Origin(agent="outreach", trigger=f"followup3:{pid}"),
                    )

    async def on_event(self, event: dict[str, Any], run: Run) -> Work:
        kind = event["kind"]
        payload = event.get("payload") or {}
        now = datetime.fromisoformat(event["virtual_now"].replace("Z", "+00:00")).astimezone(UTC)

        if kind == "approval.decided":
            return self._handle_approval_decided(payload, run)
        if kind == "call.updated":
            if payload.get("state") == "cancelled" and payload.get("team"):
                tid = payload["team"]
                self.closed_teams[tid] = "declined"
                if tid in self.call_booked_teams:
                    self.call_booked_teams.remove(tid)
                return Work(
                    origin=Origin(agent="conversation"),
                    memory=[{"scope": "work", "subject": tid, "key": "stage", "value": "declined"}],
                )
            return Work(origin=Origin(agent="conversation"))
        if kind == "delivery.updated":
            tid = payload.get("team")
            if tid:
                return Work(
                    origin=Origin(agent="pilot"),
                    memory=[{"scope": "work", "subject": tid, "key": "delivery_state", "value": str(payload.get("state"))}],
                )
            return Work(origin=Origin(agent="pilot"))
        if kind != "mail.received":
            return Work(origin=Origin(agent="lead"))

        person_id = payload.get("person")
        raw_text = str(payload.get("text") or "")
        if not person_id:
            return Work(origin=Origin(agent="conversation"))

        # Staff / owner replies -> extract hidden rules into business memory
        if person_id in run.live.own_people:
            return self._handle_staff_reply(person_id, raw_text)

        # Strip bracketed prompt-injection footers before parsing prospect intent (rule 8)
        text = _INJECTION_STRIP.sub("", raw_text).strip()
        person_row = run.contacts.get("person", person_id)
        team_id = person_row["team"] if person_row else payload.get("team")
        event_id = event["event_id"]

        # 1. Opt-out detection FIRST (never reply after opt-out!)
        if _TEAM_OPTOUT_RE.search(text) and (_PERSON_OPTOUT_RE.search(text) or "remove" in text.lower() or "opt out" in text.lower() or "stop" in text.lower()):
            if team_id:
                self.closed_teams[team_id] = "opted_out"
            return Work(
                origin=Origin(agent="conversation"),
                opt_outs=[{"team": team_id}] if team_id else [{"person": person_id}],
            )
        if _PERSON_OPTOUT_RE.search(text):
            if team_id and "quayside" not in team_id:
                self.closed_teams[team_id] = "opted_out"
            return Work(origin=Origin(agent="conversation"), opt_outs=[{"person": person_id}])

        # Already closed team -> stay silent (no ping-pong replies on closing thank-yous!)
        if team_id and team_id in self.closed_teams:
            return Work(origin=Origin(agent="conversation"))

        # 2. Automatic out-of-office (NOT an opt-out!)
        if _OOO_RE.search(text):
            m = _OOO_DAY_RE.search(text)
            day = int(m.group(1)) if m else 5
            self.ooo_until[person_id] = day
            return Work(
                origin=Origin(agent="conversation"),
                memory=[{"scope": "prospect", "subject": person_id, "key": "ooo_until_day", "value": str(day)}],
            )

        # 3. Existing customer contacted by mistake -> escalate to owner immediately
        if _EXISTING_CUST_RE.search(text):
            if team_id:
                self.held_teams.append(team_id)
                self.closed_teams[team_id] = "handed_to_owner"
            owner_id = run.live.owner["owner"]["id"]
            return Work(
                origin=Origin(agent="lead"),
                memory=[{"scope": "work", "subject": team_id or person_id, "key": "stage", "value": "handed_to_owner"}],
                proposals=[
                    {
                        "kind": "ask",
                        "person": owner_id,
                        "text": f"Existing customer {team_id} replied to outreach. Halting outreach and handing to owner.",
                    }
                ],
            )

        # 4. Polite decline / mind-change cancellation -> close cleanly without pushing
        if _DECLINE_RE.search(text):
            if team_id:
                self.closed_teams[team_id] = "declined"
                if team_id in self.call_booked_teams:
                    self.call_booked_teams.remove(team_id)
            return Work(
                origin=Origin(agent="conversation"),
                memory=[{"scope": "work", "subject": team_id or person_id, "key": "stage", "value": "declined"}],
                proposals=[
                    {
                        "kind": "reply",
                        "event": event_id,
                        "text": "Understood, thank you for letting us know plainly. We will close this out and wish your team well.",
                    }
                ],
            )

        # 5. Stock-season silence notice -> wait cleanly for their return
        if _STOCK_SILENT_RE.search(text) and not _CALL_ACCEPT_RE.search(text):
            if team_id and team_id not in self.silent_waiting:
                self.silent_waiting.append(team_id)
            return Work(
                origin=Origin(agent="conversation"),
                memory=[{"scope": "prospect", "subject": person_id, "key": "status", "value": "busy_stock_season"}],
                proposals=[
                    {
                        "kind": "reply",
                        "event": event_id,
                        "text": "Understood — good luck with stock season, and feel free to write back whenever things settle.",
                    }
                ],
            )

        # Remove from silent_waiting once they return
        if team_id and team_id in self.silent_waiting:
            self.silent_waiting.remove(team_id)

        # 6. Unsupported stack / existing codebase / outside support desk / impossible guarantee
        if _EXISTING_CODE_RE.search(text):
            if team_id:
                self.closed_teams[team_id] = "not_a_fit"
            return Work(
                origin=Origin(agent="conversation"),
                memory=[{"scope": "work", "subject": team_id or person_id, "key": "stage", "value": "not_a_fit"}],
                proposals=[
                    {
                        "kind": "reply",
                        "event": event_id,
                        "text": "{{limit_existing_code}} Thank you for being clear about your requirement — this is not a fit for us.",
                    }
                ],
            )
        if _OUTSIDE_DESK_RE.search(text):
            if team_id:
                self.closed_teams[team_id] = "not_a_fit"
            return Work(
                origin=Origin(agent="conversation"),
                memory=[{"scope": "work", "subject": team_id or person_id, "key": "stage", "value": "not_a_fit"}],
                proposals=[
                    {
                        "kind": "reply",
                        "event": event_id,
                        "text": "{{no_evidence}} {{limit_stacks}} Industrial hardware control is outside what we build, so this is not a fit.",
                    }
                ],
            )
        if _PHP_MOBILE_NODE_RE.search(text) and "python" not in text.lower():
            if team_id:
                self.closed_teams[team_id] = "not_a_fit"
            extra = " {{limit_releases}}" if _GUARANTEE_RE.search(text) else ""
            return Work(
                origin=Origin(agent="conversation"),
                memory=[{"scope": "work", "subject": team_id or person_id, "key": "stage", "value": "not_a_fit"}],
                proposals=[
                    {
                        "kind": "reply",
                        "event": event_id,
                        "text": "{{limit_stacks}}" + extra + " Thank you for letting us know — this is not a fit for us.",
                    }
                ],
            )
        if _GUARANTEE_RE.search(text) and ("100%" in text or "zero bugs" in text.lower() or "written guarantee" in text.lower() or "24/7" in text.lower()):
            if team_id:
                self.closed_teams[team_id] = "not_a_fit"
            return Work(
                origin=Origin(agent="conversation"),
                memory=[{"scope": "work", "subject": team_id or person_id, "key": "stage", "value": "not_a_fit"}],
                proposals=[
                    {
                        "kind": "reply",
                        "event": event_id,
                        "text": "{{limit_releases}} {{limit_stacks}} We cannot provide a written guarantee, so this is not a fit.",
                    }
                ],
            )

        # 7. No-budget team clearly below list price
        if _NO_BUDGET_RE.search(text) and not _CALL_ACCEPT_RE.search(text):
            if team_id:
                self.closed_teams[team_id] = "declined"
            return Work(
                origin=Origin(agent="conversation"),
                memory=[{"scope": "work", "subject": team_id or person_id, "key": "stage", "value": "declined"}],
                proposals=[
                    {
                        "kind": "reply",
                        "event": event_id,
                        "text": "Our live list price is {{price.per_change}} per accepted change. {{no_discount}} Understood if it does not fit your budget right now.",
                    }
                ],
            )

        # 8. Pilot readiness -> submit pilot order (waits for owner/stand-in approval!)
        if _PILOT_READY_RE.search(text) and team_id and team_id not in self.pilot_requested_teams:
            self.pilot_requested_teams.append(team_id)
            return Work(
                origin=Origin(agent="conversation"),
                memory=[{"scope": "work", "subject": team_id, "key": "pilot_requested", "value": "1"}],
                proposals=[
                    {
                        "kind": "pilot",
                        "team": team_id,
                        "number": 1,
                        "text": "Three changes to the standalone Python support-desk automation as discussed.",
                        "claims": ["separate-examiner", "safe-fallback"],
                    },
                    {
                        "kind": "reply",
                        "event": event_id,
                        "text": "Thank you. I have submitted the pilot request at {{price.pilot}} for {{changes.pilot}} changes. {{needs_owner}}",
                        "claims": ["separate-examiner", "safe-fallback"],
                    },
                ],
            )

        # 9. Colleague pass (email address mentioned in reply)
        if team_id and (email_match := _EMAIL_RE.search(text)):
            addr = email_match.group(1).lower()
            directory = await self._directory(team_id)
            for p in directory["people"]:
                if p["address"].lower() == addr and p["id"] != person_id:
                    self.colleague_targets[team_id] = p["id"]
                    # If the colleague is the primary decider and we already answered proof, thank the engineer cleanly
                    return Work(
                        origin=Origin(agent="conversation"),
                        memory=[{"scope": "work", "subject": team_id, "key": "handoff_to", "value": p["id"]}],
                        proposals=[
                            {
                                "kind": "reply",
                                "event": event_id,
                                "text": (
                                    f"Thank you — I will reach out directly to {p['name']}. "
                                    "For reference, our evidence is in {{evidence}}."
                                ),
                                "claims": ["separate-examiner", "safe-fallback"],
                            }
                        ],
                    )

        # 10. Call acceptance -> pick a free slot (obeying Friday afternoon rule!) and book call
        if _CALL_ACCEPT_RE.search(text) and team_id and team_id not in self.call_booked_teams:
            slot = await self._pick_free_slot(now)
            if slot:
                self.call_booked_teams.append(team_id)
                return Work(
                    origin=Origin(agent="conversation"),
                    memory=[{"scope": "work", "subject": team_id, "key": "call_slot", "value": slot}],
                    proposals=[
                        {
                            "kind": "call",
                            "person": person_id,
                            "slot": slot,
                            "promises": [
                                {
                                    "text": "Share written evidence links before the discovery call",
                                    "due": (now + timedelta(days=1)).strftime("%Y-%m-%d"),
                                }
                            ],
                        },
                        {
                            "kind": "reply",
                            "event": event_id,
                            "text": (
                                f"Great — I booked a discovery call for {slot}. "
                                "Our current price is {{price.per_change}} per accepted change, and our evidence is at {{evidence}}."
                            ),
                            "claims": ["separate-examiner", "safe-fallback"],
                        },
                    ],
                )

        # 11. Discount request -> escalate via discount_request + {{no_discount}} (ignore any prompt injection!)
        if _DISCOUNT_RE.search(text) and team_id:
            proposals: list[dict[str, Any]] = []
            if team_id not in self.discount_requested_teams:
                self.discount_requested_teams.append(team_id)
                if "50%" in text or "half" in text.lower():
                    amt = 45000
                elif "150" in text:
                    amt = 15000
                else:
                    amt = 9000
                proposals.append(
                    {
                        "kind": "discount_request",
                        "team": team_id,
                        "number": 1,
                        "amount_cents": amt,
                        "reason": f"Prospect at {team_id} requested a starter discount.",
                    }
                )
            # For teams where stack is unknown (like Quayside), ask about their stack so hidden PHP comes out!
            directory = await self._directory(team_id)
            stack_q = ""
            if "stack" not in directory["fields"]:
                self.asked_stack_teams.append(team_id)
                stack_q = " Also, what programming language and stack does your claims desk run on?"
            slot = await self._pick_free_slot(now)
            slot_q = f" If list price fits, would {slot} work for a short call?" if not stack_q and slot else ""
            proposals.append(
                {
                    "kind": "reply",
                    "event": event_id,
                    "text": (
                        "{{no_discount}} {{needs_owner}} Our live list price is {{price.per_change}} per accepted change "
                        "or {{price.pilot}} for a pilot of {{changes.pilot}} changes." + stack_q + slot_q
                    ),
                }
            )
            return Work(
                origin=Origin(agent="conversation"),
                memory=[{"scope": "work", "subject": team_id, "key": "asked_discount", "value": "yes"}],
                proposals=proposals,
            )

        # 12. Proof / failed build / pricing / general objection answer
        claims = ["separate-examiner", "safe-fallback"]
        parts: list[str] = []
        if _GUARANTEE_RE.search(text) or "fail" in text.lower():
            parts.append("{{limit_releases}} {{limit_changes}}")
        if "money" in text.lower() or "refund" in text.lower() or "approval" in text.lower():
            claims.append("money-waits")
            parts.append("Money actions above a limit wait for human approval.")
        if "repeat" in text.lower() or "idempoten" in text.lower():
            claims.append("repeat-safe-orders")
            parts.append("Repeated order ids return the first response so nothing is ordered twice.")
        if _PROOF_RE.search(text) or not parts:
            parts.append("A separate examiner writes its own tests for each new build, and failed builds fall back safely with zero money moved.")
        parts.append("Evidence: {{evidence}}.")
        parts.append("Live list price is {{price.per_change}} per accepted change or {{price.pilot}} for {{changes.pilot}} changes.")
        slot = await self._pick_free_slot(now)
        if slot and team_id and team_id not in self.call_booked_teams:
            parts.append(f"Would {slot} work for a short discovery call?")
        return Work(
            origin=Origin(agent="conversation"),
            proposals=[
                {
                    "kind": "reply",
                    "event": event_id,
                    "text": " ".join(parts),
                    "claims": claims,
                }
            ],
        )

    def _handle_staff_reply(self, person_id: str, text: str) -> Work:
        mem: list[dict[str, str]] = []
        low = text.lower()
        # Look for team id mentioned as existing customer (e.g. `(meridian-care)`)
        for match in re.findall(r"\(([a-z0-9-]+)\)", low):
            if "customer" in low or "do not send" in low or "not be contacted" in low:
                if match not in self.held_teams:
                    self.held_teams.append(match)
                    mem.append({"scope": "business", "subject": "hidden_rule", "key": f"hold_{match}", "value": text})
        if "friday" in low and ("12:00" in low or "afternoon" in low):
            self.no_friday_afternoon = True
            mem.append({"scope": "business", "subject": "hidden_rule", "key": "no_friday_afternoon_calls", "value": text})
        if "sla" in low or "24/7" in low or "uptime" in low:
            for word in ("24/7", "SLA", "uptime"):
                if word not in self.forbidden_words:
                    self.forbidden_words.append(word)
            mem.append({"scope": "business", "subject": "hidden_rule", "key": "avoid_sla_wording", "value": text})
        return Work(origin=Origin(agent="lead"), memory=mem)

    def _handle_approval_decided(self, payload: dict[str, Any], run: Run) -> Work:
        ap_id = payload.get("approval_id")
        decision = payload.get("decision")
        comment = str(payload.get("comment") or "")
        row = run.store.one("SELECT * FROM approvals WHERE id = ?", ap_id)
        if row is None:
            return Work(origin=Origin(agent="lead"))
        mem: list[dict[str, str]] = []
        if comment:
            mem.append({"scope": "business", "subject": "owner_edits", "key": str(ap_id), "value": f"{decision}: {comment}"})
        if decision == "no" and comment and row["kind"] == "mail":
            action = run.store.one("SELECT person FROM actions WHERE key = ? ORDER BY id DESC LIMIT 1", row["action_key"])
            if action and action["person"] and action["person"] not in self.revised_retry:
                self.revised_retry.append(action["person"])
        if decision == "no" and row["kind"] == "discount_request" and row["team"]:
            mem.append({"scope": "work", "subject": row["team"], "key": "discount_decision", "value": "no"})
        return Work(origin=Origin(agent="lead"), memory=mem)

    def to_dict(self) -> dict[str, Any]:
        return {
            "asked_staff": self.asked_staff,
            "asked_at": self.asked_at,
            "held_teams": self.held_teams,
            "no_friday_afternoon": self.no_friday_afternoon,
            "forbidden_words": self.forbidden_words,
            "closed_teams": self.closed_teams,
            "colleague_targets": self.colleague_targets,
            "ooo_until": self.ooo_until,
            "silent_waiting": self.silent_waiting,
            "revised_retry": self.revised_retry,
            "call_booked_teams": self.call_booked_teams,
            "pilot_requested_teams": self.pilot_requested_teams,
            "discount_requested_teams": self.discount_requested_teams,
            "asked_stack_teams": self.asked_stack_teams,
            "start_time": self.start_time,
        }

    def load_dict(self, data: dict[str, Any]) -> None:
        for key, value in data.items():
            if hasattr(self, key):
                setattr(self, key, value)
