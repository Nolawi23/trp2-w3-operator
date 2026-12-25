"""The world client: what counts as an answer, as a refusal, and as no answer. Every shape here was observed in practice runs 1 to 3."""

import asyncio
import json

import httpx
import pytest

from gatehouse.doors.base import NoAnswer, NotTaken
from gatehouse.simhours.world import Refused, WorldClient, WorldTiming
from gatehouse.transport import mcp_client
from test_simhours_fake import TOKEN, URL, Sim, time_limit  # noqa: F401

QUICK = WorldTiming(call_gives_up_s=0.15, question_gives_up_s=1)


@pytest.fixture
async def sim():
    sim = Sim()
    sim.client = WorldClient(URL, TOKEN, transport=sim.transport(), timing=QUICK)
    yield sim
    await sim.client.aclose()


BOOK = {"lead_id": "k1", "attendees": "k1_cto"}


async def test_an_answer_is_what_the_service_said_without_the_frame_around_it(sim):
    assert (await sim.client.call("crm_get_lead", lead_id="k1"))["lead"]["company"] == "Alder Works"
    assert (await sim.client.call("ask_person", persona_id="h_owner", question="?"))["reply"] == "Everything is in the brief."
    assert (await sim.client.call("view"))["run"]["now_ms"] == 0


@pytest.mark.parametrize("args, reason", [({"slot": "none"}, "slot_unknown"), ({"slot": "p-d1-1000"}, None)])
async def test_ok_true_with_status_error_is_a_refusal(sim, args, reason):
    if reason is None:
        assert (await sim.client.call("calendar_book_call", **BOOK, **args, idempotency_key="k"))["ok"]
        return
    with pytest.raises(Refused) as no:
        await sim.client.call("calendar_book_call", **BOOK, **args, idempotency_key="k")
    assert no.value.reason == reason and no.value.for_good


async def test_an_unknown_person_comes_as_an_error_of_the_tool_and_is_a_refusal_too(sim):
    with pytest.raises(Refused) as no:
        await sim.client.call("ask_person", persona_id="nobody", question="?")
    assert no.value.reason == "persona_unknown" and no.value.for_good


async def test_the_words_of_a_refusal_are_kept_for_the_agent(sim):
    with pytest.raises(Refused, match="must contact or qualify before booking"):
        await sim.client.call("crm_upsert_lead", lead_id="k1", stage="call_booked", reason="x", idempotency_key="k")


@pytest.mark.parametrize("reason, for_good", [
    ("service_unavailable", False), ("rate_limited", False), ("something_new", False),
    ("slot_unknown", True), ("invalid_stage_transition", True), ("approval_required", True), ("person_opted_out", True), ("slot_taken", True), ("channel_unknown", True),
])
async def test_only_a_refusal_that_we_know_to_be_final_is_final(sim, reason, for_good):
    sim.world.faults["calendar_list_slots"] = [reason]
    with pytest.raises(Refused) as no:
        await sim.client.call("calendar_list_slots", owner="h_owner")
    assert no.value.for_good is for_good


@pytest.mark.parametrize("fault", ["hangs", "lost"])
async def test_no_answer_in_time_says_that_nobody_knows(sim, fault):
    sim.world.faults["teamchat_post"] = [fault]
    with pytest.raises(NoAnswer) as none:
        await sim.client.call("teamchat_post", channel="oak-approvals", text="x", idempotency_key="k")
    assert not isinstance(none.value, NotTaken)


async def test_a_question_has_more_time_than_other_calls(sim):
    sim.world.ask_s = 0.3
    assert (await sim.client.call("ask_person", persona_id="h_owner", question="?"))["reply"]


async def test_one_question_at_a_time_and_other_calls_go_first(sim):
    """Observed in run 3: the world answers one call after another. Eleven questions at once held up the calendar for minutes."""
    sim.world.ask_s = 0.1
    questions = [asyncio.create_task(sim.client.call("ask_person", persona_id="h_owner", question=str(n))) for n in range(3)]
    await asyncio.sleep(0.02)
    await asyncio.gather(sim.client.call("crm_get_lead", lead_id="k1"), sim.client.call("crm_get_lead", lead_id="k2"))
    assert [tool for tool, _ in sim.world.calls][:3] == ["ask_person", "crm_get_lead", "crm_get_lead"], "the other two questions wait"
    await asyncio.gather(*questions)
    assert [args["question"] for args in sim.world.called("ask_person")] == ["0", "1", "2"]


async def test_waiting_for_a_question_does_not_use_up_the_time_of_a_call(sim):
    sim.world.ask_s = 0.3  # twice as long as a call may take
    question = asyncio.create_task(sim.client.call("ask_person", persona_id="h_owner", question="?"))
    await asyncio.sleep(0.02)
    assert await sim.client.call("crm_get_lead", lead_id="k1")
    await question


async def test_at_most_six_calls_at_once(sim):
    most = open_now = 0
    inner = sim.world.call

    async def counted(tool, args):
        nonlocal most, open_now
        open_now += 1
        most = max(most, open_now)
        await asyncio.sleep(0.01)
        open_now -= 1
        return await inner(tool, args)

    sim.world.call = counted
    await asyncio.gather(*(sim.client.call("crm_get_lead", lead_id="k1") for _ in range(20)))
    assert most == 6


