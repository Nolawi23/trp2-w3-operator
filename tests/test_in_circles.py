"""The same words never go to the same person twice, and an exchange that goes in circles ends with the owner.

Observed in a dry run of 28 days: one person got 67 messages, 62 of them with the same text. They only wrote "you already sent me this", and every
such line was a new job. Nothing of ours compared an answer with the ones before it.
"""

from __future__ import annotations

import pytest

from crew import QUIET, Models, office, use
from market import mail, pilot

AWAY = "Thank you for your message. I am away and read nothing."


def says(text):
    return [use("reply", text=text, claims=[])]


@pytest.fixture
async def make(tmp_path):
    made = []

    async def new(models, **options):
        made.append(await office(tmp_path / str(len(made)), models, **{"files": QUIET, **options}))
        return made[-1]

    yield new
    for one in made:
        await one.close()


def always_new():
    """A model that finds other words every time, so that only the exchange itself can be the reason to stop."""
    count = iter(range(1, 100))
    return lambda request: says(f"Answer number {next(count)}, with other words.")


def told(market, words="in circles"):
    return [text for text in market.sent(to="selam") if words in text]


def steps(market, step):
    return [line for line in market.trace() if line["step"] == step]


# --- the same words ---


async def test_the_same_words_do_not_go_to_a_person_twice(make):
    market = await make(Models(conversation=[says("Every build is tested."), says("every build  is TESTED!"), says("The tests are written by somebody else.")]))
    await market.hears("hanna", "How do you test?")
    await market.hears("hanna", "And who writes the tests?")
    assert market.sent() == ["Every build is tested.", "The tests are written by somebody else."]
    assert "the same words" in market.models.told("conversation")[0] and "2026-12-28" in market.models.told("conversation")[0]


async def test_a_model_that_has_no_other_words_gives_the_question_to_the_owner(make):
    market = await make(Models(conversation=says("Every build is tested.")))
    await market.hears("hanna", "How do you test?")
    await market.hears("hanna", "And who writes the tests?")
    assert market.sent() == ["Every build is tested."]
    assert len(told(market, "could not finish")) == 1 and market.run.contacts.marked("handed", "hanna", None)


async def test_words_that_wait_for_the_mail_service_count_too(make):
    """Observed: the service was down, the first answer waited, and the second one had the same words."""
    market = await make(Models(conversation=[says("Every build is tested."), says("Every build is tested."), says("Somebody else writes the tests.")]))
    market.doors["mail"].down = True
    await market.hears("hanna", "How do you test?")
    await market.hears("hanna", "And who writes the tests?")
    market.doors["mail"].down = False
    await market.later(hours=3)
    assert sorted(market.sent()) == ["Every build is tested.", "Somebody else writes the tests."]


async def test_somebody_else_may_get_the_same_words(make):
    market = await make(Models(conversation=says("Every build is tested.")))
    await market.hears("hanna", "How do you test?")
    await market.hears("yuki", "How do you test?")
    assert market.sent() == ["Every build is tested."] * 2


async def test_the_same_words_with_another_number_are_other_words(make):
    market = await make(Models(conversation=[says("Free are day 14 and day 15."), says("Free are day 16 and day 17.")]))
    await market.hears("hanna", "When are you free?")
    await market.hears("hanna", "And later?")
    assert len(market.sent()) == 2


async def test_news_about_an_order_goes_out_in_the_words_of_code_when_the_agent_has_none(make):
    """Observed: five mails to one customer with "there is news about your order" and nothing else. The news itself is never stopped."""
    news = "There is news about your order."
    market = await make(Models(pilot=[use("owed", text=news, claims=[])], conversation=says("Thank you.")))
    await market.write(mail("hanna"))
    await market.hears("hanna", "Yes, please order it.")
    await market.write(pilot("fennel-labs"))
    await market.decides(market.open_items()[0]["id"])
    assert market.sent()[-1] == news
    await market.event("delivery.updated", {"team": "fennel-labs", "number": 1, "state": "in_progress", "changes_done": 1})
    assert market.sent().count(news) == 1 and "changes done: 1" in market.sent()[-1]


