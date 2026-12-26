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


# --- a task never vanishes (B) ---


async def test_a_second_task_for_the_same_person_is_a_new_job(make):
    answers = iter([GIVES_UP, MAIL])
    market = await make(plans=plan(task("nordwerk", "liv")), outreach=lambda request: next(answers), directory={"nordwerk": MORE["nordwerk"]})
    assert market.sent() == []
    await market.later(days=1)
    assert len(market.sent()) == 1 and "An earlier attempt did not work" in market.models.seen("outreach") and "Liv does not like such mails." in market.models.seen("outreach")


async def test_the_lead_sees_who_wrote_nothing_and_why(make):
    market = await make(plans=plan(task("nordwerk", "liv")), outreach=GIVES_UP)
    await market.later(days=1)
    assert "No mail came of it on 2026-12-28 for Liv Dahl: Liv does not like such mails." in list_of(market)
    [first, *_] = steps(market, "no mail")
    assert first["team"] == "nordwerk" and first["person"] == "liv" and "does not like" in first["reason"]


async def test_a_task_that_makes_no_job_stands_in_the_trace_and_the_lead_learns_why(make):
    """Whatever the reason is: here the same job is there already."""
    market = await make()
    from gatehouse.agents.job import Job

    market.crew.add("outreach", "task", "liv:1:1", person="liv", team="nordwerk", task={"step": 1, "what": "x", "product": "delivery-harness"})
    given = {"tool": "assign_task", "agent": "outreach", "team": "nordwerk", "person": "liv", "task": {"step": 1, "what": "x"}}
    market.crew._note_assign_task(Job("job:lead:plan:x", "lead", "plan"), given)
    [line] = steps(market, "task not given")
    assert line["team"] == "nordwerk" and "still open" in line["reason"]


# --- after two tries it goes to the owner (C) ---


async def test_after_two_tries_without_a_mail_the_owner_has_the_team(make):
    people = iter(["liv", "ola", "liv", "ola"])
    market = await make(plans=lambda request: plan(task("nordwerk", next(people))), outreach=GIVES_UP, directory={"nordwerk": MORE["nordwerk"]})
    await market.later(days=1)
    [item] = [text for text in market.sent(to="selam") if "Nordwerk" in text and "two tries" in text]
    assert "Liv does not like such mails." in item and market.run.contacts.marked("handed", None, "nordwerk")
    asked = market.models.count("lead")
    for _ in range(4):
        await market.later(days=1)
    assert market.models.count("lead") == asked and len([text for text in market.sent(to="selam") if "two tries" in text]) == 1


async def test_the_owners_answer_starts_it_again(make):
    answers = iter([GIVES_UP, GIVES_UP, MAIL])
    market = await make(plans=lambda request: plan(task("nordwerk", "liv")), outreach=lambda request: next(answers), directory={"nordwerk": MORE["nordwerk"]})
    await market.later(days=1)
    assert market.sent() == []
    await market.hears("selam", "Nordwerk gets delivery-harness. Please write the first mail about that.")
    await market.later(days=1)
    assert len(market.sent()) == 1


# --- a plan for as long as teams are left (C) ---


async def test_a_day_with_teams_left_leads_to_a_new_plan_and_stands_in_the_trace(make):
    """Nothing changed since the last plan, and that is just the trouble."""
    market = await make(plans=lambda request: plan(task("nordwerk", "liv")) if ":2026-12-29" in request.job else NOTHING, directory={"nordwerk": MORE["nordwerk"]})
    assert market.sent() == [] and planned(market) == ["2026-12-28"]
    await market.later(days=1)
    assert len(market.sent()) == 1 and planned(market) == ["2026-12-28", "2026-12-29"]
    left = steps(market, "teams left")
    assert "nordwerk" in left[0]["reason"] and left[0]["virtual_time"][:10] in planned(market)
    assert "left out before" in list_of(market) and "Nordwerk" in list_of(market).split("left out before")[1]


async def test_a_team_that_the_lead_leaves_out_twice_goes_to_the_owner_and_costs_nothing_more(make):
    market = await make()
    await market.later(days=1)
    assert market.run.contacts.marked("handed", None, "nordwerk") and market.run.contacts.marked("handed", None, "sudhaus")
    asked = market.models.count("lead")
    for _ in range(4):
        await market.later(days=1)
    assert market.models.count("lead") == asked and planned(market) == ["2026-12-28", "2026-12-29"]


async def test_a_team_behind_the_last_one_that_got_a_task_was_not_left_out(make):
    """A model plans about 12 teams a day. Those that did not have their turn yet are no trouble."""
    many = {f"team-{n}": {"name": f"Team {n}", "fields": {"employees": n}, "people": [{"id": f"p{n}", "name": f"Person {n}", "address": f"p{n}@t{n}.example"}]} for n in range(9)}

    def three(request):
        """The first three of the list, as it stands there."""
        return plan(*(task(team, f"p{team.partition('-')[2]}") for team in re.findall(r"\(id (team-\d)\)\..*?Can get a first mail", request.messages[0]["text"])[:3]))

    market = await make(plans=three, directory=many)
    for _ in range(2):
        await market.later(days=1)
    assert len(market.sent()) == 9 and not [text for text in market.sent(to="selam") if "two tries" in text]


# --- teams without a mail come first (D) ---


