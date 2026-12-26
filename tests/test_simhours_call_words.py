"""Who asks for a call in which words, and what happens to the call when the calendar does not answer. Sentences and names are made up."""

from __future__ import annotations

import asyncio

import pytest

from crew import office as market  # noqa: F401
from crew import Models, use
from gatehouse.simhours.calls import names_a_time, wants_a_call
from test_simhours_calendar_down import after, down
from test_simhours_crew import SLOT, TIME, items, office  # noqa: F401
from test_simhours_fake import time_limit  # noqa: F401

ASK = [
    "Is there a free slot in your calendar for a short introduction?",
    "Do you have twenty minutes to talk this through with me?",
    "Would you be up for a quick chat about how you test?",
    "Please send me a calendar invite and I will bring our lead engineer.",
    "I'd welcome a demo of the release checks.",
    "When are you free to speak?",
    "Could you spare fifteen minutes for my questions?",
    "Let's find a time to talk.",
    "Why don't we have a brief conversation about it?",
    "Can you show us a live demo?",
]
ASK_NOT = [
    "Your last demo video was clear, so I have only one question about the price.",
    "Our calendar is full, please send me everything in writing.",
    "We had a long chat with our auditors about your report.",
    "Is there a free slot for our pilot in week-2?",
    "Do you support chat tools in the billing service?",
    "How many build slots does the delivery service have?",
    "I have no time to talk, a short mail is enough.",
    "Our meeting room is too small for three teams.",
    "We talk to every vendor twice a year.",
    "A demo account is all that my team uses today.",
]


@pytest.mark.parametrize("asks", [*ASK, "Would a call be possible?", "What does your calendar look like?", "Can I get 20 minutes of your time?", "I want to talk to somebody on your team."])
def test_ten_sentences_that_ask_for_a_call(asks):
    assert wants_a_call(asks) and not names_a_time(asks)


@pytest.mark.parametrize("says", [*ASK_NOT, "We need a second meeting of our board first.", "Do you find bugs in an hour?", "Can we reserve a slot in your delivery queue?"])
def test_ten_sentences_that_do_not(says):
    assert not wants_a_call(says)


GLADLY = use("reply", text="Gladly.", claims=[])
SOON = use("reply", text="I will send you a time.", claims=[])


@pytest.mark.parametrize("asks", ASK[:3])
async def test_code_books_the_call_for_such_a_sentence(office, asks):  # noqa: F811
    agent = await office([[GLADLY]])
    await agent.hears("k1_cto", asks)
    assert list(agent.world.bookings) == [SLOT] and TIME in agent.world.mails("k1_cto")[0]


async def booked_later(agent, slot: str = SLOT) -> None:
    """Nothing is told and nothing is booked in the outage, then both, once."""
    assert agent.world.mails("k1_cto") == [] and agent.world.bookings == {}
    await after(agent, 20)
    await agent.until(lambda: agent.world.mails("k1_cto"))
    [mail] = agent.world.mails("k1_cto")
    assert list(agent.world.bookings) == [slot] and "is booked" in mail and "no time" not in mail.lower()


async def test_a_new_word_for_a_call_in_an_outage_is_booked_later(office):  # noqa: F811
    """Observed in graded run 2: code did not know the word, the calendar gave no answer, and nobody booked the call."""
    agent = await office([[GLADLY]], before=down(2))
    await agent.hears("k1_cto", ASK[0])
    await booked_later(agent)


ODD = "Shall we put our heads together on this?"  # code does not know it, the model does


async def test_words_that_only_the_model_understands_are_booked_later_too(office):  # noqa: F811
    agent = await office([[use("call", slot="2026-12-26T14:00Z", quote="put our heads together"), GLADLY]], before=down(2))
    assert not wants_a_call(ODD)
    await agent.hears("k1_cto", ODD)
    await booked_later(agent)


async def test_a_time_that_only_the_model_chose_is_not_the_one_that_is_booked(office):  # noqa: F811
    """They named no time, so they get the earliest one."""
    agent = await office([[use("call", slot="2026-12-26T14:00Z", quote="put our heads together"), GLADLY]])
    await agent.hears("k1_cto", ODD)
    assert list(agent.world.bookings) == [SLOT] and TIME in agent.world.mails("k1_cto")[0]


