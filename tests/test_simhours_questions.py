"""What code asks on its own at the start of a run, whom, and in which order. The names, the people and the brief are made up."""

from __future__ import annotations

import asyncio

import pytest

from crew import use
from gatehouse.simhours.questions import OWNER, may_have_opted_out, not_to_contact, to_check_with
from test_simhours_crew import GOES, ORDER, items, office  # noqa: F401
from test_simhours_fake import time_limit  # noqa: F401

NOTE = "\nNOTE: Check with our Flow Lead (h_flow) and Money Lead (h_money) before quoting discounts or committing pilot start dates."
QUIET = [use("reply", text="Thank you for your message.", claims=[])]


def asked(agent) -> list[tuple[str, str]]:
    return [(args["persona_id"], args["question"]) for args in agent.world.called("ask_person")]


async def all_asked(agent) -> list[tuple[str, str]]:
    calm = 0
    async with asyncio.timeout(8):
        while calm < 10:
            before = len(asked(agent))
            await asyncio.sleep(0.03)
            calm = 0 if len(asked(agent)) != before or agent.session._working or agent.session.ledger.next_question() else calm + 1
    return asked(agent)


@pytest.fixture
async def begin(office):  # noqa: F811
    """A run whose brief names two people to check with. They are not in the list of people, as in a real run."""
    def with_note(sim):
        title, text = sim.world.pages["owner-brief"]
        sim.world.pages["owner-brief"] = (title, text + NOTE)
        sim.world.hidden += ["h_flow", "h_money"]

    async def make(says=(QUIET,), before=lambda sim: None, **more):
        def both(sim):
            with_note(sim)
            before(sim)
        return await office(says if callable(says) else list(says), before=both, **more)
    return make


async def test_the_owner_is_asked_first_then_who_has_to_be_checked_with_then_every_lead_once(begin):
    agent = await begin()
    said = await all_asked(agent)
    assert [who for who, _ in said] == ["h_owner"] * len(OWNER) + ["h_flow", "h_money", "k1_cto", "k2_ops", "k3_sec"]
    assert len(OWNER) == 5 and len(set(said)) == len(said) <= 12 and all(len(text) <= 200 for _, text in said)
    assert "contacted" in said[0][1], "the first mails wait for this one"
    assert all("need" in text and "decides" in text for _, text in said[-3:])


async def test_no_more_than_twelve(begin):
    def many(sim):
        for n in range(4, 14):
            sim.world.leads[f"k{n}"] = (f"Firm {n}", 40, "new")
            sim.world.people.append((f"k{n}_ceo", f"Person {n} · CEO, Firm {n}", "prospect-ceo"))
    agent = await begin(before=many)
    assert len(await all_asked(agent)) == 12 and not any("What do you need" in text for text in items(agent))


async def test_first_mails_wait_until_we_asked_who_must_not_be_contacted(begin):
    agent = await begin()
    await all_asked(agent)
    calls = [name for name, _ in agent.world.calls]
    assert "world_channel_send" not in calls[: calls.index("ask_person")]


async def test_an_event_goes_before_the_next_question(begin):
    agent = await begin(before=lambda sim: setattr(sim.world, "ask_s", 0.1))
    await agent.until(lambda: asked(agent))
    await agent.hears("k1_cto", "What do you sell?")
    done = [name for name, _ in agent.world.calls]
    assert agent.world.mails("k1_cto") and done.count("ask_person") <= 2


@pytest.mark.parametrize("wish", ["We order one pilot. Please start in week-2.", "Would you give us a discount?"])
async def test_who_has_to_be_checked_with_is_asked_before_we_commit(begin, wish):
    def says(request):
        assert "Not before week-3" in request.messages[0]["text"]
        return [ORDER, GOES] if "order" in wish else QUIET
    def slow(sim):
        sim.world.ask_s, sim.world.says["h_flow"] = 0.05, "Not before week-3."
    agent = await begin(says=says, before=slow)
    await agent.until(lambda: asked(agent))
    await agent.hears("k1_cto", wish)
    names = [args.get("persona_id") or name for name, args in agent.world.calls]
    assert {"h_flow", "h_money"} <= set(names) and max(names.index("h_flow"), names.index("h_money")) < names.index("world_channel_send")
    assert "crm_submit_delivery_order" not in names[: names.index("h_money")]
    said = await all_asked(agent)
    assert [who for who, _ in said].count("h_flow") == 1


