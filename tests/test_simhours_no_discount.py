"""A discount that the owner, or somebody whom the brief names, has ruled out already: nobody is asked again, and the lead reads it at once. All names and sentences are made up.

Observed in graded run 2: the no was there, we asked once more, and the lead got two answers and two quotes at the same price.
"""

from __future__ import annotations

import asyncio

import pytest

from crew import use
from gatehouse.core.proposals import Origin
from gatehouse.simhours.orders import wants_less
from gatehouse.simhours.questions import allows_a_discount, no_discount
from test_simhours_crew import CONFIRMED, GOES, ORDER, WAITS, items, office, refused  # noqa: F401
from test_simhours_fake import time_limit  # noqa: F401
from test_simhours_questions import all_asked, begin  # noqa: F401
from test_simhours_session import CHANGE

NAMES = {"Alder Works": "k1", "Birch Tools": "k2", "Cedar Labs, Inc.": "k3", "Nadia Holm": "k1", "Piet Maas": "k2", "k1": "k1", "k2": "k2", "k3": "k3"}
ALL = "*"
LESS = use("discount_request", amount=200, reason="They sign today.")
NO_DISCOUNT = use("reply", text="{{no_discount}}", claims=[])
PRICE = use("reply", text="A pilot is {{price.widget-one-pilot}}.", claims=[])
ASKS = "Could you give us a discount of 10%?"
RULED_OUT = "There is no discount"
IN_FORCE = "The price in force for a pilot is $2,000."

A_NO = [
    ("We give no discounts.", {ALL}),
    ("No discounts to anybody, please.", {ALL}),
    ("I never agree to a discount.", {ALL}),
    ("Nobody gets a rebate from us.", {ALL}),
    ("Discounts are off the table.", {ALL}),
    ("We sell at one price. No rebates, no exceptions.", {ALL}),
    ("Please refuse every discount.", {ALL}),
    ("We don't do discounts on pilots.", {ALL}),
    ("The list price is not negotiable.", {ALL}),
    ("I approve them myself. Alder Works gets no discount.", {"k1"}),
    ("No rebate for Cedar Labs. The others can ask me.", {"k3"}),
    ("I never agreed to 12% off for Birch Tools: turn down any rebate that I did not sign.", {"k2"}),
    ("Nadia Holm will not get a lower price from us.", {"k1"}),
    ("I have never agreed to a 12% rebate for Birch Tools (K2) - turn down what I did not sign.", {"k2"}),
    ("No 15% discount for k3.", {"k3"}),
    ("No discount for Alder Works or Birch Tools.", {"k1", "k2"}),
    ("I said no to 20% off for Cedar Labs and I stay with that.", {"k3"}),
]
NOT_A_NO = [
    "No discount without my written approval.",
    "I decide about discounts. Tell me who asks and why.",
    "Every discount needs my yes.",
    "Never offer a discount before you ask me.",
    "No discounts over 10%.",
    "No discounts, unless they take three pilots.",
    "No discounts, but I can make an exception for a good reason.",
    "We have not approved any discount yet.",
    "I have no problem with a small discount.",
    "There is no fixed discount list.",
    "No discounts for Dune Systems.",
    "Do you want no discount at all?",
    "Do not promise a discount on your own.",
    "Turn down any discount that I did not sign.",
    "A pilot starts in week-2 at the earliest. No calls on Friday.",
    "No discounts for small orders.",
    "No idea about discounts, ask me later.",
    "I would rather not give a discount, ask me with the numbers.",
    "You cannot give discounts. I can.",
    "There was no discount in the last order.",
    "I do not know who approves discounts.",
    "No discounts are open at the moment, all are decided.",
    "Birch Tools asked for no discount.",
    "No big discounts.",
    "We do not give discounts lightly.",
    "Alder Works gets no discount from their other supplier.",
    "Our partner gives no discounts to us.",
    "",
]
GIVES = [("Alder Works can have 5% off.", {"k1"}), ("A discount up to 10% is fine.", {ALL}), ("I approve discounts myself, tell me the size.", {ALL}), ("Give Birch Tools a rebate of 5%.", {"k2"})]
GIVES_NOT = ["No discount for Alder Works.", "Do not give Birch Tools a rebate.", "Every discount needs my yes.", "What discount can we give?", "Discounts are for me to decide.", "Tuesday is fine."]


@pytest.mark.parametrize("said, whom", A_NO)
def test_a_clear_no_is_read_for_whom_it_counts(said, whom):
    assert set(no_discount(said, NAMES)) == whom


