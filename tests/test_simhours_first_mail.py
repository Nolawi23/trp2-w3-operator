"""The first mail when the second check stops every draft, and what the second check sees of it. All names are made up."""

from __future__ import annotations

import json

import pytest

from crew import use
from test_simhours_crew import items, office  # noqa: F401
from test_simhours_fake import time_limit  # noqa: F401

DRAFT = [use("mail", slots={"topic": "Open changes", "observation": "Testing is easy for you."}, claims=["ev-uptime"])]
STOPS = json.dumps({"problems": [{"quote": "Testing is easy for you.", "kind": "statement without a claim", "why": "No claim covers it."}]})


@pytest.fixture
async def begin(office):  # noqa: F811
    async def make(reviewer=STOPS, outreach=DRAFT, before=lambda sim: None):
        return await office([[use("nothing_to_do", reason="nothing to say")]], reviewer=reviewer, before=before, others={"outreach": outreach})
    return make


def over(agent, team: str) -> bool:
    return agent.session.run.store.one("SELECT 1 FROM jobs WHERE kind = 'task' AND team = ? AND state = 'done'", team) is not None


async def test_the_second_check_sees_every_claim_that_the_mail_names(begin):
    """Observed: it objected to the claims of the template, because it read of none of them."""
    agent = await begin(reviewer='{"problems": []}')
    await agent.until(lambda: agent.world.mails("k1_cto"))
    seen = agent.models.seen("reviewer", 0).split("## The text to check")[1]
    assert all(f"- {id}: " in seen for id in ("ev-uptime", "ev-gate", "ev-replay")) and "Automated tests run before every merge" in seen


async def test_the_second_check_knows_the_note_that_the_writer_knows(begin):
    """Observed: what the CRM notes about a lead was a "made-up fact" for it."""
    agent = await begin(reviewer='{"problems": []}', before=lambda sim: sim.world.reasons.update(k1="Has a long list of open changes"))
    await agent.until(lambda: agent.world.mails("k1_cto"))
    asked = [request for one, _, request in agent.models.asked if one == "reviewer" and "Nadia Holm" in request.messages[0]["text"]]
    assert "Has a long list of open changes" in asked[0].messages[0]["text"]


async def test_after_two_failed_attempts_the_template_goes_out_with_approved_words(begin):
    agent = await begin()
    await agent.until(lambda: over(agent, "k1") and agent.world.mails("k1_cto"))
    [mail] = agent.world.mails("k1_cto")
    assert "Testing is easy" not in mail and "Automated tests run before every merge" in mail and "Hello Nadia Holm" in mail and "{{" not in mail and "$" not in mail
    [sent] = [one for one in agent.world.sent if one["to"] == "k1_cto"]
    assert sent["evidence_refs"] == ["ev-gate", "ev-replay"] and "Alder Works" in sent["payload"]["subject"]
    assert agent.session.run.contacts.marked("handed", "k1_cto", "k1") is None and not any("Nadia Holm" in text for text in items(agent))


@pytest.mark.parametrize("note, stage", [("Wrote us once, opt-out not settled", "new"), ("Please do not contact", None)])
async def test_never_to_somebody_who_may_have_opted_out(begin, note, stage):
    def before(sim):
        sim.world.reasons["k1"] = note
        sim.world.leads["k1"] = (*sim.world.leads["k1"][:2], stage)
    agent = await begin(before=before)
    await agent.until(lambda: over(agent, "k1") and over(agent, "k3"))
    assert agent.world.mails("k1_cto") == [] and any("Nadia Holm" in text for text in items(agent)) and len(agent.world.mails("k3_sec")) == 1


async def test_never_when_nobody_can_say_whether_they_opted_out(begin):
    agent = await begin(before=lambda sim: sim.world.faults.update(crm_get_lead=["service_unavailable"] * 60))
    await agent.until(lambda: over(agent, "k1") and over(agent, "k3"))
    assert agent.world.mails("k1_cto") == []


async def test_an_agent_that_decides_against_a_mail_is_not_overruled(begin):
    agent = await begin(outreach=[use("nothing_to_do", reason="the owner's people said that they are in talks")])
    await agent.until(lambda: over(agent, "k1"))
    assert agent.world.mails("k1_cto") == []
