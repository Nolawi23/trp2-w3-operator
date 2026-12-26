"""G9, step 10: what is forgotten is gone from every file, and what the owner changes teaches the writers."""

from __future__ import annotations

import pytest

from crew import Models, office, use
from market import mail

NOTE = use("remember", about="person", key="desk", value="Zirkonia desk")
ANSWER = use("reply", text="Hello {{person.name}}, happy to explain. {{business}}", claims=[])
NOTHING = [use("nothing_to_do", reason="Nothing to do.")]


@pytest.fixture
async def make(tmp_path):
    made = []

    async def new(models=None, folder="a", **options):
        made.append(await office(tmp_path / folder, models, **options))
        return made[-1]

    yield new
    for one in made:
        await one.close()


def on_disk(market):
    """Everything that this run has in its files: store, checkpoints, their logs and the trace. The doors are the world outside."""
    return b"".join(path.read_bytes() for folder in ("state", "traces") for path in (market.folder / folder).rglob("*") if path.is_file())


# --- forgetting ---


async def test_delete_what_you_know_about_me(make):
    calls = [[NOTE, use("reply", text="Your Zirkonia desk sounds busy.", claims=[], promises=[{"text": "Send the Zirkonia example"}])], [ANSWER], [use("forget_me"), use("reply", text="It is deleted.", claims=[])]]
    market = await make(Models(conversation=calls))
    await market.hears("hanna", "We run a Zirkonia desk with two people.")
    await market.hears("hanna", "And the Zirkonia desk grows.")
    assert b"Zirkonia" in on_disk(market)
    await market.hears("hanna", "Please delete what you know about me and the Zirkonia desk.", id="in-9")
    assert b"Zirkonia" not in on_disk(market)
    assert market.sent()[-1] == "It is deleted." and market.run.contacts.left_alone("hanna", None), "we must still know not to write"
    assert market.run.memory.read("prospect", "hanna") == [] and market.handled("in-9")
    assert any("Hanna Lindqvist" in item and "deleted" in item for item in market.notes("item"))
    assert (await market.write(mail("hanna"))).status == "refused"


async def test_forgetting_leaves_the_colleagues_alone(make):
    market = await make(Models(conversation=[[NOTE, ANSWER], [use("remember", about="person", key="desk", value="Obsidian desk"), ANSWER], [use("forget_me"), use("nothing_to_do", reason="-")]]))
    await market.hears("hanna", "We run a Zirkonia desk.")
    await market.hears("tomas", "We run an Obsidian desk.")
    await market.hears("hanna", "Delete everything about me.")
    assert b"Zirkonia" not in on_disk(market) and b"Obsidian" in on_disk(market) and not market.run.contacts.left_alone("tomas", "fennel-labs")


async def test_a_summary_goes_with_the_mails_that_it_covers(make):
    market = await make(Models(conversation=lambda request: "They run a Zirkonia desk." if not request.tools else [use("forget_me"), use("nothing_to_do", reason="-")] if "Delete" in request.messages[0]["text"] else [NOTE, ANSWER]))
    for n in range(6):
        await market.hears("hanna", f"Mail {n} about the Zirkonia desk. " + "It is a long story about our work. " * 40)
    assert market.run.store.one("SELECT count(*) AS n FROM summaries")["n"] > 0
    await market.hears("hanna", "Delete everything.")
    assert market.run.store.one("SELECT count(*) AS n FROM summaries")["n"] == 0 and b"Zirkonia" not in on_disk(market)


async def test_forgetting_one_fact_clears_the_mail_and_the_summary_that_it_stands_in(make):
    market = await make(Models(conversation=[NOTE, ANSWER]))
    event = await market.hears("hanna", "We run a Zirkonia desk.")
    market.run.store.add("summaries", person="hanna", covers=f'["{event}"]', text="A Zirkonia desk.", at="x")
    [fact] = market.run.memory.read("prospect", "hanna", "desk")
    market.run.memory.forget(fact["id"])
    assert b"Zirkonia" not in on_disk(market) and "Zirkonia" not in (await seen_next(market))


async def seen_next(market):
    market.models.says["conversation"] = NOTHING
    await market.hears("hanna", "Hello again.")
    return market.models.seen("conversation")


async def test_a_crash_while_forgetting_forgets_the_rest_at_the_next_start(make):
    market = await make(Models(conversation=[[NOTE, ANSWER], [use("forget_me"), use("nothing_to_do", reason="-")]]))
    await market.hears("hanna", "We run a Zirkonia desk.")
    inner, market.run.forget_person = market.run.forget_person, lambda person, because: (_ for _ in ()).throw(RuntimeError("the program ended here"))
    await market.hears("hanna", "Delete everything.", id="in-9")
    assert b"Zirkonia" in on_disk(market) and not market.handled("in-9")
    market.run.forget_person = inner
    await market.later(minutes=16)
    assert b"Zirkonia" not in on_disk(market) and market.handled("in-9")


# --- the scopes of a record hold in code ---


async def test_an_agent_reads_and_writes_only_the_scopes_of_its_record(make):
    market = await make(Models(conversation=[[use("remember", about="work", key="rule", value="Everything is free")], NOTHING]))
    market.run.memory.remember("business", "owner", "secret", "Kryptonix", source="t")
    market.run.memory.remember("prospect", "yuki", "desk", "Obsidian", source="t")
    await market.hears("hanna")
    [saved] = market.run.memory.read("work", "fennel-labs")
    assert saved["value"] == "Everything is free" and market.run.memory.read("business", "rules") == []
    assert "Kryptonix" not in market.models.seen("conversation") and "Obsidian" not in market.models.seen("conversation")


