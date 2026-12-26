"""Teams that nobody has written to stay on the list until they have a mail, are closed with a reason, or are with the owner.

Observed in the big run: tasks were dropped without a word, two teams were cut out of the lead's list, a decision of the owner led to nothing,
and after five days there was no plan any more, with 20 of 30 teams never written to.
"""

from __future__ import annotations

import re

import pytest

from crew import FILES, Models, office, use
from market import SLOTS, mail
from test_lead import DIRECTORY, NOTHING, QUESTIONS, asks_first, plan, task

MAIL = [use("mail", slots=SLOTS[1])]
GIVES_UP = [use("nothing_to_do", reason="Liv does not like such mails.")]
MORE = {**DIRECTORY, "nordwerk": {**DIRECTORY["nordwerk"], "people": [*DIRECTORY["nordwerk"]["people"], {"id": "ola", "name": "Ola Berg", "address": "ola@nordwerk.example"}]}}
YES = [use("fit", fits="yes", why="Three people answer mail by hand.", product="delivery-harness")]


@pytest.fixture
async def make(tmp_path):
    made = []

    async def new(*, plans=NOTHING, hears=NOTHING, outreach=MAIL, research=YES, directory=MORE, **says):
        def lead(request):
            if asks_first(request):
                return QUESTIONS
            if ":plan:" in request.job:
                return plans(request) if callable(plans) else plans
            return hears

        market = await office(tmp_path / str(len(made)), Models(lead=lead, research=research, outreach=outreach, **says), files=FILES)
        market.reads.directory = directory
        for team in ("fennel-labs", "quayside-freight", "loomtide"):  # the teams that every test market has
            market.run.contacts.mark("hold", team=team, because="not in this test", source="t")
        made.append(market)
        await market.event("tick", {})
        await market.later(hours=5)
        return market

    yield new
    for market in made:
        await market.close()


def steps(market, step):
    return [line for line in market.trace() if line["step"] == step]


def planned(market):
    return [job["id"].rpartition(":")[2] for job in market.jobs() if ":plan:" in job["id"]]


def list_of(market, n=-1):
    return [request for agent, _, request in market.models.asked if agent == "lead" and ":plan:" in request.job][n].messages[0]["text"]


async def test_the_lead_sees_every_team_that_it_can_plan(make):
    """Observed: 30 teams with their notes took 3,600 tokens where 3,000 fit, and the cut took six teams out of the middle."""
    long = "They have forty requests a week that wait for an answer, and nobody has time for them. " * 4
    many = {f"team-{n}": {"name": f"Team Number {n}", "fields": {"employees": n, "stack": "Python", "trade": "a trade with a long name"}, "notes": long, "people": [{"id": f"p{n}-{m}", "name": f"Person {n} of {m}", "address": f"p{n}{m}@t{n}.example"} for m in range(2)]} for n in range(30)}
    market = await make(directory=many)
    text = list_of(market)
    assert "[... shortened ...]" not in text
    for n in range(30):
        assert re.search(rf"\(id team-{n}\)\. Fit: yes.*Can get a first mail: .*\(id p{n}-0\).*\(id p{n}-1\)", text), n
