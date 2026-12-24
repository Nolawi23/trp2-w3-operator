"""Reply shapes of operator@1.0.0. The only file to change when Sim Hours shows us something new."""

from __future__ import annotations

from typing import Any

from gatehouse.config import AGENT_NAME, AGENT_VERSION

CONTRACT = "operator"  # exact strings, or the health check fails
CONTRACT_VERSION = "1"
NO_RUN = "no-run"  # used when a tool is called and no session was ever opened


def describe_reply() -> dict[str, Any]:
    return {
        "contract": CONTRACT,
        "contract_version": CONTRACT_VERSION,
        "name": AGENT_NAME,
        "version": AGENT_VERSION,
    }


def start_session_reply() -> dict[str, Any]:
    return {"accepted": True}


def deliver_reply(event_id: Any, *, stopped: bool = False) -> dict[str, Any]:
    # "ignored" after a stop is our choice; the contract does not say what to answer.
    return {"event_id": event_id, "status": "ignored" if stopped else "handled"}


def status_reply(*, stopped: bool) -> dict[str, Any]:
    return {"state": "stopped" if stopped else "idle", "in_flight": []}


def stop_reply() -> dict[str, Any]:
    return {"stopped": True, "open_actions": 0}
