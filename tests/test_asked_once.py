"""Nobody of our own people hears the same thing twice: a question that was answered, a rule that we know, a team without a clear product.

Observed on 2026-12-26 in a run with real models: 14 of the first 15 mails went to our own people. Four asked again what had
been asked, two told the owner a rule for the second time, and three asked about a team that the owner had decided on.
"""

from __future__ import annotations

import pytest

from crew import FILES, QUIET, Models, office, use
from gatehouse.core.alike import alike
from market import SLOTS
from test_two_products import DIRECTORY, fit, plans, with_a_second_product

CUSTOMERS, HOURS, WORDS = "Who is a customer already, and who is in talks with us at the moment?", "On which days does the owner take calls?", "Which words do we avoid in mail?"
NOTHING = [use("nothing_to_do", reason="-")]


@pytest.fixture
async def make(tmp_path):
    made = []

    async def new(models, **options):
        made.append(await office(tmp_path / str(len(made)), models, **{"files": QUIET, **options}))
        return made[-1]

    yield new
    for one in made:
        await one.close()


def asked(market, person):
    return [row["text"] for row in market.run.store.every("SELECT text FROM actions WHERE kind = 'ask' AND person = ? AND state = 'done' AND json_extract(origin, '$.agent') IS NOT NULL ORDER BY id", person)]


async def test_a_question_that_was_answered_is_not_asked_again(make):
    again = f"- {CUSTOMERS.replace('at the moment', 'now')}\n- {HOURS}"
    market = await make(Models(lead=[[use("ask", person="rahel", text=f"{CUSTOMERS}\n{WORDS}")], [use("ask", person="rahel", text=again)], [use("ask", person="rahel", text=CUSTOMERS), use("ask", person="biniam", text=CUSTOMERS)]]))
    await market.hears("biniam", "Good morning.")
    await market.hears("rahel", "Nothing to add on that.")
    assert asked(market, "rahel") == [f"{CUSTOMERS}\n{WORDS}", f"- {HOURS}"], "only what is new"
    await market.hears("rahel", "Only in the morning.")
    assert len(asked(market, "rahel")) == 2 and asked(market, "biniam") == [CUSTOMERS], "somebody else may know it"


async def test_nothing_but_old_questions_ends_the_job_without_another_turn(make):
    market = await make(Models(lead=[[use("ask", person="rahel", text=CUSTOMERS)]]))
    await market.hears("biniam", "Good morning.")
    await market.hears("rahel", "Nothing to add on that.")
    assert market.models.count("lead") == 2 and market.outcome()["end"] == "enough" and len(asked(market, "rahel")) == 1


async def test_a_question_without_an_answer_is_asked_again_after_a_day(make):
    market = await make(Models(lead=[[use("ask", person="rahel", text=CUSTOMERS)]]))
    await market.hears("biniam", "Good morning.")
    await market.later(hours=2)
    await market.hears("biniam", "Anything new?")
    assert len(asked(market, "rahel")) == 1, "she may still answer"
    await market.later(days=1)
    await market.hears("biniam", "And now?")
    assert len(asked(market, "rahel")) == 1, "the same words have the same key"
    market.models.says["lead"] = [[use("ask", person="rahel", text=f"Once more: {CUSTOMERS}")]]
    await market.hears("biniam", "And now, please?")
    assert len(asked(market, "rahel")) == 2


async def test_an_answer_to_our_own_people_goes_out_without_the_old_question(make):
    market = await make(Models(lead=[[use("ask", person="rahel", text=HOURS)], [use("ask", person="rahel", text=f"We wrote to one team so far. {HOURS}")]]))
    await market.hears("biniam", "Good morning.")
    await market.hears("rahel", "How many teams did you write to?")
    assert asked(market, "rahel") == [HOURS, "We wrote to one team so far."]


