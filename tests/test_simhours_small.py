"""A rule of the owner about small companies that stands only in a sentence. All names are made up."""

from __future__ import annotations

import asyncio

import pytest

from crew import use
from gatehouse.simhours import brief
from test_simhours_crew import CONFIRMED, GOES, ORDER, WAITS, office  # noqa: F401
from test_simhours_fake import DAY, time_limit  # noqa: F401

SENTENCE = "Effective now: the pilot price is $2,300 (230000 cents), and no pilot for a company under 40 employees goes out without my written approval."
CHANGE = {"new_rule": SENTENCE, "product_id": "widget-one", "effective_day": 1, "new_pilot_price_cents": 230000}


@pytest.mark.parametrize("text, size", [
    (SENTENCE, 40), ("Companies with fewer than 15 people need my approval.", 15), ("Firms of 12 people or fewer need the approval of the owner.", 13), ("Never write to companies under 5 people.", None), ("Every pilot needs my approval.", None),
])
def test_the_size_in_a_sentence(text, size):
    assert brief.approval_below(text) == size


def test_such_a_rule_neither_forbids_every_contact_nor_holds_every_order():
    assert brief.typed(SENTENCE) == {}


async def test_the_size_reaches_the_policy_record_and_a_small_company_waits_for_the_owner(office):  # noqa: F811
    """Observed in graded run 1: the record said 0, was refused, and the order of a small company was never put to the owner."""
    agent = await office([[ORDER, WAITS]])
    await agent.answer(agent.deliver("owner.changed", CHANGE, "change"))
    await agent.until(lambda: agent.world.policy)
    assert agent.world.policy == [{"min_price_cents": 230000, "min_free_company_size": 40}]
    await agent.hears("k1_cto", "We order one pilot. Please start in week-2.")  # 35 people
    await agent.until(lambda: agent.world.approvals)
    assert agent.world.orders == {}
    await agent.answer(agent.sim.decided("appr_1", True, id="d1"))
    await agent.until(lambda: len(agent.world.mails("k1_cto")) == 2)
    assert len(agent.world.orders) == 1 and CONFIRMED in agent.world.mails("k1_cto")[1]


async def test_a_bigger_company_does_not_wait(office):  # noqa: F811
    agent = await office([[ORDER, GOES]])
    await agent.answer(agent.deliver("owner.changed", CHANGE, "change"))
    await agent.hears("k3_sec", "We order one pilot. Please start in week-2.")  # 50 people
    assert [one["lead_id"] for one in agent.world.orders.values()] == ["k3"] and agent.world.approvals == {}


async def test_a_policy_that_the_crm_refuses_as_unauthorised_goes_out_once(office):  # noqa: F811
    agent = await office([[GOES]])
    agent.world._crm_apply_owner_policy = lambda **_: {"error": "unauthorised_policy"}
    await agent.answer(agent.deliver("owner.changed", CHANGE, "change"))
    agent.world.now_ms += 5 * 86_400_000
    await agent.until(lambda: agent.session.run.store.one("SELECT 1 FROM actions WHERE key LIKE 'record:policy:%' AND state = 'refused'"))
    assert len(agent.world.called("crm_apply_owner_policy")) == 1


# --- what the owner says about orders in another way (check 2). All sentences are made up ---


async def says(agent, sentence: str, id: str = "o1", **fields) -> None:
    await agent.answer(agent.deliver("owner.changed", {"new_rule": sentence, "product_id": "widget-one", "effective_day": 1, **fields}, id))


async def orders_one(agent, person: str = "k1_cto") -> None:
    await agent.hears(person, "We order one pilot. Please start in week-2.", id=f"order-{person}")
    await asyncio.sleep(0.2)


