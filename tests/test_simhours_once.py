"""What the CRM hears about somebody who writes more than once. All names are made up."""

from __future__ import annotations

import asyncio

from crew import use
from test_simhours_crew import office  # noqa: F401
from test_simhours_fake import time_limit  # noqa: F401


async def test_a_colleague_who_writes_twice_is_recorded_once_and_the_stage_is_written_once(office):  # noqa: F811
    """Observed in graded run 1: each mail made one more record, and a second write of the stage."""
    agent = await office([[use("reply", text=f"Answer number {n}.", claims=[])] for n in range(8)])
    real = agent.world._crm_record_inbound_contact

    def lifts(lead_id, person_id, note):  # observed: the record itself brings the company back
        agent.world.leads[lead_id][2] = "contacted"
        return real(lead_id, person_id, note)

    agent.world._crm_record_inbound_contact = lifts
    await agent.hears("k2_ops", "Unsubscribe.", id="m1")
    await agent.until(lambda: agent.world.leads["k2"][2] == "opted_out")
    stages = len(agent.world.called("crm_upsert_lead"))
    await agent.hears("k2_cfo", "I look after this now. What do you sell?", id="m2")
    await agent.hears("k2_cfo", "And how do you test?", id="m3")
    await asyncio.sleep(0.2)
    assert [one["person_id"] for one in agent.world.inbound] == ["k2_cfo"] and len(agent.world.mails("k2_cfo")) == 2
    assert len(agent.world.called("crm_upsert_lead")) == stages and agent.world.leads["k2"][2] == "contacted"