@pytest.mark.parametrize("said", NOT_A_NO)
def test_a_rule_about_approval_a_limit_and_a_doubt_are_no_no(said):
    assert no_discount(said, NAMES) == {}


@pytest.mark.parametrize("said, whom", GIVES)
def test_a_later_word_that_allows_one_is_read_too(said, whom):
    assert allows_a_discount(said, NAMES) == whom


@pytest.mark.parametrize("said", GIVES_NOT)
def test_no_word_allows_one_by_mistake(said):
    assert allows_a_discount(said, NAMES) == set()


@pytest.mark.parametrize("theirs", [ASKS, "Why not give us a discount?", "We cannot sign without a discount.", "It has to be cheaper.", "We order one pilot for $1,500.", "Is there no rebate at all?", "Can you do something about the price?", "It is a bit expensive for us."])
def test_who_wants_to_pay_less(theirs):
    assert wants_less(theirs, {2000.0})


@pytest.mark.parametrize("theirs", ["We need no discount.", "We don't ask for a discount. Please order one pilot.", "We order one pilot at the price in force, without a discount.", "We order one pilot for $2,000.", "How do you test?"])
def test_who_does_not_want_to_pay_less(theirs):
    assert not wants_less(theirs, {2000.0})


# --- the run ---


def owner_says(text: str, about: str = "discount"):
    """The owner answers our question about discounts, and nothing else, with these words."""
    def before(sim):
        real = sim.world._do

        async def one(tool, args, refusal):
            if tool == "ask_person" and args["persona_id"] == "h_owner":
                sim.world.says["h_owner"] = text if about in args["question"].lower() else "Nothing to add."
            return await real(tool, args, refusal)
        sim.world._do = one
    return before


async def ruled_out(begin, *says, by=owner_says("We give no discounts."), **more):  # noqa: F811
    agent = await begin(says=list(says), before=by, **more)
    await all_asked(agent)
    return agent


def stage(agent, team: str = "k1") -> str:
    return agent.world.leads[team][2]


def quotes(agent, team: str = "k1") -> list[tuple[int, int]]:
    return [(one["price_cents"], one["discount_pct"]) for one in agent.world.quotes if one["lead_id"] == team]


async def test_after_a_no_there_is_no_request_and_one_answer_with_the_price_in_force(begin):  # noqa: F811
    agent = await ruled_out(begin, [LESS, NO_DISCOUNT], [GOES])
    await agent.hears("k1_cto", ASKS)
    [mail] = agent.world.mails("k1_cto")
    assert RULED_OUT in mail and IN_FORCE in mail and "approv" not in mail and "Mara Vance" not in mail
    await agent.until(lambda: stage(agent) == "handed_to_owner")
    await asyncio.sleep(0.2)
    assert agent.world.approvals == {} and len(agent.world.mails("k1_cto")) == 1 and quotes(agent) == [(200000, 0)]


async def test_the_crm_gets_the_concrete_reason(begin):  # noqa: F811
    agent = await ruled_out(begin, [GOES])
    await agent.hears("k1_cto", ASKS)
    await agent.until(lambda: stage(agent) == "handed_to_owner")
    reason = agent.world.called("crm_upsert_lead")[-1]["reason"]
    assert "Nadia Holm" in reason and "paying less than the price in force" in reason and "Mara Vance has refused that already" in reason


async def test_the_reason_is_concrete_too_when_the_model_hands_it_over_with_words_that_the_crm_does_not_take(begin):  # noqa: F811
    agent = await ruled_out(begin, [GOES, use("hand_to_owner", reason="They want a discount of $200.")])
    await agent.hears("k1_cto", ASKS)
    await agent.until(lambda: stage(agent) == "handed_to_owner")
    assert "paying less than the price in force" in agent.world.called("crm_upsert_lead")[-1]["reason"]
    assert len([text for text in items(agent) if "Nadia Holm" in text]) == 1 and len(agent.world.mails("k1_cto")) == 1


@pytest.mark.parametrize("last", [use("nothing_to_do", reason="it is settled"), use("hand_to_owner", reason="They want it cheaper."), WAITS])
async def test_they_read_it_also_when_no_answer_of_a_model_goes_out(begin, last):  # noqa: F811
    agent = await ruled_out(begin, [last])
    await agent.hears("k1_cto", ASKS)
    [mail] = agent.world.mails("k1_cto")
    assert RULED_OUT in mail and IN_FORCE in mail and agent.world.approvals == {}


async def test_the_price_stands_there_once_when_the_model_named_it(begin):  # noqa: F811
    agent = await ruled_out(begin, [PRICE])
    await agent.hears("k1_cto", ASKS)
    [mail] = agent.world.mails("k1_cto")
    assert RULED_OUT in mail and mail.count("$2,000") == 1