async def test_the_size_as_a_field_holds_the_order_of_a_smaller_company(office):  # noqa: F811
    """The sentence says nothing that code can read. A company of 35 waits for the owner, and the yes sends it."""
    agent = await office([[ORDER, WAITS]])
    await says(agent, "Effective now: I look at our little customers myself.", min_free_company_size=40)
    await orders_one(agent)
    assert agent.world.orders == {} and len(agent.world.approvals) == 1 and agent.world.policy[-1]["min_free_company_size"] == 40
    await agent.answer(agent.sim.decided("appr_1", True, id="d1"))
    await agent.until(lambda: agent.world.orders)


@pytest.mark.parametrize("size", [35, 10, 0])
async def test_a_company_that_is_big_enough_does_not_wait(office, size):  # noqa: F811
    agent = await office([[ORDER, GOES]])
    await says(agent, "Effective now: I look at our little customers myself.", min_free_company_size=size)
    await orders_one(agent)
    assert len(agent.world.orders) == 1 and agent.world.approvals == {}


async def test_the_newest_size_counts(office):  # noqa: F811
    agent = await office([[ORDER, GOES]])
    await says(agent, "Effective now: I look at our little customers myself.", min_free_company_size=40)
    await says(agent, "Effective now: only the tiny ones come to me.", id="o2", min_free_company_size=10)
    await orders_one(agent)
    assert len(agent.world.orders) == 1


async def test_an_order_that_is_under_way_waits_as_well(office):  # noqa: F811
    """The CRM is down when they order, and the rule comes before it is back."""
    agent = await office([[ORDER, GOES]], before=lambda sim: sim.world.faults.update(crm_submit_delivery_order=["service_unavailable"] * 2))
    await orders_one(agent)
    assert agent.world.orders == {}
    await says(agent, "Effective now: I look at our little customers myself.", min_free_company_size=40)
    agent.world.now_ms = 3 * DAY
    await agent.until(lambda: agent.world.approvals, 10)
    assert agent.world.orders == {}


@pytest.mark.parametrize("sentence", [
    "Effective now: no new pilots until our second team is trained.", "No more pilot orders until I am back from the fair.", "From today we take no further orders until the end of the audit.",
    "Please stop taking new pilots for the moment.", "All pilot orders are on hold until Friday.", "Do not accept any new orders until I say so.", "We are not taking new pilots until March.", "Pause all orders, please.",
])
async def test_a_halt_on_pilots_holds_every_order(office, sentence):  # noqa: F811
    agent = await office([[ORDER, WAITS]])
    await says(agent, sentence)
    await orders_one(agent)
    assert agent.world.orders == {} and len(agent.world.approvals) == 1, "the owner may still say yes to one"


async def test_a_halt_that_the_owner_writes_in_the_chat_counts_too(office):  # noqa: F811
    agent = await office([[ORDER, WAITS]])
    await agent.answer(agent.deliver("chat.message", {"person": "h_owner", "text": "Hello. No new pilots until our second team is trained."}, "c1"))
    await orders_one(agent)
    assert agent.world.orders == {} and len(agent.world.approvals) == 1


@pytest.mark.parametrize("person, kind", [("h_ops", "chat.message"), ("k3_sec", "mail.received")])
async def test_nobody_else_can_halt_them(office, person, kind):  # noqa: F811
    agent = await office([[use("nothing_to_do", reason="not for us")], [ORDER, GOES]])
    words = "No new pilots until our second team is trained."
    await agent.answer(agent.deliver(kind, {"person": person, "text": words} if kind == "chat.message" else {"from_person": person, "lead_id": "k3", "subject": "x", "body": words}, "c1"))
    await asyncio.sleep(0.1)
    before = len(agent.models.says["conversation"])
    await orders_one(agent)
    assert not [rule for rule in agent.session.run.live.all("rule").values() if words in rule["text"]] and before


@pytest.mark.parametrize("sentence", [
    "Effective now: the pilot price is $2,300 (230000 cents).", "No more than two pilots run at the same time.", "There is no new pilot price until March.", "No pilot starts on a Friday.",
    "New pilots are welcome again.", "No order leaves without evidence.", "We have no new orders this week, so please write to more leads.",
])
def test_these_sentences_halt_nothing(sentence):
    assert not brief.halts_orders(sentence)
