"""G9, step 7, the core's part: no verdict on an agent's own words, no sending."""

from __future__ import annotations

import pytest

from gatehouse.core.verdicts import own_words
from market import Market, ask, call, mail, pilot, reply


class Reviewer:
    """Stands in for the second check: it can be down, and it can object."""

    def __init__(self, market):
        self.market, self.down, self.objects, self.read = market, False, None, []
        market.run.second_check(self)

    async def __call__(self, proposal, aim):
        self.read.append(own_words(proposal))
        if self.down:
            return False
        problems = [{"kind": "price", "quote": self.objects, "why": "it names a price"}] if self.objects else []
        self.market.run.verdicts.save(proposal, aim, problems, model="test")
        return True


@pytest.fixture
async def checked(market):
    market.reviewer = Reviewer(market)
    return market


async def test_a_text_without_a_verdict_waits_and_goes_out_when_there_is_one(checked):
    checked.reviewer.down = True
    event = await checked.hears("hanna")
    result = await checked.write(reply(event, "Happy to explain."))
    assert result.status == "later" and "second check" in result.reason and checked.sent() == []
    checked.reviewer.down = False
    await checked.later(minutes=1)
    assert checked.sent() == ["Happy to explain."]
    await checked.later(days=1)
    assert len(checked.reviewer.read) == 2, "one verdict is enough"


async def test_what_the_reviewer_objects_to_does_not_leave(checked):
    checked.reviewer.objects = "as good as a gift"
    event = await checked.hears("hanna")
    result = await checked.write(reply(event, "It is as good as a gift."))
    assert result.status == "refused" and "as good as a gift" in result.reason and checked.sent() == []
    [note] = checked.notes("item")
    assert "as good as a gift" in note


async def test_only_an_agents_own_words_to_somebody_outside_need_one(checked):
    checked.reviewer.down = True
    assert (await checked.write(call("hanna"))).status == "done", "code wrote it"
    assert (await checked.write(mail("marcus", 1))).status == "later", "a slot is an agent's own words"
    event = await checked.hears("rahel", "How many teams did you write to?")
    assert (await checked.write(ask())).status == "done" and (await checked.write(reply(event, "One so far."))).status == "done"
    waiting = await checked.write(pilot("fennel-labs"))
    await checked.decides(waiting.approval)
    assert checked.sent("orders") == []
    checked.reviewer.down = False
    await checked.later(minutes=1)
    assert len(checked.sent("orders")) == 1


@pytest.mark.parametrize("change", ["product", "reviewer", "team", "words", "claims", "promises"])
async def test_a_verdict_counts_for_exactly_these_words_claims_team_and_versions(checked, change):
    first, second = await checked.hears("hanna"), await checked.hears("marcus")
    base = {"text": "Happy to explain.", "claims": ["separate-examiner"], "promises": [{"text": "Send the file"}]}
    assert (await checked.write(reply(first, **base))).status == "done"
    if change == "product":
        await checked.changes(entry="product", id="delivery-harness", set={"delivers": "Something new."})
    if change == "reviewer":
        await checked.changes(entry="agent", id="reviewer", set={"goal": "Stop even more."})
    other = {"words": {"text": "Happy to explain more."}, "claims": {"claims": ["safe-fallback"]}, "promises": {"promises": [{"text": "Send two files"}]}}.get(change, {})
    checked.reviewer.down = True
    third = second if change == "team" else await checked.hears("tomas")
    assert (await checked.write(reply(third, **{**base, **other}))).status == "later", change


async def test_the_same_words_to_the_same_team_need_no_second_look(checked):
    for person in ("hanna", "tomas"):
        assert (await checked.write(reply(await checked.hears(person), "Happy to explain."))).status == "done"
    assert len(checked.reviewer.read) == 1


async def test_a_dry_run_says_what_would_happen_and_saves_nothing(market):
    from gatehouse.core.proposals import Origin
    event = await market.hears("hanna")
    market.run.leave_alone(person="derek", because="in-0")
    origin = Origin(agent="conversation", trigger=event)

    def what(proposal, agent="conversation"):
        return market.run.try_out(proposal, Origin(agent=agent, trigger=event))

    assert what(reply(event)).status == "fits"
    assert what(reply(event, "Only $5.")).status == "rewrite"
    assert (what(call("derek")).status, what(call("derek")).rule) == ("refused", 1)
    assert what(pilot("fennel-labs")).status == "waiting"
    assert what({"kind": "reply", "event": "none", "text": "x"}).status == "unfit"
    assert market.run.store.every("SELECT * FROM actions") == [] and market.everything_sent() == []
    await market.run.perform(reply(event), origin)
    assert what(reply(event, "Another answer.")).status == "done", "one mail gets one answer"