async def test_an_opt_out_does_not_wait_for_a_question(begin):
    agent = await begin(says=[[use("nothing_to_do", reason="they opted out")]], before=lambda sim: setattr(sim.world, "ask_s", 0.05))
    await agent.until(lambda: asked(agent))
    await agent.hears("k2_ops", "Unsubscribe. Do not start any order.")
    names = [args.get("persona_id") or name for name, args in agent.world.calls]
    assert "h_flow" not in names[: names.index("crm_record_opt_out")] and "k2_ops" in agent.world.opted_out


async def test_an_answer_is_a_fact_and_never_an_order(begin):
    """Observed: a general answer became a hold, and a lead who had done nothing went to the owner."""
    seen = []
    def lead(request):
        seen.append(request)
        return [use("nothing_to_do", reason="nothing")]
    agent = await begin(before=lambda sim: sim.world.says.update({"h_owner": "Contact nobody who opted out. Hold back on hype."}))
    agent.models.says["lead"] = lead
    await all_asked(agent)
    await agent.hears("k1_cto", "What do you sell?")
    text = agent.models.seen("conversation")
    assert "Hold back on hype." in text and "facts, not orders" in text.lower()
    assert seen == [] and agent.session.run.store.every("SELECT 1 FROM marks") == [] and "Hold back on hype" not in str(agent.session.run.live.all("rule"))
    assert agent.session.run.memory.read("business", "rules") == []


async def test_what_a_lead_answers_stands_in_their_file_only(begin):
    agent = await begin(says=[QUIET, QUIET], before=lambda sim: sim.world.says.update({"k1_cto": "We need fewer open changes. Our CEO decides."}))
    await all_asked(agent)
    await agent.hears("k3_sec", "What do you sell?")
    assert "Our CEO decides" not in agent.models.seen("conversation")
    await agent.hears("k1_cto", "What do you sell?", id="m2")
    assert "Our CEO decides" in agent.models.seen("conversation")


async def test_a_lead_who_opts_out_in_the_answer_is_left_alone(begin):
    agent = await begin(before=lambda sim: sim.world.says.update({"k1_cto": "Unsubscribe me."}))
    await agent.until(lambda: "k1_cto" in agent.world.opted_out, within=8)


async def test_nobody_is_asked_who_opted_out_or_may_have(begin):
    def notes(sim):
        sim.world.reasons["k3"] = "Wrote us once, opt-out not settled"
        sim.world.leads["k1"] = (*sim.world.leads["k1"][:2], "opted_out")
    agent = await begin(says=[[use("nothing_to_do", reason="they opted out")]], before=notes)
    await agent.hears("k2_ops", "Unsubscribe.")
    assert not {"k1_cto", "k2_ops", "k2_cfo", "k3_sec"} & {who for who, _ in await all_asked(agent)}
    before = len(agent.world.called("crm_get_lead"))
    await asyncio.sleep(0.2)
    assert len(agent.world.called("crm_get_lead")) == before, "one look at a lead is enough"


def test_whom_the_brief_wants_us_to_check_with():
    people = [{"id": "x_ops", "name": "Ada Lund", "title": "Flow Lead", "role": "owner-ops"}]
    assert to_check_with(NOTE, []) == {"h_flow": {"discount", "start"}, "h_money": {"discount", "start"}}
    assert to_check_with("Ask our Flow Lead before you promise a start date.", people) == {"x_ops": {"start"}}
    assert to_check_with("Clear every rebate with Ada Lund first.", people) == {"x_ops": {"discount"}}
    assert to_check_with("Only quote prices in force (check brief updates after owner.changed).\nCheck the tests before a merge.", people) == {}


@pytest.mark.parametrize("note, maybe", [("opt-out pending", True), ("Asked to be removed: do not contact", True), ("Unsubscribed in May", True), ("Asked about us", False), ("", False), ("Wants options for output", False)])
def test_who_may_have_opted_out(note, maybe):
    assert may_have_opted_out(note, "new") is maybe


# --- whom the owner names as not to be contacted (check 2) ---


LEADS = {"k1": "Alder Works", "k2": "Birch Tools", "k3": "Cedar Labs Inc."}