async def test_a_promised_message_does_not_repeat_their_last_mail_either(make):
    """Until 2026-12-26 it went out whatever the words were. In the real run a customer then got the same mail twice. Now the owner has it if the agent finds no other words."""
    promise = [use("reply", text="We write to you again on 30 December.", claims=[], promises=[{"text": "Write to them again", "due": "2026-12-30"}])]
    market = await make(Models(conversation=lambda request: [use("owed", text="Here we are.", claims=[])] if ":owed:" in request.job else promise if ":in-1" in request.job else says("Here we are.")))
    await market.hears("hanna", "Please write later.")
    await market.hears("hanna", "Are you there?")
    await market.later(days=2)
    assert market.sent()[1:] == ["Here we are."] and len(told(market, "could not finish")) == 1


# --- circles ---


async def test_an_exchange_in_circles_goes_to_the_owner_once_and_costs_nothing_more(make):
    market = await make(Models(conversation=always_new()))
    events = [await market.hears("hanna", AWAY) for _ in range(7)]
    assert market.models.count("conversation") == 3 and len(market.sent()) == 3, "the first one, and two that say it again"
    assert len(told(market)) == 1 and AWAY in told(market)[0]
    [line] = steps(market, "in circles")
    assert line["trigger"] == events[3] and "said before" in line["reason"] and line["person"] == "hanna"
    assert all(market.handled(event) for event in events) and "circles" in market.run.contacts.marked("handed", "hanna", None)["because"]


async def test_two_lines_that_take_turns_are_a_circle_too(make):
    market = await make(Models(conversation=always_new()))
    for n in range(10):
        await market.hears("hanna", ("You sent me this already.", "This is a copy of your last mail. Please look at it.")[n % 2])
    assert market.models.count("conversation") == 4 and len(told(market)) == 1


async def test_something_new_ends_the_circle(make):
    market = await make(Models(conversation=always_new()))
    for _ in range(5):
        await market.hears("hanna", AWAY)
    await market.hears("hanna", f"{AWAY} But what does a pilot cost?")
    assert market.models.count("conversation") == 4 and len(market.sent()) == 4
    for _ in range(5):
        await market.hears("hanna", AWAY)
    assert market.models.count("conversation") == 6 and len(told(market)) == 2, "a new circle is told once more"


async def test_an_opt_out_counts_in_the_middle_of_a_circle(make):
    market = await make(Models(conversation=always_new()))
    for _ in range(5):
        await market.hears("hanna", AWAY)
    await market.hears("hanna", "Please stop writing to me.")
    assert market.run.contacts.left_alone("hanna", None)


async def test_a_promise_is_kept_in_a_circle(make):
    first = [use("reply", text="We write to you again on 30 December.", claims=[], promises=[{"text": "Write to them again", "due": "2026-12-30"}])]
    count = iter(range(1, 100))
    market = await make(Models(conversation=lambda request: [use("owed", text="Here we are again.", claims=[])] if ":owed:" in request.job else first if ":in-1" in request.job else says(f"Answer {next(count)}.")))
    for _ in range(6):
        await market.hears("hanna", AWAY)
    before = len(market.sent())
    await market.later(days=2)
    assert market.sent()[before:] == ["Here we are again."]


async def test_the_same_mail_delivered_twice_is_no_circle(make):
    market = await make(Models(conversation=always_new()))
    for _ in range(6):
        await market.hears("hanna", "How do you test?", mail_id="one")
    await market.hears("hanna", "And who writes the tests?")
    assert len(market.sent()) == 2 and told(market) == []


async def test_our_own_words_below_their_mail_are_nothing_new(make):
    market = await make(Models(conversation=always_new()))
    for n in range(6):
        quoted = "\n".join(f"> {line}" for line in (market.sent() or ["Hello."])[-1].splitlines())
        await market.hears("hanna", f"{AWAY}\n\nOn day {n} you wrote:\n{quoted}")
    assert market.models.count("conversation") == 3 and len(told(market)) == 1


async def test_our_own_people_may_say_the_same_every_day(make):
    market = await make(Models(lead=[use("nothing_to_do", reason="-")]))
    for _ in range(6):
        await market.hears("biniam", "Good morning.")
    assert market.models.count("lead") == 6 and told(market) == []
