"""The program ends in the middle of a run and is started again with the same command. No second `start_session` comes."""

from __future__ import annotations

import asyncio
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from gatehouse.simhours import kept
from gatehouse.transport.store import ProbeStore
from test_simhours_fake import DAY, TOKEN, session, time_limit  # noqa: F401
from test_simhours_session import CHANGE, Agent, answers

UNSUBSCRIBE = ("k1_cto", "Please opt me out permanently.", "Unsubscribe")


@pytest.fixture
async def place(tmp_path):
    """Starts the program on one folder and one world, as often as a test wants."""
    began = []

    class Place:
        folder, secret = tmp_path, kept.file_of(tmp_path / "state", "run-1")

        async def first(self, think=answers, **more) -> Agent:
            began.append(Agent(tmp_path, think=think))
            return await began[-1].begin().open(**more)

        def again(self, think=answers, **options) -> Agent:
            began.append(Agent(tmp_path, began[0].sim, think=think, **options))
            return began[-1].begin()

        async def on(self, **options) -> Agent:
            """Started again, and at work."""
            agent = self.again(**options)
            await agent.until(lambda: agent.session and agent.session._ready)
            return agent

    yield Place()
    for agent in began:
        if not agent._task.done():
            await agent.end()


def stop(agent, **more) -> str:
    return agent.sim.push("stop", {"stop_id": "s", "reason": "Enough.", "virtual_now": "2026-12-24T09:00:00Z"}, run_id="run-1", limit_s=15, **more)


# --- it goes on ---


async def test_the_open_run_goes_on_without_a_new_start(place):
    one = await place.first()
    await one.hears()
    await one.end()
    two = await place.on()
    assert two.session.id == "run-1" and two.session.run.live.owner["owner"]["name"] == "Mara Vance"
    assert (await two.hears("k3_sec", "What do you sell?", id="m2"))["status"] == "handled"
    assert [one["to"] for one in two.world.sent] == ["k1_cto", "k3_sec"]


async def test_the_same_event_after_a_restart_has_the_same_answer_and_no_second_effect(place):
    one = await place.first()
    said = await one.hears()
    await one.end()
    two = await place.on()
    assert await two.hears() == said and len(two.world.sent) == 1 and two.heard == []


async def test_an_event_that_was_saved_and_not_worked_on_is_worked_on(place):
    async def for_ever(event, run):
        await asyncio.sleep(30)

    one = await place.first(for_ever)
    one.mail()
    await one.until(lambda: one.heard)
    await one.end()
    two = await place.on()
    await two.until(lambda: two.world.sent)
    assert [one["to"] for one in two.world.sent] == ["k1_cto"]


async def test_an_event_that_came_before_the_brief_was_read_is_not_lost(place):
    one = Agent(place.folder)
    one.world.faults["view"] = ["hangs"] * 50
    one.begin()
    await one.answer(one.sim.push("start_session", session(), run_id="run-1", limit_s=60))
    one.mail()
    await one.until(lambda: one.session.ledger.waiting("9999"))
    await one.end()
    one.world.faults.clear()
    two = Agent(place.folder, one.sim, think=answers).begin()
    await two.until(lambda: two.world.sent)
    await two.end()


async def test_what_waited_for_a_service_goes_out_after_the_restart(place):
    one = await place.first()
    one.world.faults["world_channel_send"] = ["service_unavailable"]
    await one.hears()
    assert one.world.sent == []
    await one.end()
    two = await place.on()
    two.world.now_ms = 2 * DAY
    await two.until(lambda: two.world.sent)
    assert len(two.world.sent) == 1


async def test_a_pause_and_an_approval_that_waits_are_still_there(place):
    ask = lambda event, run: [{"kind": "discount_request", "team": "k1", "number": 1, "amount_cents": 20000, "reason": "They sign today."}] if event["event_id"] == "m1" else []
    one = await place.first(ask)
    await one.hears()
    await one.hears("k3_sec", "We are heads down for the next two weeks. Please get back to us then.", id="m2")
    until = one.session.run.quiet_until("k3_sec")
    assert until and one.world.approvals["appr_1"]["status"] == "pending"
    await one.end()
    two = await place.on(think=ask)
    assert two.session.run.quiet_until("k3_sec") == until
    await two.answer(two.sim.decided("appr_1", False, "No discounts."))
    await two.until(lambda: two.session.run.store.one("SELECT state FROM approvals")["state"] == "no")
    assert len(two.world.approvals) == 1


