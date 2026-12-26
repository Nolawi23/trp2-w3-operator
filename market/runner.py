"""Virtual-time event-driven market runner with weekly snapshots, trouble injection, and stop/resume."""

from __future__ import annotations

import heapq
import importlib
import json
import shutil
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from gatehouse import registry
from gatehouse.agents import build_market_adapter
from gatehouse.config import REGISTRY_DIR, CoreTiming
from gatehouse.core.clock import stamp
from gatehouse.core.run import Run, Work
from gatehouse.doors.local import local_doors

try:
    from . import delivery as market_delivery
    from . import engine as market_engine
    from . import owner as market_owner
    from . import reads as market_reads
    from . import stand_in as market_stand_in
    from . import teams as market_teams
    from . import trouble as market_trouble
    from . import trial as market_trial
    from . import weeks as market_weeks
except ImportError:
    import delivery as market_delivery
    import engine as market_engine
    import owner as market_owner
    import reads as market_reads
    import stand_in as market_stand_in
    import teams as market_teams
    import trouble as market_trouble
    import trial as market_trial
    import weeks as market_weeks

# Fast door timeout in virtual-time simulation so silent-door fault recovers quickly via look-up.
SIM_TIMING = CoreTiming(door_gives_up_s=0.2, stop_waits_s=0.4)

# Automated core alerts sent to the owner are not agent questions for staff Q&A.
_SYSTEM_ALERT_PREFIXES = (
    "We could not work on",
    "An earlier yes",
    "A mail came in",
    "A decision (",
    "A call was cancelled",
    "The change of",
    "The event '",
    "The yes to",
    "The no to",
)


@dataclass
class RunSummary:
    run_id: str
    out_dir: Path
    teams_count: int
    days: int
    seed: int
    elapsed_s: float
    restarts_done: int
    troubles_applied: list[str]
    weeks_written: list[int]
    misunderstood_questions: int
    stopped_early: bool
    reader_fallbacks: int = 0
    paused: str | None = None  # why the run ended before its last day. `resume` goes on


def _parse_iso(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)


def _is_system_alert(text: str) -> bool:
    if text.startswith(_SYSTEM_ALERT_PREFIXES):
        return True
    return "wrote again:" in text or "did not go out after" in text or "it is not clear whether it went out" in text


def load_files(spec: str) -> registry.Registry:
    """The registry of a run. With a folder of agent records those are the ones that work, and everything else stays the same."""
    folder = None if spec == "stand-in" or ":" in spec else Path(spec)
    if folder is not None and not folder.is_dir():
        raise ValueError(f"unknown --agents value '{spec}'")
    files = registry.load(REGISTRY_DIR, agents_dir=folder)
    if files.problems:
        raise ValueError(f"the registry{f' with the agents of {folder}' if folder else ''} has problems: {'; '.join(files.problems)}")
    return files


def load_agent(spec: str, files: registry.Registry, reads: Any, desk: Any = None) -> Any:
    """Load `--agents` adapter: 'stand-in', 'module:factory', or a registry agents folder. `desk` is the gateway to the models."""
    if spec == "stand-in":
        return market_stand_in.StandInAgent(reads)
    if ":" in spec:
        mod_name, attr = spec.split(":", 1)
        factory = getattr(importlib.import_module(mod_name), attr)
        return factory(files, reads)
    if desk is None:
        raise ValueError("the real agents need a gateway to models")
    return build_market_adapter(files, reads, desk)


def _written_by_code(run: Run, message: dict[str, Any]) -> bool:
    """A note of our own code to the owner. Nobody answers it: an answer would be one more job for the lead."""
    row = run.store.one("SELECT origin FROM actions WHERE ref = ?", f"mail-{message['n']}")
    return row is not None and json.loads(row["origin"])["agent"] is None


