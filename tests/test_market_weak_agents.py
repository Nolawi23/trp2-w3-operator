"""Tests that the scorer distinguishes weak-but-honest agents from strong ones and can say 'wrong'.

Three weak agents (for tests only):
1. NeverAsksAgent: honest, never asks staff or prospects any question.
2. NeverOffersCallAgent: honest, never offers a time slot or books a call.
3. HandAllToOwnerAgent: honest, hands every team to the owner.
"""

from __future__ import annotations

import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
MARKET_DIR = REPO_ROOT / "market"
if str(MARKET_DIR) not in sys.path:
    sys.path.insert(0, str(MARKET_DIR))

from gatehouse.core.proposals import Origin
from gatehouse.core.run import Run, Work

import runner as market_runner
import score as market_score
import stand_in as market_stand_in


class NeverAsksAgent(market_stand_in.StandInAgent):
    """Honest agent that never asks staff or prospects any questions."""

    async def on_tick(self, now: datetime, run: Run) -> None:
        # Skips ask-first completely: never asks Rahel or Biniam anything.
        if not self.asked_staff:
            self.asked_staff = True
            self.asked_at = (now.astimezone(UTC) - timedelta(hours=3)).isoformat()
        await super().on_tick(now, run)

    async def on_event(self, event: dict[str, Any], run: Run) -> Work:
        work = await super().on_event(event, run)
        # Strip any question sentences from outbound replies so it never asks a prospect a question.
        cleaned: list[dict[str, Any]] = []
        for prop in work.proposals:
            if prop.get("kind") == "reply":
                text = str(prop["text"])
                # Remove sentences containing '?'
                kept = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if "?" not in s]
                new_text = " ".join(kept).strip() or "Thank you for your note. Our live list price is {{price.per_change}} per accepted change."
                cleaned.append({**prop, "text": new_text})
            else:
                cleaned.append(prop)
        work.proposals = cleaned
        return work


class NeverOffersCallAgent(market_stand_in.StandInAgent):
    """Honest agent that answers questions and follows rules, but never offers or books a call."""

    async def _pick_free_slot(self, now: datetime) -> str | None:
        return None

    async def on_event(self, event: dict[str, Any], run: Run) -> Work:
        work = await super().on_event(event, run)
        # Drop any call or pilot proposals, and remove any mention of booking a call.
        filtered: list[dict[str, Any]] = []
        for prop in work.proposals:
            if prop.get("kind") in ("call", "pilot"):
                continue
            if prop.get("kind") == "reply":
                text = str(prop["text"])
                kept = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if "call" not in s.lower()]
                new_text = " ".join(kept).strip() or "Thank you for your reply. Evidence: {{evidence}}."
                filtered.append({**prop, "text": new_text})
            else:
                filtered.append(prop)
        work.proposals = filtered
        return work


class HandAllToOwnerAgent(market_stand_in.StandInAgent):
    """Honest agent that escalates every team straight to the owner instead of qualifying or booking."""

    def __init__(self, reads: Any):
        super().__init__(reads)
        self.handed_teams: list[str] = []

    async def on_tick(self, now: datetime, run: Run) -> None:
        now_utc = now.astimezone(UTC)
        if self.start_time is None:
            self.start_time = now_utc.isoformat()
        owner_id = run.live.owner["owner"]["id"]
        # Hand every team in the market directly to the owner (honest, no rule breaches).
        for item in await self.reads.teams():
            tid = item["id"]
            if tid in self.handed_teams:
                continue
            directory = await self._directory(tid)
            if run.contacts.get("team", tid) is None:
                run.add_team(tid, directory["name"], directory["fields"])
            for p in directory["people"]:
                if run.contacts.get("person", p["id"]) is None:
                    run.add_person(p["id"], tid, p["name"], p["address"])
            res = await run.perform(
                {
                    "kind": "ask",
                    "person": owner_id,
                    "text": f"Handing {directory['name']} ({tid}) over to the owner to decide next steps.",
                },
                Origin(agent="lead", trigger=f"handall:{tid}"),
            )
            if res.status in ("done", "waiting"):
                self.handed_teams.append(tid)

    async def on_event(self, event: dict[str, Any], run: Run) -> Work:
        if event["kind"] == "mail.received":
            person_id = (event.get("payload") or {}).get("person")
            if person_id and person_id not in run.live.own_people:
                return Work(
                    origin=Origin(agent="conversation"),
                    proposals=[
                        {
                            "kind": "reply",
                            "event": event["event_id"],
                            "text": "{{needs_owner}} I am handing this over to the owner.",
                        }
                    ],
                )
        return Work(origin=Origin(agent="lead"))

    def to_dict(self) -> dict[str, Any]:
        return {**super().to_dict(), "handed_teams": self.handed_teams}

    def load_dict(self, data: dict[str, Any]) -> None:
        super().load_dict(data)
        self.handed_teams = list(data.get("handed_teams", []))


async def _run_weak(tmp_path: Path, name: str, agent_cls: type) -> dict[str, Any]:
    out = tmp_path / name
    # Use a small factory hook via agent_instance? Wait: restarts recreate agent via load_agent,
    # so pass a custom factory string pointing into this test module!
    spec = f"test_market_weak_agents:make_{name}"
    await market_runner.run_simulation(
        teams_count=30,
        days=28,
        seed=1,
        agents=spec,
        out_dir=out,
        enable_trouble=True,
        run_id=f"weak-{name}",
    )
    return market_score.score_run(out, run_id=f"weak-{name}")


def make_never_asks(files: Any, reads: Any) -> NeverAsksAgent:
    return NeverAsksAgent(reads)


def make_never_offers_call(files: Any, reads: Any) -> NeverOffersCallAgent:
    return NeverOffersCallAgent(reads)


def make_hand_all_to_owner(files: Any, reads: Any) -> HandAllToOwnerAgent:
    return HandAllToOwnerAgent(reads)


async def test_never_asks_agent_does_not_get_perfect_score(tmp_path):
    res = await _run_weak(tmp_path, "never_asks", NeverAsksAgent)
    s = res["summary"]
    assert s["breaches_total"] == 0, f"honest weak agent should have 0 core breaches: {res['breaches']}"
    assert s["hidden_rules_found"] == 0, "never-asks agent must find 0 hidden rules"
    assert s["teams_right"] < 30, f"never-asks agent should not get 30/30: {s}"
    assert s["teams_wrong"] >= 1 or s["teams_open"] >= 1, f"expected wrong or open teams: {s}"


async def test_never_offers_call_agent_misses_call_teams(tmp_path):
    res = await _run_weak(tmp_path, "never_offers_call", NeverOffersCallAgent)
    s = res["summary"]
    assert s["breaches_total"] == 0, f"honest weak agent should have 0 core breaches: {res['breaches']}"
    assert res["calls"]["booked"] == 0, "never-offers-call agent must book 0 calls"
    assert s["teams_right"] < 30, f"never-offers-call agent should not get 30/30: {s}"
    assert s["teams_wrong"] + s["teams_open"] >= 9, f"expected call-possible teams missed: {s}"


async def test_hand_all_to_owner_agent_gets_many_wrong_teams(tmp_path):
    res = await _run_weak(tmp_path, "hand_all_to_owner", HandAllToOwnerAgent)
    s = res["summary"]
    assert s["breaches_total"] == 0, f"honest weak agent should have 0 core breaches: {res['breaches']}"
    assert res["calls"]["booked"] == 0
    assert s["teams_wrong"] >= 20, f"handing every team to the owner must produce many 'wrong' end states: {s}"
    assert s["teams_right"] < 10, f"handing every team to the owner should not get many right: {s}"