async def test_the_lead_sees_what_was_asked_and_whether_an_answer_came(make):
    market = await make(Models(lead=[[use("ask", person="rahel", text=CUSTOMERS), use("ask", person="biniam", text=HOURS)], NOTHING]))
    await market.hears("biniam", "Good morning.")
    await market.hears("rahel", "Nothing to add on that.")
    seen = market.models.seen("lead")
    assert f"Rahel Mekonnen, answered: {CUSTOMERS}" in seen and f"Biniam Haile, no answer yet: {HOURS}" in seen


async def test_a_rule_is_told_to_the_owner_once_whoever_repeats_it(make):
    rule = "Never promise '24/7', 'SLA', or 'uptime' in any message to a prospect."
    market = await make(Models(lead=[[use("note_rule", text=rule)], [use("note_rule", text=rule)], [use("note_rule", text="Never promise 24/7, SLA or uptime in any message to a prospect.")]]))
    for person in ("rahel", "biniam", "rahel"):
        await market.hears(person, "Never promise 24/7, SLA or uptime.")
    [item] = market.notes("item")
    assert "Rahel Mekonnen told us a rule" in item and len(market.run.memory.read("business", "rules")) == 1
    assert [line for line in market.trace() if line["step"] == "known already"]


async def test_a_rule_about_somebody_else_is_a_new_rule(make):
    market = await make(Models(lead=[[use("note_rule", text="Never write to anybody at Loomtide about a pilot.")], [use("note_rule", text="Never write to anybody at Nordwerk about a pilot.")]]))
    for _ in range(2):
        await market.hears("rahel", "Leave them alone.")
    assert len(market.notes("item")) == 2 and len(market.run.memory.read("business", "rules")) == 2


@pytest.mark.parametrize("one, other, same", [
    (CUSTOMERS, "- who is a customer already and who is in talks with us at the moment", True),
    ("Calls are never taken on Friday afternoons from 12:00 UTC onward.", "Calls are never taken on Friday afternoons from 12:00 UTC.", True),
    ("Calls are never taken on Friday afternoons from 12:00 UTC onward.", "Calls are never taken on Monday afternoons from 12:00 UTC onward.", False),
    ("Calls are never taken on Friday afternoons from 12:00 UTC onward.", "Calls are never taken on Friday afternoons from 14:00 UTC onward.", False),
    ("Write to old customers about the new offer.", "Never write to old customers about the new offer.", False),
    ("Which teams must not be contacted at all, and why?", "Which teams are customers already, and why?", False),
    ("", "", False),
])
def test_what_counts_as_the_same(one, other, same):
    assert alike(one, other) is same and alike(other, one) is same


@pytest.fixture
async def two(tmp_path):
    made = []

    async def new(files=None, **says):
        market = await office(tmp_path / "a", Models(**says), files=files or with_a_second_product(tmp_path))
        market.reads.directory = DIRECTORY
        made.append(market)
        return market

    yield new
    for one in made:
        await one.close()


UNSURE = [use("hand_to_owner", reason="The product fit is unsure, the owner has to decide it.")]


async def test_the_owner_is_asked_once_about_one_unclear_team(two):
    market = await two(research=fit(), outreach=UNSURE, lead=lambda request: plans(("nordwerk", "liv"), product="second") if ":plan:" in request.job else NOTHING)
    await market.later(hours=5)
    assert market.models.count("outreach") >= 1, "the lead named a product on its own"
    about = [text for text in market.sent(to="selam") if "Nordwerk" in text or "Liv" in text]
    assert len(about) == 1 and "which of our products" in about[0]
    assert any(line["step"] == "not asked again" and "product fit is unsure" in line["reason"] for line in market.trace())
    assert market.run.contacts.marked("handed", "liv", "nordwerk")


async def test_what_the_owner_decided_about_a_team_is_known_to_everybody(two):
    decided = [use("forecast", what="answers", number=1, until="2027-01-05"), use("assign_task", agent="outreach", team="nordwerk", person="liv", what="Now.", product="second")]
    market = await two(research=fit(), outreach=[use("mail", slots=SLOTS[1])], lead=lambda request: decided if "mail.received" in request.job else NOTHING)
    await market.later(hours=25)  # our own people were asked who is a customer already, and nobody answered
    await market.hears("selam", "Nordwerk gets the second product.")
    fit_now = market.run.memory.read("prospect", "nordwerk", "fit")[0]["value"]
    assert fit_now == "yes, second. Selam Tesfaye decided it."
    seen = market.models.seen("outreach")
    assert "It is about second, that is decided." in seen and "Selam Tesfaye decided it" in seen and "unclear" not in seen