async def test_a_change_of_the_owner_still_counts_and_the_old_page_brings_nothing_back(place):
    one = await place.first()
    await one.answer(one.deliver("owner.changed", CHANGE, "change"))
    rules = one.session.run.live.all("rule")
    await one.end()
    two = await place.on()
    assert two.session.run.live.get("price", "widget-one-pilot")["cents"] == 230000 and two.session.run.live.all("rule") == rules
    await two.hears()
    assert "$2,300" in two.world.mails()[0] and len(two.world.policy) == 1


async def test_a_rule_that_came_onto_a_page_while_we_were_down_is_found_with_the_change(place):
    one = await place.first()
    await one.end()
    title, text = one.world.pages["house-rules"]
    one.world.pages["house-rules"] = (title, text + "\nR9. Every pilot order needs my written approval first.")
    two = await place.on()
    assert two.session.run.live.get("rule", 9) is None, "only the owner's change makes a rule"
    await two.answer(two.deliver("owner.changed", CHANGE, "change"))
    assert two.session.run.live.get("rule", 9)["values"] == {"kinds": ["pilot"]}


async def test_a_start_that_was_cut_off_and_comes_again_opens_the_run_once(place):
    """The token was saved, and the answer never left."""
    one = await place.first()
    await one.end()
    with sqlite3.connect(place.folder / "state" / "simhours" / "relay.db") as db:
        db.execute("UPDATE replies SET reply = NULL")
    two = await place.on()
    before = two.session
    assert await two.answer(two.sim.push("start_session", session(), run_id="run-1", limit_s=60)) == {"accepted": True}
    await asyncio.sleep(0.1)
    assert two.session is before and not before._closed and (await two.hears())["status"] == "handled"


async def test_status_says_that_we_are_starting_again(place):
    one = await place.first()
    await one.end()
    one.world.faults["view"] = ["hangs"] * 50
    two = place.again()
    assert (await two.answer(two.sim.push("status", run_id="run-1")))["state"] == "restarting"
    two.world.faults.clear()
    await two.until(lambda: two.session._ready)
    assert (await two.answer(two.sim.push("status", run_id="run-1")))["state"] in ("idle", "working")


async def test_a_world_that_is_down_at_the_restart_costs_nothing(place):
    one = await place.first()
    await one.end()
    one.world.faults["view"] = ["hangs", "hangs"]
    two = await place.on()
    assert (await two.hears())["status"] == "handled" and len(two.world.sent) == 1


# --- what waited at the relay comes first ---


async def a_mail_that_waits(place) -> Agent:
    one = await place.first()
    one.world.faults["world_channel_send"] = ["service_unavailable"]
    await one.hears()
    await one.end()
    one.world.now_ms = 2 * DAY  # from now on it is due
    return one


async def slowly(place, **options) -> Agent:
    """Started again, and the relay hands out what waits only after a while. The world answers at once."""
    two = place.again(**options)
    two.sim.relay_status = 503
    await asyncio.sleep(0.3)
    two.sim.relay_status = 200
    return two


async def test_a_stop_that_came_while_we_were_down_counts_before_anything_leaves(place):
    one = await a_mail_that_waits(place)
    writes = len(one.world.writes())
    said = stop(one)
    two = await slowly(place)
    assert await two.answer(said, within=10) == {"stopped": True, "open_actions": 1}
    await asyncio.sleep(0.4)
    assert len(two.world.writes()) == writes and two.world.sent == [] and not place.secret.exists()


async def test_an_opt_out_that_came_while_we_were_down_counts_before_anything_leaves(place):
    one = await a_mail_that_waits(place)
    one.mail(*UNSUBSCRIBE, id="out")
    two = await slowly(place, think=None)
    await two.until(lambda: two.world.opted_out, within=10)
    await asyncio.sleep(0.2)
    assert two.world.sent == [] and two.world.blocked == []


