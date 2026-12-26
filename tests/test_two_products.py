"""Two live products: each team hears about the one that it needs. Without a clear answer the owner decides. No product name stands in the code."""

from __future__ import annotations

import json

import pytest
import yaml

from crew import Models, office, use
from gatehouse import registry
from gatehouse.config import REGISTRY_DIR
from gatehouse.core.proposals import product_of
from market import SLOTS, mail, pilot
from test_lead import DIRECTORY, NOTHING, QUESTIONS, asks_first
from test_rules import with_a_second_product

FIRST_MAIL = [use("mail", slots=SLOTS[1])]
FORECAST = use("forecast", what="answers", number=1, until="2027-01-05")


def fit(product="unclear", verdict="yes"):
    ruled_out = {"because": "They want no new vendor"} if verdict == "no" else {}
    return [use("fit", fits=verdict, why="They write long orders.", **({"product": product} if product else {}), **ruled_out)]


def assign(team, person, **more):
    """What the lead says when an own person has written."""
    return [FORECAST, use("assign_task", agent="outreach", team=team, person=person, what="Now.", **more)]


def plans(*who, **more):
    return [use("plan_day", forecast={"what": "answers", "number": 1, "until": "2027-01-05"}, tasks=[{"agent": "outreach", "team": team, "person": person, "what": "Now.", **more} for team, person in who])]


@pytest.fixture
async def two(tmp_path):
    """A run with two live products. Its teams come from the directory."""
    made = []

    async def new(research, plan=NOTHING, files=None, **says):
        def lead(request):
            if asks_first(request):
                return QUESTIONS
            if ":plan:" in request.job:
                return plan if len(request.messages) == 1 else NOTHING
            return says.get("hears", NOTHING)

        models = Models(lead=lead, research=research, outreach=FIRST_MAIL)
        market = await office(tmp_path / "run", models, files=files or with_a_second_product(tmp_path))
        market.reads.directory = DIRECTORY
        made.append(market)
        await market.event("tick", {})
        await market.later(hours=5)
        return market

    yield new
    for one in made:
        await one.close()


def about(market, team):
    return [row["product"] for row in market.run.store.every("SELECT product FROM actions WHERE kind = 'mail' AND state = 'done' AND team = ? ORDER BY id", team)]


async def test_the_first_mail_is_about_the_product_that_research_named(two):
    market = await two(lambda request: fit("second" if "sudhaus" in request.job else "delivery-harness"), plans(("nordwerk", "liv"), ("sudhaus", "pia")))
    assert about(market, "sudhaus") == ["second"] and about(market, "nordwerk") == ["delivery-harness"]
    assert "second-first-mail" in " ".join(market.models.seen("outreach", n) for n in range(2))
    assert "Fit: yes, second. They write long orders." in market.models.seen("lead")


async def test_the_task_of_the_lead_comes_before_what_was_noted(two):
    market = await two(fit("delivery-harness"), plans(("sudhaus", "pia"), product="second"))
    assert about(market, "sudhaus") == ["second"]
    assert product_of(market.run.store, market.run.live, "sudhaus") == "second"  # from now on our last mail says it


async def test_without_a_clear_answer_nothing_goes_out_and_the_owner_is_asked_once(two):
    market = await two(fit(), plans(("nordwerk", "liv")))
    assert market.sent() == [] and "not clear which of our products" in " ".join(market.models.told("lead"))
    asked = [text for text in market.sent(to="selam") if "which of our products" in text]
    assert len(asked) == len(DIRECTORY) and any("Nordwerk" in text and "delivery-harness" in text and "second" in text for text in asked)
    await market.later(days=1)
    assert len([text for text in market.sent(to="selam") if "which of our products" in text]) == len(DIRECTORY)


async def test_the_answer_of_the_owner_starts_the_first_mail(two):
    market = await two(fit(), plans(("nordwerk", "liv")), hears=assign("nordwerk", "liv", product="second"))
    assert market.sent() == []
    await market.hears("selam", "Nordwerk gets the second product.")
    await market.later(hours=1)
    assert about(market, "nordwerk") == ["second"]


