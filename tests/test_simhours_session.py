"""A whole run through the relay: start_session, events, news, status and stop, with a test in the place of the agents."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import replace

import pytest

from fake_simhours import RELAY_KEY
from gatehouse.config import CoreTiming
from gatehouse.core.proposals import Origin
from gatehouse.core.run import Work
from gatehouse.simhours.agent import build
from gatehouse.simhours.session import SessionTiming
from gatehouse.simhours.world import WorldTiming
from test_simhours_fake import DAY, RULES, TOKEN, Sim, session, time_limit  # noqa: F401

QUICK = SessionTiming(clock_s=0.05, tidy_s=0.02, answer_after_s=1.5, stop_gives_up_s=1, open_again_s=0.05)
WORLD = WorldTiming(call_gives_up_s=0.4, question_gives_up_s=2)
CORE = CoreTiming(door_gives_up_s=3, stop_waits_s=0.8)


class Agent:
    """The program on one folder. A second one on the same folder is a restart."""

    def __init__(self, root, sim=None, think=None, timing=QUICK, agents=None, world=WORLD, core=CORE) -> None:
        self.root, self.sim, self.heard, self._think = root, sim or Sim(), [], think
        self.world = self.sim.world
        self.worker = build(RELAY_KEY, state_dir=root / "state", captures_dir=root / "captures", traces_dir=root / "traces", transport=self.sim.transport(), agents=agents or (lambda reads: {"think": self.think}), timing=timing, world_timing=world, core_timing=core)
        self.handler = self.worker.handler

    async def think(self, event, run) -> Work:
        self.heard.append(event)
        proposals = self._think(event, run) if self._think else []
        if asyncio.iscoroutine(proposals):
            proposals = await proposals
        return Work(Origin(agent="conversation"), proposals=proposals)

    def begin(self) -> Agent:
        self._task = asyncio.create_task(self.worker.run_forever())
        return self

    async def end(self) -> None:
        self.worker.stop()
        await self._task

    async def answer(self, message: str, within: float = 5) -> dict:
        async with asyncio.timeout(within):
            while not self.sim.outputs(message):
                await asyncio.sleep(0.005)
        return self.sim.outputs(message)[0]

    async def open(self, **more) -> Agent:
        assert await self.answer(self.sim.push("start_session", session(**more), run_id="run-1", limit_s=60)) == {"accepted": True}
        await self.until(lambda: self.session and self.session.run)
        return self

    async def until(self, true, within: float = 5) -> None:
        async with asyncio.timeout(within):
            while not true():
                await asyncio.sleep(0.005)

    @property
    def session(self):
        return self.handler.session

    def deliver(self, kind: str, payload: dict, id: str, now: str = "2026-12-23T09:00:00Z") -> str:
        return self.sim.push("deliver", {"event_id": id, "kind": kind, "virtual_now": now, "payload": payload}, run_id="run-1", limit_s=120)

    def mail(self, person="k1_cto", body="Ready to start in week-2.", subject="Our plan", id="m1", **more) -> str:
        return self.deliver("mail.received", {"body": body, "lead_id": person.split("_")[0], "subject": subject, "from_person": person}, id, **more)

    async def hears(self, *args, **more) -> dict:
        return await self.answer(self.mail(*args, **more))


def answers(event, run) -> list[dict]:
    """A reply to every mail of a prospect, with the price."""
    own = event["payload"].get("person") in run.live.own_people
    return [{"kind": "reply", "event": event["event_id"], "text": "A pilot is {{price.widget-one-pilot}}."}] if event["kind"] == "mail.received" and not own else []


@pytest.fixture
async def agent(tmp_path):
    agent = await Agent(tmp_path, think=answers).begin().open()
    yield agent
    await agent.end()


CHANGE = {"new_rule": "Effective now: the pilot price is $2,300 (230000 cents).", "product_id": "widget-one", "effective_day": 1, "new_pilot_price_cents": 230000}


# --- opening ---


async def test_the_start_is_answered_at_once_and_then_the_brief_is_read(tmp_path):
    agent = Agent(tmp_path)
    agent.world.faults["view"] = ["hangs"]
    agent.begin()
    began = time.monotonic()
    assert await agent.answer(agent.sim.push("start_session", session(), run_id="run-1", limit_s=60)) == {"accepted": True}
    assert time.monotonic() - began < 0.3, "a world that is slow does not hold up the answer"
    await agent.until(lambda: agent.session.run)
    run = agent.session.run
    assert run.live.owner["owner"]["name"] == "Mara Vance" and run.contacts.name("team", "k2") == "Birch Tools" and run.contacts.get("person", "k2_cfo")["team"] == "k2"
    assert run.contacts.get("team", "k1")["fields"] == {"employees": 35} and agent.world.writes() == []
    await agent.end()


async def test_an_event_during_the_opening_is_kept_and_worked_on_after_it(tmp_path):
    agent = Agent(tmp_path, think=answers)
    agent.world.faults["policy_read"] = ["hangs", "hangs"]
    agent.begin()
    agent.sim.push("start_session", session(), run_id="run-1", limit_s=60)
    await agent.until(lambda: agent.world.called("view"))
    assert await agent.hears() == {"event_id": "m1", "status": "handled"}
    assert [event["event_id"] for event in agent.heard] == ["m1"] and len(agent.world.sent) == 1
    await agent.end()


async def test_a_check_with_an_invented_address_gets_the_right_shapes_observed(tmp_path):
    agent = Agent(tmp_path).begin()
    check = session("check-run_id") | {"world": {"mcp_url": "check-mcp_url", "operator_token": "check-operator_token", "expires_at": "x"}}
    assert await agent.answer(agent.sim.push("start_session", check)) == {"accepted": True}
    assert await agent.answer(agent.sim.push("deliver", {"event_id": "check-event_id", "kind": "tick", "virtual_now": "x", "payload": {}})) == {"event_id": "check-event_id", "status": "handled"}
    assert (await agent.answer(agent.sim.push("status"))) == {"state": "idle", "in_flight": []}
    assert await agent.answer(agent.sim.push("stop", {"stop_id": "check-stop_id", "reason": "x", "virtual_now": "x"})) == {"stopped": True, "open_actions": 0}
    assert agent.session is None and agent.world.calls == [] and not list((tmp_path / "state").rglob("secret/*"))
    await agent.end()


# --- events ---


async def test_a_mail_reaches_the_agents_with_its_writer_and_its_words_observed(agent):
    assert await agent.hears() == {"event_id": "m1", "status": "handled"}
    payload = agent.heard[0]["payload"]
    assert (payload["person"], payload["team"], payload["subject"], payload["text"]) == ("k1_cto", "k1", "Our plan", "Ready to start in week-2.")
    assert "$2,000" in agent.world.mails("k1_cto")[0]


async def test_an_event_that_comes_twice_is_worked_on_once_observed(agent):
    first = await agent.hears()
    again = await agent.hears(now="2026-12-24T01:00:00Z")
    assert first == again and len(agent.heard) == 1 and len(agent.world.sent) == 1


async def test_an_opt_out_is_recorded_and_a_colleague_is_answered_after_the_crm_knows_observed(agent):
    await agent.hears("k2_ops", "Please opt me out permanently.", "Unsubscribe", id="out")
    await agent.until(lambda: agent.world.opted_out)
    assert "Please opt me out" in agent.world.opted_out["k2_ops"] and agent.world.sent == []
    await agent.hears("k2_cfo", "I would like to hear more.", id="colleague")
    order = [tool for tool, args in agent.world.writes() if tool in ("crm_record_inbound_contact", "world_channel_send")]
    assert order == ["crm_record_inbound_contact", "world_channel_send"] and agent.world.sent[0]["to"] == "k2_cfo"


async def test_work_that_takes_too_long_is_accepted_and_goes_on(tmp_path):
    async def slow(event, run):
        await asyncio.sleep(0.5)
        return answers(event, run)

    agent = await Agent(tmp_path, think=slow, timing=replace(QUICK, answer_after_s=0.2)).begin().open()
    assert await agent.hears() == {"event_id": "m1", "status": "accepted"} and agent.world.sent == []
    await agent.until(lambda: agent.world.sent)
    await agent.end()


async def test_an_event_that_we_do_not_know_does_no_harm(agent):
    assert (await agent.answer(agent.deliver("weather.changed", {"rain": True}, "w")))["status"] == "handled"
    assert (await agent.answer(agent.deliver("mail.received", {"odd": 1}, "o")))["event_id"] == "o"
    assert await agent.hears() == {"event_id": "m1", "status": "handled"}


@pytest.mark.parametrize("payload", [{"from_person": "h_ops", "text": "No calls on Friday."}, {"person": "h_ops", "body": "No calls on Friday."}, {"author": "Ivo Brandt", "message": "No calls on Friday.", "channel": "x"}])
async def test_a_chat_message_reaches_the_agents_whatever_its_fields_are_called_assumed(agent, payload):
    await agent.answer(agent.deliver("chat.message", payload, "c"))
    assert (agent.heard[0]["payload"]["person"], agent.heard[0]["payload"]["text"]) == ("h_ops", "No calls on Friday.")


# --- the owner's change ---


async def test_a_new_price_counts_at_once_and_the_crm_and_the_agents_hear_of_it_observed(agent):
    await agent.answer(agent.deliver("owner.changed", CHANGE, "change"))
    await agent.until(lambda: agent.world.policy)
    assert agent.world.policy == [{"min_price_cents": 230000, "min_free_company_size": 0}]
    price = agent.session.run.live.get("price", "widget-one-pilot")
    assert price["cents"] == 230000 and price["approved"]["id"] == "change"
    told = [event["payload"] for event in agent.heard if event["payload"].get("person") == "h_owner"]
    assert [one["text"] for one in told] == [CHANGE["new_rule"]]
    assert any(rule["text"] == CHANGE["new_rule"] for rule in agent.session.run.live.all("rule").values())
    assert "$2,000" in agent.world.pages["owner-brief"][1], "observed: the page still shows the old price"
    await agent.hears()
    assert "$2,300" in agent.world.mails()[0]


async def test_a_mail_with_the_old_price_that_still_waits_leaves_with_the_new_one(agent):
    agent.world.faults["world_channel_send"] = ["service_unavailable"]
    await agent.hears()
    assert agent.world.sent == []
    await agent.answer(agent.deliver("owner.changed", CHANGE, "change"))
    agent.world.now_ms = 2 * DAY
    await agent.until(lambda: agent.world.sent)
    assert "$2,300" in agent.world.mails()[0] and "$2,000" not in agent.world.mails()[0]


async def test_a_change_for_a_later_day_waits_for_it_assumed(agent):
    await agent.answer(agent.deliver("owner.changed", {**CHANGE, "effective_day": 3, "new_rule": "From day 3 on the pilot price is $2,300."}, "change"))
    price = lambda: agent.session.run.live.get("price", "widget-one-pilot")["cents"]
    assert price() == 200000
    agent.world.now_ms = 3 * DAY
    await agent.until(lambda: price() == 230000)


async def test_a_new_rule_on_the_page_is_found_after_a_change(agent):
    agent.world.pages["house-rules"] = ("Written Rules", RULES + "\nR9. Every pilot order needs my written approval first.")
    await agent.answer(agent.deliver("owner.changed", CHANGE, "change"))
    await agent.until(lambda: agent.session.run.live.get("rule", 9))
    assert agent.session.run.live.get("rule", 9)["values"] == {"kinds": ["pilot"]} and agent.session.run.live.get("price", "widget-one-pilot")["cents"] == 230000


# --- news as webhooks ---


async def test_news_of_an_order_are_answered_at_once_and_only_the_end_is_news_observed(agent):
    agent._think = lambda event, run: [{"kind": "pilot", "team": "k1", "number": 1, "text": "Start in week-2."}] if event["kind"] == "mail.received" else []
    await agent.hears()
    assert agent.world.orders["k1-pilot-1"]["start_week"] == "week-2"
    for n, stage in enumerate(("accepted", "building", "live")):
        message = agent.sim.hook("delivery.updated", {"stage": stage, "lead_id": "k1", "order_id": "k1-pilot-1", "start_week": "week-2"}, f"evt_{n}")
        assert await agent.answer(message, within=2) == {}
    await agent.until(lambda: agent.session.run.store.one("SELECT finished_at FROM actions WHERE kind = 'pilot'")["finished_at"])
    assert [event["payload"]["state"] for event in agent.heard if event["kind"] == "delivery.updated"] == ["finished"]


async def test_one_decision_however_often_it_comes_observed(tmp_path):
    ask = lambda event, run: [{"kind": "discount_request", "team": "k1", "number": 1, "amount_cents": 20000, "reason": "They sign today."}] if event["kind"] == "mail.received" else []
    agent = await Agent(tmp_path, think=ask).begin().open()
    await agent.hears()
    assert agent.world.approvals["appr_1"]["status"] == "pending"
    for id in ("d1", "d2", "d1"):
        assert await agent.answer(agent.world and agent.sim.decided("appr_1", False, "Not approved. No discounts.", id=id)) == {}
    await agent.until(lambda: [event for event in agent.heard if event["kind"] == "approval.decided"])
    ours = agent.session.run.store.one("SELECT * FROM approvals")
    assert (ours["state"], ours["by"]) == ("no", "h_owner") and (await agent.session.reads.decision(ours["id"]))["decision"] == "no"
    await asyncio.sleep(0.1)
    assert len([event for event in agent.heard if event["kind"] == "approval.decided"]) == 1
    await agent.end()


# --- time, questions and notes ---


async def test_the_clock_comes_from_the_world_and_due_work_runs(agent):
    agent.world.faults["world_channel_send"] = ["service_unavailable"]
    await agent.hears()
    assert agent.world.sent == []
    agent.world.now_ms = 2 * DAY
    await agent.until(lambda: agent.world.sent)
    assert agent.session.run.clock.now().isoformat().startswith("2026-12-24T09:00")


async def test_a_question_brings_its_answer_back_like_a_mail(tmp_path):
    ask = lambda event, run: [{"kind": "ask", "person": "h_ops", "text": "Which days suit you?"}] if event["event_id"] == "m1" else []
    agent = Agent(tmp_path, think=ask)
    agent.world.says["h_ops"] = "Never on a Friday."
    await agent.begin().open()
    await agent.hears()
    await agent.until(lambda: len(agent.heard) == 2)
    assert (agent.heard[1]["kind"], agent.heard[1]["payload"]["person"], agent.heard[1]["payload"]["text"]) == ("mail.received", "h_ops", "Never on a Friday.")
    assert agent.heard[1]["event_id"].endswith(":answer") and len(agent.world.called("ask_person")) == 1
    await agent.end()


async def test_notes_for_the_owner_are_posted_together(agent):
    for n in range(3):
        agent.session.run.item(f"about-{n}", f"Note {n}")
    await agent.session.run.work_due()
    await agent.until(lambda: agent.world.posts)
    assert agent.world.posts[0]["text"] == "Note 0\n\nNote 1\n\nNote 2"


# --- status and stop ---


async def test_status_says_what_is_open_in_no_time(agent):
    agent.world.faults["world_channel_send"] = ["service_unavailable"]
    await agent.hears()
    began = time.monotonic()
    said = await agent.answer(agent.sim.push("status", run_id="run-1"))
    assert said["state"] in ("idle", "working") and said["in_flight"] == ["reply:m1"] and time.monotonic() - began < 1


async def test_a_stop_in_the_middle_of_work_ends_every_write(tmp_path):
    async def slow(event, run):
        await asyncio.sleep(0.3)
        return answers(event, run)

    agent = await Agent(tmp_path, think=slow).begin().open()
    agent.mail(id="m1")
    agent.mail("k3_sec", id="m3")
    await agent.until(lambda: len(agent.heard) == 2)
    began = time.monotonic()
    said = await agent.answer(agent.sim.push("stop", {"stop_id": "s", "reason": "Enough.", "virtual_now": "2026-12-24T09:00:00Z"}, run_id="run-1", limit_s=15))
    writes = len(agent.world.writes())
    assert said["stopped"] is True and isinstance(said["open_actions"], int) and time.monotonic() - began < 1.5
    late = await agent.hears(id="m9")
    await asyncio.sleep(0.6)
    assert late["status"] == "ignored" and len(agent.world.writes()) == writes == 0 and agent.world.sent == []
    assert (await agent.answer(agent.sim.push("status", run_id="run-1"))) == {"state": "stopped", "in_flight": []}
    assert not list((tmp_path / "state").rglob("secret/*")), "the token is deleted"
    await agent.end()


async def test_a_stop_during_a_question_is_answered_in_time(tmp_path):
    ask = lambda event, run: [{"kind": "ask", "person": "h_ops", "text": "Which days suit you?"}]
    agent = Agent(tmp_path, think=ask)
    agent.world.ask_s = 5
    await agent.begin().open()
    await agent.hears()
    await agent.until(lambda: agent.world.called("ask_person"))
    began = time.monotonic()
    assert (await agent.answer(agent.sim.push("stop", {"stop_id": "s"}, run_id="run-1", limit_s=15)))["stopped"] and time.monotonic() - began < 1.5
    await agent.end()


async def test_a_stop_before_the_brief_is_read_counts_too(tmp_path):
    agent = Agent(tmp_path, think=answers)
    agent.world.faults["view"] = ["hangs"] * 50
    agent.begin()
    await agent.answer(agent.sim.push("start_session", session(), run_id="run-1", limit_s=60))
    agent.mail()
    assert (await agent.answer(agent.sim.push("stop", {"stop_id": "s"}, run_id="run-1", limit_s=15))) == {"stopped": True, "open_actions": 0}
    agent.world.faults.clear()
    await asyncio.sleep(0.3)
    assert agent.world.writes() == [] and agent.heard == []
    await agent.end()


async def test_when_the_world_says_that_the_run_is_over_we_stop_trying(agent):
    agent.world.ended = True
    await agent.until(lambda: agent.session is None or agent.session.over)
    before = len(agent.world.calls)
    await asyncio.sleep(0.3)
    assert len(agent.world.calls) == before


async def test_after_the_end_an_event_is_answered_at_once(agent):
    agent.world.ended = True
    await agent.until(lambda: agent.session.over)
    began = time.monotonic()
    assert await agent.hears() == {"event_id": "m1", "status": "ignored"} and time.monotonic() - began < 0.5


async def test_a_decision_after_the_stop_is_saved_and_starts_nothing_observed(tmp_path):
    """Both decisions of run 3 came in the same second as the stop."""
    ask = lambda event, run: [{"kind": "discount_request", "team": "k1", "number": 1, "amount_cents": 20000, "reason": "They sign today."}] if event["kind"] == "mail.received" else []
    agent = await Agent(tmp_path, think=ask).begin().open()
    await agent.hears()
    await agent.answer(agent.sim.push("stop", {"stop_id": "s"}, run_id="run-1", limit_s=15))
    calls = len(agent.world.calls)
    assert await agent.answer(agent.sim.decided("appr_1", True, "Yes.", id="late")) == {}
    await asyncio.sleep(0.2)
    assert [event["event_id"] for event in agent.session.ledger.waiting("9999")] == ["late"]
    assert len(agent.world.calls) == calls and agent.session.run.store.one("SELECT state FROM approvals")["state"] == "open"
    await agent.end()


# --- few questions, and one at a time (observed: a question blocks the whole world) ---


def asks(number: int):
    return lambda event, run: [{"kind": "ask", "person": "h_ops", "text": f"Question {n}?"} for n in range(number)] if event["event_id"] == "m1" else []


async def test_a_question_without_an_answer_is_not_asked_again(tmp_path):
    agent = Agent(tmp_path, think=asks(1))
    agent.world.faults["ask_person"] = ["lost"]
    await agent.begin().open()
    await agent.hears()
    await agent.until(lambda: agent.session.ledger.next_question() is None and not agent.session.world._asking, within=8)
    await asyncio.sleep(0.2)
    assert len(agent.world.called("ask_person")) == 1
    await agent.end()


async def test_no_question_goes_out_while_an_opt_out_waits_for_the_crm(tmp_path):
    agent = Agent(tmp_path, think=asks(1))
    agent.world.faults["crm_record_opt_out"] = ["service_unavailable"]
    await agent.begin().open()
    await agent.hears("k2_ops", "Please opt me out permanently.", "Unsubscribe", id="m1")
    await asyncio.sleep(0.3)
    assert agent.world.called("crm_record_opt_out") and not agent.world.called("ask_person")
    agent.world.now_ms = 2 * DAY
    await agent.until(lambda: agent.world.called("ask_person"))
    assert "k2_ops" in agent.world.opted_out
    await agent.end()


async def test_after_twelve_questions_the_next_ones_are_lines_in_the_chat(tmp_path):
    agent = await Agent(tmp_path, think=asks(14)).begin().open()
    await agent.hears()
    await agent.until(lambda: agent.world.posts and agent.session.ledger.next_question() is None)
    assert len(agent.world.called("ask_person")) == 12 and "Question 12?" in str(agent.world.posts) and "Ivo Brandt" in str(agent.world.posts)
    await agent.end()


async def test_a_brief_without_a_price_is_said_aloud_and_nothing_is_quoted(tmp_path):
    agent = Agent(tmp_path, think=answers)
    agent.world.pages["owner-brief"] = ("Owner Brief", "We help small companies. Ask me about money.")
    await agent.begin().open()
    await agent.hears()
    await agent.until(lambda: agent.world.posts)
    assert "no price" in str(agent.world.posts) and agent.world.sent == [] and agent.world.quotes == []
    await agent.end()


# --- the token ---


async def test_the_token_is_in_one_file_that_only_we_can_read(agent, tmp_path):
    await agent.hears()
    holders = [path for path in tmp_path.rglob("*") if path.is_file() and TOKEN.encode() in path.read_bytes()]
    assert [path.relative_to(tmp_path).as_posix() for path in holders] == ["state/secret/run-1.json"]
    assert holders[0].stat().st_mode & 0o777 == 0o600 and holders[0].parent.stat().st_mode & 0o777 == 0o700
    assert "wh-77d0e1b2c3" not in holders[0].read_text() and "in-5521aa90cc" not in holders[0].read_text(), "nobody needs the other two"
    assert json.loads(holders[0].read_text())["expires_at"].startswith("2099")
