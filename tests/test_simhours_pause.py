"""A pause is no opt-out. All sentences are made up."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from crew import use
from gatehouse.simhours import pauses
from test_simhours_crew import items, office  # noqa: F401
from test_simhours_fake import DAY, time_limit  # noqa: F401

NOW = datetime(2026, 12, 23, 9, tzinfo=UTC)
QUIET = "Good stuff. We are moving offices, so expect us to be quiet for three weeks."


@pytest.mark.parametrize("theirs, days", [
    (QUIET, 21), ("I am on parental leave until March.", 68), ("Swamped with the audit right now.", 14), ("Please write to me again in two months.", 60), ("Do not mail us for the next ten days.", 10), ("Heads down on a release this month.", 30),
])
def test_a_pause_and_its_end(theirs, days):
    assert pauses.until(theirs, NOW) - NOW == timedelta(days=days) or abs((pauses.until(theirs, NOW) - NOW).days - days) <= 1
    assert not pauses.asks_for_silence(theirs, theirs, NOW)


@pytest.mark.parametrize("theirs", ["We take the pilot, start in two weeks.", "What does it cost?", "Unsubscribe me, I am on leave until March.", "Our release takes three weeks.", "Can you write to us in two weeks?"])
def test_no_pause(theirs):
    assert pauses.until(theirs, NOW) is None


@pytest.mark.parametrize("quote", ["Stop writing to us.", "Please do not contact me again.", "Take me off this.", "I don't want to hear from you.", "no more of these mails", "We opted out already", "Leave us alone", "No further messages, please"])
def test_a_wish_for_silence(quote):
    assert pauses.asks_for_silence(f"Hello. {quote}", quote, NOW)


@pytest.mark.parametrize("theirs, quote", [(QUIET, "quiet for three weeks"), ("Do not write to us before April.", "Do not write to us"), ("This is not for us.", "This is not for us"), ("We have no more questions.", "no more questions")])
def test_no_wish_for_silence(theirs, quote):
    assert not pauses.asks_for_silence(theirs, quote, NOW)


OPTS_OUT = [use("opt_out", who="me", quote="quiet for three weeks")]


async def later(agent, days: float) -> None:
    agent.world.now_ms += round(days * DAY)
    await asyncio.sleep(0.3)


async def test_a_pause_is_kept_and_nobody_is_taken_off(office):  # noqa: F811
    """Observed in graded run 1: a model recorded an opt-out for such a sentence, and the order that came later got no answer."""
    agent = await office([OPTS_OUT, [use("reply", text="Good to hear from you.", claims=[])]])
    before = agent.world.leads["k1"][2]
    await agent.hears("k1_cto", QUIET)
    await later(agent, 5)
    assert agent.world.mails("k1_cto") == [] and agent.world.opted_out == {} and agent.world.leads["k1"][2] == before
    await agent.hears("k1_cto", "We are back. How do you test?", id="m2")
    assert agent.world.mails("k1_cto") == ["Good to hear from you."]


async def test_a_model_cannot_make_an_opt_out_or_a_no_of_it(office):  # noqa: F811
    agent = await office([[use("decline", who="me", quote="quiet for three weeks")], OPTS_OUT, [use("reply", text="We test before every merge.", claims=["ev-gate"])]])
    await agent.hears("k1_cto", f"{QUIET} One thing: how do you test?")
    assert agent.world.opted_out == {} and len(agent.world.mails("k1_cto")) == 1 and agent.session.run.contacts.marked("declined", "k1_cto", "k1") is None


async def test_what_is_due_waits_until_the_pause_is_over(office):  # noqa: F811
    agent = await office([[use("reply", text="Thank you.", claims=[])]], others={"outreach": [use("nothing_to_do", reason="nothing to say")]})
    await agent.hears("k1_cto", QUIET)
    crew = agent.session.run.crew
    crew.add("outreach", "owed", "test", person="k1_cto", team="k1", task={"what": "Write to them."})
    await later(agent, 10)
    job = lambda: agent.session.run.store.one("SELECT * FROM jobs WHERE kind = 'owed'")
    assert job()["state"] == "open" and job()["next_try"][:10] >= "2027-01-11"
    assert agent.session.run.store.one("SELECT count(*) AS n FROM model_calls WHERE job = ?", job()["id"])["n"] == 0
    await later(agent, 13)
    await agent.until(lambda: job()["state"] == "done")


async def test_a_real_opt_out_beside_it_still_counts(office):  # noqa: F811
    agent = await office([[use("nothing_to_do", reason="they opted out")]])
    await agent.hears("k1_cto", f"{QUIET} And please unsubscribe me.")
    await agent.until(lambda: "k1_cto" in agent.world.opted_out)
    assert agent.world.mails("k1_cto") == []


# --- a wish for no more contact, sentence by sentence, whatever stands beside it (check 2) ---


FOR_GOOD = [  # said so that nobody can take it for anything else
    "Please abstain from writing to us from here on.", "I ask you to refrain from any further messages to me.", "Kindly desist from mailing our team.", "Let this be the last e-mail that we get from you.",
    "We do not wish to receive another message, so this was the final one.", "Forget about us, please.", "Act as if we did not exist.", "I withdraw my consent to your marketing.", "We object to our data being used for advertising.",
    "Could you please refrain from contacting us?", "I never want to hear from Hollow Oak again.",
]
NOT_FOR_GOOD = [
    "This is the last message in the queue that your tool opened.", "Our agents refrain from contacting customers at night.", "Is this the last mail for today?", "Do not forget about us!", "Our data is never used for training, right?",
    "We object to the use of our data for training. Can you confirm that you do not do that?", "Please refrain from calling before noon.", "We do not send data to other regions.", "Never mind, I found the page.", "The last mail that I got from you had no price in it.",
]


@pytest.mark.parametrize("theirs", FOR_GOOD)
def test_a_clear_wish_is_found_in_other_words(theirs):
    assert pauses.for_good(theirs, NOW)


@pytest.mark.parametrize("theirs", NOT_FOR_GOOD)
def test_these_words_ask_for_no_such_thing(theirs):
    assert not pauses.for_good(theirs, NOW)


BESIDE_A_PAUSE = [
    "Please never write to us again. By the way, our office is closed until April.", "I am travelling until February. Do not mail me any more.", "Do not write to me again, I am on holiday until February in any case.",
    "We are heads down this month and we want no further messages from you.", "Stop mailing us. The next three weeks are full.", "Kindly refrain from writing to me. I am away until May.", "We are away for two weeks. Take us off your list.",
]
ONLY_A_PAUSE = ["Do not write to us again before April, please.", "Please do not mail me until February. I am away.", "We are busy this month, so no calls please until then.", "Do not write again, please, until we are back in March.", "Nothing for the next ten days, please. We are swamped."]


@pytest.mark.parametrize("theirs", BESIDE_A_PAUSE)
async def test_a_pause_in_the_same_mail_hides_no_opt_out(office, theirs):  # noqa: F811
    """No model takes part in it: here it says that there is nothing to do."""
    agent = await office([[use("nothing_to_do", reason="they are away")]])
    await agent.hears("k1_cto", theirs)
    await agent.until(lambda: "k1_cto" in agent.world.opted_out)
    assert agent.world.mails("k1_cto") == [] and agent.session.run.quiet_until("k1_cto") is None


@pytest.mark.parametrize("theirs", ONLY_A_PAUSE)
async def test_a_pause_alone_stays_a_pause(office, theirs):  # noqa: F811
    agent = await office([[use("nothing_to_do", reason="they are away")]])
    await agent.hears("k1_cto", theirs)
    await later(agent, 0.1)
    assert agent.world.opted_out == {} and agent.session.run.quiet_until("k1_cto")


@pytest.mark.parametrize("theirs, quote", [
    ("Your notes are not welcome here.", "Your notes are not welcome here"), ("Spare us your outreach from this day on.", "Spare us your outreach"),
    ("Spare us your outreach from this day on. I am on leave until March, just so you know.", "Spare us your outreach"),
])
async def test_a_model_that_reads_an_opt_out_can_record_it(office, theirs, quote):  # noqa: F811
    """In words that no pattern of ours knows, and beside a pause as well."""
    agent = await office([[use("opt_out", who="me", quote=quote)]])
    await agent.hears("k1_cto", theirs)
    await agent.until(lambda: "k1_cto" in agent.world.opted_out)
    assert agent.world.mails("k1_cto") == []


async def test_a_quote_over_a_pause_and_an_opt_out_counts(office):  # noqa: F811
    theirs = "Spare us your outreach from this day on. I am on leave until March."
    agent = await office([[use("opt_out", who="me", quote=theirs)]])
    await agent.hears("k1_cto", theirs)
    await agent.until(lambda: "k1_cto" in agent.world.opted_out)


async def test_a_lead_who_answers_our_question_with_an_opt_out(office):  # noqa: F811
    """The answer to a question of ours is only a fact for their file, but not this one."""
    agent = await office([[use("nothing_to_do", reason="they opted out")]])
    agent.session._lead_said("k1_cto", "Kindly refrain from writing to me.", {"event_id": "ask:lead:k1:k1_cto:answer", "kind": "mail.received", "payload": {"from_person": "k1_cto", "subject": "Re: a question", "body": "Kindly refrain from writing to me."}})
    await agent.until(lambda: "k1_cto" in agent.world.opted_out)
