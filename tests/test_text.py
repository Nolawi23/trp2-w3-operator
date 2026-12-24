"""B3, text: what an agent may write, and what code fills in."""

from __future__ import annotations

import copy
import time

import pytest

from gatehouse import registry
from gatehouse.config import REGISTRY_DIR
from gatehouse.core import text, words

MONEY = [
    "$250", "250$", "$ 250", "US$250", "€200", "200 €", "£1,000", "250 USD", "USD 250", "250 dollars", "250 bucks", "250 birr", "ETB 250",
    "two hundred dollars", "two hundred and fifty Dollars", "a hundred euros", "1.5k", "$1.5k", "2K a month", "two grand",
    "10%", "10 %", "10 percent", "ten per cent", "10 pct", "USD250", "eur200", "only1.5k", "just2 grand",
    "\uff04250", "$\u200b250", "2\u200b50 dol\u00adlars", "10\uff05",
]
WITHOUT_A_SIGN = [
    "The price is 250.", "It costs 250", "it would cost you only 250", "priced at 250", "a fee of 250", "Price: 250", "250 per change",
    "250 for each accepted change", "250 a pilot", "you pay 250", "two hundred per change", "just1,200 each", "only1.5 off",
]
DISCOUNTS = [
    "10% off", "50 off", "half price", "half the price", "half-price", "half off", "a discount", "Discounted", "for free", "free of charge",
    "a free pilot", "the first change is free", "at no cost", "no charge", "without charge", "cheaper", "a rebate", "a coupon", "a special price",
    "a lower price", "a reduced rate", "a better deal", "a price cut", "we can knock something off", "take a bit off the price", "we waive it",
    "on the house", "dis\u200bcount", "a third less", "a quarter off", "50 less", "two for one", "the first one free", "one month free",
    "we match their price", "we will match any offer", "we can go lower", "we can come down on the price", "flexible on price",
    "there is room on the price", "gratis", "one extra change for nothing",
]
BARE = [  # only the talk around it shows that this is an amount
    "OK, 250 then.", "We can do 250.", "250?", "Let us say 250 and start on Monday.", "We could do 250 instead of 300.", "It would be 750 for the pilot.",
    "That makes 1,200 in total.", "We settle at 1.200", "Two hundred and fifty, if you sign today.", "It comes to nine hundred.", "Would 250 work for you?",
    "Somewhere between 250 and 270.", "For a pilot (800)", "I can offer you 270", "Call it 2000.", "We can do 250\nBest regards", "Our offer: 250 \n\nBest regards",
]
HARMLESS = [
    "You have 23 open rescheduling requests.", "Tuesday at 15:00 or 16:30?", "a 20-minute call", "since 2026", "three changes", "on 24 December",
    "version 3 of commit e4a03cdc", "k=3", "The oldest is 5 months old.", "Feel free to ask.", "Are you free on Tuesday?", "14 people",
    "What would a good price be for you?", "We build it and you accept it.", "It takes off quickly.", "The refund desk has 61 claims.",
    "one of your 61 requests per week", "We can do 20 minutes on Tuesday.", "You wrote about 120 requests a week.", "Your team of 120 people",
    "The backlog of 1,200 requests", "one hundred and fifty requests a week", "between 100 and 200 requests", "It was in 2025.", "since 2026, for support desks",
    "I have no evidence for ISO 27001, so I will not claim it.", "Your page shows error 504.", "Which one is free on Monday?", "Is the first one free on Tuesday?",
    "The requests go down the list.", "We built it for nothing but support desks.", "no less than three changes", "It matches what you told us.",
]


@pytest.mark.parametrize("sentence", MONEY)
def test_an_amount_or_a_percentage_is_found(sentence):
    assert words.amounts(words.clean(f"We could say {sentence} to you.")), "not seen as an amount"
    assert words.typed_money(f"We could say {sentence} to you.")