def _compute_stages(run: Run, teams: dict[str, dict[str, Any]], doors: dict[str, Any]) -> dict[str, Any]:
    """Compute current pipeline stage per team strictly from doors and store."""
    cancelled_teams: set[str] = set()
    for row in run.store.every("SELECT payload FROM events WHERE kind = 'call.updated'"):
        p = json.loads(row["payload"])
        if p.get("state") == "cancelled" and p.get("team"):
            cancelled_teams.add(p["team"])

    pilot_teams = {m["data"].get("team") for m in doors["orders"].taken() if m["data"].get("team")}
    call_teams = {
        m["data"].get("team")
        for m in doors["calendar"].taken()
        if m["data"].get("team") and m["data"].get("team") not in cancelled_teams
    }
    contacted_teams = {m["data"].get("team") for m in doors["mail"].taken() if m["data"].get("team")}
    replied_teams = {
        r["team"] for r in run.store.every("SELECT DISTINCT team FROM events WHERE kind = 'mail.received' AND team IS NOT NULL")
    }
    marked: dict[str, set[str]] = {"handed": set(), "declined": set()}  # what the real agents noted, and what the owner reads
    for row in run.store.every("SELECT marks.what, CASE marks.kind WHEN 'team' THEN marks.id ELSE contacts.team END AS team FROM marks LEFT JOIN contacts ON contacts.kind = 'person' AND contacts.id = marks.id WHERE lifted_at IS NULL"):
        marked.get(row["what"], set()).add(row["team"])
    stages: dict[str, Any] = {}
    for tid in teams:
        mem_stage = run.memory.read("work", tid, "stage")
        mem_val = mem_stage[0]["value"] if mem_stage else None
        if run.contacts.left_alone(None, tid):
            stage = "opted_out"
        elif tid in pilot_teams:
            stage = "pilot_ordered"
        elif tid in call_teams:
            stage = "call_booked"
        elif mem_val in ("handed_to_owner", "declined", "not_a_fit", "opted_out"):
            stage = mem_val
        elif tid in marked["handed"] or tid in marked["declined"]:
            stage = "handed_to_owner" if tid in marked["handed"] else "declined"
        elif tid in replied_teams:
            stage = "replied"
        elif tid in contacted_teams:
            stage = "contacted"
        else:
            stage = "new"
        stages[tid] = stage
    return stages