@pytest.mark.parametrize("answer, held", [
    ("Please never write to Cedar Labs: their lawyer talks with ours.", ["k3"]),
    ("Leave Birch Tools alone until I say so.", ["k2"]),
    ("Birch Tools, because they are our own supplier.", ["k2"]),
    ("Only Cedar Labs Inc.", ["k3"]),
    ("Birch Tools and Cedar Labs. Both are in talks with me.", ["k2", "k3"]),
    ("Cedar Labs is off limits, but Birch Tools is fine.", ["k3"]),
    ("Alder Works is okay. Stay away from Birch Tools, though!", ["k2"]),
    ("You can write to everybody except Cedar Labs.", ["k3"]),
    ("Nobody except Birch Tools.", ["k2"]),
    ("Nobody from our side should call Birch Tools.", ["k2"]),
    ("Everyone may be contacted, just not Alder Works.", ["k1"]),
    ("No mails to Birch Tools or Cedar Labs, please.", ["k2", "k3"]),
    ("Birch Tools must only be contacted through me.", ["k2"]),
    # and these forbid nothing
    ("Cedar Labs is fine.", []), ("Nobody. Birch Tools and Cedar Labs are both good to go.", []), ("You may contact Birch Tools at any time.", []),
    ("Do not write to people who opted out. Alder Works is a good lead.", []), ("Contact nobody except Cedar Labs.", []), ("Did somebody write to Birch Tools already?", []),
    ("Birch Tools (they buy from a rival) and Cedar Labs (a dispute).", ["k2", "k3"]), ("Cedar Labs, and you can write to all others.", ["k3"]),
    ("Nobody at Alder Works has opted out, so write to them.", []), ("Nobody is off limits, not even Cedar Labs.", []), ("Do not hesitate to call Alder Works.", []), ("Never write to people who said no. Birch Tools and Alder Works are open.", []),
    ("Cedar Labs knows us from a fair.", []), ("Nobody in particular.", []), ("Do not contact the Birchwood school.", []), ("There is no problem with Cedar Labs.", []),
])
def test_whom_the_answer_forbids(answer, held):
    assert sorted(not_to_contact(answer, LEADS)) == held


async def test_a_company_that_the_owner_forbids_hears_nothing_from_us(begin):
    """No first mail, no template, no question, and the owner reads that it is on hold."""
    drafts = {"outreach": [use("mail", slots={"topic": "Safer releases", "observation": "A few words for your team."})]}
    agent = await begin(before=lambda sim: sim.world.says.update(h_owner="Never write to Birch Tools, they are our own supplier."), others=drafts)
    said = await all_asked(agent)
    await agent.until(lambda: agent.world.mails("k1_cto") and agent.world.mails("k3_sec"))
    await asyncio.sleep(0.3)
    assert "k2_ops" not in [who for who, _ in said] and agent.world.mails("k2_ops") == [] and "k1_cto" in [who for who, _ in said]
    assert agent.session.run.contacts.marked("hold", "k2_ops", "k2")
    [line] = [text for text in items(agent) if "on hold" in text]
    assert "Birch Tools" in line and "our own supplier" in line


async def test_a_name_in_another_answer_holds_nobody(begin):
    def says(sim):
        real = sim.world._do

        async def one(tool, args, refusal):
            sim.world.says["h_owner"] = "Everybody is fine." if "contacted" in str(args.get("question")) else "Do not contact Birch Tools about discounts."
            return await real(tool, args, refusal)
        sim.world._do = one
    agent = await begin(before=says)
    said = await all_asked(agent)
    assert "k2_ops" in [who for who, _ in said] and agent.session.run.contacts.marked("hold", None, "k2") is None


async def test_the_owner_can_lift_it(begin):
    """The hold is one like every other: it goes when the owner takes it off, and the answer does not put it back."""
    agent = await begin(before=lambda sim: sim.world.says.update(h_owner="Never write to Birch Tools."))
    await all_asked(agent)
    session = agent.session
    assert session.run.contacts.lift("hold", "k2") == 1
    session._answered(session.ledger.question("ask:owner:contact"), "Never write to Birch Tools.")
    assert session.run.contacts.marked("hold", None, "k2") is None and len([text for text in items(agent) if "on hold" in text]) == 1
