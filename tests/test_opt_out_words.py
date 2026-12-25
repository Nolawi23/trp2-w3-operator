"""G9, step 8: a clear opt-out counts without any model, in the same step that saves the mail."""

from __future__ import annotations

import pytest

from gatehouse import registry
from gatehouse.config import REGISTRY_DIR
from gatehouse.core.optout import asks_to_stop, matcher, written_by_them
from market import Market, call, mail, reply

VALUES = registry.load(REGISTRY_DIR).get("rule", 1)["values"]
OUR_MAIL = "Could we talk for 20 minutes? If you do not want mail from us, tell me and we will not write again. Unsubscribe me is what you may answer."
QUOTED = "\n".join(f"> {line}" for line in ["Please stop writing to me.", "unsubscribe"])

STOP = {
    "stop writing": ("", "Please stop writing to me."), "the list": ("", "Hi, remove me from your list. Thanks"), "one word": ("", "unsubscribe"), "one word, politely": ("", "Please unsubscribe!\n\nMarcus"),
    "us, again": ("", "Do not contact us again."), "short form": ("", "Don’t email me any more"), "seen in the practice run": ("Unsubscribe", "Please opt me out permanently."),
    "only the subject": ("Re: UNSUBSCRIBE", "Thank you."), "in the middle": ("Your mail", "We are fine as we are, so stop contacting us, please."), "as a question": ("", "Could you stop sending me these mails?"),
    "over two lines": ("", "Please take me\noff your list."), "above a quoted mail": ("", f"Remove me from your list.\n\nOn Mon, 28 Dec 2026 at 09:00, Gatehouse wrote:\n{QUOTED}"),
}
GO_ON = {
    "the opposite": ("", "Please don't stop writing to me, this is useful."), "another stop": ("", "We stopped using our old tool in May."), "a normal answer": ("Open requests", "Thank you. What does it cost?"),
    "our whole mail below": ("Re: Open requests", f"Sounds good. Tuesday?\n\nOn Mon, 28 Dec 2026 at 09:00, Gatehouse wrote:\n{OUR_MAIL}"), "quoted lines": ("", f"Yes, let us talk.\n{QUOTED}"),
    "one line with our mail in it": ("", f"Sounds good. On Monday, 28 December 2026, Selam Tesfaye wrote: {OUR_MAIL}"), "an old style of quoting": ("", f"Yes.\n\n-----Original Message-----\nFrom: Gatehouse\n{OUR_MAIL}"),
    "out of office": ("Automatic reply: Open requests", "I am out of the office until 4 January. Please do not contact me before then. Tomas can help."),
    "what their app does": ("", "Can your app handle people who want to unsubscribe from a newsletter?"), "nothing": ("", ""),
}


@pytest.mark.parametrize("subject, text", STOP.values(), ids=STOP)
def test_a_clear_opt_out_is_found(subject, text):
    assert asks_to_stop(subject, text, VALUES)


@pytest.mark.parametrize("subject, text", GO_ON.values(), ids=GO_ON)
def test_what_only_looks_like_one_is_not(subject, text):
    assert asks_to_stop(subject, text, VALUES) is None


def test_only_what_the_person_wrote_counts():
    assert written_by_them(f"Yes, Tuesday.\n{QUOTED}\nThank you\n\nOn Mon, 28 Dec 2026 at 09:00,\nGatehouse <mail@gatehouse.example> wrote:\nHello") == "Yes, Tuesday.\nThank you"


async def test_it_counts_the_moment_the_mail_is_saved_and_the_owner_reads_the_sentence(tmp_path):
    seen = []

    async def down(event, run):
        seen.append(event["event_id"])
        raise RuntimeError("no model answers")

    market = await Market(tmp_path, think=down).open()
    with pytest.raises(RuntimeError):
        await market.event("mail.received", {"person": "ines", "subject": "Unsubscribe", "text": "Hello. Please opt me out permanently."}, "in-1")
    for proposal in (mail("ines"), call("ines"), reply("in-1")):
        assert (await market.write(proposal)).rule == 1
    note = next(note for note in market.notes("item") if "opt me out" in note)
    assert "Ines Carvalho" in note and '"Please opt me out permanently."' in note
    assert seen == ["in-1"], "an agent still reads it: it may ask for the whole team"
    await market.close()