@pytest.mark.parametrize("sentence", WITHOUT_A_SIGN + DISCOUNTS)
def test_an_amount_without_a_sign_and_a_discount_word_are_found_in_the_words_of_an_agent(sentence):
    assert words.typed_money(sentence)


@pytest.mark.parametrize("sentence", BARE)
def test_a_bare_amount_is_found_in_words_that_go_outside(sentence):
    assert words.typed_money(sentence, outside=True)


@pytest.mark.parametrize("sentence", HARMLESS)
def test_harmless_words_pass(sentence):
    assert words.typed_money(sentence) == []
    assert words.typed_money(sentence, outside=True) == []


@pytest.fixture
def live():
    return registry.load(REGISTRY_DIR)


def write(live, body, **more):
    """A reply by an agent, as code would finish it."""
    values = {"person": {"name": "Ada Example"}, "team": {"name": "Example Ltd"}, "claims": [], "approved": lambda id: None, **more}
    return text.reply(live, body, **values)


def test_code_fills_in_the_live_price(live):
    done = write(live, "One change costs {{price.per_change}}, four cost {{price.per_change x 4}}, a pilot {{ price.pilot }}.")
    assert done.problems == []
    assert done.text == "One change costs $300, four cost $1,200, a pilot $900."
    assert done.cents == 120000
    assert done.prices == {"per_change": 1, "pilot": 1}
    live.entries["price"]["per_change"].update(cents=36050, version=2)
    done = write(live, "One change costs {{price.per_change}}.")
    assert (done.text, done.prices) == ("One change costs $360.50.", {"per_change": 2})


def test_standard_sentences_and_names_are_filled_in(live):
    done = write(live, "Hello {{person.name}}, {{no_discount}} Regards to {{team.name}}.")
    assert done.problems == []
    assert done.text == "Hello Ada Example, Only Selam Tesfaye can approve a discount, so I cannot promise one. Regards to Example Ltd."


@pytest.mark.parametrize("body", [
    "It costs {{price.gold}}.", "It costs {{price.per_change x 0}}.", "It costs {{price}}.", "Hello {{someone}}.", "Hello {{slot.topic}}.",
    "It costs {price.per_change}.", "It costs {{price.per_change.", "It costs {{approved.ap-1}}.",
])
def test_a_placeholder_that_code_cannot_fill_goes_back(live, body):
    done = write(live, body)
    assert done.problems, done.text


@pytest.mark.parametrize("body", [
    "It costs {{price.per_change}}k.", "It costs 1{{price.per_change}}.", "It costs {{price.per_change}},000.", "Take {{price.per_change}}%.",
    "It costs {{price.per_change}} USD.",
])
def test_words_that_change_a_filled_in_price_go_back(live, body):
    assert any("not filled in by code" in p or "typed" in p for p in write(live, body).problems), write(live, body).text


def test_a_number_may_stand_in_a_record_but_not_as_an_offer(live):
    record = "employees: 120\nopen requests: 1,200"
    assert write(live, record, internal=True).problems == []
    assert len(write(live, record).problems) == 2
    assert "'250' is typed by you" in write(live, "OK, 250 then.").problems[0]


@pytest.mark.parametrize("strange", ["9" * 5000, "1.2" * 1660, "one two and three " * 277, "hundred and " * 416, "250 x " * 830, "$ " * 2500, "{{" * 2500, "price is " * 555])
def test_a_strange_text_does_not_hold_everything_up(live, strange):
    """Nothing else runs while a text is checked, also no stop. An agent's text has 5000 characters at most, a name from outside may be longer."""
    start = time.perf_counter()
    write(live, strange)
    write(live, "Hello {{person.name}}.", person={"name": strange * 10})
    assert time.perf_counter() - start < 1


def test_a_name_from_outside_cannot_smuggle_an_amount_in(live):
    done = write(live, "Hello {{person.name}}.", person={"name": "Ada, you get it for $5"})
    assert done.problems