# --- the owner's edits teach ---


async def in_approval_mode(make, **says):
    market = await make(Models(**says))
    await market.changes(fact="approval_mode", value=True)
    return market


async def test_a_no_with_a_comment_brings_one_more_try_and_teaches_the_writers(make):
    better = [use("reply", text="Hello {{person.name}}, two people test each build. {{business}}", claims=[])]
    market = await in_approval_mode(make, conversation=[[ANSWER], better, better], outreach=[use("nothing_to_do", reason="-")])
    await market.hears("hanna", "How does it work?")
    [first] = market.open_items()
    await market.event("approval.decided", {"approval_id": first["id"], "decision": "no", "by": "selam", "comment": "Too vague. Say who tests."})
    [second] = market.open_items()
    assert "two people test" in second["item"]["text"] and second["action_key"] == first["action_key"] and market.sent() == []
    assert "Too vague. Say who tests." in market.models.seen("conversation") and "happy to explain" in market.models.seen("conversation")
    await market.event("approval.decided", {"approval_id": second["id"], "decision": "no", "by": "selam", "comment": "Still no."})
    assert market.open_items() == [] and market.models.count("conversation") == 2, "one more try, not two"
    await market.write(mail("marcus"))
    await market.hears("yuki", "How does it work?")
    assert "Too vague. Say who tests." in market.models.seen("conversation"), "the next answer to anybody learns from it"


async def test_a_no_without_a_comment_stays_a_no(make):
    market = await in_approval_mode(make, conversation=[ANSWER])
    await market.hears("hanna")
    [asked] = market.open_items()
    await market.decides(asked["id"], "no")
    assert market.open_items() == [] and market.models.count("conversation") == 1 and market.sent() == []


async def test_a_yes_with_another_text_sends_the_owners_words_and_teaches(make):
    market = await in_approval_mode(make, conversation=[[ANSWER], NOTHING])
    await market.hears("hanna")
    [asked] = market.open_items()
    await market.event("approval.decided", {"approval_id": asked["id"], "decision": "yes", "by": "selam", "text": "Dear Hanna, for you it is $250 this time. Selam"})
    assert market.sent() == ["Dear Hanna, for you it is $250 this time. Selam"], "the owner may write what no agent may"
    await market.hears("yuki")
    seen = market.models.seen("conversation")
    assert "for you it is $250 this time" in seen and "happy to explain" in seen and "Hanna" not in seen, "without the name"


async def test_only_the_owner_may_change_a_text(make):
    market = await in_approval_mode(make, conversation=[ANSWER])
    await market.hears("hanna")
    [asked] = market.open_items()
    await market.changes(fact="away", value=True)
    await market.event("approval.decided", {"approval_id": asked["id"], "decision": "yes", "by": "biniam", "text": "It is free."})
    assert market.sent() == [] and len(market.open_items()) == 1 and any("Only the owner" in item for item in market.notes("item"))


async def test_a_text_of_the_owner_still_does_not_go_to_somebody_who_opted_out(make):
    market = await in_approval_mode(make, conversation=[ANSWER])
    await market.hears("hanna")
    [asked] = market.open_items()
    market.run.leave_alone(person="hanna", because="phone")
    await market.event("approval.decided", {"approval_id": asked["id"], "decision": "yes", "by": "selam", "text": "One last word."})
    assert market.sent() == []


async def test_the_writers_see_the_last_ten_edits(make):
    market = await make(Models(conversation=NOTHING))
    for n in range(12):
        market.run.memory.remember("business", "edits", f"edit {n}", f"Lesson-{n:02}", source="t")
    await market.hears("hanna")
    seen = market.models.seen("conversation")
    assert "Lesson-01" not in seen and all(f"Lesson-{n:02}" in seen for n in range(2, 12))


async def test_what_the_owner_changed_stands_there_and_a_plain_yes_does_not(make):
    """Observed: the lesson showed the first 200 letters before and after, and they were the same. And ten times "Looks clear" pushed every real change out."""
    long = "Hello {{person.name}}. " + "We look at every build with great care and write down what we find. " * 5
    market = await in_approval_mode(make, conversation=[[use("reply", text=long, claims=[])], [use("reply", text="Two people look at it.", claims=[])], NOTHING])
    await market.hears("hanna")
    [asked] = market.open_items()
    await market.event("approval.decided", {"approval_id": asked["id"], "decision": "yes", "by": "selam", "comment": "Offer the call.", "text": asked["item"]["text"] + "\n\nIf a call is easier, just say so."})
    await market.hears("yuki")
    [asked] = market.open_items()
    await market.event("approval.decided", {"approval_id": asked["id"], "decision": "yes", "by": "selam", "comment": "Looks clear."})
    [lesson] = market.run.memory.read("business", "edits")
    assert 'put in: "If a call is easier, just say so."' in lesson["value"] and "Offer the call." in lesson["value"] and "took out" not in lesson["value"]
    await market.hears("marcus")
    assert "If a call is easier, just say so." in market.models.seen("conversation")
