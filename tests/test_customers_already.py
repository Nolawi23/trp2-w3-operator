"""Who is our customer already gets no first mail, and neither does a colleague of theirs.

Observed in the real run of 30 teams: the question went only to the owner, who had nothing to add. Then one person of a team wrote "we already work
directly with you as an existing client", only that person went to the owner, and two days later a colleague of theirs had a first mail.
"""

from __future__ import annotations

import pytest

from crew import FILES, Models, office, use

NOTHING = [use("nothing_to_do", reason="There is nothing to do.")]
TO_THE_OWNER = [use("hand_to_owner", reason="They ask for the founder.")]


@pytest.fixture
async def make(tmp_path):
    made = []

    async def new(models, **options):
        made.append(await office(tmp_path / str(len(made)), models, **options))
        return made[-1]

    yield new
    for one in made:
        await one.close()


# --- everybody of ours is asked ---


async def test_each_of_our_own_people_is_asked_who_is_a_customer(make):
    asks = [use("ask", person="selam", text="Who decides when you are away?"), use("ask", person="rahel", text="Which words do we avoid?")]
    market = await make(Models(lead=lambda request: asks if ":ask_first:" in request.job else NOTHING), files=FILES)
    await market.event("tick", {})
    for person in market.run.live.own_people:
        assert "\n".join(market.sent(to=person)).count("Who is a customer already") == 1, person
    assert market.sent(to="rahel")[0].startswith("Which words do we avoid?") and len(market.sent(to="rahel")) == 1, "one message with a line for each question"


async def test_whoever_was_asked_about_customers_is_not_asked_twice(make):
    asks = [use("ask", person="rahel", text="Which teams are customers of ours already?")]
    market = await make(Models(lead=lambda request: asks if ":ask_first:" in request.job else NOTHING), files=FILES)
    await market.event("tick", {})
    assert market.sent(to="rahel") == ["Which teams are customers of ours already?"]


# --- what they say themselves ---


@pytest.mark.parametrize("text", [
    "Hold on, we already work directly with Gatehouse as an existing client. Hand this over to your founder rather than pitching us.",
    "Wait, Fennel Labs is already an active Gatehouse customer!", "We are already a customer of yours.", "We're an existing client. Please ask your founder.", "We are a paying customer already, so why this mail?\nThanks",
    "There must be a mix-up. We are already a customer of yours, so please pass this on and do not pitch us.", "Please do not pitch us, we are already a customer of yours.",
])
def test_they_are_our_customer(text):
    from gatehouse.agents.ours import already_ours

    assert already_ours(text, "Gatehouse", "Fennel Labs")


@pytest.mark.parametrize("text", [
    "We already work with another vendor.", "We are already a customer of another vendor.", "We already work with Acme on this.", "We are not a customer yet.", "Do you have existing customers like us?", "We have 40 existing customers waiting.",
    "Are we already a customer of yours?", "We would become a customer if you had a phone line.", "Our customers already work with you in mind.", "We are an existing client of Acme.",
    "We are not already a customer of yours, so please do explain.", "If we were to sign, we are already a customer of yours by May.", "I don't think we are already a customer of yours.", "We are already a customer of yours, or not?",
])
def test_they_are_not(text):
    from gatehouse.agents.ours import already_ours

    assert not already_ours(text, "Gatehouse", "Fennel Labs")


async def test_the_whole_team_goes_to_the_owner(make):
    market = await make(Models(conversation=TO_THE_OWNER))
    await market.hears("hanna", "We already work directly with Gatehouse as an existing client. Hand this over to your founder.")
    assert market.run.contacts.marked("handed", None, "fennel-labs") and "fennel-labs" not in market.crew.files.openings()
    assert len([one for one in market.sent(to="selam") if "customer already" in one]) == 1


@pytest.mark.parametrize("text", ["We already work with another vendor. Hand this over to your founder.", "Please hand this over to your founder."])
async def test_otherwise_only_the_writer_goes_there(make, text):
    market = await make(Models(conversation=TO_THE_OWNER))
    await market.hears("hanna", text)
    assert market.run.contacts.marked("handed", "hanna", None) and not market.run.contacts.marked("handed", None, "fennel-labs")
    assert market.crew.files.openings()["fennel-labs"] == ["tomas", "priya"]


async def test_the_owner_can_open_the_team_again(make):
    market = await make(Models(conversation=TO_THE_OWNER, lead=NOTHING), files=FILES)
    await market.hears("hanna", "We are already a customer of yours. Give this to your founder.")
    assert "fennel-labs" not in market.crew.files.openings()
    await market.hears("selam", "Fennel Labs gets delivery-harness.")
    assert not market.run.contacts.marked("handed", "hanna", "fennel-labs") and "tomas" in market.crew.files.openings()["fennel-labs"]


@pytest.mark.parametrize("text, mails", [("We are already a customer of yours. Give this to your founder.", 0), ("Please give this to your founder.", 1)])
async def test_a_first_mail_that_was_planned_before_does_not_even_wait(make, text, mails):
    market = await make(Models(conversation=TO_THE_OWNER, outreach=[use("mail", slots={"topic": "Open requests", "observation": "Requests wait at your team."})]))
    await market.hears("yuki", text)
    market.crew.add("outreach", "task", "owen:1:1", person="owen", team="loomtide", task={"what": "The first mail.", "step": 1, "product": "delivery-harness"})
    await market.later(days=4)
    assert market.sent(to="owen") == [] and len(market.open_items()) == mails, "after a reply of a colleague a first mail waits for the owner, and in the run the owner said yes to it"
