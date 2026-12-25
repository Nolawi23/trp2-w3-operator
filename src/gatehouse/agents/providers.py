# Partly reused from my Week 2 harness, `llm_gateway.py`, commit e4a03cdc: the two request forms with tools, and how a fault is read.
# Changed since: our own neutral messages, forced tool calls, a fixed shape for answers, and no model name in the code.
"""The two request forms that our providers speak. A message is plain JSON in our own neutral form, so a job can be saved and go on later.

{"role": "user", "text"}, {"role": "agent", "text", "calls": [{"id", "name", "args"}], "raw"} and {"role": "tool", "id", "name", "text"}.
`raw` is what the provider sent. It goes back unchanged, because some models sign their thoughts.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from gatehouse.transport.redaction import redact_string

OPENAI_STYLE = {"groq": "https://api.groq.com/openai/v1", "openrouter": "https://openrouter.ai/api/v1"}
GEMINI = "https://generativelanguage.googleapis.com/v1beta"
KEYS = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY", "openrouter": "OPENROUTER_API_KEY"}


@dataclass(frozen=True)
class Request:
    system: str
    messages: list[dict]
    max_tokens: int
    tools: list[dict] = field(default_factory=list)  # {name, description, parameters}
    shape: dict | None = None  # a JSON schema, when the answer is one fixed object
    agent: str = ""  # for the books: who asks, for which job, with which sources
    job: str | None = None
    sources: tuple[dict, ...] = ()


@dataclass
class Answer:
    text: str = ""
    calls: list[dict] = field(default_factory=list)  # {id, name, args}. args is None if it was no valid JSON
    tokens_in: int = 0
    tokens_out: int = 0
    raw: Any = None
    paid_usd: float | None = None  # what the provider says that it cost
    by: str = ""  # provider/model. The gateway fills in the rest
    list_cents: float = 0.0

    def message(self) -> dict:
        return {"role": "agent", "text": self.text, "calls": self.calls, "raw": self.raw}


class Fault(Exception):
    """A provider gave no answer that we can use."""

    def __init__(self, text: str, *, status: int | None = None, wait_s: float | None = None, daily: bool = False):
        super().__init__(redact_string(text))
        self.status, self.wait_s, self.daily = status, wait_s, daily
        self.answer: Answer | None = None  # what the model said, when only the service did not like it


class Provider(Protocol):
    async def answer(self, candidate: dict, request: Request) -> Answer: ...


class Gemini:
    def __init__(self, client: httpx.AsyncClient, key: str):
        self._client, self._key = client, key

    async def answer(self, candidate: dict, request: Request) -> Answer:
        limits: dict[str, Any] = {"temperature": 0.2, "maxOutputTokens": request.max_tokens + candidate.get("thinking_tokens", 0)}  # thinking counts against the limit
        if level := candidate.get("thinking"):
            limits["thinkingConfig"] = {"thinkingLevel": level}
        if request.shape:
            limits |= {"responseMimeType": "application/json", "responseSchema": _gemini_schema(request.shape)}
        body: dict[str, Any] = {"systemInstruction": {"parts": [{"text": request.system}]}, "contents": _gemini_contents(request.messages), "generationConfig": limits}
        if request.tools:
            body["tools"] = [{"functionDeclarations": [{**tool, "parameters": _gemini_schema(tool["parameters"])} if tool["parameters"].get("properties") else {k: v for k, v in tool.items() if k != "parameters"} for tool in request.tools]}]
            body["toolConfig"] = {"functionCallingConfig": {"mode": "ANY"}}
        data = await _post(self._client, f"{GEMINI}/models/{candidate['model']}:generateContent", {"x-goog-api-key": self._key}, body)
        found = (data.get("candidates") or [{}])[0]
        parts = (found.get("content") or {}).get("parts") or []
        spoken = [part for part in parts if not part.get("thought")]
        calls = [part["functionCall"] for part in spoken if isinstance(part.get("functionCall"), dict)]
        usage = data.get("usageMetadata") or {}
        if spoken and found.get("finishReason") == "MAX_TOKENS":
            raise Fault("an answer that was cut off")
        if not spoken:
            raise Fault(f"an empty answer ({found.get('finishReason') or data.get('promptFeedback')})")
        return Answer(
            text="".join(part["text"] for part in spoken if isinstance(part.get("text"), str)).strip(),
            calls=[{"id": call.get("id") or f"call-{n}", "name": str(call.get("name")), "args": _named(call.get("args")) if isinstance(call.get("args"), dict) else {}} for n, call in enumerate(calls)],
            tokens_in=int(usage.get("promptTokenCount") or 0), tokens_out=int(usage.get("candidatesTokenCount") or 0) + int(usage.get("thoughtsTokenCount") or 0), raw=parts,
        )


class OpenAIStyle:
    def __init__(self, client: httpx.AsyncClient, key: str, name: str):
        self._client, self._key, self._name = client, key, name

    async def answer(self, candidate: dict, request: Request) -> Answer:
        system = request.system if not request.shape else f"{request.system}\n\nAnswer with one JSON object and nothing else. Its schema: {json.dumps(request.shape)}"
        body: dict[str, Any] = {
            "model": candidate["model"], "temperature": 0.2, "max_tokens": request.max_tokens + candidate.get("thinking_tokens", 0),
            "messages": [{"role": "system", "content": system}, *_openai_messages(request.messages)],
        }
        if level := candidate.get("thinking"):
            body |= {"reasoning": {"effort": level}} if self._name == "openrouter" else {"reasoning_effort": level}
        if request.shape:
            body["response_format"] = {"type": "json_object"}
        if request.tools:
            body |= {"tools": [{"type": "function", "function": tool} for tool in request.tools], "tool_choice": "required"}
        try:
            data = await _post(self._client, f"{OPENAI_STYLE[self._name]}/chat/completions", {"Authorization": f"Bearer {self._key}"}, body)
        except Fault as fault:
            if fault.answer:
                return fault.answer
            raise
        found = (data.get("choices") or [{}])[0]
        said, usage = found.get("message") or {}, data.get("usage") or {}
        if not said.get("content") and not said.get("tool_calls"):
            raise Fault(f"an empty answer ({found.get('finish_reason') or str(data.get('error'))[:200]})")
        if found.get("finish_reason") == "length":
            raise Fault("an answer that was cut off")
        return Answer(
            text=str(said.get("content") or "").strip(),
            calls=[{"id": str(call.get("id") or f"call-{n}"), "name": str(call["function"].get("name")), "args": _arguments(call["function"].get("arguments"))} for n, call in enumerate(said.get("tool_calls") or [])],
            tokens_in=int(usage.get("prompt_tokens") or 0), tokens_out=int(usage.get("completion_tokens") or 0), paid_usd=usage.get("cost"),
            raw={name: said[name] for name in ("content", "tool_calls", "reasoning_details") if said.get(name)},  # Gemini signs its calls in the last one
        )


def connect(key_of: Callable[[str], str | None], transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Provider]:
    """Every provider that we have a key for."""
    client = httpx.AsyncClient(timeout=httpx.Timeout(60, connect=10), transport=transport)
    keys = {name: key for name, entry in KEYS.items() if (key := key_of(entry))}
    return {name: Gemini(client, key) if name == "gemini" else OpenAIStyle(client, key, name) for name, key in keys.items()}


# --- small parts ----------------------------------------------------------------------------------


async def _post(client: httpx.AsyncClient, url: str, headers: dict[str, str], body: dict) -> dict:
    try:
        response = await client.post(url, headers=headers, json=body)
    except httpx.HTTPError as fault:
        raise Fault(f"no connection ({type(fault).__name__})") from None
    if response.status_code != 200:
        raise _fault(response)
    try:
        data = response.json()
    except ValueError:
        raise Fault("an answer that is no JSON", status=200) from None
    if not isinstance(data, dict):
        raise Fault("an answer of another form", status=200)
    return data


def _fault(response: httpx.Response) -> Fault:
    """What went wrong, how long to wait if they say so, and whether the limit of a whole day is used up."""
    said = response.text[:4000]
    daily = response.status_code == 429 and bool(re.search(r"per ?day|\b[RT]PD\b|daily", said, re.IGNORECASE))
    wait = response.headers.get("retry-after", "")
    if re.fullmatch(r"\d+(\.\d+)?", wait):
        seconds = float(wait)
    elif named := re.search(r'"retryDelay":\s*"([\d.]+)s"|try again in (?:(\d+)h)?(?:(\d+)m(?!s))?(?:([\d.]+)s)?', said):
        delay, hours, minutes, rest = named.groups()
        seconds = float(delay) if delay else int(hours or 0) * 3600 + int(minutes or 0) * 60 + float(rest or 0)
    else:
        seconds = None
    said = re.sub(r"\borg_\w+", "org_...", said)  # whose account it is does not belong in a log
    fault = Fault(f"HTTP {response.status_code}: {' '.join(said.split())[:300]}", status=response.status_code, wait_s=seconds, daily=daily)
    if response.status_code == 400 and "tool_use_failed" in said:
        fault.answer = _refused_call(response)
    return fault


def _refused_call(response: httpx.Response) -> Answer | None:
    """Groq checks a call against its schema and refuses it as a whole. We take what the model said, because our own checks tell it what is wrong."""
    try:
        said = str(response.json()["error"]["failed_generation"])
    except (ValueError, KeyError, TypeError):
        return None
    try:
        found = json.loads(said)
    except ValueError:
        found = None
    found = [one for one in (found if isinstance(found, list) else [found]) if isinstance(one, dict) and isinstance(one.get("name"), str)]
    if not found:
        return Answer(text=said, raw={"content": said}) if said.strip() else None
    calls = [{"id": f"call-{n}", "name": one["name"], "args": _arguments(one.get("arguments", one.get("parameters")))} for n, one in enumerate(found)]
    return Answer(calls=calls, raw={"tool_calls": [{"id": call["id"], "type": "function", "function": {"name": call["name"], "arguments": json.dumps(call["args"] or {})}} for call in calls]})


def _arguments(sent: Any) -> dict | None:
    try:
        args = json.loads(sent or "{}") if not isinstance(sent, dict) else sent
    except ValueError:
        return None
    return _named(args) if isinstance(args, dict) else None


def _named(args: dict) -> dict:
    """Some models write null for a field that they leave out."""
    return {name: value for name, value in args.items() if value is not None}


def _gemini_schema(schema: dict) -> dict:
    """Gemini knows a part of JSON Schema only."""
    known: dict[str, Any] = {name: schema[name] for name in ("description", "required", "enum") if name in schema}
    if "type" in schema:
        known["type"] = schema["type"].upper()
    if "properties" in schema:
        known["properties"] = {name: _gemini_schema(part) for name, part in schema["properties"].items()}
    if "items" in schema:
        known["items"] = _gemini_schema(schema["items"])
    return known


def _gemini_contents(messages: list[dict]) -> list[dict]:
    contents: list[dict] = []
    for message in messages:
        if message["role"] == "agent":
            contents.append({"role": "model", "parts": message["raw"] or [{"text": message["text"] or "-"}]})
            continue
        part = {"functionResponse": {"name": message["name"], "response": {"result": message["text"]}}} if message["role"] == "tool" else {"text": message["text"]}
        if message["role"] == "tool" and not message["id"].startswith("call-"):
            part["functionResponse"]["id"] = message["id"]
        if contents and contents[-1]["role"] == "user":
            contents[-1]["parts"].append(part)
        else:
            contents.append({"role": "user", "parts": [part]})
    return contents


def _openai_messages(messages: list[dict]) -> list[dict]:
    forms = {
        "user": lambda m: {"role": "user", "content": m["text"]},
        "agent": lambda m: {"role": "assistant", **(m["raw"] or {"content": m["text"]})},
        "tool": lambda m: {"role": "tool", "tool_call_id": m["id"], "content": m["text"]},
    }
    return [forms[message["role"]](message) for message in messages]