async def test_a_product_without_an_approved_first_mail_goes_to_the_owner(two, tmp_path):
    files = with_a_second_product(tmp_path)
    del files.entries["template"]["second-first-mail"]
    market = await two(fit("second"), plans(("nordwerk", "liv")), files=files)
    assert market.sent() == [] and any("no first mail about 'second'" in text for text in market.sent(to="selam"))


async def test_a_verdict_without_a_product_is_sent_back(two):
    """Observed: a small model left the field out for six of six teams, though it wrote the product in its reason."""
    market = await two(lambda request: fit(None if len(request.messages) == 1 else "second"), plans(("nordwerk", "liv")))
    assert "write again: name the `product`" in " ".join(market.models.told("research")) and about(market, "nordwerk") == ["second"]
    [tool] = [tool for tool in next(request for agent, _, request in market.models.asked if agent == "research").tools if tool["name"] == "fit"]
    assert set(tool["parameters"]["properties"]["product"]["enum"]) == {*market.crew.files.products, "unclear"} and "product" in tool["parameters"]["required"]


async def test_who_does_not_fit_needs_no_product(two, monkeypatch):
    for team, known in list(DIRECTORY.items()):
        monkeypatch.setitem(DIRECTORY, team, {**known, "notes": "They want no new vendor this year."})
    market = await two(fit(None, "no"))
    assert market.models.count("research") == len(DIRECTORY) and not any("which of our products" in text for text in market.sent(to="selam"))


async def test_a_product_that_we_do_not_sell_is_sent_back(two):
    market = await two(lambda request: fit("a-third" if len(request.messages) == 1 else "second"), plans(("nordwerk", "liv"), product="a-third"))
    assert "we sell no product 'a-third'" in " ".join(market.models.told("research")) and "we sell no product 'a-third'" in " ".join(market.models.told("lead"))


async def test_a_yes_to_a_product_without_orders_never_orders_the_other_one(tmp_path):
    folder = tmp_path / "files"
    folder.mkdir()
    with_a_second_product(folder)
    entry = folder / "registry" / "products" / "second.yaml"
    data = yaml.safe_load(entry.read_text())
    del data["capacity"]
    entry.write_text(yaml.safe_dump(data, sort_keys=False))
    market = await office(tmp_path / "run", files=registry.load(folder / "registry"))
    try:
        assert (await market.write(mail("ines", template="second-first-mail"))).status == "done"
        sent = await market.write(pilot("quayside-freight"))
        assert sent.status == "refused" and "not clear which product" in sent.reason
        assert (await market.write(mail("hanna"))).status == "done"
        assert (await market.write(pilot("fennel-labs"))).status == "waiting"
    finally:
        await market.close()


async def test_with_one_product_nobody_sees_the_question(tmp_path):
    """The prompts and the tools stay as they were."""
    files = registry.load(REGISTRY_DIR)
    for id in [id for id in files.entries["product"] if id != "delivery-harness"]:
        del files.entries["product"][id]
    market = await office(tmp_path, Models(lead=lambda request: QUESTIONS if asks_first(request) else NOTHING, research=fit(None)), files=files)
    market.reads.directory = DIRECTORY
    try:
        await market.event("tick", {})
        await market.later(hours=5)
        tools = [tool for agent, _, request in market.models.asked if agent in ("lead", "research") for tool in request.tools if tool["name"] in ("fit", "assign_task", "plan_day")]
        assert {tool["name"] for tool in tools} == {"fit", "assign_task", "plan_day"} and all("product\"" not in json.dumps(tool["parameters"]) for tool in tools)
        assert "Fit: yes. They write long orders." in market.models.seen("lead") and not any("which of our products" in text for text in market.sent(to="selam"))
    finally:
        await market.close()
