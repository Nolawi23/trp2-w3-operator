"""The owner's entry and the approved mails name the same length of a call. The check of our texts believes the entry, so two numbers would make one of them a lie."""

from __future__ import annotations

import re

import pytest

from crew import FILES

NAMED = {id: [int(number) for number in re.findall(r"\b(\d+)[- ]minutes?\b", template["body"])] for id, template in FILES.all("template").items() if template["kind"] == "mail"}


@pytest.mark.parametrize("id", [id for id, minutes in NAMED.items() if minutes])
def test_an_approved_mail_asks_for_as_long_as_a_call_lasts(id):
    assert set(NAMED[id]) == {FILES.owner["call_minutes"]}


def test_the_mails_do_name_a_length():
    assert sum(map(bool, NAMED.values())) >= 3, "else the test above checks nothing"
