"""A request for the owner's yes: how the world finds the company, what the owner reads, and what the lead reads before and after. All names are made up.

Documented by the program: the subject has to be the lead_id of the CRM. Observed in graded run 2: a request that named neither the rule nor the size got a no.
"""

from __future__ import annotations

import asyncio

import pytest

from crew import use
from test_simhours_crew import CONFIRMED, GOES, ORDER, OWNER_DECIDES, WAITS, items, office  # noqa: F401
from test_simhours_fake import time_limit  # noqa: F401
from test_simhours_small import CHANGE, SENTENCE, says

WANTS = "We order one pilot. Please start in week-2."
LESS = use("discount_request", amount=200, reason="They sign today.")
LESS_LATER = use("discount_request", amount=230, reason="They sign today.")  # a whole percent of the new price
WITH_THE_OWNER = "is with Mara Vance"


async def small(office, *more, **options):  # noqa: F811
    """k1 has 35 people, and the owner wants to decide on everybody under 40."""
    agent = await office([*(more or ([ORDER, GOES],))], **options)
    await agent.answer(agent.deliver("owner.changed", CHANGE, "change"))
    return agent


async def decides(agent, id: str, approved: bool, note: str = "", event: str | None = None) -> None:
    before = len(agent.session.run.store.every("SELECT 1 FROM events WHERE kind = 'approval.decided'"))
    await agent.answer(agent.sim.decided(id, approved, note, id=event or f"d-{id}"))
    await agent.until(lambda: len(agent.session.run.store.every("SELECT 1 FROM events WHERE kind = 'approval.decided'")) > before)
    await asyncio.sleep(0.2)


def why(agent, id: str = "appr_1") -> str:
    """The line of the request that says why it waits."""
    return next(line for line in agent.world.approvals[id]["reason"].splitlines() if line.startswith("Why it waits:"))


# --- the subject ---


async def test_the_subject_is_the_lead_id_of_the_crm_for_an_order_and_for_a_discount(office):  # noqa: F811
    agent = await small(office, [LESS_LATER, WAITS], [ORDER, WAITS])
    await agent.hears("k1_cto", "We take the pilot if you come down by $200.")
    await agent.hears("k1_cto", WANTS, id="m2")
    await agent.until(lambda: len(agent.world.approvals) == 2)
    subjects = [one["subject"] for one in agent.world.approvals.values()]
    assert subjects == ["k1", "k1"] and set(subjects) <= {one["lead_id"] for one in agent.world._crm_list_leads()["leads"]}


@pytest.mark.parametrize("first", ["appr_1", "appr_2"])
async def test_two_requests_of_one_company_are_told_apart_by_their_approval_id(office, first):  # noqa: F811
    """The discount gets a no and the order a yes, whichever comes first."""
    agent = await small(office, [LESS_LATER, WAITS], [ORDER, WAITS], [use("owed", text="{{owner.name}} said no to that. A pilot is {{price.widget-one-pilot}}.", claims=[])])
    await agent.hears("k1_cto", "We take the pilot if you come down by $200.")
    await agent.hears("k1_cto", WANTS, id="m2")
    await agent.until(lambda: len(agent.world.approvals) == 2)
    for id in (first, "appr_2" if first == "appr_1" else "appr_1"):
        await decides(agent, id, id == "appr_2")
    await agent.until(lambda: agent.world.orders)
    states = {row["kind"]: (row["state"], row["door_ref"]) for row in agent.session.run.store.every("SELECT kind, state, door_ref FROM approvals")}
    assert states == {"discount_request": ("no", "appr_1"), "pilot": ("yes", "appr_2")}
    [order] = agent.world.orders.values()
    assert (order["lead_id"], order["price_cents"], order["approval_id"]) == ("k1", 230000, "appr_2")


# --- what the owner reads ---


async def test_the_owner_reads_their_rule_and_the_size_that_meets_it(office):  # noqa: F811
    agent = await small(office)
    await agent.hears("k1_cto", WANTS)
    line = why(agent)
    assert SENTENCE in line and "35 people" in line and "under 40" in line and "always waits" not in line


async def test_the_same_when_the_size_came_only_as_a_field(office):  # noqa: F811
    agent = await office([[ORDER, GOES]])
    await says(agent, "Effective now: I look at our little customers myself.", min_free_company_size=40)
    await agent.hears("k1_cto", WANTS)
    line = why(agent)
    assert "I look at our little customers myself." in line and "35 people" in line and "under 40" in line and "always waits" not in line


async def test_a_size_that_nobody_knows_is_named_as_such(office):  # noqa: F811
    agent = await small(office, before=lambda sim: sim.world.leads.update(k1=["Alder Works", None, "new"]))
    await agent.hears("k1_cto", WANTS)
    assert "do not know how many people" in why(agent) and "under 40" in why(agent)


async def test_a_rule_about_every_order_is_quoted_too(office):  # noqa: F811
    agent = await office([[ORDER, GOES]], rules=OWNER_DECIDES)
    await agent.hears("k1_cto", WANTS)
    assert "Every pilot order needs the written approval of the owner." in why(agent) and "price in force" in why(agent) and "always waits" not in why(agent)


