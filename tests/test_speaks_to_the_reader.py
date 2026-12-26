"""A mail of a sequence speaks to its reader, never about them. Observed: "We met Yuki Arakawa at a community event", sent to Yuki Arakawa."""

from __future__ import annotations

import pytest

from crew import FILES, Models, office, use
from gatehouse.core.words import about_the_reader
from market import mail

ABOUT = [
    "We met Yuki Arakawa at a community event.", "We met yuki arakawa at an event.", "We heard that Yuki has 17 returns requests.", "Yuki's desk has 17 requests.", "Ms Arakawa told us about it.",
    "We met {{person.name}} at an event.", "We met {{ person.name }} at an event.", "The founder has written a change order, and she looks for a reader.", "We know that your founder answers mail by hand.",
]
TO = [
    "You told us at a community event about 17 returns requests.", "Loomtide has 17 returns requests, and you answer them by hand.", "Sofia Rinaldi told us that your team has 17 requests.", "As a founder you answer mail by hand.",
    "Your team was founded in 2019.", "We read about {{team.name}} and your 17 requests.",
]


@pytest.mark.parametrize("text", ABOUT)
def test_words_about_the_reader_are_found(text):
    assert about_the_reader(text, "Yuki Arakawa", "Founder", "Loomtide")


@pytest.mark.parametrize("text", TO)
def test_words_to_the_reader_are_fine(text):
    assert about_the_reader(text, "Yuki Arakawa", "Founder", "Loomtide") is None


@pytest.mark.parametrize("name, role, team, text", [
    ("Will May", "", "Loomtide", "Your season starts in May. Will it be a busy one?"),
    ("Hanna Fennel", "Clinic operations lead", "Fennel Labs", "You run the clinics of Fennel Labs."),
    ("Bo Li", "", "Loomtide", "You told us about the board."), ("Ana Lead", "Backend lead", "Loomtide", "You lead the backend team."), ("", "", "", "You told us about it."),
])
def test_a_name_that_is_also_a_word_or_the_name_of_the_team_is_no_mistake(name, role, team, text):
    assert about_the_reader(text, name, role, team) is None


def test_a_role_of_two_counts_each():
    assert about_the_reader("The owner answers mail by hand.", "Ana Reis", "Owner and head baker", "Bakery") and about_the_reader("We heard of your head baker.", "Ana Reis", "Owner and head baker", "Bakery")


async def test_it_goes_back_and_only_the_right_words_go_out(market):
    wrong = await market.write(mail("yuki", slots={"topic": "Returns requests", "observation": "We met Yuki Arakawa at a community event."}))
    assert wrong.status == "rewrite" and "'you'" in wrong.reason and market.sent() == []
    assert (await market.write(mail("yuki", slots={"topic": "Returns requests", "observation": "You told us at an event about 17 returns requests."}))).status == "done"
    [text] = market.sent()
    assert text.count("Yuki Arakawa") == 1 and "Hello Yuki Arakawa," in text


@pytest.fixture
async def make(tmp_path):
    made = []

    async def new(models, **options):
        made.append(await office(tmp_path, models, **options))
        return made[-1]

    yield new
    for one in made:
        await one.close()


async def test_the_agent_is_told_before_and_corrects_it_when_code_says_so(make):
    def outreach(request):
        return [use("mail", slots={"topic": "Mail by hand", "observation": "The founder answers mail by hand." if len(request.messages) == 1 else "You answer mail by hand."})]

    def lead(request):
        plan = [use("plan_day", forecast={"what": "answers", "number": 1, "until": "2027-01-05"}, tasks=[{"agent": "outreach", "team": "nordwerk", "person": "liv", "what": "By hand."}])]
        return plan if ":plan:" in request.job else [use("nothing_to_do", reason="x")]

    market = await make(Models(lead=lead, outreach=outreach, research=[use("fit", fits="yes", why="By hand.", product="delivery-harness")]), files=FILES)
    market.reads.directory = {"nordwerk": {"name": "Nordwerk", "fields": {"employees": 20}, "people": [{"id": "liv", "name": "Liv Dahl", "role": "Founder", "address": "liv@nordwerk.example"}]}}
    await market.event("tick", {})
    await market.later(hours=5)
    [text] = market.sent()
    assert "You answer mail by hand." in text and "the founder" in " ".join(market.models.told("outreach")).lower()
    assert 'Speak to the reader as "you"' in market.models.seen("outreach") and "Liv Dahl, Founder" in market.models.seen("outreach")


async def test_the_role_is_gone_when_they_ask_us_to_delete_it(market):
    market.run.add_person("hanna", "fennel-labs", "Hanna Lindqvist", "hanna@fennel-labs.example", "Zirkonia lead")
    assert market.run.contacts.get("person", "hanna")["fields"] == {"role": "Zirkonia lead"}
    market.run.forget_person("hanna", "test")
    assert market.run.contacts.get("person", "hanna")["fields"] == {}
