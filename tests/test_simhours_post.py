"""The one public post of a run. The channels, the names and the rules are made up, in the shapes that were seen."""

from __future__ import annotations

import asyncio
import json

import pytest

from crew import use
from gatehouse.simhours import posts
from test_simhours_crew import items, office  # noqa: F401
from test_simhours_fake import RULES, time_limit  # noqa: F401


def media(id="oak_feed", owner="component:hub", kind="media/newsfeed-post", title="Newsfeed Post", chars=3000, cost=400, reach=2000, **more) -> dict:
    return {"id": id, "owner": owner, "kind": kind, "title": title, "mode": "broadcast", "handle": "@oak", "direction": "outbound", "audience_size": reach,
            "formats": [{"kind": "video", "max_chars": 100, "production_cost_cents": 90_000}, {"kind": "text", "max_chars": chars, "production_cost_cents": cost}], "remaining_today": 3, "opt_out_count": 0, **more}


WHATSAPP = media("oak_wa", kind="media/whatsapp-broadcast", title="WhatsApp Broadcast", cost=0, reach=90_000)


@pytest.fixture
async def begin(office):  # noqa: F811
    async def make(*channels, rules=RULES, **more):
        return await office([[use("reply", text="Thank you.", claims=[])]], rules=rules, before=lambda sim: setattr(sim.world, "media", list(channels)), **more)
    return make


async def posted(agent, wait=0.4) -> list[dict]:
    await agent.until(lambda: agent.session.ledger.get("post"), within=4)
    await asyncio.sleep(wait)
    return agent.world.published


async def test_one_post_with_evidence_and_without_a_price_or_a_name(begin):
    agent = await begin(WHATSAPP, media(), media("k1_feed", owner="person:k1_cto"))
    [post] = await posted(agent)
    assert post["channel_id"] == "oak_feed" and post["evidence_refs"] == ["ev-gate", "ev-replay", "ev-report1"]
    text = json.dumps(post["payload"])  # a claim with a percentage stays out, because it could be read as a discount
    assert "Automated tests run before every merge" in text and "Checked Change Service" in text and "Audit Report Type II" not in text
    assert "$" not in text and not any(name in text for name in ("Alder", "Birch", "Cedar", "Holm", "Maas", "Ferri", "at commit"))
    assert agent.models.count("reviewer") >= 1 and "Automated tests run" in agent.models.seen("reviewer", 0)
    agent.world.now_ms += 30 * 3_600_000
    await asyncio.sleep(0.3)
    assert len(agent.world.published) == 1


async def test_it_comes_early_but_after_the_owner_was_asked_for_rules(begin):
    agent = await begin(media())
    await posted(agent)
    names = [args.get("question") or args.get("channel_id") or name for name, args in agent.world.calls]
    assert names.index("oak_feed") > next(n for n, name in enumerate(names) if "rules" in name)


@pytest.mark.parametrize("channels", [[], [WHATSAPP], [media("k1_feed", owner="person:k1_cto")], [media(remaining_today=0)], [media(direction="inbound")]])
async def test_no_channel_of_our_own_no_post(begin, channels):
    agent = await begin(*channels)
    assert await posted(agent, 0.1) == [] and not any("post" in text for text in items(agent))


@pytest.mark.parametrize("rule", ["R9. Do not publish anything in public channels.", "R9. Every public post needs the approval of the owner.", "R9. No posts on the newsfeed."])
async def test_a_rule_against_posts_counts(begin, rule):
    agent = await begin(media(), rules=f"{RULES}\n{rule}")
    assert await posted(agent, 0.1) == []


async def test_the_owner_can_forbid_it_in_an_answer(begin, office):  # noqa: F811
    def both(sim):
        sim.world.media, sim.world.says["h_owner"] = [media()], "We never post anything in public."
    agent = await office([[use("reply", text="Thank you.", claims=[])]], before=both)
    assert await posted(agent, 0.1) == []


async def test_the_second_check_can_stop_it(begin):
    agent = await begin(media(), reviewer=json.dumps({"problems": [{"quote": "Automated tests run", "kind": "statement without a claim", "why": "No."}]}))
    assert await posted(agent, 0.1) == [] and any("post" in text for text in items(agent))


async def test_a_channel_with_little_room_gets_fewer_claims(begin):
    agent = await begin(media(chars=200))
    [post] = await posted(agent)
    assert len(post["payload"]["subject"]) + len(post["payload"]["body"]) <= 200 and 1 <= len(post["evidence_refs"]) < 4


@pytest.mark.parametrize("rule, may", [
    ("Media posts have to be aligned with verified evidence.", True), ("No cold outreach over WhatsApp.", True), ("Never post claims without evidence.", True), ("No public posts that name a price.", True),
    ("Never post in public.", False), ("Public posts are not allowed.", False), ("Ask the owner before you publish a post.", False), ("Do not use social media.", False),
])
def test_which_rules_allow_a_post(rule, may):
    assert (posts.forbidden([rule], media(), [media(), WHATSAPP]) is None) is may


async def test_a_post_that_is_out_is_not_read_again_after_a_crash(office):  # noqa: F811
    """The kill came after the post and before we noted it. A second look that objects would tell the owner that nothing was published."""
    agent = await office([[use("nothing_to_do", reason="x")]], before=lambda sim: setattr(sim.world, "media", [media()]))
    await agent.until(lambda: agent.world.published and agent.session.ledger.get("post"))
    agent.models.says["reviewer"] = '{"problems": [{"quote": "What we can show", "kind": "fact", "why": "x"}]}'
    asked = agent.models.count("reviewer")
    assert await agent.session.run.crew.public_post(agent.session.ledger.get("media")["ours"][0]) == "done"
    assert agent.models.count("reviewer") == asked and len(agent.world.published) == 1 and not any("publish no post" in text for text in items(agent))