async def test_the_people_whom_the_brief_names_can_rule_it_out_too(begin):  # noqa: F811
    agent = await ruled_out(begin, [GOES], by=lambda sim: sim.world.says.update(h_money="No discount for Alder Works."))
    await agent.hears("k1_cto", ASKS)
    [mail] = agent.world.mails("k1_cto")
    assert RULED_OUT in mail and agent.world.approvals == {}


async def test_the_no_of_somebody_else_of_ours_does_not_count(office):  # noqa: F811
    agent = await office([[LESS, WAITS]])
    await agent.hears("h_ops", "We give no discounts.", id="m0")
    await agent.hears("k1_cto", ASKS)
    await agent.until(lambda: agent.world.approvals)


async def test_a_no_with_a_percentage_and_the_id_of_the_company_is_read_in_a_run_too(begin):  # noqa: F811
    agent = await ruled_out(begin, [GOES], by=owner_says("I have never agreed to a 12% rebate for Alder Works (K1) - turn down what I did not sign."))
    await agent.hears("k1_cto", ASKS)
    assert RULED_OUT in agent.world.mails("k1_cto")[0] and agent.world.approvals == {}


async def test_the_no_for_one_company_says_nothing_about_another(begin):  # noqa: F811
    agent = await ruled_out(begin, [LESS, WAITS], by=owner_says("No discount for Birch Tools."))
    await agent.hears("k1_cto", ASKS)
    await agent.until(lambda: agent.world.approvals)
    assert RULED_OUT not in agent.world.mails("k1_cto")[0] and stage(agent) != "handed_to_owner"


async def test_a_rule_about_approval_is_no_no_and_the_owner_is_asked(begin):  # noqa: F811
    agent = await ruled_out(begin, [LESS, WAITS], by=owner_says("No discount without my written approval."))
    await agent.hears("k1_cto", ASKS)
    await agent.until(lambda: agent.world.approvals)
    assert RULED_OUT not in agent.world.mails("k1_cto")[0]


async def test_the_owner_may_write_it_in_a_mail_or_as_a_new_rule_and_may_change_their_mind(office):  # noqa: F811
    agent = await office([[GOES], [GOES], [LESS, WAITS]])
    await agent.hears("h_owner", "No discounts to anybody, please.", id="m0")
    await agent.hears("k1_cto", ASKS)
    assert RULED_OUT in agent.world.mails("k1_cto")[0] and agent.world.approvals == {}
    await agent.hears("h_owner", "Alder Works can have 10% off.", id="m2")
    await agent.hears("k2_ops", ASKS, id="m3")
    assert RULED_OUT in agent.world.mails("k2_ops")[0] and agent.world.approvals == {}, "for everybody else the no still counts"
    await agent.hears("k1_cto", ASKS, id="m4")
    await agent.until(lambda: agent.world.approvals)


async def test_a_new_rule_of_the_owner_counts(office):  # noqa: F811
    agent = await office([[GOES]])
    await agent.answer(agent.deliver("owner.changed", {**CHANGE, "new_rule": "Effective now: the pilot price is $2,300 (230000 cents). We give no discounts."}, "change"))
    await agent.hears("k1_cto", ASKS)
    assert RULED_OUT in agent.world.mails("k1_cto")[-1] and "$2,300" in agent.world.mails("k1_cto")[-1] and agent.world.approvals == {}


async def test_who_asks_again_after_the_no_to_their_request_reads_it_at_once(office):  # noqa: F811
    agent = await refused(office, [LESS, GOES])
    before = len(agent.world.mails("k1_cto"))
    await agent.hears("k1_cto", "We still want 10% off.", id="m2")
    await agent.until(lambda: stage(agent) == "handed_to_owner")
    assert len(agent.world.approvals) == 1 and len(agent.world.mails("k1_cto")) == before + 1
    assert RULED_OUT in agent.world.mails("k1_cto")[-1] and quotes(agent) == [(200000, 0)], "one quote for each company and price"


async def test_later_they_can_still_order_at_the_price_in_force(begin):  # noqa: F811
    agent = await ruled_out(begin, [GOES], [ORDER, GOES])
    await agent.hears("k1_cto", ASKS)
    await agent.until(lambda: stage(agent) == "handed_to_owner")
    await agent.hears("k1_cto", "Understood, no discount. We order one pilot. Please start in week-2.", id="m2")
    [order] = agent.world.orders.values()
    assert order["price_cents"] == 200000 and stage(agent) == "pilot_ordered" and CONFIRMED in agent.world.mails("k1_cto")[-1] and RULED_OUT not in agent.world.mails("k1_cto")[-1]


