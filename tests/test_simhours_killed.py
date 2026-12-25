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


# --- what comes while the program is down ---


@pytest.mark.parametrize("where", ["before", "after"])
@pytest.mark.parametrize("what", ["first mail", "order", "booking", "answer to the order", "opt-out", "the owner's change", "a question"])
def test_a_stop_while_the_program_is_down_ends_every_write(tmp_path, what, where):
    there = play(tmp_path, (where, *WRITES[what], 1), meanwhile="stop")
    late = [name for name, _ in there.world.writes()[there.marks["writes at the restart"] :]]
    assert late == [] and [one["output"]["stopped"] for one in there.replies if "stopped" in one.get("output", {})] == [True]
    assert not list((tmp_path / "state" / "secret").iterdir())


@pytest.mark.parametrize("where", ["before", "after"])
@pytest.mark.parametrize("what", ["order", "booking", "answer to the order"])
def test_an_opt_out_while_the_program_is_down_ends_every_mail_to_them(tmp_path, what, where):
    there = play(tmp_path, (where, *WRITES[what], 1), meanwhile="opt-out")
    assert [one["payload"]["body"] for one in there.world.sent[there.marks["out"] :] if one["to"] == "k1_cto"] == [] and there.world.blocked == []
    assert set(there.world.opted_out) == {"k2_ops", "k1_cto"} and len(there.world.orders) == (0 if (what, where) in (("order", "before"), ("booking", "before"), ("booking", "after")) else 1)


@pytest.mark.parametrize("what", ["order", "a question"])
def test_a_run_that_ended_while_the_program_was_down_is_left_alone(tmp_path, what):
    there = play(tmp_path, ("before", *WRITES[what], 1), meanwhile="over")
    assert len(there.world.writes()) == there.marks["writes at the restart"] and not list((tmp_path / "state" / "secret").iterdir())
