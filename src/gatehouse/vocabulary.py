"""Every name that an agent record may use. The loader checks records against it, and tests check that code has a part for each name."""

from __future__ import annotations

CLASSES = ("small", "writer", "check")  # of models. `registry/models/` says which models a class has

EVENTS = ("mail.received", "chat.message", "approval.decided", "owner.changed", "delivery.updated", "call.updated", "tick")
DUE = ("ask_first", "follow_up", "owed", "plan", "lesson")  # what code finds when it looks for work

SOURCES = (  # what a context can hold
    "task", "message", "thread", "prospect_file", "team_file", "promises", "decision", "owner_profile", "owner_rules", "owner_edits",
    "offer", "claims", "limits", "template", "approved_order", "booked_call", "their_yes", "delivery", "stages", "goal", "skills", "calendar", "asked",
)

KIND_TOOLS = ("mail", "reply", "owed", "call", "pilot", "discount_request", "ask")  # they end in an action of the core
END_TOOLS = ("opt_out", "decline", "forget_me", "hand_to_owner", "nothing_to_do", "remember", "fit", "assign_task", "forecast", "plan_day", "hold", "note_rule", "propose_change")
READ_TOOLS = ("team_directory", "free_slots", "order_status", "read_message", "load_skill")
CODE_ONLY = ("approval_request", "pipeline", "report", "record")  # kinds that code makes. A record may name them, and no model sees them
TOOLS = (*KIND_TOOLS, *END_TOOLS, *READ_TOOLS, *CODE_ONLY)
