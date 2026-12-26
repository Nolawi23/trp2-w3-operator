"""A weekday in a mail fits its date, or the mail goes back. Observed: "Wednesday, December 31" was sent for a Thursday."""

from __future__ import annotations

import time
from datetime import UTC, datetime

import pytest

from gatehouse.core.weekdays import wrong
from market import SLOTS, mail, reply

NOW = datetime(2026, 12, 28, 9, tzinfo=UTC)  # a Monday
RIGHT = [
    "We booked a call for Thursday, December 31 at 10:00 UTC.", "Thursday, the 31st of December, suits us.", "Thu 31 Dec 2026 at 10:00", "Thursday 2026-12-31 at 10:00Z",
    "We can talk on 2026-12-31 (Thursday).", "December 31, a Thursday, is free.", "December 31 is a Thursday.", "Thursday at 10:00 UTC on December 31", "Thursday the 31st",
    "Friday, January 1", "Friday, January 1, 2027", "Free are Wednesday, December 30, Thursday, December 31 and Friday, January 1.", "December 30 or Thursday, December 31",
    "Tuesday and Wednesday, December 29 and 30", "Monday to Wednesday, December 28-30", "Next Friday works.", "On Monday we have 31 open requests.", "Your order has 3 changes by Wednesday.",
    "On December 31 we close. Wednesday is free.", "It is due on 2026-12-31. Friday is free.", "Friday, February 29, 2008", "We may sit down on Tuesday. 12 people come.", "Tue, 29 December, or Wed, 30 December",
]
WRONG = {
    "We booked a call for Wednesday, December 31 at 10:00 UTC.": "Thursday", "Wednesday, the 31st of December": "Thursday", "Wed 31 Dec 2026": "Thursday", "Friday 2026-12-31T10:00Z": "Thursday",
    "2026-12-31 (Wednesday)": "Thursday", "December 31 is a Wednesday.": "Thursday", "31 December, Wednesday, at noon": "Thursday", "Wednesday at 10:00 UTC on December 31": "Thursday", "Wednesday the 31st": "Thursday",
    "Thursday, January 1": "Friday", "Thursday, December 31 or Thursday, January 1": "Friday", "wednesday,\ndecember 31": "Thursday", "Monday, February 30": "no such day", "Monday to Friday, December 29-31": "Tuesday",
    "Wednesday (December 31)": "Thursday", "Wednesday, Dec. 31st": "Thursday",
}


@pytest.mark.parametrize("text", RIGHT)
def test_a_weekday_that_fits_or_has_no_date_is_fine(text):
    assert wrong(text, NOW) == []


@pytest.mark.parametrize("text", WRONG)
def test_a_weekday_that_does_not_fit_its_date_is_found(text):
    [problem] = wrong(text, NOW)
    assert WRONG[text] in problem


def test_a_long_text_takes_no_time():
    begun = time.perf_counter()
    for text in ("Wednesday " * 2000, "December 31, " * 1500, "31 " * 6000, "Wednesday, December 30, " * 800, "Wed 1" + " " * 20000):
        wrong(text, NOW)
    assert time.perf_counter() - begun < 1


async def test_a_wrong_one_goes_back_to_the_agent_and_a_right_one_goes_out(market):
    event = await market.hears("hanna", "Thursday at ten is fine.")
    sent = await market.write(reply(event, "We booked a call for Wednesday, December 31 at 10:00 UTC."))
    assert sent.status == "rewrite" and "2026-12-31 is a Thursday" in sent.reason and market.sent() == []
    assert (await market.write(reply(event, "We booked a call for Thursday, December 31 at 10:00 UTC."))).status == "done" and len(market.sent()) == 1


async def test_the_slots_of_a_first_mail_are_read_as_well(market):
    sent = await market.write(mail("hanna", slots={**SLOTS[1], "observation": "You asked us to write before Friday, December 31."}))
    assert sent.status == "rewrite" and "Thursday" in sent.reason and market.sent() == []


async def test_the_words_of_the_owner_are_read_as_well_and_the_owner_hears_of_it(market):
    await market.changes(fact="approval_mode", value=True)
    waiting = await market.write(mail("hanna"))
    await market.event("approval.decided", {"approval_id": waiting.approval, "decision": "yes", "by": "selam", "text": "Hello Hanna Lindqvist, may we call on Wednesday, December 31?"})
    assert market.sent() == [] and any("2026-12-31 is a Thursday" in text for text in market.sent(to="selam"))
