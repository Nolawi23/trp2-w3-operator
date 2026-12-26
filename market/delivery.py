"""Local Factory contract v1 delivery service (simulated; builds nothing).

Persists orders in its own SQLite file (`delivery.db`) so pilot state survives crashes and restarts.
Moves pilot changes through Factory v1 states over virtual days and lets one change fail.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

FACTORY_STATES = ("queued", "discovering", "building", "testing", "deploying", "live", "failed")
_REQUIRED_ORDER_FIELDS = ("order_id", "run_id", "kind", "client_name", "request_text", "world", "virtual_now")

# Virtual hours elapsed since submission -> (state, stage, release)
_NORMAL_TIMELINE = (
    (0.0, "queued", "accepted into build queue", None),
    (6.0, "discovering", "reading customer spec and existing checks", None),
    (18.0, "building", "generating Python support-desk change", None),
    (36.0, "testing", "separate examiner running k=3 and mutation checks", None),
    (54.0, "deploying", "examiner passed; preparing release", None),
    (72.0, "live", "change live and verified", "1.0.0"),
)
_FAIL_TIMELINE = (
    (0.0, "queued", "accepted into build queue", None),
    (6.0, "discovering", "reading customer spec", None),
    (18.0, "building", "generating Python support-desk change", None),
    (36.0, "testing", "separate examiner running mutation checks", None),
    (48.0, "failed", "examiner blocked release; Safe Fallback kept zero money moved", None),
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    run_id TEXT NOT NULL,
    order_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    client_name TEXT NOT NULL,
    request_text TEXT NOT NULL,
    product_id TEXT NOT NULL,
    world_json TEXT NOT NULL,
    submitted_at TEXT NOT NULL,
    team_id TEXT,
    pilot_number INTEGER,
    change_index INTEGER,
    should_fail INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL,
    stage TEXT NOT NULL,
    note TEXT NOT NULL,
    release TEXT,
    response_json TEXT NOT NULL,
    finished_reported INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (run_id, order_id)
);
"""


def _parse_iso(ts: str | datetime) -> datetime:
    if isinstance(ts, datetime):
        return ts.astimezone(UTC) if ts.tzinfo else ts.replace(tzinfo=UTC)
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)