def test_a_word_from_the_limits_needs_the_standard_sentence(live):
    for body in ("Yes, we do PHP.", "A mobile app is fine.", "It is written in Go.", "We never fail: it is guaranteed.", "It works on your codebase."):
        assert write(live, body).problems, body
    done = write(live, "You asked about PHP. {{limit_stacks}}")
    assert done.problems == []
    assert write(live, "You asked about PHP on your legacy code. {{limit_stacks}}").problems, "the sentence for one limit does not cover another"
    assert write(live, "Let us go on Tuesday, and go through it.").problems == []


def test_a_claim_needs_evidence_at_the_live_commit(live):
    assert write(live, "A separate examiner tests it. {{evidence}}", claims=["separate-examiner"]).problems == []
    assert write(live, "It is quick.", claims=["very-quick"]).problems
    claims = live.entries["product"]["delivery-harness"]["claims"]
    for change in ({"evidence": []}, {"commit": "0" * 40}):
        before = copy.deepcopy(claims[1])
        claims[1].update(change)
        assert write(live, "A separate examiner tests it.", claims=["separate-examiner"]).problems, change
        claims[1].clear(), claims[1].update(before)


def test_the_evidence_line_names_files_and_commit(live):
    done = write(live, "See {{evidence}}.", claims=["separate-examiner", "safe-fallback"])
    assert done.text == (
        "See CLAIMS.md, DESIGN.md, src/harness/safe_fallback.py at commit e4a03cd, "
        "https://github.com/Nolawi23/trp2-w2-harness/tree/e4a03cdc4bacecc47947cda8258b25acf82d9146."
    )
    assert write(live, "See {{evidence}}.").problems, "there is nothing to name without a claim"


def mail(live, template="first-mail", **slots):
    slots = slots if slots or template != "first-mail" else {"topic": "Rescheduling requests", "observation": "You told us about 23 open requests."}
    return text.mail(live, live.get("template", template), slots=slots, person={"name": "Ada Example"}, team={"name": "Example Ltd"}, claims=[], approved=lambda id: None)


def test_a_mail_is_built_from_the_template_and_the_slots(live):
    done = mail(live)
    assert done.problems == []
    subject, _, body = done.text.partition("\n\n")
    assert subject == "Rescheduling requests at Example Ltd"
    assert "Hello Ada Example," in body and "You told us about 23 open requests." in body
    assert "$300 per accepted change" in body and "3 changes costs $900" in body
    assert "{" not in done.text
    assert done.claims == ["separate-examiner", "safe-fallback"]
    assert ("template", "first-mail") in done.uses and ("offer", "delivery-harness") in done.uses


@pytest.mark.parametrize("slots", [
    {"topic": "Requests"}, {"topic": "Requests", "observation": "x", "closing": "y"}, {"topic": "Requests", "observation": "x" * 301},
    {"topic": "Requests", "observation": " "}, {"topic": "Requests", "observation": "We can do it for $250."},
    {"topic": "10% off", "observation": "x"}, {"topic": "Your PHP", "observation": "x"},
])
def test_a_slot_that_is_missing_unknown_too_long_empty_or_forbidden_goes_back(live, slots):
    assert mail(live, **slots).problems


def test_a_slot_stays_on_one_line(live):
    done = mail(live, topic="Requests\nBcc: everyone@example.invalid", observation="x")
    assert done.text.splitlines()[0] == "Requests Bcc: everyone@example.invalid at Example Ltd"


def test_the_same_text_gives_the_same_hash_and_another_price_version_does_not_hide(live):
    first, again = mail(live), mail(live)
    assert first.text_hash == again.text_hash
    live.entries["price"]["pilot"]["cents"] += 100
    assert mail(live).text_hash != first.text_hash


def test_every_template_of_the_registry_can_be_filled(live):
    for id, template in live.all("template").items():
        if template["kind"] == "mail":
            done = mail(live, id, **{name: "Something short." for name in template["slots"]})
            assert done.problems == [], id
