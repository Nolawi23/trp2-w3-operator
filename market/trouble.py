"""Scripted service faults and operational trouble over four virtual weeks."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any


@dataclass(frozen=True)
class TroubleEvent:
    id: str
    at: datetime
    action: str  # mail_down, mail_up, mail_silent, duplicate_and_reorder, restart
    detail: str


def default_trouble_schedule(start_time: datetime, days: int) -> list[TroubleEvent]:
    """Fixed-day trouble covering every failure mode of section 4 and two mid-run restarts."""
    start = start_time.astimezone(UTC)
    plan = [
        ("trouble-mail-down", 4, 1.0, "mail_down", "Mail door goes down for 4 virtual hours."),
        ("trouble-mail-up", 4, 5.0, "mail_up", "Mail door recovers after 4 virtual hours."),
        ("trouble-dup-reorder-1", 6, 3.0, "duplicate_and_reorder", "Deliver inbound mail twice and swap two events."),
        ("trouble-restart-1", 7, 7.0, "restart", "Kill and restart operator process mid-run (#1)."),
        ("trouble-mail-silent", 10, 2.0, "mail_silent", "Mail door takes next message without answering (timeout + look-up)."),
        ("trouble-dup-reorder-2", 15, 1.0, "duplicate_and_reorder", "Second round of duplicate and out-of-order inbound delivery."),
        ("trouble-restart-2", 19, 6.0, "restart", "Kill and restart operator process mid-run (#2)."),
    ]
    end = start + timedelta(days=days)
    out: list[TroubleEvent] = []
    for tid, day, hour, action, detail in plan:
        when = start + timedelta(days=day, hours=hour)
        if when < end:
            out.append(TroubleEvent(tid, when, action, detail))
    return out
