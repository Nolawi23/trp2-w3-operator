"""B6: the kill switch and the trace."""

from __future__ import annotations

import asyncio
import subprocess
import time

import pytest

from fake_simhours import DOOR_TOKEN
from gatehouse.config import CORE, REPO_ROOT, STATE_DIR, TRACES_DIR
from gatehouse.core.proposals import Origin
from gatehouse.doors.base import NotTaken
from gatehouse.transport import redaction
from market import Market, ask, call, mail, pilot, pipeline, reply


async def test_nothing_leaves_after_a_stop_and_everything_stays_open(market):
    event = await market.hears("marcus")
    market.doors["orders"].down = True
    await market.decides((await market.write(pilot("loomtide"))).approval, "yes")
    before = market.everything_sent()
    assert await market.run.stop("test") == 1
    market.doors["orders"].down = False
    for proposal in (mail("hanna"), reply(event), call("hanna"), pilot("fennel-labs"), pipeline("fennel-labs", event), ask()):
        assert (await market.write(proposal)).status in ("stopped", "waiting"), proposal["kind"]
    await market.later(days=2)
    assert market.everything_sent() == before
    assert market.action("pilot:loomtide:1")["state"] == "approved"
    assert await market.run.stop("again") == 7, "all seven are saved, none is finished"


async def test_only_the_owner_lifts_a_stop_and_the_saved_actions_go_on(market):
    await market.run.stop("test")
    await market.write(mail("hanna"))
    for by in ("rahel", "biniam", ""):
        assert await market.run.resume(by) is False
    assert market.sent() == []
    assert await market.run.resume("selam") is True
    assert len(market.sent()) == 1
    assert (await market.write(mail("marcus"))).status == "done"


async def test_an_approved_order_goes_on_once_after_the_resume(market):
    item = (await market.write(pilot("fennel-labs"))).approval
    await market.run.stop("test")
    await market.decides(item, "yes")
    await market.later(days=1)
    assert market.sent("orders") == [] and market.action("pilot:fennel-labs:1")["state"] == "approved"
    await market.run.resume("selam")
    assert len(market.sent("orders")) == 1, "the resume itself goes on with it"
    await market.later(days=1)
    assert len(market.sent("orders")) == 1


async def test_a_stopped_sim_hours_run_stays_stopped(tmp_path):
    market = await Market(tmp_path, sim_hours=True).open()
    await market.run.stop("test")
    assert await market.run.resume("selam") is False
    assert (await market.write(mail("hanna"))).status == "stopped"
    await market.close()
    market = await Market(tmp_path, sim_hours=True).open()
    assert (await market.write(mail("hanna"))).status == "stopped", "also after a restart"
    assert market.sent() == []
    await market.close()


async def test_what_arrives_after_a_stop_is_saved_and_an_opt_out_counts_after_the_resume(tmp_path):
    from test_events import answering

    market = await Market(tmp_path, think=answering(opt_outs=[{"person": "derek"}])).open()
    await market.run.stop("test")
    answer = await market.event("mail.received", {"mail_id": "m-1", "person": "derek", "text": "Stop."}, "e-1")
    assert answer["status"] == "ignored" and market.run.think.seen == [] and market.everything_sent() == []
    await market.run.resume("selam")
    assert market.run.think.seen == ["e-1"] and market.sent(to="derek") == []
    assert (await market.write(mail("derek"))).rule == 1
    await market.close()


async def test_ignored_stays_the_answer_after_the_resume(tmp_path):
    """Whoever sends an event again gets the first answer again, also when we have worked on the event since then."""
    from test_events import answering

    market = await Market(tmp_path, think=answering()).open()
    event = {"event_id": "e-1", "kind": "mail.received", "virtual_now": "2026-12-28T10:00:00Z", "payload": {"mail_id": "m-1", "person": "hanna", "text": "Hello"}}
    await market.run.stop("test")
    first = await market.run.handle_event(event)
    assert first == {"event_id": "e-1", "status": "ignored"}
    await market.run.resume("selam")
    assert market.run.think.seen == ["e-1"] and len(market.sent()) == 1, "the resume works on it"
    assert await market.run.handle_event(event) == first
    assert market.run.think.seen == ["e-1"] and len(market.sent()) == 1
    await market.close()


async def test_a_stop_while_a_mail_waits_for_its_turn_wins(market):
    """The first mail holds the lock. The second has passed every check and waits. Then the stop comes."""
    market.doors["mail"].slow_s = 0.1
    first, second = asyncio.create_task(market.write(mail("hanna"))), asyncio.create_task(market.write(mail("marcus")))
    await asyncio.sleep(0.03)
    await market.run.stop("test")
    assert (await first).status == "done", "it was on its way before the stop"
    assert (await second).status == "stopped"
    assert len(market.sent()) == 1