async def test_nothing_leaves_as_long_as_the_relay_does_not_answer(place):
    one = await a_mail_that_waits(place)
    one.sim.relay_status = 503
    two = place.again()
    await asyncio.sleep(0.4)
    calls = len(two.world.writes())
    assert two.world.sent == []
    two.sim.relay_status = 200
    await two.until(lambda: two.world.sent, within=10)
    assert len(two.world.writes()) > calls


# --- a question that was under way ---

WHICH = "Which days suit you?"
ASKS = lambda event, run: [{"kind": "ask", "person": "h_ops", "text": WHICH}] if event["event_id"] == "m1" else []


async def killed_while_asking(place) -> Agent:
    """The question is noted as on its way, and nobody has seen an answer."""
    one = await place.first(ASKS)
    one.world.ask_s = 30
    one.mail()
    await one.until(lambda: one.world.called("ask_person"))
    await one.end()
    one.world.ask_s = 0
    return one


async def test_a_question_that_did_not_arrive_is_asked_after_the_restart(place):
    await killed_while_asking(place)
    two = await place.on(think=ASKS)
    await two.until(lambda: two.heard)
    assert len(two.world.transcript) == 3 and [event["payload"]["text"] for event in two.heard] == ["Everything is in the brief."]


async def test_an_answer_that_nobody_heard_is_found_and_the_question_is_not_asked_again(place):
    one = await killed_while_asking(place)
    one.world.wrote("person.asked", "h_ops", WHICH)
    one.world.wrote("person.replied", "h_ops", "Never on a Friday: we ship then.")
    one.world.wrote("person.asked", "h_owner", "Something else?")
    one.world.wrote("person.replied", "h_owner", "No.")
    two = await place.on(think=ASKS)
    await two.until(lambda: two.heard)
    await asyncio.sleep(0.2)
    assert [(event["payload"]["person"], event["payload"]["text"]) for event in two.heard] == [("h_ops", "Never on a Friday: we ship then.")]
    assert len(two.world.called("ask_person")) == 1 and two.session.ledger.next_question() is None


@pytest.mark.parametrize("seen", ["asked, no answer", "only the end of the transcript", "no transcript"])
async def test_in_doubt_nobody_is_asked_twice(place, seen):
    one = await killed_while_asking(place)
    if seen == "asked, no answer":
        one.world.wrote("person.asked", "h_ops", WHICH)
    elif seen == "no transcript":
        one.world.transcript = []
    else:
        one.world.transcript[0]["seq"] = 7
    two = await place.on(think=ASKS)
    await asyncio.sleep(0.3)
    row = two.session.ledger.question("run-1:ask:h_ops:1") or two.session.ledger._db.execute("SELECT * FROM outbox").fetchone()
    assert len(two.world.called("ask_person")) == 1 and row["done"], "nothing waits for it any more"


# --- what runs a second time after a crash ---


async def test_a_change_that_was_cut_off_makes_no_second_rule(place):
    one = await place.first()
    event = {"event_id": "change", "kind": "owner.changed", "virtual_now": None, "payload": CHANGE}
    one.session._counts_from_now_on(event)
    one.session.ledger.hear(event)
    await one.end()
    two = await place.on()
    await two.until(lambda: not two.session.ledger.waiting("9999"))
    rules = [rule["text"] for rule in two.session.run.live.all("rule").values()]
    assert rules.count(CHANGE["new_rule"]) == 1 and two.session.run.live.get("price", "widget-one-pilot")["version"] == 2 and len(two.world.policy) == 1


async def test_a_new_rule_on_a_page_is_not_lost_when_the_pages_were_the_last_thing_saved(place, monkeypatch):
    one = await place.first()
    title, text = one.world.pages["house-rules"]
    one.world.pages["house-rules"] = (title, text + "\nR9. Every pilot order needs my written approval first.")
    saved = one.session._save_rules
    monkeypatch.setattr(one.session, "_save_rules", lambda id, rules: saved(id, [rule for rule in rules if rule["id"] != 9]) if not any(rule["id"] == 9 for rule in rules) else (_ for _ in ()).throw(asyncio.CancelledError))
    one.deliver("owner.changed", CHANGE, "change")
    await one.until(lambda: len(one.world.called("policy_list")) == 2)
    await asyncio.sleep(0.1)
    await one.end()
    two = await place.on()
    await two.until(lambda: two.session.run.live.get("rule", 9))