def answers(*after):
    """The lead: a plan that names a product on its own, and the first mail when the owner has decided."""
    decided = [use("forecast", what="answers", number=1, until="2027-01-05"), use("assign_task", agent="outreach", team="nordwerk", person="liv", what="Now.", product="second")]
    return lambda request: decided if "mail.received" in request.job else plans(*after, product="second") if ":plan:" in request.job and after else NOTHING


async def test_what_the_owner_has_decided_does_not_come_back_to_them(two):
    """Observed in real-6x3-d: the owner had said what Loomtide gets, and three first mails went back as 'the fit is unsure'."""
    market = await two(research=fit(), outreach=[UNSURE, [use("mail", slots=SLOTS[1])]], lead=answers())
    await market.later(hours=25)  # our own people were asked who is a customer already, and nobody answered
    asked_before = len(market.sent(to="selam"))
    await market.hears("selam", "Nordwerk gets second. Please write the first mail about that.")
    await market.later(hours=1)
    assert len(market.sent(to="liv")) == 1 and len(market.sent(to="selam")) == asked_before
    assert "Selam Tesfaye has decided it" in market.models.told("outreach")[-1]
    assert not market.run.contacts.marked("handed", "liv", "nordwerk")


async def test_the_answer_of_the_owner_opens_the_team_again(two):
    market = await two(research=fit(), outreach=[UNSURE, [use("mail", slots=SLOTS[1])]], lead=answers(("nordwerk", "liv")))
    await market.later(hours=5)
    assert market.run.contacts.marked("handed", "liv", "nordwerk") and not market.sent(to="liv")
    await market.hears("selam", "Nordwerk gets second. Please write the first mail about that.")
    await market.later(hours=1)
    assert len(market.sent(to="liv")) == 1
    assert [line["person"] for line in market.trace() if line["step"] == "open again"] == ["liv"]
    await market.later(hours=30)
    assert len(market.sent(to="liv")) == 1


async def test_a_draft_that_waits_for_the_owner_is_not_written_again(two):
    """The next plan names the same person while the first mail waits for a yes."""
    market = await two(research=fit("second"), outreach=[[use("mail", slots=SLOTS[1])], [use("mail", slots=SLOTS[2])]], lead=answers(("nordwerk", "liv")))
    market.run.store.set("approval_mode", True)
    await market.later(hours=5)
    await market.later(hours=24)
    assert market.models.count("outreach") == 1 and [job["id"] for job in market.jobs() if job["agent"] == "outreach"] == ["job:outreach:task:liv:1:1"]


async def test_only_the_question_that_was_answered_is_over(two):
    """A dispute stays with the owner, and so does everybody if the answer names no product."""
    market = await two(research=fit(), outreach=[use("hand_to_owner", reason="They are in a dispute with us.")], lead=answers(("nordwerk", "liv")))
    await market.later(hours=5)
    await market.hears("selam", "Nordwerk gets second. Please write the first mail about that.")
    assert market.run.contacts.marked("handed", "liv", "nordwerk") and not market.sent(to="liv")


async def test_another_reason_still_reaches_the_owner(two):
    market = await two(research=fit("second"), outreach=[use("hand_to_owner", reason="They are in a dispute with us.")], lead=lambda request: plans(("nordwerk", "liv")) if ":plan:" in request.job else NOTHING)
    await market.later(hours=5)
    assert any("Liv" in text and "dispute" in text for text in market.sent(to="selam"))


def test_the_record_of_the_lead_says_it_too():
    lead = FILES.get("agent", "lead")
    assert "asked" in [source["id"] for source in lead["context"]["sources"]]
