"""The world client: what counts as an answer, as a refusal, and as no answer. Every shape here was observed in practice runs 1 to 3."""

import asyncio

import pytest

from gatehouse.doors.base import NoAnswer, NotTaken
from gatehouse.simhours.world import Refused, WorldClient, WorldTiming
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