# --- it does not go on ---


async def test_a_stopped_run_is_over_for_good(place):
    one = await place.first()
    await one.answer(stop(one))
    kept.save(place.secret, session()["world"])  # killed between the stop and the end of the file
    await one.end()
    calls = len(one.world.calls)
    two = place.again()
    await asyncio.sleep(0.3)
    assert two.session is None and len(two.world.calls) == calls and not place.secret.exists()
    assert (await two.answer(two.sim.push("status", run_id="run-1"))) == {"state": "stopped", "in_flight": []}
    assert (await two.hears(id="late"))["status"] == "ignored"
    assert await two.answer(stop(two)) == {"stopped": True, "open_actions": 0}


async def test_a_stop_that_was_cut_off_says_how_much_is_open(place):
    one = await a_mail_that_waits(place)
    store = ProbeStore(place.folder / "state" / "simhours" / "relay.db")
    store.stop_run("run-1")
    store.close()
    two = place.again()
    assert await two.answer(stop(two)) == {"stopped": True, "open_actions": 1} and two.session is None


async def test_a_start_for_a_stopped_run_opens_nothing(place):
    one = Agent(place.folder)
    one.begin()
    await one.answer(stop(one))
    await one.answer(one.sim.push("start_session", session(), run_id="run-1", limit_s=60))
    await asyncio.sleep(0.1)
    assert one.session is None and one.world.calls == [] and not place.secret.exists()
    await one.end()


async def test_an_expired_run_is_not_continued_and_a_new_one_can_begin(place):
    one = await place.first(world={**session()["world"], "expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat()})
    await one.end()
    kept.save(place.secret, {**session()["world"], "expires_at": "2026-12-25T00:00:00+00:00"})
    calls = len(one.world.calls)
    two = place.again()
    await asyncio.sleep(0.2)
    assert two.session is None and len(two.world.calls) == calls and not place.secret.exists()
    await two.answer(two.sim.push("start_session", session("run-2"), run_id="run-2", limit_s=60))
    await two.until(lambda: two.session and two.session._ready)
    assert two.session.id == "run-2" and [one.name for one in place.secret.parent.iterdir()] == ["run-2.json"]


async def test_a_run_that_ended_in_the_world_is_closed_and_a_new_one_can_begin(place):
    one = await a_mail_that_waits(place)
    writes = len(one.world.writes())
    one.world.ended = True
    two = place.again()
    await two.until(lambda: two.session and two.session.over)
    assert not place.secret.exists() and len(two.world.writes()) == writes
    two.world.ended = False
    await two.answer(two.sim.push("start_session", session("run-2"), run_id="run-2", limit_s=60))
    await two.until(lambda: two.session.id == "run-2" and two.session._ready)


async def test_a_new_run_takes_the_place_of_one_that_goes_on(place):
    one = await place.first()
    await one.end()
    one.sim.push("start_session", session("run-2"), run_id="run-2", limit_s=60)
    two = place.again()
    await two.until(lambda: two.session and two.session.id == "run-2" and two.session._ready)
    await two.end()
    three = await place.on()
    assert three.session.id == "run-2" and [one.name for one in place.secret.parent.iterdir()] == ["run-2.json"]


async def test_the_token_goes_to_no_other_address(place):
    one = await place.first()
    await one.end()
    kept.save(place.secret, {**session()["world"], "mcp_url": "https://somewhere.example/api/mcp"})
    asked = len(one.sim.requests)
    two = place.again()
    await asyncio.sleep(0.2)
    assert two.session is None and not place.secret.exists() and all("somewhere" not in url for url, *_ in two.sim.requests[asked:])


async def test_the_token_is_nowhere_else_after_a_restart(place, caplog):
    caplog.set_level("DEBUG")
    one = await place.first()
    await one.end()
    two = await place.on()
    await two.hears()
    await two.end()
    holders = [path for path in place.folder.rglob("*") if path.is_file() and TOKEN.encode() in path.read_bytes()]
    logged = [record for record in caplog.records if record.name.startswith("gatehouse") and TOKEN in record.getMessage()]
    assert logged == [] and holders == [place.secret]
