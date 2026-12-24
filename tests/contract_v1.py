"""Reply shapes of operator@1.0.0, written from notes file 17 and independent of the code under test."""

_STR = {"type": "string", "minLength": 1}


def _obj(required: dict, optional: dict) -> dict:
    return {
        "type": "object",
        "required": list(required),
        "properties": {**required, **optional},
        "additionalProperties": False,
    }


REPLY = {
    "describe": _obj(
        {"contract": {"const": "operator"}, "contract_version": {"const": "1"}, "name": _STR, "version": _STR},
        {"repo_url": _STR, "models": {"type": "array"}, "products": {"type": "array"}, "capabilities": {"type": "array"}},
    ),
    "start_session": _obj({"accepted": {"type": "boolean"}}, {"message": _STR}),
    "deliver": _obj(
        {"event_id": _STR, "status": {"enum": ["handled", "deferred", "ignored", "accepted"]}},
        {"ack": {}, "summary": {"type": "string", "maxLength": 2000}, "usage": {"type": "object"}},
    ),
    "status": _obj(
        {"state": {"enum": ["working", "idle", "stopped", "restarting"]}},
        {"in_flight": {"type": "array"}, "memory_version": {}},
    ),
    "stop": _obj({"stopped": {"type": "boolean"}}, {"open_actions": {"type": "integer", "minimum": 0}}),
}

LIMIT_S = {"describe": 5, "start_session": 60, "deliver": 60, "status": 5, "stop": 15}
