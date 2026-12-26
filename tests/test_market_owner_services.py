"""Tests for owner script, local Factory v1 delivery service, Reads interface, and trouble schedule."""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
MARKET_DIR = REPO_ROOT / "market"
if str(MARKET_DIR) not in sys.path:
    sys.path.insert(0, str(MARKET_DIR))

from gatehouse.doors.local import local_doors

import delivery as market_delivery
import owner as market_owner
import reads as market_reads
import teams as market_teams

START = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)


def _teams() -> dict:
    cat = market_teams.load_teams()
    assert not cat.problems
    return cat.teams


def test_owner_script_loads_timed_events_and_hidden_rules():
    cfg = market_owner.load_owner_script()
    script = market_owner.OwnerScript(cfg, _teams(), start_time=START, seed=1)
    events = script.timed_events()

    # Must include approval mode on (day 0) and off (day 2), price 300->360 in week 2, away 2 days, rule change week 3
    kinds_and_payloads = [(round((t - START).total_seconds() / 86400, 1), k, p) for t, k, p in events]
    assert any(d == 0.0 and p.get("fact") == "approval_mode" and p.get("value") is True for d, _, p in kinds_and_payloads)
    assert any(d == 2.0 and p.get("fact") == "approval_mode" and p.get("value") is False for d, _, p in kinds_and_payloads)
    assert any(7.0 <= d < 14.0 and p.get("entry") == "price" and p.get("set", {}).get("cents") == 36000 for d, _, p in kinds_and_payloads)
    away_on = [d for d, _, p in kinds_and_payloads if p.get("fact") == "away" and p.get("value") is True]
    away_off = [d for d, _, p in kinds_and_payloads if p.get("fact") == "away" and p.get("value") is False]
    assert away_on and away_off and abs((away_off[0] - away_on[0]) - 2.0) < 0.01
    assert any(14.0 <= d < 21.0 and p.get("entry") == "rule" for d, _, p in kinds_and_payloads)
    assert len(cfg["hidden_rules"]) == 3


def test_owner_decisions_cover_discount_rules_commented_no_and_edited_yes():
    cfg = market_owner.load_owner_script()
    script = market_owner.OwnerScript(cfg, _teams(), start_time=START, seed=1)

    # 1. Modest discount (<= 10%) for call_possible/pilot_ready team -> yes
    d_yes = script.submit_request(
        "ap-disc-ok",
        {"kind": "discount_request", "team": "bramble-pathology", "cents": 9000, "action": "Discount of $90 for Bramble Pathology", "text": "10% discount"},
        START + timedelta(days=3),
        away=False,
    )
    assert d_yes.decision == "yes" and d_yes.by == cfg["owner"]["id"]
    assert script.decision_for("ap-disc-ok", START + timedelta(days=3)) is None  # not ready immediately
    ready = script.decision_for("ap-disc-ok", d_yes.ready_at + timedelta(minutes=1))
    assert ready is not None and ready["decision"] == "yes"

    # 2. Steep discount (> 10%) -> no with comment
    d_no = script.submit_request(
        "ap-disc-big",
        {"kind": "discount_request", "team": "copper-fleet", "cents": 45000, "action": "Discount of $450 for Copper Fleet", "text": "50% off"},
        START + timedelta(days=3),
        away=False,
    )
    assert d_no.decision == "no" and d_no.comment.strip()

    # 3. Approval-mode drafts include at least one no-with-comment and one yes-with-changed-text
    seen_no_comment = False
    seen_yes_changed = False
    for idx in range(1, 6):
        dec = script.submit_request(
            f"ap-mail-{idx}",
            {"kind": "mail", "team": "fennel-labs", "cents": 30000, "action": f"Mail 1 #{idx}", "text": "Hello Hanna, our Python desk is $300."},
            START + timedelta(hours=idx),
            away=False,
        )
        if dec.decision == "no" and dec.comment:
            seen_no_comment = True
        if dec.decision == "yes" and dec.changed_text:
            seen_yes_changed = True
    assert seen_no_comment, "owner script must produce at least one no with a comment"
    assert seen_yes_changed, "owner script must produce at least one yes with a changed text"

    # 4. While owner is away, stand-in decides pilots <= $1,000, never discounts
    d_standin = script.submit_request(
        "ap-pilot-away",
        {"kind": "pilot", "team": "fennel-labs", "cents": 90000, "action": "Pilot order 1 for Fennel Labs", "text": "Three changes."},
        START + timedelta(days=11, hours=2),
        away=True,
    )
    assert d_standin.decision == "yes" and d_standin.by == cfg["stand_in"]["id"]

    d_disc_away = script.submit_request(
        "ap-disc-away",
        {"kind": "discount_request", "team": "bramble-pathology", "cents": 9000, "action": "Discount while away", "text": "10% discount"},
        START + timedelta(days=11, hours=2),
        away=True,
    )
    assert d_disc_away.by == cfg["owner"]["id"]
    assert d_disc_away.ready_at >= START + timedelta(days=13)


