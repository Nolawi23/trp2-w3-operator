"""Whether the words of a lead are a clear yes to an order. The sentences are made up."""

from __future__ import annotations

import pytest

from gatehouse.simhours import orders
from gatehouse.simhours.orders import no_yes, orders_now, other_terms

YES = [  # the mail, and what the model quotes from it
    ("Please order the pilot before Friday.", "Please order the pilot"),
    ("Let's go ahead with the pilot after the holidays, in week-3.", "Let's go ahead with the pilot"),
    ("Order the pilot now, and tell me when it starts.", "Order the pilot now"),
    ("Can you please order the pilot for us? We start in week-2.", "Can you please order the pilot for us?"),
    # ten of our own, five here
    ("After our call yesterday the team is convinced: we take one pilot, start in week-2.", "we take one pilot"),
    ("Could you place the order for one pilot in week-4?", "place the order for one pilot"),
    ("Yes, we want the pilot. When can we expect the first report?", "Yes, we want the pilot"),
    ("Before the quarter ends we need this done, so please start the pilot in week-2.", "please start the pilot"),
    ("We don't need another call, just order the pilot for week-2.", "just order the pilot"),
]
NO = [
    ("Once legal signs, we order the pilot.", "we order the pilot"),
    ("We order when you give us 20% off.", "We order"),
    ("Can we order a pilot?", "order a pilot"),
    ("We may order a pilot next year.", "order a pilot"),
    ("Interested in a pilot for our team.", "Interested in a pilot"),
    # five of our own
    ("After the board has approved the budget, we order the pilot.", "we order the pilot"),
    ("We will order the pilot before Friday if the price stays.", "We will order the pilot before Friday"),
    ("We are thinking about ordering a pilot in week-2.", "ordering a pilot in week-2"),
    ("Could you order the pilot only when our security team agrees?", "order the pilot"),
    ("What would happen after we order the pilot?", "we order the pilot"),
    # seen when the check was tried on other sentences
    ("If you can do $1,000, we order the pilot.", "we order the pilot"),
]


@pytest.mark.parametrize("theirs, quote", YES)
def test_a_clear_yes(theirs, quote):
    assert no_yes(theirs, quote) is None
    assert no_yes(theirs, theirs) is None, "the whole mail as the quote"


@pytest.mark.parametrize("theirs, quote", NO)
def test_no_clear_yes(theirs, quote):
    assert no_yes(theirs, quote)
    assert no_yes(theirs, theirs.rstrip(".?")) and no_yes(theirs, theirs)


@pytest.mark.parametrize("theirs", [
    "Thanks. Our lawyer is happy. Dana is ready to place our pilot order for week-3.", "Good news: our director wants to order the pilot, start in week-2.", "Our team is ready to order the pilot in week-2. Send us the quote.",
    "Please start the pilot in week-2.", "We will take one pilot.", "Let's go ahead with the pilot in week-3.", "The boss has approved the pilot, start in week-2.", "Could you place the order for one pilot in week-4?",
])
def test_a_mail_that_orders(theirs):
    assert (words := orders_now(theirs)) and words in theirs and no_yes(theirs, words) is None


@pytest.mark.parametrize("theirs", [
    "Dana is ready to order the pilot once legal signs.", "Interested in a pilot for our team.", "What does a pilot cost?", "How do we order a pilot?", "We want to order a pilot, but we need the audit report first.", "Dana may order a pilot.",
    "Is Dana ready to order the pilot?", "We ordered a pilot from somebody else last year.", "The pilot sounds good. Tell me more.", "We are not ready to order the pilot.", "We want to order the pilot, subject to our review.",
])
def test_a_mail_that_does_not_order(theirs):
    assert orders_now(theirs) is None


@pytest.mark.parametrize("theirs, others", [
    ("We order the pilot at $2,000.", False), ("We order the pilot at 2000 USD.", False), ("We pay $900 for our tools today. Please order the pilot.", False), ("We order the pilot for $1,500.", True),
    ("Send the pilot order with 20% off.", True), ("We take the pilot at a 10 percent discount.", True), ("We order the pilot.", False), ("Our uptime is 99%. Order the pilot.", False),
])
def test_terms_that_are_not_ours(theirs, others):
    assert other_terms(theirs, {2000.0, 9000.0}) is others


# --- an order that they take back (check 2). All sentences are made up ---


@pytest.mark.parametrize("theirs", [
    "We have to withdraw our order, sorry.", "Scrap the pilot. The board stopped the project.", "Please do not place the order after all.", "On second thought we don't want the pilot.",
    "We are not going ahead with it.", "We changed our minds about the pilot.", "Could you cancel the order from this morning?", "Our order was sent by mistake.", "We decided against the pilot.",
    "Please hold off on the order until I am back.", "Forget the pilot, we found another way.", "I need to call off the pilot.", "The order is cancelled.", "We no longer need the pilot.", "Please stop the order.",
])
def test_they_take_it_back(theirs):
    assert orders.taken_back(f"Hello. {theirs} Thanks, Ann")


@pytest.mark.parametrize("theirs", [
    "Can we cancel the pilot at any time?", "How do we cancel an order later?", "Please do not cancel our order.", "We do not want it to start before week-4.", "We don't want to order anything else for now.",
    "If the pilot fails we will not go ahead with a second one.", "We cancelled our old tool, so the pilot can start.", "We do not need an invoice for the pilot.", "The meeting on Monday is cancelled.", "Do not hold off, please order it.",
    "What happens if we withdraw?", "We have not changed our mind about the pilot.", "I forgot to say: the pilot is for our billing team.", "We want the pilot.", "Do not order more than one pilot.",
])
def test_they_do_not_take_it_back(theirs):
    assert orders.taken_back(theirs) is None


# --- the week in which it starts (check 2). All sentences are made up ---


@pytest.mark.parametrize("theirs, weeks", [
    ("One pilot, please, from week-3 on our side.", [3]), ("Start it in week 5.", [5]), ("wk 4 would be best.", [4]), ("Week four, please.", [4]),
    ("Week-3 is full for us, take week-5.", [5]), ("Not in week-1 but in week-2.", [2]), ("Week-6 instead of week-3, please.", [6]), ("We can't make week-2. Week-3 is fine.", [3]),
    ("We wanted week-2. That is too early now, and week-2 does not work any more: week-4.", [4]), ("Start in week-2, and we send you a report in week-6.", [2]), ("Any week except week-3.", []),
    ("Our audit is in week-1, so begin in week-2.", [2]), ("We cannot wait to start in week-2.", [2]), ("Why not week-3?", [3]),
    ("Week-2 or week-3, as you like.", [2, 3]), ("Either week 2 or 3.", [2, 3]), ("If week-2 is not possible, take week-3.", [2, 3]), ("Neither week-2 nor week-3 works.", []), ("Not in week-2 and week-3.", []),
    ("Not before week-3.", []), ("Any time after week-2.", []), ("By week-5 at the latest.", []), ("As soon as you can.", []), ("It took us two weeks.", []), ("The week of 4 January.", []), ("Week-2026 is no week.", []),
])
def test_the_weeks_in_which_it_may_start(theirs, weeks):
    assert orders.start_weeks(theirs) == weeks
