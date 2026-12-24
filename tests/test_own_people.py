"""The owner, the stand-in and the staff work with us: mail to them stays in the house, and they are never prospects."""

from __future__ import annotations

import asyncio

import pytest

from gatehouse.core.proposals import Origin
from gatehouse.core.run import Work
from market import Market, ask, discount, reply
from test_rules import changed_registry, new_rule


def contacts(market):
    return {row["id"] for row in market.run.store.every("SELECT id FROM contacts WHERE kind = 'person'")}


@pytest.mark.parametrize("person, name", [("selam", "Selam Tesfaye"), ("biniam", "Biniam Haile"), ("rahel", "Rahel Mekonnen")])
async def test_a_reply_to_them_goes_out_at_once_also_in_approval_mode(market, person, name):
    await market.changes(fact="approval_mode", value=True)
    before = contacts(market)
    event = await market.hears(person, "Which stack does Quayside use, and how many claims do they have?")
    result = await market.write(reply(event, "Hello {{person.name}}, they use PHP, and 120 claims wait."))
    assert result.status == "done" and market.action(result.key)["tier"] == "act"
    assert market.sent(to=person) == [f"Hello {name}, they use PHP, and 120 claims wait."]
    assert market.open_items() == [] and market.notes("told") == [], "nobody is asked, and nobody has to be told"
    assert contacts(market) == before, "they are no prospects"
    assert (await market.write(reply(event, "Another answer."))).key == result.key and len(market.sent(to=person)) == 1
    assert (await market.write(reply(await market.hears("hanna"), "Hello."))).status == "waiting", "a prospect still waits"


async def test_what_they_read_is_still_checked(market):
    event = await market.hears("selam", "What do we tell Loomtide?")
    for typed in ("We could offer $250.", "Let us give them 10% off.", "It is {{price.made_up}}."):
        assert (await market.write(reply(event, typed))).status == "rewrite", typed
    assert market.sent(to="selam") == []


async def test_the_kill_switch_holds_for_them_too(market):
    event = await market.hears("selam", "Is everything all right?")
    await market.run.stop("test")
    assert (await market.write(reply(event, "Yes."))).status == "stopped"
    assert market.sent(to="selam") == []


async def test_no_rule_about_contacts_counts_their_mail(tmp_path):
    files = changed_registry(tmp_path, "rules.yaml", lambda rules: rules.append(new_rule(13, "max_per_week", count=1, per="business", kinds=["reply"])))
    market = await Market(tmp_path, files=files).open()
    for _ in range(3):
        assert (await market.write(reply(await market.hears("selam", "And now?")))).status == "done"
    assert (await market.write(reply(await market.hears("hanna")))).status == "done", "mail inside the house does not use the limit up"
    assert (await market.write(reply(await market.hears("yuki")))).rule == 13
    await market.close()


async def test_an_unread_mail_of_theirs_holds_nothing_back(tmp_path):
    may_read = asyncio.Event()

    async def think(event, run):
        if event["event_id"] == "in-2":
            await may_read.wait()
        return Work(Origin(agent="conversation", trigger=event["event_id"]))

    market = await Market(tmp_path, think=think).open()
    await market.hears("selam", "How many calls do we have?", id="in-1")
    reading = asyncio.create_task(market.hears("selam", "One more thing.", id="in-2"))
    await asyncio.sleep(0.01)
    assert (await market.write(reply("in-1", "Two calls."))).status == "done"
    may_read.set()
    await reading
    await market.close()


async def test_they_are_never_added_as_prospects_and_cannot_opt_out(market):
    before = contacts(market)
    market.run.add_person("selam", None, "Selam Tesfaye", "selam@gatehouse.example")
    event = await market.hears("rahel", "Stop writing to me about Loomtide.")
    market.run.leave_alone(person="rahel", because=event)
    assert contacts(market) == before
    [item] = market.notes("item")
    assert "Rahel Mekonnen" in item and event in item, "the owner hears of it"
    assert (await market.write(reply(event, "I will ask Biniam."))).status == "done"
    assert (await market.write(ask("rahel", "Who takes over from you, {{person.name}}?"))).status == "done"
    assert market.sent(to="rahel")[-1] == "Who takes over from you, Rahel Mekonnen?"


async def test_a_mail_of_theirs_that_nobody_could_read_is_named_without_the_talk_about_silence(tmp_path):
    async def think(event, run):
        raise RuntimeError("the model gave no answer")

    market = await Market(tmp_path, think=think).open()
    with pytest.raises(RuntimeError):
        await market.hears("rahel", "Tuesday suits the owner.")
    [item] = market.notes("item")
    assert "from Rahel Mekonnen" in item and "we do not write to" not in item
    await market.close()


async def test_who_belongs_to_them_is_an_entry(market):
    event = await market.hears("derek", "I work for Gatehouse now.")
    assert (await market.write(reply(event, "Good to know."))).status == "done" and len(market.notes("told")) == 1
    await market.changes(entry="owner", id="gatehouse", set={"staff": [{"id": "derek", "name": "Derek Shaw"}]})
    await market.changes(fact="approval_mode", value=True)
    assert (await market.write(reply(await market.hears("derek", "Hello again."), "Welcome."))).status == "done"
    assert (await market.write(discount("quayside-freight"))).status == "waiting"
    assert (await market.write(ask("rahel"))).status == "refused", "she left"