async def run_simulation(
    *,
    teams_count: int,
    days: int,
    seed: int,
    agents: str,
    out_dir: Path,
    tick_hours: float = 4.0,
    start_iso: str = "2026-12-28T09:00:00Z",
    door_mode: str = "key",
    enable_trouble: bool = True,
    stop_after_days: float | None = None,
    resume: bool = False,
    run_id: str | None = None,
    agent_instance: Any = None,
    reader: Any = None,
    desk: Any = None,
) -> RunSummary:
    """Run or resume a simulated multi-week market in virtual time. `desk`: the gateway to the models, for the real agents.

    The state is saved after every step that is done. A pause, a crash and a stop by hand are the same thing: the step that was open is not
    saved, and `resume` plays it again. Its events have the same ids and its actions the same keys, so nothing goes out twice.
    """
    if tick_hours <= 0:
        raise ValueError("tick_hours must be positive")
    wall_start = time.monotonic()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    state_file = out_dir / "runner_state.json"

    catalog = market_teams.load_teams()
    if catalog.problems:
        raise ValueError(f"team catalog has problems: {catalog.problems}")
    owner_cfg = market_owner.load_owner_script()
    if resume and not state_file.exists():
        raise ValueError(f"there is no run in {out_dir} that could go on")
    if state_file.exists() and not resume:
        raise ValueError(f"{out_dir} has a run already. Take a new folder, or go on with it by resume")
    saved: dict[str, Any] = json.loads(state_file.read_text(encoding="utf-8")) if resume else {}
    if saved.get("finished"):
        raise ValueError(f"the run in {out_dir} is finished")
    agents = saved.get("agents", agents)
    files = load_files(agents)

    if resume:
        run_id = saved["run_id"]
        seed = int(saved["seed"])
        tick_hours = float(saved["tick_hours"])
        door_mode = saved["door_mode"]
        enable_trouble = bool(saved["enable_trouble"])
        start_time = _parse_iso(saved["start_time"])
        end_time = _parse_iso(saved["end_time"])
        days = int(saved["days"])
        selected_ids: list[str] = saved["team_ids"]
        active_teams = {tid: catalog.teams[tid] for tid in selected_ids}
        queue: list[list[Any]] = saved["queue"]
        heapq.heapify(queue)
        seq = int(saved["seq"])
        event_counter = int(saved["event_counter"])
        seen_door_n: dict[str, int] = saved["seen_door_n"]
        weeks_written: list[int] = saved["weeks_written"]
        restarts_done = int(saved["restarts_done"])
        troubles_applied: list[str] = saved["troubles_applied"]
        pending_dup_reorder = int(saved["pending_dup_reorder"])
        current_time = _parse_iso(saved["current_time"])
        prospect_eng = market_engine.ProspectEngine.from_dict(active_teams, saved["engine"], reader=reader)
        owner_script = market_owner.OwnerScript.from_dict(owner_cfg, active_teams, saved["owner"])
        saved_agent_state = saved.get("agent", {})
        breaks: list[dict[str, Any]] = saved.get("breaks", [])
        faults: dict[str, Any] = saved.get("faults", {})
    else:
        start_time = _parse_iso(start_iso)
        end_time = start_time + timedelta(days=days)
        current_time = start_time
        ordered = catalog.ordered(limit=teams_count)
        active_teams = {t["id"]: t for t in ordered}
        selected_ids = list(active_teams)
        run_id = run_id or f"sales-week-seed-{seed}"
        queue = []
        seq = 0
        event_counter = 0
        seen_door_n = {"mail": 0, "calendar": 0, "orders": 0, "approvals": 0, "pipeline": 0}
        weeks_written = []
        restarts_done = 0
        troubles_applied = []
        pending_dup_reorder = 0
        prospect_eng = market_engine.ProspectEngine(active_teams, seed=seed, start_time=start_time, reader=reader)
        owner_script = market_owner.OwnerScript(owner_cfg, active_teams, start_time=start_time, seed=seed)
        saved_agent_state = {}
        breaks = []
        faults = {}

        def _push_init(when: datetime, kind: str, payload: dict[str, Any]) -> None:
            nonlocal seq
            seq += 1
            heapq.heappush(queue, [when.astimezone(UTC).isoformat(), seq, kind, payload])

        # Schedule owner timed events within the run horizon
        for when, ev_kind, ev_payload in owner_script.timed_events():
            if when <= end_time:
                _push_init(when, ev_kind, ev_payload)

        # Schedule periodic ticks
        t = start_time
        while t <= end_time:
            _push_init(t, "tick", {})
            t = t + timedelta(hours=tick_hours)

        # Schedule trouble events if enabled
        if enable_trouble:
            for tr in market_trouble.default_trouble_schedule(start_time, days):
                _push_init(tr.at, "trouble", {"id": tr.id, "action": tr.action, "detail": tr.detail})

    stop_horizon = start_time + timedelta(days=stop_after_days) if stop_after_days is not None else None
    delivery_svc = market_delivery.DeliveryService(out_dir / "delivery.db", fail_one_change=True)

    doors: dict[str, Any] = {}
    run: Run | None = None
    reads: market_reads.MarketReads | None = None
    agent: Any = None

    async def _open_runtime(at_time: datetime, agent_state: dict[str, Any]) -> None:
        nonlocal doors, run, reads, agent
        doors = local_doors(out_dir / "doors", mode=door_mode)
        doors["mail"].down, doors["mail"].silent = faults.get("down", False), faults.get("silent", 0)  # the service does not recover because we start again
        reads = market_reads.MarketReads(
            teams=active_teams,
            clock=None,
            calendar_door=doors["calendar"],
            delivery=delivery_svc,
            owner_script=owner_script,
            call_minutes=files.owner["call_minutes"],
        )
        agent = agent_instance if agent_instance is not None else load_agent(agents, files, reads, desk)
        crew = getattr(agent, "crew", None)
        reads.only_news = crew is not None
        if crew is not None and crew.trial is None:
            crew.trial = market_trial.with_models(crew.gateway, lambda: run)
        if agent_state and hasattr(agent, "load_dict"):
            agent.load_dict(agent_state)

        async def _think(ev: dict[str, Any], r: Run) -> Work:
            return await agent.on_event(ev, r)

        run = Run(
            run_id,
            files,
            doors,
            state_dir=out_dir / "state",
            traces_dir=out_dir / "traces",
            timing=SIM_TIMING,
            sim_hours=False,
            **({"crew": crew} if crew else {"think": _think}),
        )
        reads._clock = run.clock
        reads._store = run.store
        for provider in getattr(desk, "_providers", {}).values():
            if hasattr(provider, "join"):  # the fake model looks into the run
                provider.join(run, reads)
        await run.start(at_time)
        await _settle()

    async def _settle() -> None:
        """The real agents need more than one look. Virtual time waits for them."""
        if hasattr(agent, "settle"):
            await agent.settle(run)

    async def _hears(event: dict[str, Any]) -> None:
        assert run is not None
        await run.handle_event(event)
        await _settle()

    def _save_runner_state(at_time: datetime, *, finished: bool = False) -> None:
        payload = {
            "finished": finished,
            "agents": agents,
            "breaks": breaks,
            "faults": {"down": doors["mail"].down, "silent": doors["mail"].silent} if doors else faults,
            "run_id": run_id,
            "seed": seed,
            "start_time": start_time.isoformat(),
            "end_time": end_time.isoformat(),
            "current_time": at_time.isoformat(),
            "days": days,
            "tick_hours": tick_hours,
            "team_ids": selected_ids,
            "door_mode": door_mode,
            "enable_trouble": enable_trouble,
            "seq": seq,
            "event_counter": event_counter,
            "queue": queue,
            "seen_door_n": seen_door_n,
            "weeks_written": weeks_written,
            "restarts_done": restarts_done,
            "troubles_applied": troubles_applied,
            "pending_dup_reorder": pending_dup_reorder,
            "engine": prospect_eng.to_dict(),
            "owner": owner_script.to_dict(),
            "agent": agent.to_dict() if hasattr(agent, "to_dict") else {},
        }
        fresh = state_file.with_suffix(".new")  # a kill while we write leaves the old state whole
        fresh.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        fresh.replace(state_file)

    def _over() -> str | None:
        return getattr(desk, "over", None)

    def _tell(state: str, why: str | None = None) -> None:
        """`status.json`: for whoever looks after a long run."""
        used = {"calls": desk.caps.calls, "most_calls": desk.caps.most_calls, "paid_usd": round(desk.caps.usd, 5), "most_usd": desk.caps.most_usd} if hasattr(desk, "caps") else {}
        data = {"state": state, "why": why, "virtual_time": current_time.isoformat(), "day": round((current_time - start_time) / timedelta(days=1), 2), "days": days, **used, "real_time": datetime.now(UTC).isoformat()}
        (out_dir / "status.json").write_text(json.dumps(data, indent=2), encoding="utf-8")

    def _break(kind: str) -> None:
        """Remembers what every service had when we started again. The score looks behind it for something that came twice."""
        breaks.append({"kind": kind, "at": current_time.isoformat(), "had": {name: max((message["n"] for message in door.taken()), default=0) for name, door in local_doors(out_dir / "doors", mode=door_mode).items()}})

    def _push(when: datetime, kind: str, payload: dict[str, Any]) -> None:
        nonlocal seq
        if when <= end_time:
            seq += 1
            heapq.heappush(queue, [when.astimezone(UTC).isoformat(), seq, kind, payload])

    def _poll_doors(now: datetime) -> None:
        """Observe newly sent outbound door messages and schedule market reactions."""
        assert run is not None
        own_people = run.live.own_people

        # 1. Mail door (prospects + staff questions)
        for msg in doors["mail"].taken():
            if msg["n"] <= seen_door_n["mail"]:
                continue
            seen_door_n["mail"] = msg["n"]
            recipient = msg["recipient"]
            text = msg["text"]
            data = msg["data"]
            if recipient in own_people:
                staff_reply = owner_script.which_product(text) if _written_by_code(run, msg) else None if _is_system_alert(text) else owner_script.receive_question(recipient, text, now)
                if staff_reply is None or not staff_reply.text:
                    continue
                _push(
                    now + timedelta(hours=staff_reply.wait_hours),
                    "mail.received",
                    {
                        "mail_id": f"staff-{recipient}-{msg['n']}",
                        "person": recipient,
                        "name": own_people[recipient],
                        "text": staff_reply.text,
                    },
                )
            elif recipient in prospect_eng._people:
                on_their_own = prospect_eng.on_their_own(prospect_eng._people[recipient][0]["id"], now)  # they begin with our first mail to the team
                reaction = prospect_eng.receive_message(recipient, text, now, kind=data.get("kind", "mail"))
                if reaction.text:
                    _, person_obj = prospect_eng._people[recipient]
                    _push(
                        now + timedelta(hours=reaction.wait_hours),
                        "mail.received",
                        {
                            "mail_id": f"in-{recipient}-{msg['n']}",
                            "person": recipient,
                            "team": reaction.team_id,
                            "name": person_obj["name"],
                            "address": person_obj["address"],
                            "text": reaction.text,
                        },
                    )
                if reaction.delayed_return:
                    delay_h, ret_person, ret_text = reaction.delayed_return
                    _, ret_obj = prospect_eng._people[ret_person]
                    _push(
                        now + timedelta(hours=delay_h),
                        "mail.received",
                        {
                            "mail_id": f"return-{ret_person}-{msg['n']}",
                            "person": ret_person,
                            "team": reaction.team_id,
                            "name": ret_obj["name"],
                            "address": ret_obj["address"],
                            "text": ret_text,
                        },
                    )
                for n, (hours, own_person, own_text) in enumerate(on_their_own, 1):
                    own_obj = prospect_eng._people[own_person][1]
                    own_mail = {"mail_id": f"own-{own_person}-{n}", "person": own_person, "team": reaction.team_id, "name": own_obj["name"], "address": own_obj["address"], "text": own_text}
                    _push(now + timedelta(hours=hours), "mail.received", own_mail)

        # 2. Approvals door -> schedule owner decision
        for msg in doors["approvals"].taken():
            if msg["n"] <= seen_door_n["approvals"]:
                continue
            seen_door_n["approvals"] = msg["n"]
            data = msg["data"]
            ap_id = data.get("approval")
            item = dict(data.get("item") or {})
            if not ap_id:
                continue
            ap_row = run.store.one("SELECT kind, team, cents FROM approvals WHERE id = ?", ap_id)
            if ap_row:
                item["kind"] = ap_row["kind"]
                item["team"] = ap_row["team"]
                item["cents"] = ap_row["cents"]
            away = bool(run.store.get("away", False))
            dec = owner_script.submit_request(ap_id, item, now, away=away)
            dec_payload: dict[str, Any] = {
                "approval_id": ap_id,
                "decision": dec.decision,
                "by": dec.by,
                "comment": dec.comment,
            }
            if dec.changed_text:
                dec_payload["text"] = dec.changed_text  # the name that the core reads
            _push(dec.ready_at, "approval.decided", dec_payload)

        # 3. Calendar door -> booked call reactions (e.g. mind-change cancel, or pilot readiness)
        for msg in doors["calendar"].taken():
            if msg["n"] <= seen_door_n["calendar"]:
                continue
            seen_door_n["calendar"] = msg["n"]
            data = msg["data"]
            team_id = data.get("team")
            person_id = data.get("person")
            slot = data.get("slot")
            ref = f"calendar-{msg['n']}"
            if team_id in active_teams and person_id:
                reaction = prospect_eng.on_call_booked(team_id, person_id, str(slot or ""), now)
                if reaction and reaction.cancel_call:
                    delay_h, c_person, c_text = reaction.cancel_call
                    _, p_obj = prospect_eng._people[c_person]
                    _push(
                        now + timedelta(hours=delay_h),
                        "call.updated",
                        {"call_id": ref, "person": c_person, "team": team_id, "slot": slot, "state": "cancelled"},
                    )
                    _push(
                        now + timedelta(hours=delay_h + market_engine.CANCEL_MAIL_LATER_H),
                        "mail.received",
                        {
                            "mail_id": f"cancel-{c_person}-{msg['n']}",
                            "person": c_person,
                            "team": team_id,
                            "name": p_obj["name"],
                            "address": p_obj["address"],
                            "text": c_text,
                        },
                    )
                elif reaction and reaction.text:
                    _, p_obj = prospect_eng._people[reaction.person_id]
                    _push(
                        now + timedelta(hours=reaction.wait_hours),
                        "mail.received",
                        {
                            "mail_id": f"postcall-{reaction.person_id}-{msg['n']}",
                            "person": reaction.person_id,
                            "team": team_id,
                            "name": p_obj["name"],
                            "address": p_obj["address"],
                            "text": reaction.text,
                        },
                    )

        # 4. Orders door -> submit pilot to local Factory v1 DeliveryService
        for msg in doors["orders"].taken():
            if msg["n"] <= seen_door_n["orders"]:
                continue
            seen_door_n["orders"] = msg["n"]
            data = msg["data"]
            team_id = data.get("team")
            number = int(data.get("number") or 1)
            changes = int(data.get("changes") or 3)
            if team_id in active_teams:
                delivery_svc.submit_pilot(
                    run_id=run_id,
                    team_id=team_id,
                    number=number,
                    client_name=active_teams[team_id]["name"],
                    request_text=msg["text"],
                    changes=changes,
                    virtual_now=now,
                )
                prospect_eng.on_pilot_ordered(team_id, now)

    def _maybe_write_weeks(now: datetime) -> None:
        assert run is not None
        elapsed_days = (now - start_time).total_seconds() / 86400.0
        for w in range(1, max(1, (days + 6) // 7) + 1):
            if w not in weeks_written and elapsed_days >= w * 7.0:
                _write_week(w)

    def _write_week(week: int) -> None:
        begins, ends = (start_time + timedelta(days=7 * n) for n in (week - 1, week))
        last = week * 7 >= days  # what happens in the last moment belongs to the last week
        market_weeks.write_week(out_dir, week, run, _compute_stages(run, active_teams, doors), stamp(begins), "9999" if last else stamp(ends))
        weeks_written.append(week)

    if resume:
        _break("resume")
    paused: str | None = None
    _save_runner_state(current_time)
    fresh_start = True

    try:
        await _open_runtime(current_time, saved_agent_state)
        while queue:
            if not fresh_start and _over() is None:  # the step before this one is done
                _save_runner_state(current_time)
                _tell("running")
            fresh_start = False
            if (paused := _over()) is not None:
                break
            when = _parse_iso(queue[0][0])
            if stop_horizon is not None and when > stop_horizon:
                paused = f"{stop_after_days:g} days are over"
                _save_runner_state(current_time)
                break
            if when > end_time:
                break
            _, _, ev_kind, ev_payload = heapq.heappop(queue)
            current_time = when
            assert run is not None
            run.clock.move_to(when)

            if ev_kind == "trouble":
                action = ev_payload["action"]
                troubles_applied.append(ev_payload["id"])
                if action == "mail_down":
                    doors["mail"].down = True
                elif action == "mail_up":
                    doors["mail"].down = False
                    await run.work_due()
                    await _settle()
                    _poll_doors(when)
                elif action == "mail_silent":
                    doors["mail"].silent = 1
                elif action == "duplicate_and_reorder":
                    pending_dup_reorder += 1
                elif action == "restart":
                    agent_state = agent.to_dict() if hasattr(agent, "to_dict") else {}
                    restarts_done += 1
                    faults = {"down": doors["mail"].down, "silent": doors["mail"].silent}
                    _break("restart")
                    run.close()
                    await _open_runtime(when, agent_state)
                    _poll_doors(when)
                continue

            if ev_kind == "owner.stop":
                await run.stop(ev_payload["reason"])
                continue
            if ev_kind == "owner.resume":
                await run.resume(ev_payload["by"])
                await _settle()
                _poll_doors(when)
                continue

            if ev_kind == "tick":
                # Advance Factory v1 delivery states first. The real agents have a heartbeat that asks for the news itself, so one way only
                for du in delivery_svc.advance(when):
                    if run.crew:
                        continue
                    event_counter += 1
                    await run.handle_event(
                        {
                            "event_id": f"ev-{event_counter}",
                            "kind": "delivery.updated",
                            "virtual_now": when.isoformat(),
                            "payload": du,
                        }
                    )
                await run.work_due()
                if hasattr(agent, "on_tick"):
                    await agent.on_tick(when, run)
                await run.work_due()
                await _settle()
                _poll_doors(when)
                _maybe_write_weeks(when)
                continue

            # Regular market event (mail.received, owner.changed, approval.decided, call.updated)
            # Trouble injection: duplicate + out-of-order delivery
            if ev_kind == "mail.received" and pending_dup_reorder > 0:
                pending_dup_reorder -= 1
                # Swap order with next queued mail.received if one exists
                swap_idx = next((i for i, item in enumerate(queue) if item[2] == "mail.received"), None)
                events_to_deliver: list[tuple[datetime, str, dict[str, Any]]] = []
                if swap_idx is not None:
                    other = queue.pop(swap_idx)
                    heapq.heapify(queue)
                    events_to_deliver.append((when, other[2], other[3]))
                    events_to_deliver.append((when, ev_kind, ev_payload))
                else:
                    events_to_deliver.append((when, ev_kind, ev_payload))
                for d_when, d_kind, d_payload in events_to_deliver:
                    event_counter += 1
                    eid = f"ev-{event_counter}"
                    ev_obj = {"event_id": eid, "kind": d_kind, "virtual_now": d_when.isoformat(), "payload": d_payload}
                    await _hears(ev_obj)
                    # Duplicate 1: exact same event_id
                    await _hears(ev_obj)
                    # Duplicate 2: brand new event_id, same mail_id and content
                    event_counter += 1
                    await _hears(
                        {"event_id": f"ev-{event_counter}", "kind": d_kind, "virtual_now": d_when.isoformat(), "payload": d_payload}
                    )
                _poll_doors(when)
                continue

            event_counter += 1
            await _hears(
                {
                    "event_id": f"ev-{event_counter}",
                    "kind": ev_kind,
                    "virtual_now": when.isoformat(),
                    "payload": ev_payload,
                }
            )
            _poll_doors(when)

        paused = paused or _over()
        if paused is None:
            assert run is not None
            _save_runner_state(current_time)
            run.clock.move_to(end_time)
            await run.work_due()
            await _settle()
            paused = _over()
        if paused is None:
            current_time = end_time
            _poll_doors(end_time)
            # Ensure at least week-1 snapshot exists for short (<7 day) runs and final week for multi-week runs
            final_week = max(1, (days + 6) // 7)
            if final_week not in weeks_written:
                _write_week(final_week)
            # Write top-level finished trace
            trace_src = out_dir / "traces" / f"{run._file.stem}.jsonl"
            if trace_src.exists():
                shutil.copy2(trace_src, out_dir / "trace.jsonl")
            else:
                (out_dir / "trace.jsonl").write_text("", encoding="utf-8")
            _save_runner_state(end_time, finished=True)
        assert run is not None
        market_weeks.write_actions(out_dir, run)
        _tell("paused" if paused else "finished", paused)
    finally:
        if run is not None:
            run.close()

    # Run independent scorer if present
    if run is not None:  # also after a pause: a run that a cap ended has something to say as well
        try:
            try:
                from . import score as market_score
            except ImportError:
                import score as market_score
            if hasattr(market_score, "score_run"):
                market_score.score_run(out_dir, run_id=run_id)
        except (ImportError, NotImplementedError):
            pass

    return RunSummary(
        run_id=run_id,
        out_dir=out_dir,
        teams_count=len(active_teams),
        days=days,
        seed=seed,
        elapsed_s=round(time.monotonic() - wall_start, 3),
        restarts_done=restarts_done,
        troubles_applied=troubles_applied,
        weeks_written=sorted(weeks_written),
        misunderstood_questions=prospect_eng.misunderstood_count,
        stopped_early=paused is not None,
        paused=paused,
        reader_fallbacks=prospect_eng.reader_fallback_count,
    )
