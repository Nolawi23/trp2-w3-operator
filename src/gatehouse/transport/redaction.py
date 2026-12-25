# Reused from my Week 2 harness, commit e4a03cdc
# Changed since: secrets seen at run time, and those a caller names, are also scrubbed by value; oversized replies keep the operator@1.0.0 fields.
"""Strict secret redaction and Relay output sanitization helpers."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any

from gatehouse.config import MAX_REPLY_BYTES

_SAFE_KEY_NAMES: frozenset[str] = frozenset(
    {
        "idempotency_key",
        "entity_key",
        "sort_key",
        "partition_key",
        "primary_key",
        "cache_key",
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "thoughts_tokens",
        "cached_tokens",
        "reasoning_tokens",
    }
)

_SENSITIVE_KEY_SUBSTRINGS: tuple[str, ...] = (
    "secret",
    "token",
    "password",
    "passwd",
    "authorization",
    "cookie",
    "credential",
    "bearer",
    "api_key",
    "apikey",
    "relay_key",
    "access_key",
    "private_key",
    "jwt",
    "signature",
)

_SECRET_VALUE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"swrelay\.v1\.[A-Za-z0-9._-]+"), "[REDACTED_RELAY_KEY]"),
    (re.compile(r"whsec_[A-Za-z0-9+/=._-]+"), "[REDACTED_WEBHOOK_SECRET]"),
    (re.compile(r"(?i)Bearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer [REDACTED]"),
    (
        re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
        "[REDACTED_JWT]",
    ),
    (re.compile(r"(?:ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]+"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"AIza[0-9A-Za-z\-_]{20,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"sk-[A-Za-z0-9\-_]{16,}"), "[REDACTED_API_KEY]"),
)


# Secrets seen while running (relay key, door tokens). In memory only: pattern matching alone
# would miss an opaque token that somebody repeats in a text field.
_known_secrets: set[str] = set()
_MIN_SECRET_LEN = 8


def remember_secret(value: Any) -> None:
    """Scrub this exact value from every later log line, capture and database row."""
    if isinstance(value, str) and len(value.strip()) >= _MIN_SECRET_LEN:
        _known_secrets.add(value.strip())


def remember_secrets_in(value: Any, *, under_sensitive_key: bool = False) -> None:
    """Remember every string held under a sensitive key, also inside JSON text."""
    if isinstance(value, dict):
        for k, v in value.items():
            remember_secrets_in(v, under_sensitive_key=under_sensitive_key or is_sensitive_key(str(k)))
    elif isinstance(value, (list, tuple)):
        for v in value:
            remember_secrets_in(v, under_sensitive_key=under_sensitive_key)
    elif isinstance(value, str):
        if under_sensitive_key:
            remember_secret(value)
        elif value.lstrip()[:1] in ("{", "["):
            try:
                remember_secrets_in(json.loads(value))
            except (ValueError, RecursionError):
                pass


def is_sensitive_key(key: str) -> bool:
    """Return True if a mapping key name likely holds a secret or credential."""
    lowered = key.strip().lower().replace("-", "_")
    if lowered in _SAFE_KEY_NAMES:
        return False
    return any(sub in lowered for sub in _SENSITIVE_KEY_SUBSTRINGS)


def redact_string(value: str, held: Iterable[str] = ()) -> str:
    """Scrub known secret/token patterns from a string, and the exact value of every secret in `held`, however short."""
    redacted = value
    exact = _known_secrets | {secret.strip() for secret in held if secret.strip()}
    for secret in sorted(exact, key=len, reverse=True):  # the longest first, or the rest of it would stay
        redacted = redacted.replace(secret, "[REDACTED]")
    for pattern, replacement in _SECRET_VALUE_PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


def redact_values(value: Any) -> Any:
    """Scrub secret values but keep every key. For tool schemas, where a key like page_token is a field name."""
    if isinstance(value, dict):
        return {str(k): redact_values(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_values(item) for item in value]
    return redact_string(value) if isinstance(value, str) else value


def redact_data(value: Any) -> Any:
    """Recursively redact sensitive keys and secret-like string values."""
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if is_sensitive_key(key_str):
                sanitized[key_str] = "[REDACTED]"
            else:
                sanitized[key_str] = redact_data(v)
        return sanitized
    if isinstance(value, list):
        return [redact_data(item) for item in value]
    if isinstance(value, tuple):
        return [redact_data(item) for item in value]
    if isinstance(value, str):
        return redact_string(value)
    return value


def strip_nul_bytes(value: Any) -> Any:
    """Recursively remove NUL bytes from strings and dict keys."""
    if isinstance(value, dict):
        return {str(k).replace("\x00", ""): strip_nul_bytes(v) for k, v in value.items()}
    if isinstance(value, list):
        return [strip_nul_bytes(item) for item in value]
    if isinstance(value, tuple):
        return [strip_nul_bytes(item) for item in value]
    if isinstance(value, str):
        return value.replace("\x00", "")
    return value


def _serialized_byte_len(obj: dict[str, Any]) -> int:
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def sanitize_relay_output(output: dict[str, Any], max_bytes: int = MAX_REPLY_BYTES) -> dict[str, Any]:
    """Ensure a Relay reply output object has no NUL bytes and fits within max_bytes (64 KiB)."""
    if not isinstance(output, dict):
        raise TypeError(f"Relay output must be a dict, got {type(output).__name__}.")

    cleaned: dict[str, Any] = strip_nul_bytes(output)
    if _serialized_byte_len(cleaned) <= max_bytes:
        return cleaned

    # Iteratively trim large string fields until the JSON payload fits within max_bytes.
    trimmed = dict(cleaned)
    for field_name in ("summary", "message", "ack"):
        val = trimmed.get(field_name)
        if isinstance(val, str) and len(val) > 256:
            trimmed[field_name] = val[:256] + "...[truncated]"
            if _serialized_byte_len(trimmed) <= max_bytes:
                return trimmed

    # Still too large: drop non-essential oversized keys while preserving core contract keys.
    preserved_keys = (
        "contract",
        "contract_version",
        "name",
        "version",
        "accepted",
        "message",
        "event_id",
        "status",
        "ack",
        "state",
        "in_flight",
        "memory_version",
        "stopped",
        "open_actions",
    )
    compact = {k: trimmed[k] for k in preserved_keys if k in trimmed}
    if "summary" in trimmed and isinstance(trimmed["summary"], str):
        compact["summary"] = trimmed["summary"][:500]
    if _serialized_byte_len(compact) <= max_bytes:
        return compact

    return {"ok": False, "error": "output_exceeded_max_bytes"}