class DeliveryService:
    """Simulated Factory contract v1 service (`submit_order`, `order_status`). Builds nothing."""

    def __init__(self, db_path: Path, *, fail_one_change: bool = True):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.fail_one_change = fail_one_change
        with self._open() as db:
            db.executescript(_SCHEMA)

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.db_path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def submit_order(
        self,
        *,
        order_id: str,
        run_id: str,
        kind: str,
        client_name: str,
        request_text: str,
        world: dict[str, Any],
        virtual_now: str,
        product_id: str | None = None,
        model_gateway: dict[str, Any] | None = None,
        team_id: str | None = None,
        pilot_number: int | None = None,
        change_index: int | None = None,
        should_fail: bool = False,
    ) -> dict[str, Any]:
        """Factory v1 submit_order: idempotent on (run_id, order_id)."""
        if kind not in ("new_product", "change"):
            raise ValueError(f"invalid Factory v1 order kind '{kind}'")
        if not order_id or not run_id or not client_name or not request_text:
            raise ValueError("missing required Factory v1 submit_order fields")
        if not isinstance(world, dict):
            raise ValueError("world must be a dict")
        submitted = _parse_iso(virtual_now)
        prod_id = product_id or f"prod-{team_id or client_name.lower().replace(' ', '-')}"
        response = {
            "accepted": True,
            "product_id": prod_id,
            "message": f"Accepted {kind} order {order_id} (simulated delivery; builds nothing).",
        }
        with self._open() as db:
            existing = db.execute(
                "SELECT response_json FROM orders WHERE run_id = ? AND order_id = ?",
                (run_id, order_id),
            ).fetchone()
            if existing:
                return json.loads(existing["response_json"])
            db.execute(
                """
                INSERT INTO orders (
                    run_id, order_id, kind, client_name, request_text, product_id, world_json,
                    submitted_at, team_id, pilot_number, change_index, should_fail,
                    state, stage, note, release, response_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', 'accepted into build queue', ?, NULL, ?)
                """,
                (
                    run_id, order_id, kind, client_name, request_text, prod_id, json.dumps(world, sort_keys=True),
                    submitted.isoformat(), team_id, pilot_number, change_index, int(should_fail),
                    "Simulated Factory v1 order queued.", json.dumps(response, sort_keys=True),
                ),
            )
        return response

    def order_status(self, order_id: str) -> dict[str, Any]:
        """Factory v1 order_status: returns {state, stage, note, release} (release is str or None)."""
        with self._open() as db:
            row = db.execute("SELECT state, stage, note, release FROM orders WHERE order_id = ? ORDER BY rowid DESC LIMIT 1", (order_id,)).fetchone()
        if row is None:
            return {"state": "failed", "stage": "unknown", "note": f"unknown order '{order_id}'", "release": None}
        return {"state": row["state"], "stage": row["stage"], "note": row["note"], "release": row["release"]}

    def submit_pilot(
        self,
        *,
        run_id: str,
        team_id: str,
        number: int,
        client_name: str,
        request_text: str,
        changes: int,
        virtual_now: datetime,
    ) -> list[dict[str, Any]]:
        """Submit a multi-change pilot as Factory v1 orders; lets one change fail across the run."""
        with self._open() as db:
            already_has_failure = db.execute("SELECT 1 FROM orders WHERE run_id = ? AND should_fail = 1 LIMIT 1", (run_id,)).fetchone() is not None
        orders: list[dict[str, Any]] = []
        world = {
            "mcp_url": f"local://simulated-delivery/{run_id}",
            "factory_token": "simulated-local",
            "app_token": "simulated-local",
            "webhook_secret": "simulated-local",
            "inbound_url": f"local://simulated-hooks/{run_id}",
            "inbound_secret": "simulated-local",
            "expires_at": (virtual_now.astimezone(UTC).replace(year=virtual_now.year + 1)).isoformat(),
        }
        prod_id = f"prod-{team_id}-{number}"
        for idx in range(1, max(1, changes) + 1):
            order_id = f"pilot-{team_id}-{number}-chg-{idx}"
            # Let change 2 of the first pilot fail if fail_one_change is enabled
            fail_this = self.fail_one_change and not already_has_failure and idx == min(2, changes)
            if fail_this:
                already_has_failure = True
            resp = self.submit_order(
                order_id=order_id,
                run_id=run_id,
                kind="new_product" if idx == 1 else "change",
                client_name=client_name,
                request_text=f"{request_text} (change {idx} of {changes})",
                world=world,
                virtual_now=virtual_now.astimezone(UTC).isoformat(),
                product_id=prod_id,
                team_id=team_id,
                pilot_number=number,
                change_index=idx,
                should_fail=fail_this,
            )
            orders.append({"order_id": order_id, **resp})
        return orders

    def advance(self, now: datetime) -> list[dict[str, Any]]:
        """Advance all open orders in virtual time and return newly emitted `delivery.updated` payloads."""
        now_utc = now.astimezone(UTC)
        updates: list[dict[str, Any]] = []
        with self._open() as db:
            rows = db.execute("SELECT * FROM orders ORDER BY rowid").fetchall()
            for row in rows:
                if row["state"] in ("live", "failed"):
                    continue
                submitted = _parse_iso(row["submitted_at"])
                elapsed_h = max(0.0, (now_utc - submitted).total_seconds() / 3600.0)
                # Stagger changes slightly by change_index so they don't all finish in the exact same minute
                stagger = (int(row["change_index"] or 1) - 1) * 12.0
                effective_h = max(0.0, elapsed_h - stagger)
                timeline = _FAIL_TIMELINE if row["should_fail"] else _NORMAL_TIMELINE
                new_state, new_stage, new_release = timeline[0][1], timeline[0][2], timeline[0][3]
                for threshold, st, stage, rel in timeline:
                    if effective_h >= threshold:
                        new_state, new_stage = st, stage
                        new_release = f"1.0.{row['change_index'] or 0}" if rel else None
                if new_state != row["state"]:
                    note = f"Change {row['change_index']}: {new_stage}"
                    db.execute(
                        "UPDATE orders SET state = ?, stage = ?, note = ?, release = ? WHERE run_id = ? AND order_id = ?",
                        (new_state, new_stage, note, new_release, row["run_id"], row["order_id"]),
                    )
                    if row["team_id"] and row["pilot_number"] is not None:
                        updates.append(
                            {
                                "delivery_id": f"deliv-{row['order_id']}-{new_state}",
                                "team": row["team_id"],
                                "number": row["pilot_number"],
                                "order_id": row["order_id"],
                                "state": new_state,
                                "note": note,
                            }
                        )

            # Check if any pilot has all changes in terminal state (live/failed) and hasn't emitted `finished`
            pilots = db.execute(
                "SELECT DISTINCT run_id, team_id, pilot_number FROM orders WHERE team_id IS NOT NULL AND pilot_number IS NOT NULL"
            ).fetchall()
            for p in pilots:
                p_rows = db.execute(
                    "SELECT * FROM orders WHERE run_id = ? AND team_id = ? AND pilot_number = ? ORDER BY change_index",
                    (p["run_id"], p["team_id"], p["pilot_number"]),
                ).fetchall()
                if all(r["state"] in ("live", "failed") for r in p_rows) and not all(r["finished_reported"] for r in p_rows):
                    live_n = sum(1 for r in p_rows if r["state"] == "live")
                    fail_n = sum(1 for r in p_rows if r["state"] == "failed")
                    db.execute(
                        "UPDATE orders SET finished_reported = 1 WHERE run_id = ? AND team_id = ? AND pilot_number = ?",
                        (p["run_id"], p["team_id"], p["pilot_number"]),
                    )
                    updates.append(
                        {
                            "delivery_id": f"deliv-finished-{p['team_id']}-{p['pilot_number']}",
                            "team": p["team_id"],
                            "number": p["pilot_number"],
                            "state": "finished",
                            "changes_done": live_n,
                            "changes_failed": fail_n,
                            "note": f"Pilot complete: {live_n} live, {fail_n} failed (safe fallback).",
                        }
                    )
        return updates

    def pilot_status(self, team_id: str, number: int) -> dict[str, Any]:
        """Status summary matching `Reads.order_status(team, number)`."""
        with self._open() as db:
            rows = db.execute(
                "SELECT state, note, change_index FROM orders WHERE team_id = ? AND pilot_number = ? ORDER BY change_index",
                (team_id, number),
            ).fetchall()
        if not rows:
            return {"state": "not_found", "changes_done": 0, "note": f"No pilot order {number} for '{team_id}'."}
        live_n = sum(1 for r in rows if r["state"] == "live")
        fail_n = sum(1 for r in rows if r["state"] == "failed")
        if all(r["state"] in ("live", "failed") for r in rows):
            state = "finished"
            note = f"{live_n} of {len(rows)} changes live, {fail_n} failed (Safe Fallback)."
        else:
            active = next(r for r in rows if r["state"] not in ("live", "failed"))
            state = active["state"]
            note = f"{live_n} live, {fail_n} failed; change {active['change_index']} is {active['state']}."
        return {"state": state, "changes_done": live_n, "note": note}

    def pilot_news(self, team_id: str, number: int) -> dict[str, Any]:
        """What a customer would want to hear: it is being built, one more change is live or failed, it is finished.

        `pilot_status` changes with every step of every change, and each new state would be one more message to the customer.
        """
        with self._open() as db:
            states = [row["state"] for row in db.execute("SELECT state FROM orders WHERE team_id = ? AND pilot_number = ?", (team_id, number))]
        if not states:
            return {"state": "unknown", "changes_done": 0, "note": ""}  # it has not reached the service yet
        live, failed = states.count("live"), states.count("failed")
        state = "finished" if live + failed == len(states) else f"building, {failed} failed" if failed else "building"
        note = f"{live} of {len(states)} changes are live." + (f" {failed} failed its tests and did not go live." if failed else "")
        return {"state": state, "changes_done": live, "note": note}

    def all_pilots(self) -> list[dict[str, Any]]:
        """Summary of every pilot submitted to this delivery service (for scoring)."""
        with self._open() as db:
            pilots = db.execute(
                "SELECT DISTINCT team_id, pilot_number FROM orders WHERE team_id IS NOT NULL AND pilot_number IS NOT NULL ORDER BY rowid"
            ).fetchall()
            out: list[dict[str, Any]] = []
            for p in pilots:
                rows = db.execute(
                    "SELECT order_id, state, note, change_index FROM orders WHERE team_id = ? AND pilot_number = ? ORDER BY change_index",
                    (p["team_id"], p["pilot_number"]),
                ).fetchall()
                live_n = sum(1 for r in rows if r["state"] == "live")
                fail_n = sum(1 for r in rows if r["state"] == "failed")
                st = self.pilot_status(p["team_id"], p["pilot_number"])
                out.append(
                    {
                        "team": p["team_id"],
                        "number": p["pilot_number"],
                        "state": st["state"],
                        "changes_total": len(rows),
                        "changes_done": live_n,
                        "changes_failed": fail_n,
                        "note": st["note"],
                    }
                )
            return out
