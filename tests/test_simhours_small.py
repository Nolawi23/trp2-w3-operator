"""A rule of the owner about small companies that stands only in a sentence. All names are made up."""

from __future__ import annotations

import pytest

from gatehouse.simhours import brief
from test_simhours_crew import CONFIRMED, GOES, ORDER, WAITS, office  # noqa: F401
from test_simhours_fake import time_limit  # noqa: F401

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
