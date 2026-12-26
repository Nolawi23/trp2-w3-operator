"""The two small changes in the core for Sim Hours: a kind `record` that only code makes, and a start for an order."""

from __future__ import annotations

import pytest

from gatehouse.core.proposals import CODE, KINDS
from market import Market, pilot


@pytest.fixture
async def market(tmp_path):
    market = await Market(tmp_path).open()
    yield market
    await market.close()


def record(what: str, about: str, slots: dict, **more) -> dict:
    return {"kind": "record", "what": what, "about": about, "slots": slots, **more}


async def test_a_record_goes_to_the_pipeline_once_per_what_and_id(market):
    first = await market.run.perform(record("policy", "change-1", {"price": "x"}), CODE)
    again = await market.run.perform(record("policy", "change-1", {"price": "x"}), CODE)
    other = await market.run.perform(record("opt_out", "change-1", {"reason": "x"}), CODE)
    assert (first.status, first.key) == ("done", "record:policy:change-1") and (again.status, again.key) == ("done", first.key) and other.key == "record:opt_out:change-1"
    taken = market.doors["pipeline"].taken()
    assert [(one["data"]["kind"], one["data"]["what"], one["data"]["about"], one["data"]["fields"]) for one in taken] == [
        ("record", "policy", "change-1", {"price": "x"}), ("record", "opt_out", "change-1", {"reason": "x"}),
    ]


async def test_an_opt_out_may_be_recorded_although_nobody_may_write_to_this_person(market):
    market.run.leave_alone(person="hanna", because="phone")
    result = await market.run.perform(record("opt_out", "hanna", {"reason": "phone"}, person="hanna"), CODE)
    assert result.status == "done" and market.doors["pipeline"].taken()[-1]["data"]["person"] == "hanna"


async def test_only_code_makes_a_record(market):
    refused = await market.write(record("opt_out", "hanna", {"reason": "x"}, person="hanna"))
    assert refused.status == "refused" and "made by code only" in refused.reason


async def test_a_record_of_somebody_unknown_does_not_leave(market):
    refused = await market.run.perform(record("opt_out", "nobody", {"reason": "x"}, person="nobody"), CODE)
    assert refused.status == "refused" and "there is no person" in refused.reason


async def test_the_start_of_an_order_is_in_the_text_that_the_owner_approves_and_goes_to_the_service(market):
    order = {**pilot("fennel-labs"), "start": "week-3"}
    asked = await market.write(order)
    assert asked.status == "waiting" and "Start: week-3" in market.sent("approvals")[-1]
    await market.decides(asked.approval, "yes")
    assert market.doors["orders"].taken()[-1]["data"]["start"] == "week-3"


async def test_an_order_without_a_start_is_as_before(market):
    asked = await market.write(pilot("fennel-labs"))
    assert "Start" not in market.sent("approvals")[-1]
    await market.decides(asked.approval, "yes")
    assert "start" not in market.doors["orders"].taken()[-1]["data"]


async def test_another_start_needs_another_yes(market):
    asked = await market.write({**pilot("fennel-labs"), "start": "week-3"})
    other = await market.write({**pilot("fennel-labs"), "start": "week-4"})
    assert other.approval != asked.approval


def test_the_table_of_kinds_has_the_new_kind():
    assert KINDS["record"].by_code_only and not KINDS["record"].contact and KINDS["record"].tier == "act" and KINDS["record"].door == "pipeline"
