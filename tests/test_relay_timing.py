"""Part A2: a reply gets through although the network loses some, and a dead poll does not hold us up."""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fake_simhours import FakeSimHours, Rig, event_args, eventually, start_args, stop_args

from gatehouse.config import RELAY, RelayTiming
from gatehouse.simhours.probe import ProbeHandler

# The real numbers, 25 times faster: again after 0.06 s, a copy gives up after 0.24 s, and so on.
FAST = RelayTiming(polls=4, poll_wait_s=5, poll_gives_up_s=0.4, poll_retry_cap_s=0.2, reply_again_s=0.06, reply_copies=4,
                   reply_copy_gives_up_s=0.24, reply_after_deadline_s=0.2, reply_default_limit_s=1)


@pytest.fixture
def sim() -> FakeSimHours:
    return FakeSimHours()


def test_the_real_numbers_fit_the_limits_of_the_contract() -> None:
    assert (RELAY.polls, RELAY.poll_wait_s, RELAY.poll_gives_up_s) == (4, 5, 10)
    assert (RELAY.reply_again_s, RELAY.reply_copies, RELAY.reply_copy_gives_up_s) == (1.5, 4, 6)
    assert RELAY.reply_after_deadline_s == 5
    assert 2 * RELAY.reply_again_s < 5  # two lost copies and a third one still fit into a 5 s limit


async def test_a_swallowed_reply_is_sent_again_and_stop_is_answered_in_time(tmp_path: Path, sim: FakeSimHours) -> None:
    sim.reply_script["m-stop"] = ["swallow"]
    async with Rig(tmp_path, sim, timing=FAST) as rig:
        await rig.call("start_session", start_args())
        began = time.monotonic()
        sim.push("stop", stop_args(), message_id="m-stop", limit_s=0.6)  # 15 s, 25 times faster
        assert await rig.reply_to("m-stop") == {"stopped": True, "open_actions": 0}
        assert time.monotonic() - began < 0.6
    assert sim.copies["m-stop"] == 2
    cap = next(c for c in rig.captures() if c["item"]["message_id"] == "m-stop")
    assert cap["relay_said"] == "accepted" and cap["copies"] == 2


async def test_two_copies_arrive_and_no_work_is_done_twice(tmp_path: Path, sim: FakeSimHours) -> None:
    work: list[str] = []

    class Counting(ProbeHandler):
        async def on_event(self, run_id: str, args: dict[str, Any]) -> dict[str, Any]:
            work.append(args["event_id"])
            return {**await super().on_event(run_id, args), "summary": f"work {len(work)}"}

    sim.reply_script["m1"] = ["silent"]  # it arrives, but we never hear that it did
    async with Rig(tmp_path, sim, Counting, timing=FAST) as rig:
        sim.push("deliver", event_args(), message_id="m1", limit_s=2.4)
        second = await rig.reply_to("m1", count=2)
        await asyncio.sleep(3 * FAST.reply_again_s)
    assert sim.outputs("m1") == [second, second] and second["summary"] == "work 1"
    assert work == ["ev-1"]
    assert sim.copies["m1"] == 2  # "duplicate" is a final word too


async def test_expired_ends_the_sending(tmp_path: Path, sim: FakeSimHours) -> None:
    sim.reply_script["m1"] = ["swallow", "expired"]
    async with Rig(tmp_path, sim, timing=FAST) as rig:
        sim.push("status", message_id="m1", limit_s=0.2)
        await rig.reply_to("m1")
        await asyncio.sleep(4 * FAST.reply_again_s)
        assert sim.copies["m1"] == 2 and sim.copies_open == 0  # the swallowed copy is not left running


async def test_four_copies_at_most_and_an_end_after_the_deadline(tmp_path: Path, sim: FakeSimHours,
                                                                 caplog: pytest.LogCaptureFixture) -> None:
    sim.reply_script["m1"] = ["swallow"] * 99
    # Copies that hold on for longer than the four ticks, so that the limit of four is really reached.
    timing = replace(FAST, reply_copy_gives_up_s=0.45)
    async with Rig(tmp_path, sim, timing=timing) as rig:
        began = time.monotonic()
        sim.push("deliver", event_args(), message_id="m1", limit_s=0.6)
        await eventually(lambda: "not confirmed" in caplog.text)
        assert 0.7 < time.monotonic() - began < 1.2  # deadline 0.6 s, then 0.2 s more
        sent = sim.copies["m1"]
        await asyncio.sleep(4 * timing.reply_again_s)
        assert sim.copies["m1"] == sent and sim.copies_open == 0
        assert (await rig.call("status"))["state"] == "idle"  # the probe goes on
    assert sim.most_copies_open == 4
    assert sent > 4  # a copy that gave up made room for a new one


async def test_a_word_that_is_not_final_does_not_end_the_sending(tmp_path: Path, sim: FakeSimHours) -> None:
    sim.reply_script["m1"] = ["unknown", "ok"]
    async with Rig(tmp_path, sim, timing=FAST) as rig:
        sim.push("status", message_id="m1")
        await rig.reply_to("m1", count=2)
        await eventually(lambda: any(c.get("relay_said") == "duplicate" for c in rig.captures()))


async def test_an_item_that_looks_too_late_is_still_answered(tmp_path: Path, sim: FakeSimHours) -> None:
    # The relay's clock decides, not ours: with a wrong clock on this Mac we would otherwise never answer.
    async with Rig(tmp_path, sim, timing=FAST) as rig:
        sim.push("status", message_id="m1", limit_s=-60)
        assert (await rig.reply_to("m1"))["state"] == "idle"


async def test_a_hanging_poll_is_given_up_and_the_next_one_works(tmp_path: Path, sim: FakeSimHours) -> None:
    sim.hanging_polls = 4  # every poll of the first round hangs
    async with Rig(tmp_path, sim, timing=FAST) as rig:
        await eventually(lambda: sim.polls_open == 4)
        began = time.monotonic()
        assert (await rig.call("status"))["state"] == "idle"
        assert time.monotonic() - began < 2 * FAST.poll_gives_up_s


async def test_four_polls_at_once_that_wait_five_seconds(tmp_path: Path, sim: FakeSimHours) -> None:
    async with Rig(tmp_path, sim, timing=FAST) as rig:
        await rig.call("status")
        await eventually(lambda: sim.most_polls_open >= 4)
    assert sim.most_polls_open == 4 and sim.poll_waits == {5}


async def test_after_a_break_the_polls_are_back_soon(tmp_path: Path, sim: FakeSimHours) -> None:
    async with Rig(tmp_path, sim, timing=FAST) as rig:
        await rig.call("status")
        sim.relay_status = 503
        await asyncio.sleep(2.5)  # long enough for waits without a cap to have grown past two seconds
        sim.relay_status = 200
        began = time.monotonic()
        await rig.call("status")
        assert time.monotonic() - began < 0.5