async def test_a_stop_during_a_slow_door_call_answers_after_it_and_nothing_comes_later(market):
    market.doors["mail"].slow_s = 0.15
    sending = asyncio.create_task(market.write(mail("hanna")))
    await asyncio.sleep(0.03)
    await market.run.stop("test")
    answered = time.time()
    await sending
    await asyncio.sleep(0.3)
    assert [m["at"] <= answered for m in market.doors["mail"].taken()] == [True]


async def test_the_real_limits_answer_a_stop_within_fifteen_seconds(tmp_path):
    """The only test with the real numbers: a door that would take 20 s."""
    assert CORE.door_gives_up_s < CORE.stop_waits_s < 15
    market = await Market(tmp_path, timing=CORE).open()
    market.doors["mail"].slow_s = 20
    sending = asyncio.create_task(market.write(mail("hanna")))
    await asyncio.sleep(0.05)
    started = time.monotonic()
    await market.run.stop("test")
    took = time.monotonic() - started
    assert 7 < took < 9.5, took
    assert (await sending).status in ("later", "stopped")
    assert market.sent() == []
    await market.close()


async def test_a_door_that_ignores_the_end_of_its_time_does_not_hold_a_stop_up(market):
    async def stubborn(message):
        for _ in range(20):
            try:
                await asyncio.sleep(0.1)
            except asyncio.CancelledError:
                pass
        return "late"

    market.doors["mail"].send = stubborn
    sending = asyncio.create_task(market.write(mail("hanna")))
    await asyncio.sleep(0.03)
    started = time.monotonic()
    await market.run.stop("test")
    assert time.monotonic() - started < 0.6
    await sending


async def test_every_step_is_one_line_in_the_trace(market):
    event = await market.hears("marcus")
    origin = Origin(agent="conversation", trigger=event, context=({"source": "thread", "size": 120},))
    await market.run.perform(reply(event, "One change costs {{price.per_change}}. {{no_discount}}"), origin)
    line = next(l for l in market.trace() if l.get("action") == f"reply:m-{event}")
    assert line["trigger"] == event and line["agent"] == "conversation" and line["agent_version"] == market.run.live.get("agent", "conversation")["version"]
    assert line["context"] == [{"source": "thread", "size": 120}]
    assert (line["tier"], line["rule"]) == ("act_and_tell", None) and line["reason"]
    assert line["versions"]["price per_change"] == 1 and line["versions"]["template no_discount"] == 1 and line["versions"]["rule 1"] == market.run.live.get("rule", 1)["version"]
    assert line["model"] is None and line["tokens"] is None and line["cost_cents"] is None
    assert line["virtual_time"].startswith("2026-12-28T09:00") and line["wall_time"]
    steps = [l["step"] for l in market.trace() if l.get("action") == f"reply:m-{event}"]
    assert steps[0] == "decided" and steps[-1] == "done"


@pytest.mark.parametrize("proposal, step", [(mail("derek"), "refused"), (mail("hanna", slots={"topic": "x", "observation": "only $5"}), "rewrite"), (pilot("fennel-labs"), "waiting")])
async def test_what_does_not_leave_is_in_the_trace_with_rule_and_reason(market, proposal, step):
    market.run.leave_alone(person="derek", because="in-1")
    await market.write(proposal)
    lines = [l for l in market.trace() if l["step"] == step]
    assert lines and lines[0]["reason"] and (step == "rewrite" or lines[0]["rule"])


async def test_a_door_token_never_reaches_a_trace(market, monkeypatch):
    """A service may repeat our token in its fault. The relay remembers every token that comes in, and here one comes in."""
    monkeypatch.setattr(redaction, "_known_secrets", set())
    redaction.remember_secrets_in({"door": {"token": DOOR_TOKEN}})

    async def refuses(message):
        raise NotTaken(f"401: the token {DOOR_TOKEN} is not valid here")

    market.doors["mail"].send = refuses
    assert (await market.write(mail("hanna"))).status == "later"
    [line] = [line for line in market.trace() if line["step"] == "later"]
    assert line["fault"] == "401: the token [REDACTED] is not valid here"
    assert DOOR_TOKEN not in (market.folder / "traces" / "week-1.jsonl").read_text(encoding="utf-8")