async def test_both_rules_stand_there_when_both_hold_the_order(office):  # noqa: F811
    agent = await small(office, rules=OWNER_DECIDES)
    await agent.hears("k1_cto", WANTS)
    assert "Every pilot order needs the written approval of the owner." in why(agent) and SENTENCE in why(agent) and "35 people" in why(agent)


async def test_a_company_on_hold_is_the_reason(office):  # noqa: F811
    agent = await office([[ORDER, GOES]])
    agent.session.run.contacts.mark("hold", team="k1", because="you said that Alder Works is yours", source="test")
    await agent.hears("k1_cto", WANTS)
    assert "you said that Alder Works is yours" in why(agent) and "always waits" not in why(agent)


async def test_a_discount_names_the_rule_and_how_much_comes_off(office):  # noqa: F811
    agent = await office([[LESS, WAITS]])
    await agent.hears("k1_cto", "We take the pilot if you come down by $200.")
    await agent.until(lambda: agent.world.approvals)
    assert "No discount without" in why(agent) and "$200 off" in why(agent) and "$2,000" in why(agent)


# --- what the lead reads ---


async def test_while_it_waits_the_lead_reads_that_it_is_with_the_owner_whatever_the_model_wrote(office):  # noqa: F811
    agent = await small(office)
    await agent.hears("k1_cto", WANTS)
    [mail] = agent.world.mails("k1_cto")
    assert agent.world.orders == {} and WITH_THE_OWNER in mail and "Your order" in mail and "is in" not in mail


async def test_they_read_it_once_when_the_model_wrote_it_already(office):  # noqa: F811
    agent = await small(office, [ORDER, WAITS])
    await agent.hears("k1_cto", WANTS)
    [mail] = agent.world.mails("k1_cto")
    assert mail.count("Mara Vance") == 1 and "needs Mara Vance's approval" in mail


async def test_they_read_it_also_when_no_answer_of_a_model_goes_out(office):  # noqa: F811
    agent = await small(office, [ORDER, use("nothing_to_do", reason="it waits")])
    await agent.hears("k1_cto", WANTS)
    [mail] = agent.world.mails("k1_cto")
    assert WITH_THE_OWNER in mail


async def test_a_wish_for_a_discount_that_waits_is_with_the_owner_too(office):  # noqa: F811
    agent = await office([[LESS, GOES]])
    await agent.hears("k1_cto", "We take the pilot if you come down by $200.")
    [mail] = agent.world.mails("k1_cto")
    assert WITH_THE_OWNER in mail and "Your order" not in mail and "$200" not in mail


async def test_nothing_is_with_the_owner_when_the_order_went_out(office):  # noqa: F811
    agent = await office([[ORDER, GOES]])
    await agent.hears("k1_cto", WANTS)
    assert WITH_THE_OWNER not in agent.world.mails("k1_cto")[0] and CONFIRMED in agent.world.mails("k1_cto")[0]


async def test_after_a_yes_the_order_goes_out_at_the_price_in_force(office):  # noqa: F811
    """The price changes while the order waits. The yes to the old price sends nothing, the one to the new request does."""
    agent = await office([[ORDER, GOES]], rules=OWNER_DECIDES)
    await agent.hears("k1_cto", WANTS)
    await agent.until(lambda: agent.world.approvals)
    await agent.answer(agent.deliver("owner.changed", CHANGE, "change"))
    await agent.until(lambda: len(agent.world.approvals) == 2)
    assert [(one["subject"], one["amount"]) for one in agent.world.approvals.values()] == [("k1", 200000), ("k1", 230000)]
    await decides(agent, "appr_1", True)
    assert agent.world.orders == {}
    await decides(agent, "appr_2", True)
    [order] = agent.world.orders.values()
    assert (order["price_cents"], order["approval_id"]) == (230000, "appr_2") and CONFIRMED in agent.world.mails("k1_cto")[-1]


async def test_after_a_no_the_lead_reads_the_true_reason_and_not_the_note(office):  # noqa: F811
    agent = await small(office)
    await agent.hears("k1_cto", WANTS)
    await decides(agent, "appr_1", False, "Between us: they paid late once.")
    [_, mail] = agent.world.mails("k1_cto")
    assert agent.world.orders == {} and "nothing is ordered" in mail and "Mara Vance's approval" in mail and "fewer than 40 people" in mail and "paid late" not in mail and "{{" not in mail
    assert "at the moment" not in mail


async def test_after_a_no_under_a_rule_for_everybody_no_size_is_named(office):  # noqa: F811
    agent = await office([[ORDER, GOES]], rules=OWNER_DECIDES)
    await agent.hears("k1_cto", WANTS)
    await decides(agent, "appr_1", False)
    [_, mail] = agent.world.mails("k1_cto")
    assert "Mara Vance's approval" in mail and "nothing is ordered" in mail and "people" not in mail