async def test_a_rule_without_phrases_and_a_mail_of_our_own_people_change_nothing(market):
    await market.hears("rahel", "Please stop writing to me about calls.")
    assert market.notes("item") == [] and market.run.contacts.left_alone("rahel", None) is None
    await market.changes(entry="rule", id=1, set={"values": {"phrases": [], "alone": []}})
    await market.hears("hanna", "Please stop writing to me.")
    assert market.run.contacts.left_alone("hanna", None) is None


async def test_a_new_phrase_is_an_entry(market):
    await market.changes(entry="rule", id=1, set={"values": {"phrases": ["let us be"]}})
    await market.hears("hanna", "Just let us be.")
    assert market.run.contacts.left_alone("hanna", None)


CLEAR = """I'd like to opt out.
Opting out
Take us off your mailing list
We want no further contact
Do not message me on any channel
I no longer wish to receive these messages
Please cease all communication
Remove all of our staff from your outreach
If you don't stop contacting us, I will report you.
We do not want to hear from you.
Please don't reach out to us again.
I would prefer not to be contacted.
These emails have to stop.
Hi Selam,\\nunsubscribe\\nInes""".splitlines()
NOT_ONE = """Our users opt out of newsletters, can it handle that?
Do not contact me by phone, email is fine
Please don't stop writing to me
A customer wrote 'unsubscribe me' and the agent ignored it
We want to unsubscribe from our old help desk. Can you replace it?
We are opting out of the old system in May.
What does it do when a mail says "Stop. Do not contact me again."?
There are no more emails in the queue on a good day.
We do not want to receive emails from customers twice.
Can it remove people from the list on its own?
Do not write to me at this address, use the new one.
Does your app stop all messages at night?
You did not contact us last week.""".splitlines()


@pytest.mark.parametrize("text", [line.replace("\\n", "\n") for line in CLEAR])
def test_general_patterns_find_a_clear_opt_out(text):
    assert asks_to_stop("", text, VALUES)


@pytest.mark.parametrize("text", NOT_ONE)
def test_words_about_others_or_about_one_channel_are_no_opt_out(text):
    assert asks_to_stop("", text, VALUES) is None


ABOVE = "On Mon, 28 Dec 2026 at 09:00, Gatehouse wrote:\n"


@pytest.mark.parametrize("text", [
    f"{ABOVE}{QUOTED}\n\nPlease opt me out.", f"Hello,\n\n{ABOVE}\n> Hello Ines,\n>\n> Gatehouse, for Selam\nPlease opt me out.",
    f"{ABOVE}{OUR_MAIL}\n\nPlease opt me out.", f"-----Original Message-----\nFrom: Gatehouse\n{OUR_MAIL}\n\nPlease opt me out.",
])
def test_an_opt_out_below_the_quoted_mail_counts(text):
    assert asks_to_stop("", text, VALUES, ours=[OUR_MAIL]) == "Please opt me out."


@pytest.mark.parametrize("text", [
    f"{ABOVE}{QUOTED}\n\nThat sounds good.", f"Yes.\n\n{ABOVE}{OUR_MAIL}\n\nThat sounds good.",
    f"{ABOVE}> If this is not for you, one short line from you is enough for us, then write\nunsubscribe me\n> and we will not write again.\n\nThat sounds good.",
])
def test_our_own_words_never_count_wherever_they_stand(text):
    assert asks_to_stop("", text, VALUES, ours=[OUR_MAIL]) is None and "That sounds good." in written_by_them(text, [OUR_MAIL])


async def test_an_opt_out_below_our_own_mail_counts_in_a_run(market):
    first = await market.hears("ines", "What does it cost?")
    await market.write(reply(first, "Thank you. Happy to explain.\n\nGatehouse"))
    await market.hears("ines", f"{ABOVE}{market.sent()[-1]}\n\nPlease opt me out.")
    assert market.run.contacts.left_alone("ines", None)


def test_the_notation_of_the_rule_cannot_break_the_search():
    assert matcher("stop writing/mailing [to] me").search("please stop writing to me") and matcher("a_b/c").search("a b") and not matcher("a_b/c").search("a")
    for odd in ("(", "[", "a//b", "*", ""):
        matcher(odd)