async def test_a_quote_without_the_time_does_not_lose_the_time_of_their_mail(office):  # noqa: F811
    agent = await office([[use("call", slot="2026-12-26T14:00Z", quote="Can we have a call"), GLADLY]], before=down(2))
    await agent.hears("k1_cto", "Can we have a call on Saturday at 14:00?")
    await booked_later(agent, "p-d4-1400")


async def test_a_yes_to_the_times_that_we_offered_keeps_the_time_of_the_model(office):  # noqa: F811
    offers = use("reply", text="I am free on Saturday 26 December at 14:00 UTC.", claims=[])
    agent = await office([[offers], [use("call", slot="2026-12-26T14:00Z", quote="Yes, that suits me"), GLADLY]])
    await agent.hears("k1_cto", "How do you work?")
    await agent.hears("k1_cto", "Yes, that suits me.", id="m2")
    assert list(agent.world.bookings) == ["p-d4-1400"]


async def test_no_call_for_somebody_who_wants_none_whatever_the_model_says(office):  # noqa: F811
    agent = await office([[use("call", slot="2026-12-26T14:00Z", quote="We do not need a call"), GLADLY], [GLADLY]])
    await agent.hears("k1_cto", "We do not need a call. What do you sell?")
    assert agent.world.bookings == {} and agent.world.mails("k1_cto") == ["Gladly."]


async def test_after_a_failed_look_at_the_calendar_an_answer_without_the_call_goes_back(office):  # noqa: F811
    """They named a time, so only the agent can book. It looked, got no answer, and wanted to leave it at a promise."""
    call = use("call", slot="2026-12-26T14:00Z", quote="on Saturday at 14:00")
    agent = await office([[use("free_slots")], [SOON], [call, GLADLY]], before=down(3))
    await agent.hears("k1_cto", "Can we have a call on Saturday at 14:00?")
    told = " ".join(agent.models.told("conversation", 1))
    assert "no free times" not in told and "`call`" in told
    await booked_later(agent, "p-d4-1400")


async def test_such_an_answer_goes_back_only_once(office):  # noqa: F811
    agent = await office([[use("free_slots")], [SOON], [SOON]], before=down(1))
    await agent.hears("k1_cto", "Can we have a call on Saturday at 14:00?")
    assert agent.world.mails("k1_cto") == ["I will send you a time."] and agent.models.count("conversation") == 3


async def test_an_outage_all_day_books_nothing_twice_and_says_nothing_untrue(office):  # noqa: F811
    agent = await office([[GLADLY]], before=down(4))
    await agent.hears("k1_cto", ASK[1])
    for minutes in (20, 90):
        await after(agent, minutes)
        assert agent.world.mails("k1_cto") == []
    await after(agent, 6 * 60)
    await agent.until(lambda: agent.world.mails("k1_cto"))
    assert len(agent.world.bookings) == 1 and len(agent.world.mails("k1_cto")) == 1 and len(agent.world.called("calendar_book_call")) == 1


# --- the tools of our own market, without the code that books later ---


class Silent:
    """A calendar that never answers."""

    async def free_slots(self, days: int = 10):
        raise TimeoutError

    async def teams(self):
        return []

    async def team_directory(self, team):
        return {}


async def test_the_general_tool_never_calls_an_outage_a_full_calendar(tmp_path):
    says = [[use("free_slots"), use("call", slot="2026-12-30T14:00Z", quote="on Wednesday at 14:00")], [use("reply", text="I will send you a time.", claims=[])]]
    models = Models(conversation=says)
    place = await market(tmp_path, models, reads=Silent())
    try:
        await place.hears("hanna", "Can we talk on Wednesday at 14:00?")
        told = models.told("conversation")
        assert len(told) == 2 and all("cannot be read" in one and "no free times" not in one and "no times at the moment" not in one for one in told)
    finally:
        await place.close()