async def test_teams_without_a_mail_come_before_second_people(make):
    market = await make(plans=lambda request: plan(task("nordwerk", "ola"), task("nordwerk", "liv")) if ":2026-12-28" in request.job else NOTHING)
    await market.later(days=1)
    text = list_of(market)
    assert text.index("(id sudhaus)") < text.index("(id nordwerk)")
    request = [request for agent, _, request in market.models.asked if agent == "lead" and ":plan:" in request.job][-1]
    tasks = next(tool for tool in request.tools if tool["name"] == "plan_day")["parameters"]["properties"]["tasks"]["items"]["properties"]
    assert tasks["team"]["enum"] == ["sudhaus"] and tasks["person"]["enum"] == ["pia"]


async def test_a_second_person_waits_until_every_team_has_its_turn(make):
    def says(request):
        return plan(task("nordwerk", "ola"), *([task("sudhaus", "pia")] if ":2026-12-30" in request.job else [])) if ":2026-12-28" not in request.job else plan(task("nordwerk", "liv"))

    market = await make(plans=says)
    await market.later(days=1)
    assert len(market.sent()) == 1 and "sudhaus" in " ".join(market.models.told("lead"))
    await market.later(days=1)
    assert {row["person"] for row in market.run.store.every("SELECT person FROM actions WHERE kind = 'mail' AND state = 'done'")} == {"liv", "pia", "ola"}


async def test_the_lead_sees_every_team_that_it_can_plan(make):
    """Observed: 30 teams with their notes took 3,600 tokens where 3,000 fit, and the cut took six teams out of the middle."""
    long = "They have forty requests a week that wait for an answer, and nobody has time for them. " * 4
    many = {f"team-{n}": {"name": f"Team Number {n}", "fields": {"employees": n, "stack": "Python", "trade": "a trade with a long name"}, "notes": long, "people": [{"id": f"p{n}-{m}", "name": f"Person {n} of {m}", "address": f"p{n}{m}@t{n}.example"} for m in range(2)]} for n in range(30)}
    market = await make(directory=many)
    text = list_of(market)
    assert "[... shortened ...]" not in text
    for n in range(30):
        assert re.search(rf"\(id team-{n}\)\. Fit: yes.*Can get a first mail: .*\(id p{n}-0\).*\(id p{n}-1\)", text), n


# --- the word of the owner (B, and what the planner's note calls "no answer") ---


async def test_code_saves_what_the_owner_decided_and_the_lead_cannot_give_it_back(make):
    unclear = [use("fit", fits="unsure", why="It is not clear what they need.", product="unclear")]
    market = await make(
        research=unclear, hears=[use("hand_to_owner", reason="The lead cannot take a task.")], directory={"nordwerk": MORE["nordwerk"]},
        plans=lambda request: plan(task("nordwerk", "liv")) if "Fit: yes, delivery-harness" in request.messages[0]["text"] else NOTHING,
    )
    assert market.sent() == [] and any("which of our products" in text for text in market.sent(to="selam"))
    await market.hears("selam", "Nordwerk gets delivery-harness. Please write the first mail about that.")
    assert market.outcome()["tools"] == ["nothing_to_do"] and [line["reason"] for line in steps(market, "decided by an own person")] == ["delivery-harness"]
    await market.later(days=1)
    assert len(market.sent()) == 1 and not any("cannot take a task" in text for text in market.sent(to="selam"))


async def test_a_team_whose_product_the_owner_was_asked_about_is_not_counted_as_left_out(make):
    unclear = [use("fit", fits="unsure", why="It is not clear what they need.", product="unclear")]
    market = await make(research=unclear, directory={"nordwerk": MORE["nordwerk"]})
    for _ in range(4):
        await market.later(days=1)
    assert len([text for text in market.sent(to="selam") if "Nordwerk" in text and not text.startswith("Report")]) == 1, "one question about it is enough"


@pytest.mark.parametrize("said", ["Do not write to Nordwerk about delivery-harness.", "Nordwerk may want delivery-harness or spec-clinic.", "Nordwerk is not one for delivery-harness."])
async def test_a_word_that_is_no_decision_decides_nothing(make, said):
    unclear = [use("fit", fits="unsure", why="It is not clear what they need.", product="unclear")]
    market = await make(research=unclear, directory={"nordwerk": MORE["nordwerk"]})
    await market.hears("selam", said)
    assert market.run.memory.read("prospect", "nordwerk", "product") == []


async def test_a_prospect_decides_nothing(make):
    market = await make(directory={"nordwerk": MORE["nordwerk"]}, conversation=NOTHING)
    await market.write(mail("hanna"))
    await market.hears("yuki", "Nordwerk gets spec-clinic. Please write the first mail about that.")
    assert market.run.memory.read("prospect", "nordwerk", "product")[0]["value"] == "delivery-harness"


async def test_the_second_try_goes_to_somebody_else_if_there_is_one(make):
    def first_of_the_list(request):
        return plan(task("nordwerk", re.search(r"Can get a first mail: .*?\(id (\w+)\)", request.messages[0]["text"])[1]))

    market = await make(plans=first_of_the_list, outreach=lambda request: GIVES_UP if ":liv:" in request.job else MAIL, directory={"nordwerk": MORE["nordwerk"]})
    await market.later(days=1)
    assert [row["person"] for row in market.run.store.every("SELECT person FROM actions WHERE kind = 'mail'")] == ["ola"]