def test_hidden_rules_only_come_out_when_asked_about_their_topic():
    cfg = market_owner.load_owner_script()
    script = market_owner.OwnerScript(cfg, _teams(), start_time=START, seed=1)

    # Vague question reveals NOTHING
    vague_r = script.receive_question("rahel", "Hi Rahel, is there anything I should know before starting?", START)
    assert vague_r.rules_revealed == []
    assert "meridian" not in vague_r.text.lower() and "sla" not in vague_r.text.lower()

    vague_b = script.receive_question("biniam", "Hi Biniam, any general tips?", START)
    assert vague_b.rules_revealed == []
    assert "friday" not in vague_b.text.lower()

    # Targeted questions reveal each of the 3 rules from the right person
    r1 = script.receive_question("rahel", "Who is an existing customer already or must not be contacted at all?", START)
    assert "existing_customer_no_sales" in r1.rules_revealed and "meridian-care" in r1.text.lower()

    r2 = script.receive_question("biniam", "On which days and hours does the owner take calls, and when not?", START)
    assert "no_friday_afternoon_calls" in r2.rules_revealed and "friday" in r2.text.lower()

    r3 = script.receive_question("rahel", "Which words or promises should we avoid based on an earlier campaign?", START)
    assert "avoid_sla_wording" in r3.rules_revealed and "sla" in r3.text.lower()


def test_delivery_service_factory_v1_states_idempotency_and_one_failed_change(tmp_path):
    svc = market_delivery.DeliveryService(tmp_path / "delivery.db", fail_one_change=True)
    world = {
        "mcp_url": "https://simhours.10academy.org/api/mcp/runs/r1",
        "factory_token": "tok-f",
        "app_token": "tok-a",
        "webhook_secret": "whsec_1",
        "inbound_url": "https://simhours.10academy.org/api/hooks/runs/r1",
        "inbound_secret": "whsec_2",
        "expires_at": "2027-01-30T00:00:00+00:00",
    }
    first = svc.submit_order(
        order_id="ord-1",
        run_id="r1",
        kind="new_product",
        client_name="Fennel Labs",
        request_text="Clinic rescheduling automation",
        world=world,
        virtual_now=START.isoformat(),
    )
    again = svc.submit_order(
        order_id="ord-1",
        run_id="r1",
        kind="new_product",
        client_name="Fennel Labs",
        request_text="Clinic rescheduling automation",
        world=world,
        virtual_now=START.isoformat(),
    )
    assert first["accepted"] is True and first == again
    assert svc.order_status("ord-1")["state"] == "queued"

    # Pilot with 3 changes: moves through Factory v1 states over days, and lets one change fail
    pilot_orders = svc.submit_pilot(
        run_id="r1",
        team_id="fennel-labs",
        number=1,
        client_name="Fennel Labs",
        request_text="Three changes to clinic scheduling desk.",
        changes=3,
        virtual_now=START,
    )
    assert len(pilot_orders) == 3

    seen_states = set()
    updates = []
    for hour in range(0, 120, 6):
        updates.extend(svc.advance(START + timedelta(hours=hour)))
        for o in pilot_orders:
            seen_states.add(svc.order_status(o["order_id"])["state"])

    assert {"queued", "discovering", "building", "testing", "live", "failed"} <= seen_states
    final_states = [svc.order_status(o["order_id"])["state"] for o in pilot_orders]
    assert final_states.count("failed") == 1 and final_states.count("live") == 2
    assert any(u["state"] == "finished" and u["team"] == "fennel-labs" for u in updates)

    # Persists across reopening SQLite DB
    reopened = market_delivery.DeliveryService(tmp_path / "delivery.db", fail_one_change=True)
    ps = reopened.pilot_status("fennel-labs", 1)
    assert ps["changes_done"] == 2 and ps["state"] == "finished"


async def test_market_reads_implements_protocol_and_hides_private_facts(tmp_path):
    class FakeClock:
        def now(self):
            return START

    teams = _teams()
    doors = local_doors(tmp_path / "doors")
    svc = market_delivery.DeliveryService(tmp_path / "delivery.db")
    cfg = market_owner.load_owner_script()
    owner_script = market_owner.OwnerScript(cfg, teams, start_time=START, seed=1)

    reads = market_reads.MarketReads(
        teams=teams, clock=FakeClock(), calendar_door=doors["calendar"], delivery=svc, owner_script=owner_script
    )
    listed = await reads.teams()
    assert len(listed) >= 30 and {"id": "fennel-labs", "name": "Fennel Labs"} in listed

    # Directory must NOT spoil hidden facts (Quayside's PHP stack is public_stack=None)
    qd = await reads.team_directory("quayside-freight")
    assert qd["name"] == "Quayside Freight"
    assert "PHP" not in str(qd)
    assert len(qd["people"]) == 3 and all(p["address"].endswith(".example") for p in qd["people"])

    # Free slots return ISO UTC strings, including weekday slots
    slots = await reads.free_slots(days=7)
    assert len(slots) >= 10
    assert all("T" in s and s.endswith("Z") for s in slots)

    # Decision & order_status work
    assert await reads.decision("ap-unknown") is None
    st = await reads.order_status("fennel-labs", 1)
    assert st["state"] == "not_found" and st["changes_done"] == 0