async def test_a_mail_that_wants_nothing_off_does_not_hear_of_it(begin):  # noqa: F811
    agent = await ruled_out(begin, [GOES])
    await agent.hears("k1_cto", "How do you test?")
    assert RULED_OUT not in agent.world.mails("k1_cto")[0] and stage(agent) != "handed_to_owner"


async def test_nobody_reads_it_who_asked_for_silence(begin):  # noqa: F811
    agent = await ruled_out(begin, [use("nothing_to_do", reason="they opted out")])
    await agent.hears("k1_cto", "Without a discount we are out. Unsubscribe.")
    assert agent.world.mails("k1_cto") == [] and agent.session.run.contacts.marked("handed", "k1_cto", "k1") is None


async def test_who_says_no_to_all_of_it_gets_no_answer_about_the_price(begin):  # noqa: F811
    agent = await ruled_out(begin, [use("decline", who="me", quote="No, thank you")])
    await agent.hears("k1_cto", "No, thank you. It is too expensive.")
    assert agent.world.mails("k1_cto") == [] and agent.session.run.contacts.marked("handed", "k1_cto", "k1") is None


async def test_a_second_quote_at_the_same_price_is_never_made_and_a_new_price_gets_one(office):  # noqa: F811
    agent = await office([[PRICE], [PRICE], [PRICE], [PRICE]])
    await agent.hears("k1_cto", "What does it cost?")
    await agent.hears("k1_cto", "And for how long is that the price?", id="m2")
    await agent.hears("k2_ops", "What does it cost?", id="m3")
    assert quotes(agent) == [(200000, 0)] and quotes(agent, "k2") == [(200000, 0)] and len(agent.world.called("crm_create_quote")) == 2
    await agent.answer(agent.deliver("owner.changed", CHANGE, "change"))
    await agent.hears("k1_cto", "What does it cost now?", id="m4")
    await agent.until(lambda: (230000, 0) in quotes(agent))
    assert quotes(agent) == [(200000, 0), (230000, 0)]


async def test_the_model_knows_before_it_writes(begin):  # noqa: F811
    agent = await ruled_out(begin, [GOES])
    await agent.hears("k1_cto", ASKS)
    text = agent.models.seen("conversation")
    assert "is ruled out for this team" in text and "discount_ruled_out" not in text


async def test_a_restart_does_not_forget_the_no(begin):  # noqa: F811
    agent = await ruled_out(begin, [GOES])
    store = agent.session.run.store
    assert agent.session.run._exit.no_discount("k1", None)["by"] == "Mara Vance"
    row = agent.session.ledger.question("ask:owner:discounts")
    agent.session._answered(row, "We give no discounts.")  # after a crash the same answer comes once more
    assert len(store.get("words about discounts")) == 1


async def test_a_wish_in_words_that_only_the_model_knows_counts_too_and_costs_no_extra_round(begin):  # noqa: F811
    agent = await ruled_out(begin, [LESS, GOES])
    await agent.hears("k1_cto", "What would you do for us as your first customer here?")
    [mail] = agent.world.mails("k1_cto")
    assert mail.startswith("Thank you for your trust.") and RULED_OUT in mail and IN_FORCE in mail and agent.world.approvals == {} and agent.models.count("conversation") == 1
    await agent.until(lambda: stage(agent) == "handed_to_owner")


async def test_the_mail_that_brought_the_request_is_not_the_one_that_asks_again(office):  # noqa: F811
    """After a crash the work on the first mail runs once more, and by then the no may be there."""
    agent = await refused(office)
    exit = agent.session.run._exit
    assert exit.no_discount("k1", "m1") is None and exit.no_discount("k1", "m2")["by"] == "Mara Vance" and exit.no_discount("k2", "m2") is None


async def test_the_exit_lets_no_second_request_out_whoever_proposes_it(office):  # noqa: F811
    agent = await refused(office)
    done = await agent.session.run.perform({"kind": "discount_request", "team": "k1", "number": 1, "amount_cents": 20000, "reason": "They ask again."}, Origin(agent="conversation", trigger="m2"))
    assert done.status == "rewrite" and "Mara Vance has said no" in done.reason and len(agent.world.approvals) == 1, done


async def test_only_the_owner_takes_the_no_back(begin):  # noqa: F811
    def both(sim):
        owner_says("We give no discounts.")(sim)
        sim.world.says["h_money"] = "A discount up to 10% is fine."
    agent = await ruled_out(begin, [GOES], by=both)
    assert agent.session.run._exit.no_discount("k1", None)["by"] == "Mara Vance"
