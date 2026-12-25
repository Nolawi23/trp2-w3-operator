"""The real agents in a whole practice run, with a model whose answers are written here. The world, the relay and the names are made up."""

from __future__ import annotations

import re

from crew import FAST_JOBS, Models, use
from gatehouse.agents.spend import Spend
from gatehouse.simhours import agent as program
from simhours_play import NEW, OLD, play
from test_simhours_fake import time_limit  # noqa: F401

PRICE = "{{price.widget-one-pilot}}"


def lead(request):
    if ":ask_first:" in request.job:
        return [use("ask", person="h_ops", text="Which topics do we avoid in a mail?")]
    if request.job.endswith(":answer"):
        return [use("note_rule", text="Say nothing about our other customers in a mail.")]
    return [use("nothing_to_do", reason="nothing to plan")]


def outreach(request):
    step = int(re.search(r":(\d+)$", request.job)[1])
    slots = {1: {"topic": "Open changes", "observation": "Your team has a list of open changes."}, 2: {"why_it_matters": "Open changes hold up a release."}, 3: {}}
    return [use("mail", slots=slots[step])]


def conversation(request):
    said = {
        "e1": [use("reply", text=f"A pilot is {PRICE}. Automated tests run before every merge.", claims=["ev-gate"])],
        "e2": [use("opt_out", who="me", quote="Please stop writing to me")],
        "e3": [use("reply", text="We sell {{offer}}. Would a short call help?", claims=[])],
        "e4": [use("reply", text="{{no_evidence}} Then we are not the right choice for this part.", claims=[]), use("hand_to_owner", reason="They need FedRAMP High and an HSM")],
        "e5": [use("reply", text=f"The pilot is {PRICE}.", claims=[])],
        "e6": [use("pilot", text="Three changes to the billing service, start in week-2.", claims=[]), use("reply", text="Thank you. We have your three changes for week-2.", claims=[])],
    }
    return said.get(request.job.split(":")[-1], [use("nothing_to_do", reason="nothing to say")])


def pilot(request):
    return [use("owed", text="The delivery service says that your pilot is live.", claims=[])]


async def test_a_whole_practice_run_with_the_real_agents(tmp_path):
    models, spend = Models(lead=lead, outreach=outreach, conversation=conversation, pilot=pilot), Spend(tmp_path / "spend.db", 1.0, lambda: 1_766_646_000.0)
    agents = program.with_models({name: models for name in ("gemini", "groq", "openrouter")}, spend, timing=FAST_JOBS, pause=False)
    played = await play(tmp_path, agents)
    world, table = played.world, played.table()
    assert played.problems() == [], table
    assert played.first_mails == {"k1": 1, "k2": 1, "k3": 1}
    assert any(OLD in one for one in world.mails("k1_cto")) and any(NEW in one for one in world.mails("k1_cto")), table
    assert [one["person_id"] for one in world.inbound] == ["k2_cfo"] and len(world.mails("k2_cfo")) >= 1, table
    assert [(order["price_cents"], order["start_week"]) for order in world.orders.values()] == [(230000, "week-2")], table
    assert {lead: stage for lead, (_, _, stage) in world.leads.items()} == {"k1": "pilot_ordered", "k2": "contacted", "k3": "handed_to_owner"}, "a colleague who talks with us counts more than the opt-out of one person"
    assert played.stopped["stopped"] is True


def test_the_program_starts_with_the_agents_and_without_a_flag(monkeypatch):
    started = []
    monkeypatch.setattr(program.config, "read_key", lambda path, name: "a-key")

    async def run(relay_key, alone):
        started.append((relay_key, alone))

    monkeypatch.setattr(program, "_run", run)
    assert program.main([]) == 0 and program.main(["--stand-in"]) == 0
    assert started == [("a-key", False), ("a-key", True)]


def test_without_any_key_for_a_model_the_program_does_not_start(monkeypatch, capsys):
    def read_key(path, name):
        if name != program.config.RELAY_KEY_NAME:
            raise program.config.ConfigError("missing")
        return "a-key"

    monkeypatch.setattr(program.config, "read_key", read_key)
    assert program.main([]) == 2 and "--stand-in" in capsys.readouterr().err
