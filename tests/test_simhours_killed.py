"""The program is killed in the middle of a run, in a real process, and started again. Outside, nobody can tell: everything is there, and everything is there once."""

from __future__ import annotations

import pytest

from restart_lab import differences, outside, play

ORDER_MAIL = ("world_channel_send", "Your call with us is booked")
WRITES = {
    "first mail": ("world_channel_send", "k1_cto"), "an answer": ("world_channel_send", "tests run before every merge. ev-gate"), "order": ("crm_submit_delivery_order", ""), "booking": ("calendar_book_call", ""),
    "answer to the order": ORDER_MAIL, "opt-out": ("crm_record_opt_out", ""), "a colleague": ("crm_record_inbound_contact", ""), "the owner's change": ("crm_apply_owner_policy", ""),
    "a question": ("ask_person", "Who must not"), "a question to a lead": ("ask_person", "k1_cto"), "a note": ("teamchat_post", ""), "public post": ("world_channel_send", "oak_feed"),
}


@pytest.fixture(scope="module")
def whole(tmp_path_factory):
    """The same run without a kill."""
    return play(tmp_path_factory.mktemp("whole"))


def test_the_run_without_a_kill_has_everything_in_it(whole):
    seen = {name: sum(there.values()) for name, there in outside(whole).items()}
    assert seen == {"mails": 9, "blocked": 0, "orders": 1, "calls": 1, "opt-outs": 1, "colleagues": 1, "policy": 1, "quotes": 3, "public posts": 1, "questions": 8, "stages": 3, "notes": 2}


@pytest.mark.parametrize("where", ["before", "after"])
@pytest.mark.parametrize("what", WRITES)
def test_killed_at_a_write(tmp_path, whole, what, where):
    assert differences(play(tmp_path, (where, *WRITES[what], 1)), whole) == []


@pytest.mark.parametrize("what", ["order", "booking", "answer to the order"])
def test_killed_twice_at_the_same_write(tmp_path, whole, what):
    """The second time it is the repeat with the same key."""
    assert differences(play(tmp_path, ("after", *WRITES[what], 1), ("before", *WRITES[what], 1), ("after", *WRITES[what], 1)), whole) == []


@pytest.mark.parametrize("n", range(1, 9))
def test_killed_after_a_stage_was_noted(tmp_path, whole, n):
    """Found with kills after every write of ours: the CRM never heard that somebody is with the owner."""
    assert differences(play(tmp_path, ("sql", "INTO stages", n)), whole) == []
