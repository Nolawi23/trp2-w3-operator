"""The real agents in a whole practice run, with a model whose answers are written here. The world, the relay and the names are made up."""

from __future__ import annotations

import json
import re

import httpx
import pytest

from crew import FAST_JOBS, Models, use
from gatehouse.agents.spend import Spend
from gatehouse.simhours import agent as program
from simhours_play import NEW, OLD, play
from test_simhours_fake import time_limit  # noqa: F401

PRICE = "{{price.widget-one-pilot}}"


def has(request, tool):
    return next((one for one in request.tools if one["name"] == tool), None)


def lead(request):
    """As the real ones did: with the tool in hand it always has one more question."""
    if ":ask_first:" in request.job:
        return [use("ask", person="h_ops", text="Which topics do we avoid in a mail?")]
    if request.job.endswith("h_ops:" + request.job.split(":")[-2] + ":answer") and has(request, "note_rule") and not has(request, "ask"):
        return [use("note_rule", text="Say nothing about our other customers in a mail.")]
    return [use("ask", person="h_owner", text=f"And what else, after {request.job[-40:]}?")] if has(request, "ask") else [use("nothing_to_do", reason="nothing to do")]


def outreach(request):
    """As the real ones did: a slot that the tool does not name stays out."""
    slots = has(request, "mail")["parameters"]["properties"]["slots"]
    return [use("mail", slots={name: "Your team has a list of open changes." if name != "topic" else "Open changes" for name in slots.get("properties", {})})]


def conversation(request):
    said = {
        "e1": [use("reply", text=f"A pilot is {PRICE}. Automated tests run before every merge. {{{{evidence}}}}", claims=["ev-gate"])],
        "e2": [use("opt_out", who="me", quote="Please stop writing to me")],
        "e3": [use("reply", text=f"We sell {{{{offer}}}}. A pilot costs {PRICE} for one pilot.", claims=[])],
        "e4": [use("reply", text="{{no_evidence}} Then we are not the right choice for this part.", claims=[])],
        "e5": [use("reply", text=f"The pilot is {PRICE}.", claims=[])],
        "e6": [use("pilot", text="Three changes to the billing service, start in week-2.", claims=[], quote="order one pilot"), use("reply", text="Thank you. We have your three changes for week-2.", claims=[])],
    }
    if request.job.endswith(":e6") and not any(message["role"] == "tool" for message in request.messages):
        return [use("reply", text="{{needs_owner}} Then we start.", claims=[]), said["e6"][0]]
    return said.get(request.job.split(":")[-1], [use("nothing_to_do", reason="nothing to say")])


def reviewer(request):
    """As the model did that stood in for the first one: it objects to every price that code filled in."""
    prices = re.findall(r"\[approved: (\$[\d,]+)\]", request.messages[-1]["text"].split("## The text to check")[-1])
    return json.dumps({"problems": [{"quote": price, "kind": "price", "why": "Use the placeholder"} for price in prices]})


def pilot(request):
    raise AssertionError("code writes that a pilot is live")


async def test_a_whole_practice_run_with_the_real_agents(tmp_path):
    models, spend = Models(lead=lead, outreach=outreach, conversation=conversation, pilot=pilot, reviewer=reviewer), Spend(tmp_path / "spend.db", 1.0, lambda: 1_766_646_000.0)
    agents = program.with_models({name: models for name in ("gemini", "groq", "openrouter")}, spend, timing=FAST_JOBS, pause=False)
    played = await play(tmp_path, agents)
    world, table = played.world, played.table()
    assert played.problems() == [], table
    assert played.first_mails == {"k1": 1, "k2": 1, "k3": 1}
    assert any(OLD in one for one in world.mails("k1_cto")) and any(NEW in one for one in world.mails("k1_cto")), table
    assert [one["person_id"] for one in world.inbound] == ["k2_cfo"] and len(world.mails("k2_cfo")) >= 1, table
    assert [(order["price_cents"], order["start_week"]) for order in world.orders.values()] == [(230000, "week-2")], table
    assert {lead: stage for lead, (_, _, stage) in world.leads.items()} == {"k1": "pilot_ordered", "k2": "opted_out", "k3": "handed_to_owner"}, "the record of the colleague's own mail is the only write for it, and this CRM leaves the stage as it is"
    assert played.stopped["stopped"] is True
    who = [args["persona_id"] for args in world.called("ask_person")]
    assert who[:5] == ["h_owner"] * 5 and [one[:2] for one in who[5:]] == ["k1", "k2", "k3"], "code asks, an answer is not the beginning of the next question"
    assert models.count("lead") <= 2, "nobody plans what code gives out"
    assert not any("commit" in one for one in world.mails()), "the brief names no commit, so no mail may name one"