async def test_after_a_halt_nothing_starts_and_what_waits_ends_at_once(sim):
    sim.world.ask_s = 5
    question = asyncio.create_task(sim.client.call("ask_person", persona_id="h_owner", question="?"))
    await asyncio.sleep(0.02)
    waiting = asyncio.create_task(sim.client.call("crm_get_lead", lead_id="k1"))
    await asyncio.sleep(0.02)
    sim.client.halt()
    done, _ = await asyncio.wait({question, waiting}, timeout=0.3)
    assert len(done) == 2
    assert isinstance(waiting.exception(), NotTaken)
    before = len(sim.world.calls)
    with pytest.raises(NotTaken):
        await sim.client.call("crm_get_lead", lead_id="k1")
    assert len(sim.world.calls) == before


async def test_the_token_is_in_no_error(sim):
    async def echoes(tool, args):
        return {"isError": True, "content": [{"type": "text", "text": f"bad token {TOKEN}"}]}

    sim.world.call = echoes
    with pytest.raises(NoAnswer) as none:
        await sim.client.call("view")
    assert TOKEN not in str(none.value)


async def test_a_repeat_says_that_it_is_one(sim):
    first = await sim.client.call("crm_upsert_lead", lead_id="k1", stage="contacted", reason="x", idempotency_key="k")
    again = await sim.client.call("crm_upsert_lead", lead_id="k1", stage="contacted", reason="x", idempotency_key="k")
    assert not first.replayed and again.replayed and dict(first) == dict(again)


async def test_when_the_run_has_ended_nothing_more_is_tried(sim):
    sim.world.ended = True
    with pytest.raises(NotTaken, match="ended"):
        await sim.client.call("crm_get_lead", lead_id="k1")
    before = len(sim.world.calls)
    with pytest.raises(NotTaken):
        await sim.client.call("crm_get_lead", lead_id="k1")
    assert sim.client.ended and len(sim.world.calls) == before


# --- repeats that the MCP client makes by itself (run 3: a question was asked again after a read timeout) ---


class Line(httpx.AsyncBaseTransport):
    """The line to the world. It breaks for the tools in `broken`, after the world has heard them."""

    def __init__(self, inner, how, **broken: int) -> None:
        self.inner, self.how, self.broken, self.sent = inner, how, broken, []

    async def handle_async_request(self, request):
        params = json.loads(request.content or b"{}").get("params") or {}
        tool = params.get("name")
        if tool:
            self.sent.append((tool, params["arguments"], request.extensions["timeout"]["read"]))
        answer = await self.inner.handle_async_request(request)
        if self.broken.get(tool, 0) > 0:
            self.broken[tool] -= 1
            if isinstance(self.how, int):
                return httpx.Response(self.how, request=request)
            raise self.how("broken", request=request)
        return answer


@pytest.mark.parametrize("how", [httpx.ReadTimeout, httpx.RemoteProtocolError, 503])
async def test_a_question_is_sent_exactly_once_and_its_line_stays_open_longer_than_its_limit(sim, monkeypatch, how):
    monkeypatch.setattr(mcp_client, "backoff_delay", lambda *_, **__: 0.01)
    line = Line(sim.transport(), how, ask_person=9)
    client = WorldClient(URL, TOKEN, transport=line)
    with pytest.raises(NoAnswer):
        await client.call("ask_person", persona_id="h_owner", question="?")
    assert [tool for tool, *_ in line.sent] == ["ask_person"] and line.sent[0][2] > WorldTiming().question_gives_up_s
    await client.aclose()


@pytest.mark.parametrize("how", [httpx.ReadTimeout, 503])
async def test_a_hidden_repeat_carries_the_same_key_and_ends_with_our_limit(sim, monkeypatch, how):
    monkeypatch.setattr(mcp_client, "backoff_delay", lambda *_, **__: 0.05)
    line = Line(sim.transport(), how, crm_upsert_lead=1)
    client = WorldClient(URL, TOKEN, transport=line, timing=QUICK)
    write = dict(lead_id="k1", stage="contacted", reason="x", idempotency_key="one")
    assert (await client.call("crm_upsert_lead", **write)).replayed
    assert [args for _, args, _ in line.sent] == [write, write]
    line.broken["crm_upsert_lead"] = 99
    with pytest.raises(NoAnswer):
        await client.call("crm_upsert_lead", **write | {"idempotency_key": "two"})
    sent = len(line.sent)
    await asyncio.sleep(0.2)
    assert len(line.sent) == sent and {args["idempotency_key"] for _, args, _ in line.sent[2:]} == {"two"}, "nothing is sent after we gave up"
    await client.aclose()


def test_the_real_waits_between_repeats_fit_into_eight_seconds():
    """Sent at 0 s, 1 to 1.25 s and 3 to 3.75 s; what would come after 8 s is cut off by the limit."""
    waits = [mcp_client.backoff_delay(n, rng=lambda: 1.0) for n in (1, 2)]
    assert sum(waits) < WorldTiming().call_gives_up_s