CLEANED = {  # what the service or the agent says -> the tokens that the doors hold, and what may be left of it
    "a token that looks like none": ("401: plum-7 is not valid", {"pipeline": ("plum-7",)}, "401: [REDACTED] is not valid"),
    "a token of another door": ("401: plum-7 is not valid", {"mail": ("plum-7",)}, "401: [REDACTED] is not valid"),
    "a token that starts like another one": ("401: plum-7-green is not valid", {"pipeline": ("plum-7", "plum-7-green")}, "401: [REDACTED] is not valid"),
    "a token that was read with its line end": ("401: plum-7 is not valid", {"pipeline": ("plum-7\n", "")}, "401: [REDACTED] is not valid"),
    "a token that no door holds": ("401: Bearer plum-7 is not valid", {}, "401: Bearer [REDACTED] is not valid"),
}


def files_with(market, word):
    """The files of the run and of its services that hold this word: the store with its log, the trace, and what the doors took."""
    return sorted(path.name for path in market.folder.rglob("*") if path.is_file() and word.encode() in path.read_bytes())


@pytest.mark.parametrize("said, held, left", CLEANED.values(), ids=CLEANED)
@pytest.mark.parametrize("asked", (False, True), ids=("at the sending", "at the question"))
async def test_a_token_in_the_error_of_a_service_is_saved_and_sent_nowhere(market, monkeypatch, said, held, left, asked):
    monkeypatch.setattr(redaction, "_known_secrets", set())
    event = await market.hears("hanna")
    for door, tokens in held.items():
        market.doors[door].tokens = tokens

    async def refuses(message):
        raise NotTaken(said)

    async def breaks(message):
        raise RuntimeError(said)

    service = market.doors["pipeline"]
    service.send, service.look_up = (breaks, breaks) if asked else (refuses, service.look_up)
    result = await market.write(pipeline("fennel-labs", event))
    assert result.status == "later" and left in result.reason
    for _ in range(4):
        await market.later(days=2)
    [item] = market.notes("item")
    assert left in item and any(left in text for text in market.sent(to="selam")), "the owner still hears what went wrong"
    assert any(left in (line.get("fault") or "") for line in market.trace())
    assert files_with(market, "plum-7") == []


@pytest.mark.parametrize("said, held, left", CLEANED.values(), ids=CLEANED)
async def test_a_token_in_the_error_of_an_agent_is_saved_and_sent_nowhere(tmp_path, monkeypatch, said, held, left):
    monkeypatch.setattr(redaction, "_known_secrets", set())

    async def breaks(event, run):
        raise RuntimeError(said)

    market = await Market(tmp_path, think=breaks).open()
    for door, tokens in held.items():
        market.doors[door].tokens = tokens
    with pytest.raises(RuntimeError):
        await market.hears("hanna")
    for _ in range(4):
        await market.later(days=2)
    first, last = market.notes("item")
    assert left in first and left in last and sum(left in text for text in market.sent(to="selam")) == 2
    assert [left in line["reason"] for line in market.trace() if line["step"] == "event failed"] == [True] * 5, "the first try and four more"
    assert files_with(market, "plum-7") == []
    await market.close()


def test_raw_traces_stay_out_of_the_repository():
    """They hold names and reasons. The folder `traces/` is only for the ones that somebody copies there on purpose."""

    def ignored(path):
        return subprocess.run(["git", "-C", str(REPO_ROOT), "check-ignore", "-q", str(path)]).returncode == 0

    assert TRACES_DIR == STATE_DIR / "traces"
    if (REPO_ROOT / ".git").exists():  # a copy of the code has none
        assert ignored(TRACES_DIR / "run-1.jsonl") and not ignored(REPO_ROOT / "traces" / "run-1.jsonl")


async def test_every_line_of_the_trace_has_the_same_fields(market):
    fields = {"step", "run", "trigger", "agent", "agent_version", "context", "model", "tokens", "cost_cents", "action", "tier", "rule", "reason", "versions", "virtual_time", "wall_time"}
    item = (await market.write(pilot("fennel-labs"))).approval
    await market.decides(item, "yes", id="d-1")
    await market.changes(id_="own-1", entry="price", id="per_change", set={"cents": 36000})
    await market.run.stop("test")
    await market.run.resume("selam")
    lines = market.trace()
    assert all(fields <= set(line) for line in lines)
    assert {"start", "event", "decided", "waiting", "decision", "owner change", "sending", "done", "stop", "resume"} <= {line["step"] for line in lines}
    [decision] = [line for line in lines if line["step"] == "decision"]
    assert (decision["trigger"], decision["approval"], decision["decision"], decision["by"], decision["reason"]) == ("d-1", item, "yes", "selam", None)
    [change] = [line for line in lines if line["step"] == "owner change"]
    assert change["trigger"] == "own-1" and "per_change" in change["what"]