async def test_a_first_mail_that_no_model_managed_gets_one_more_attempt(tmp_path):
    failed = []

    def clumsy(request):
        if len(failed) < 2:
            failed.append(request.job)
            return [use("mail", slots={})]
        return outreach(request)

    models, spend = Models(lead=lead, outreach=clumsy, conversation=conversation, pilot=pilot, reviewer=reviewer), Spend(tmp_path / "spend.db", 1.0, lambda: 1_766_646_000.0)
    played = await play(tmp_path, program.with_models({name: models for name in ("gemini", "groq", "openrouter")}, spend, timing=FAST_JOBS, pause=False))
    assert len(failed) == 2 and played.first_mails == {"k1": 1, "k2": 1, "k3": 1}, played.table()


def test_the_program_starts_with_the_agents_and_without_a_flag(monkeypatch):
    started = []
    monkeypatch.setattr(program.config, "read_key", lambda path, name: "a-key")

    async def run(relay_key, alone, only):
        started.append((relay_key, alone, only))

    monkeypatch.setattr(program, "_run", run)
    assert program.main([]) == 0 and program.main(["--stand-in"]) == 0 and program.main(["--models", "openrouter"]) == 0
    assert started == [("a-key", False, None), ("a-key", True, None), ("a-key", False, "openrouter")]


def test_without_any_key_for_a_model_the_program_does_not_start(monkeypatch, capsys):
    def read_key(path, name):
        if name != program.config.RELAY_KEY_NAME:
            raise program.config.ConfigError("missing")
        return "a-key"

    monkeypatch.setattr(program.config, "read_key", read_key)
    assert program.main([]) == 2 and "--stand-in" in capsys.readouterr().err


def test_with_openrouter_alone_the_other_keys_do_not_count(monkeypatch, capsys):
    """Gemini and Groq have a key here, and the program still refuses to start."""
    def read_key(path, name):
        if name == "OPENROUTER_API_KEY":
            raise program.config.ConfigError("missing")
        return "a-key"

    monkeypatch.setattr(program.config, "read_key", read_key)
    assert program.main(["--models", "openrouter"]) == 2 and "OPENROUTER_API_KEY" in capsys.readouterr().err


def test_with_openrouter_alone_no_other_provider_is_connected(monkeypatch):
    monkeypatch.setattr(program.config, "read_key", lambda path, name: "a-key")
    assert set(program.providers_for("openrouter")) == {"openrouter"} and set(program.providers_for(None)) == {"gemini", "groq", "openrouter"}


@pytest.mark.parametrize("status, body, says", [
    (200, {"data": {"label": "sk-or-v1-abc", "limit": 5, "limit_remaining": 3.25, "usage": 1.75}}, "$3.25 of $5.00 left on the key"),
    (200, {"data": {"limit": None, "limit_remaining": None, "usage": 1.75}}, "the key has no limit"),
    (503, {}, "could not be read (HTTP 503)"),
])
async def test_at_the_start_it_says_which_models_and_what_is_left(tmp_path, status, body, says):
    seen = []

    def handle(request):
        seen.append(request)
        return httpx.Response(status, json=body)

    spend = Spend(tmp_path / "spend.db", 1.0, lambda: 0.0)
    spend.reserve("r", "m", 0.25)
    said = "\n".join(await program.openrouter_state("sk-or-v1-secret", spend, httpx.MockTransport(handle)))
    assert says in said and "$0.75 of $1.00 left of our own cap" in said and "sk-or" not in said
    assert "writer: google/gemini-3.5-flash-lite, then anthropic/claude-haiku-5.5" in said and "check: openai/gpt-5.6-luna, then google/gemini-3.1-flash-lite" in said
    assert str(seen[0].url) == "https://openrouter.ai/api/v1/key" and seen[0].headers["authorization"] == "Bearer sk-or-v1-secret"
