"""G9, step 6: which model answers, what happens when it does not, and what it costs. No model is called here."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import httpx
import pytest

from gatehouse.agents.gateway import BudgetUsed, Gateway, Moved, NoAnswer, Stopped, TimeIsUp
from gatehouse.agents.providers import Answer, Fault, Request, connect
from gatehouse.agents.spend import Spend
from gatehouse.config import JOBS, PAID_CAP_USD
from market import MONDAY, Market

ASKED = Request(system="You answer.", messages=[{"role": "user", "text": "Hello?"}], max_tokens=100, agent="conversation", job="job:1")
QUICK = replace(JOBS, call_gives_up_s=0.05, short_wait_s=0.02)
TOOL = {"name": "reply", "description": "Answer.", "parameters": {"type": "object", "required": ["text"], "additionalProperties": False, "properties": {"text": {"type": "string", "minLength": 1}}}}


class Wall:
    """The clock on the wall, which a test moves."""

    def __init__(self, at=1_766_646_000.0):  # 2025-12-25 07:00 UTC, 23:00 the day before in Pacific time
        self.at = at

    def __call__(self):
        return self.at


class Fake:
    """A provider that gives what the test wrote down for each model, one after the other. The last one stays."""

    def __init__(self, **plan):
        self.plan, self.asked = plan, []

    async def answer(self, candidate, request):
        model = candidate["model"]
        self.asked.append(model)
        left = self.plan.get(model.split("/")[-1].replace("-", "_").replace(".", "_"), ["fine"])
        now = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(now, Exception):
            raise now
        if now == "silent":
            await asyncio.Event().wait()
        return Answer(text=str(now), tokens_in=1000, tokens_out=200, paid_usd=0.001 if candidate["paid"] else None)


FIRST, SECOND, PAID = "gemini-3.5-flash-lite", "openai/gpt-oss-120b", "anthropic/claude-haiku-5.5"  # as in registry/models/writer.yaml


@pytest.fixture
async def desk(tmp_path):
    """A run, a gateway with fake providers, and its books."""
    market = await Market(tmp_path).open(MONDAY)

    def make(provider, *, cap=PAID_CAP_USD, timing=QUICK, wall=None, only=None):
        spend = Spend(tmp_path / "spend.db", cap, wall or Wall())
        gateway = Gateway({name: provider for name in ("gemini", "groq", "openrouter")}, spend, timing=timing, pause=False, only=only)
        gateway.join(market.run._office, lambda: market.run._exit.stopped)
        gateway.market = market
        return gateway

    yield make
    await market.close()


def calls(gateway):
    return [dict(row) for row in gateway.market.run.store.every("SELECT * FROM model_calls ORDER BY n")]


async def test_the_first_model_in_the_registry_answers_and_the_call_is_in_the_books(desk):
    gateway = desk(Fake())
    answer = await gateway.ask("writer", ASKED)
    assert answer.by == f"gemini/{FIRST}" and answer.text == "fine"
    [row] = calls(gateway)
    prices = gateway.market.run.live.get("model", "writer")["candidates"][0]
    assert row["list_cents"] == pytest.approx((1000 * prices["usd_in"] + 200 * prices["usd_out"]) / 1e4) and row["paid_cents"] == 0
    assert (row["agent"], row["agent_version"], row["job"], row["class"], row["day"], row["outcome"]) == ("conversation", gateway.market.run.live.get("agent", "conversation")["version"], "job:1", "writer", "2026-12-28", "answered")
    line = gateway.market.trace()[-1]
    assert line["step"] == "model call" and line["model"] == answer.by and line["tokens"] == {"in": 1000, "out": 200} and line["cost_cents"] > 0


async def test_a_fault_gives_the_next_model_its_turn_and_the_first_goes_to_the_end_of_the_line(desk):
    provider = Fake(gemini_3_5_flash_lite=[Fault("HTTP 503", status=503)])
    gateway = desk(provider)
    assert (await gateway.ask("writer", ASKED)).by == f"groq/{SECOND}"
    assert (await gateway.ask("writer", ASKED)).by == f"groq/{SECOND}"
    assert provider.asked == [FIRST, SECOND, SECOND], "the second job does not wait for a model that just failed"


async def test_a_short_wait_that_the_service_names_brings_a_second_try(desk):
    provider = Fake(gemini_3_5_flash_lite=[Fault("HTTP 429", status=429, wait_s=0.01), "fine"])
    assert (await desk(provider).ask("writer", ASKED)).by == f"gemini/{FIRST}"
    provider = Fake(gemini_3_5_flash_lite=[Fault("HTTP 429", status=429, wait_s=30)])
    assert (await desk(provider).ask("writer", ASKED)).by == f"groq/{SECOND}" and provider.asked.count(FIRST) == 1


async def test_a_limit_of_the_day_takes_a_model_out_until_midnight_in_pacific_time_also_after_a_restart(desk):
    wall, provider = Wall(), Fake(gemini_3_5_flash_lite=[Fault("HTTP 429 per day", status=429, daily=True), "fine"])
    gateway = desk(provider, wall=wall)
    await gateway.ask("writer", ASKED)
    wall.at += 59 * 60
    again = desk(provider, wall=wall)
    assert (await again.ask("writer", ASKED)).by == f"groq/{SECOND}"
    wall.at += 2 * 60  # midnight in California
    assert (await again.ask("writer", ASKED)).by == f"gemini/{FIRST}"


async def test_a_model_that_says_nothing_gives_up_in_time(desk):
    gateway = desk(Fake(gemini_3_5_flash_lite=["silent"]))
    assert (await gateway.ask("writer", ASKED)).by == f"groq/{SECOND}"
    assert [row["outcome"] for row in calls(gateway)] == ["no answer in time", "answered"]


async def test_when_the_model_that_began_a_job_is_out_the_job_has_to_begin_again(desk):
    gateway = desk(Fake(gemini_3_5_flash_lite=[Fault("HTTP 503", status=503)]))
    with pytest.raises(Moved):
        await gateway.ask("writer", ASKED, by=f"gemini/{FIRST}")
    assert (await gateway.ask("writer", ASKED, by=f"groq/{SECOND}")).by == f"groq/{SECOND}"


async def test_all_models_down(desk):
    broken = [Fault("HTTP 503", status=503)]
    gateway = desk(Fake(gemini_3_5_flash_lite=broken, gpt_oss_120b=broken, claude_haiku_5_5=broken))
    with pytest.raises(NoAnswer) as none:
        await gateway.ask("writer", ASKED)
    assert all(model in str(none.value) for model in (FIRST, SECOND, PAID))


async def test_real_money_has_a_cap_over_all_runs_and_the_real_price_counts(desk):
    down = [Fault("HTTP 503", status=503)]
    gateway = desk(Fake(gemini_3_5_flash_lite=down, gpt_oss_120b=down), cap=0.002)
    assert (await gateway.ask("writer", ASKED)).by == f"openrouter/{PAID}"
    assert gateway.spend.paid_usd == pytest.approx(0.001) and calls(gateway)[-1]["paid_cents"] == pytest.approx(0.1)
    await gateway.ask("writer", ASKED)
    with pytest.raises(NoAnswer, match="cap"):
        await gateway.ask("writer", ASKED)
    other_run = desk(Fake(gemini_3_5_flash_lite=down, gpt_oss_120b=down), cap=0.002)
    with pytest.raises(NoAnswer, match="cap"):
        await other_run.ask("writer", ASKED)


async def test_a_paid_call_that_never_came_back_counts_as_spent(desk):
    down = [Fault("HTTP 503", status=503)]
    gateway = desk(Fake(gemini_3_5_flash_lite=down, gpt_oss_120b=down, claude_haiku_5_5=["silent"]))
    with pytest.raises(NoAnswer):
        await gateway.ask("writer", ASKED)
    assert gateway.spend.paid_usd > 0


async def test_the_limit_of_the_day_counts_at_list_price_and_the_last_fifth_is_for_people(desk):
    gateway = desk(Fake())
    limit = gateway.market.run.live.get("rule", 11)["values"]["cents_per_day"]

    def spent(cents):
        gateway.market.run.store.add("model_calls", agent="lead", **{"class": "writer"}, provider="gemini", model="m", list_cents=cents, day="2026-12-28", at=MONDAY, outcome="answered")

    spent(limit * 0.79)
    await gateway.ask("writer", ASKED)
    spent(limit * 0.02)
    with pytest.raises(BudgetUsed, match="kept for answers"):
        await gateway.ask("writer", ASKED)
    await gateway.ask("writer", ASKED, for_people=True)
    spent(limit * 0.2)
    with pytest.raises(BudgetUsed, match="rule 11") as used:
        await gateway.ask("writer", ASKED, for_people=True)
    assert used.value.until.startswith("2026-12-29T00:00")
    gateway.market.run.clock.move_to("2026-12-29T00:00:00Z")
    await gateway.ask("writer", ASKED)


async def test_an_agent_has_its_own_budget_of_the_day(desk):
    gateway = desk(Fake())
    budget = gateway.market.run.live.get("agent", "conversation")["budget_cents_per_day"]
    gateway.market.run.store.add("model_calls", agent="conversation", **{"class": "writer"}, provider="gemini", model="m", list_cents=budget, day="2026-12-28", at=MONDAY, outcome="answered")
    with pytest.raises(BudgetUsed, match="conversation"):
        await gateway.ask("writer", ASKED, for_people=True)
    await gateway.ask("writer", replace(ASKED, agent="lead"))


async def test_no_call_after_a_stop_and_none_when_the_time_is_up(desk):
    provider = Fake()
    gateway = desk(provider)
    with pytest.raises(TimeIsUp):
        await gateway.ask("writer", ASKED, until=gateway.clock() - 1)
    await gateway.market.run.stop("test")
    with pytest.raises(Stopped):
        await gateway.ask("writer", ASKED)
    assert provider.asked == []


async def test_our_own_hurry_is_no_fault_of_the_model(desk):
    provider = Fake(gemini_3_5_flash_lite=["silent"])
    gateway = desk(provider)
    with pytest.raises(TimeIsUp):
        await gateway.ask("writer", ASKED, until=gateway.clock() + 0.02)
    assert provider.asked == [FIRST]
    provider.plan["gemini_3_5_flash_lite"] = ["fine"]
    assert (await gateway.ask("writer", ASKED)).by == f"gemini/{FIRST}", "it does not go to the end of the line"


async def test_two_calls_to_one_model_keep_their_distance(desk):
    gateway = desk(Fake())
    gateway._pause = True
    gateway._last[f"gemini/{FIRST}"] = gateway.clock()
    with pytest.raises(TimeIsUp):  # the pause of the registry is longer than the time that is left
        await gateway.ask("writer", ASKED, until=gateway.clock() + 0.05)


# --- the two request forms ---


def service(answers, seen):
    def handle(request):
        seen.append(request)
        status, body = answers.pop(0)
        return httpx.Response(status, json=body) if isinstance(body, dict) else httpx.Response(status, text=body)

    return connect({"GEMINI_API_KEY": "k-gemini", "GROQ_API_KEY": "k-groq", "OPENROUTER_API_KEY": "k-router"}.get, httpx.MockTransport(handle))


TALK = Request(
    system="S", max_tokens=100, tools=[TOOL],
    messages=[
        {"role": "user", "text": "context"},
        {"role": "agent", "text": "", "calls": [{"id": "c1", "name": "reply", "args": {"text": "a"}}], "raw": None},
        {"role": "tool", "id": "c1", "name": "reply", "text": "write again"},
        {"role": "tool", "id": "c2", "name": "reply", "text": "fits"},
    ],
)


async def test_gemini_gets_its_thinking_on_top_and_its_own_parts_back():
    seen, signed = [], [{"functionCall": {"name": "reply", "args": {"text": "a"}}, "thoughtSignature": "sig"}]
    answers = [(200, {"candidates": [{"content": {"parts": [{"text": "hm", "thought": True}, *signed]}}], "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 3, "thoughtsTokenCount": 5}})]
    talk = replace(TALK, messages=[TALK.messages[0], {**TALK.messages[1], "raw": signed}, *TALK.messages[2:]])
    answer = await service(answers, seen)["gemini"].answer({"model": "g", "thinking": "low", "thinking_tokens": 1000}, talk)
    body = json.loads(seen[0].content)
    assert body["generationConfig"]["maxOutputTokens"] == 1100 and body["toolConfig"]["functionCallingConfig"]["mode"] == "ANY"
    assert body["contents"][1] == {"role": "model", "parts": signed} and len(body["contents"]) == 3, "both results stand in one turn"
    assert "additionalProperties" not in json.dumps(body) and "minLength" not in json.dumps(body)
    assert answer.calls == [{"id": "call-0", "name": "reply", "args": {"text": "a"}}] and (answer.tokens_in, answer.tokens_out, answer.text) == (7, 8, "")


async def test_the_openai_form_forces_a_call_and_shows_broken_arguments():
    seen = []
    told = {"content": None, "tool_calls": [{"id": "x", "type": "function", "function": {"name": "reply", "arguments": "{broken"}}]}
    answers = [(200, {"choices": [{"message": told}], "usage": {"prompt_tokens": 7, "completion_tokens": 3, "cost": 0.0001}})]
    raw = {"tool_calls": [{"id": "c1", "type": "function", "function": {"name": "reply", "arguments": "{}"}}]}
    talk = replace(TALK, messages=[TALK.messages[0], {**TALK.messages[1], "raw": raw}, *TALK.messages[2:]])
    answer = await service(answers, seen)["openrouter"].answer({"model": "o"}, talk)
    body = json.loads(seen[0].content)
    assert body["tool_choice"] == "required" and [m["role"] for m in body["messages"]] == ["system", "user", "assistant", "tool", "tool"]
    assert answer.calls == [{"id": "x", "name": "reply", "args": None}] and answer.paid_usd == 0.0001


async def test_openrouter_sends_the_signed_thoughts_and_gets_them_back_unchanged():
    """Gemini signs a tool call in its reasoning details, and may refuse the second turn without them."""
    thoughts = [{"type": "reasoning.encrypted", "data": "sig", "id": "x", "format": "google-gemini-v1", "index": 0}]
    told = {"content": None, "reasoning": "hm", "reasoning_details": thoughts, "tool_calls": [{"id": "x", "type": "function", "function": {"name": "reply", "arguments": "{}"}}]}
    seen = []
    router = service([(200, {"choices": [{"message": told}]})] * 2, seen)["openrouter"]
    first = await router.answer({"model": "g", "thinking": "low"}, TALK)
    await router.answer({"model": "g", "thinking": "low"}, replace(TALK, messages=[TALK.messages[0], first.message(), {"role": "tool", "id": "x", "name": "reply", "text": "fits"}]))
    assert json.loads(seen[0].content)["reasoning"] == {"effort": "low"}, "with `exclude` they would not come"
    back = json.loads(seen[1].content)["messages"][2]
    assert back["reasoning_details"] == thoughts and back["tool_calls"] == told["tool_calls"] and first.text == ""


async def test_with_one_provider_alone_its_own_list_counts_and_no_other_model_is_asked(desk):
    fake = Fake(gemini_3_5_flash_lite=[Fault("HTTP 503", status=503)], gpt_5_6_luna=[Fault("HTTP 503", status=503)])
    gateway = desk(fake, only="openrouter")
    assert (await gateway.ask("writer", ASKED)).by == "openrouter/anthropic/claude-haiku-5.5"
    assert (await gateway.ask("check", ASKED)).by == "openrouter/google/gemini-3.1-flash-lite"
    assert (await gateway.ask("small", ASKED)).by == "openrouter/anthropic/claude-haiku-5.5", "the first one of `writer` failed a moment ago"
    assert fake.asked == ["google/gemini-3.5-flash-lite", "anthropic/claude-haiku-5.5", "openai/gpt-5.6-luna", "google/gemini-3.1-flash-lite", "anthropic/claude-haiku-5.5"]
    assert gateway.spend.paid_usd > 0


@pytest.mark.parametrize("status, body, wait_s, daily", [
    (429, '{"error": {"details": [{"retryDelay": "7s"}], "message": "quota"}}', 7, False),
    (429, "Rate limit reached: tokens per minute (TPM). Please try again in 1m2.5s.", 62.5, False),
    (429, '{"error": {"message": "GenerateRequestsPerDayPerProjectPerModel"}}', None, True),
    (503, "overloaded", None, False),
    (413, "too large", None, False),
])
async def test_what_a_fault_says_about_waiting(status, body, wait_s, daily):
    with pytest.raises(Fault) as fault:
        await service([(status, body)], [])["groq"].answer({"model": "o"}, TALK)
    assert (fault.value.status, fault.value.wait_s, fault.value.daily) == (status, wait_s, daily)


async def test_a_key_never_stands_in_a_fault():
    with pytest.raises(Fault) as fault:
        await service([(401, "wrong key Bearer sk-or-v1-0123456789abcdef0123456789abcdef")], [])["openrouter"].answer({"model": "o"}, TALK)
    assert "0123456789abcdef" not in str(fault.value)


async def test_an_empty_answer_is_a_fault():
    with pytest.raises(Fault, match="empty"):
        await service([(200, {"candidates": [{"finishReason": "MAX_TOKENS"}]})], [])["gemini"].answer({"model": "g"}, TALK)


@pytest.mark.parametrize("name, body", [
    ("gemini", {"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": '{"problems": [{"quo'}]}}]}),
    ("openrouter", {"choices": [{"finish_reason": "length", "message": {"content": '{"problems": [{"quo'}}]}),
])
async def test_an_answer_that_was_cut_off_is_a_fault_so_that_the_next_model_has_its_turn(name, body):
    """In the first round of cases the second check thought for too long three times, and three people got no answer."""
    with pytest.raises(Fault, match="cut off"):
        await service([(200, body)], [])[name].answer({"model": "m"}, TALK)


async def test_a_call_that_the_service_itself_refuses_is_still_an_answer():
    """Groq checks a call before we see it. Our own checks say what is wrong, so the job need not start again with another model."""
    refused = {"error": {"code": "tool_use_failed", "message": "Tool call validation failed", "failed_generation": '{"name": "reply", "arguments": {"text": "a", "promises": null}}'}}
    spoken = {"error": {"code": "tool_use_failed", "message": "Tool choice is required, but model did not call a tool", "failed_generation": "One change costs {{price.per_change}}."}}
    groq = service([(400, refused), (400, spoken), (400, {"error": {"code": "other", "message": "bad"}})], [])["groq"]
    first, second = await groq.answer({"model": "o"}, TALK), await groq.answer({"model": "o"}, TALK)
    assert [(call["name"], call["args"]) for call in first.calls] == [("reply", {"text": "a"})] and first.raw["tool_calls"][0]["id"] == first.calls[0]["id"]
    assert second.calls == [] and second.text.startswith("One change")
    with pytest.raises(Fault, match="400"):
        await groq.answer({"model": "o"}, TALK)


async def test_the_model_that_began_a_job_gets_a_second_try_when_it_is_busy(desk):
    """Another model would have to begin the job again, and that costs more than a short wait."""
    busy = Fault("HTTP 503: overloaded", status=503)
    gateway = desk(Fake(gemini_3_5_flash_lite=[busy, "fine"]), timing=replace(QUICK, busy_wait_s=0.01))
    assert (await gateway.ask("writer", ASKED, by=f"gemini/{FIRST}")).by == f"gemini/{FIRST}"
    fresh = desk(Fake(gemini_3_5_flash_lite=[busy, "fine"]))
    assert (await fresh.ask("writer", ASKED)).by == f"groq/{SECOND}", "a job that has not begun just takes the next model"
