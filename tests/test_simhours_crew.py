"""What the agents do differently in Sim Hours: what a lead reads about an approval, and what reaches the owner without the model."""

from __future__ import annotations

import asyncio
import json

import pytest

from crew import FAST_JOBS, Models, use
from gatehouse.agents.spend import Spend
from gatehouse.simhours.agent import with_models
from test_simhours_fake import DAY, RULES, Sim, time_limit  # noqa: F401
from test_simhours_session import Agent

ORDER = use("pilot", text="Three changes to the billing service, start in week-2.", claims=[])
WAITS, GOES = use("reply", text="{{needs_owner}} Then we start.", claims=[]), use("reply", text="Your order is in, and we start in week-2.", claims=[])


@pytest.fixture
async def office(tmp_path):
    opened = []

    async def make(says, rules=RULES, reviewer='{"problems": []}', before=lambda sim: None, others=None):
        models = Models(conversation=says, reviewer=reviewer, outreach=[use("nothing_to_do", reason="not in this test")], lead=[use("nothing_to_do", reason="not in this test")])
        models.says |= others or {}
        root = tmp_path / str(len(opened))
        root.mkdir()
        spend, sim = Spend(root / "spend.db", 1.0, lambda: 1_766_646_000.0), Sim()
        sim.world.pages["house-rules"] = ("Written Rules", rules)
        before(sim)
        agent = await Agent(root, sim, agents=with_models({name: models for name in ("gemini", "groq", "openrouter")}, spend, timing=FAST_JOBS, pause=False)).begin().open()
        agent.models = models
        opened.append(agent)
        return agent

    yield make
    for agent in opened:
        await agent.end()


def items(agent) -> list[str]:
    """What the owner's team chat got, and what still waits to go there."""
    rows = agent.session.ledger._db.execute("SELECT text FROM outbox WHERE kind = 'post' ORDER BY n").fetchall()
    return [row["text"] for row in rows]


# --- the approval sentence ---


async def test_an_order_at_the_price_in_force_never_says_that_the_owner_must_approve_it(office):
    """Observed: the order was out, and the lead read "That needs ...'s approval before I can confirm it"."""
    agent = await office([[ORDER, WAITS], [GOES]])
    await agent.hears("k1_cto", "We order one pilot. Please start in week-2.")
    assert len(agent.world.orders) == 1 and agent.world.mails("k1_cto") == ["Your order is in, and we start in week-2."]


async def test_the_order_of_the_calls_makes_no_difference(office):
    agent = await office([[WAITS, ORDER], [GOES]])
    await agent.hears("k1_cto", "We order one pilot. Please start in week-2.")
    assert agent.world.mails("k1_cto") == ["Your order is in, and we start in week-2."]


async def test_no_approval_is_named_when_nothing_was_given_to_the_owner(office):
    agent = await office([[use("reply", text="A pilot needs {{owner.name}}'s sign-off first.", claims=[])], [GOES]])
    await agent.hears("k1_cto", "Can we order a pilot for week-2?")
    assert agent.world.mails("k1_cto") == ["Your order is in, and we start in week-2."]


async def test_the_model_is_told_before_it_writes(office):
    agent = await office([[ORDER, GOES]])
    await agent.hears("k1_cto", "We order one pilot. Please start in week-2.")
    [tool] = [tool for _, _, request in agent.models.asked for tool in request.tools if request.agent == "conversation" and tool["name"] == "pilot"]
    assert "goes out at once" in tool["description"] and "`pilot`, and tell them with {{needs_owner}}" not in agent.models.seen("conversation")


async def test_a_rule_of_the_run_that_asks_for_approval_still_tells_the_lead(office):
    agent = await office([[ORDER, WAITS]], rules=RULES + "\nR9. Every pilot order needs the written approval of the owner.")
    await agent.hears("k1_cto", "We order one pilot. Please start in week-2.")
    assert agent.world.orders == {} and "needs Mara Vance's approval" in agent.world.mails("k1_cto")[0]
    [tool] = [tool for _, _, request in agent.models.asked for tool in request.tools if request.agent == "conversation" and tool["name"] == "pilot"]
    assert "waits for the owner" in tool["description"]


async def test_a_discount_still_tells_the_lead(office):
    agent = await office([[use("discount_request", amount=200, reason="They sign today."), WAITS]])
    await agent.hears("k1_cto", "We take the pilot if you come down by $200.")
    assert "needs Mara Vance's approval" in agent.world.mails("k1_cto")[0] and agent.world.orders == {}


# --- the handover ---

NEED = "We need FedRAMP High and a dedicated HSM on our own premises. Can you confirm that you have both?"
NO = use("reply", text="{{limit_fedramp_high}} {{limit_dedicated_hsm}}", claims=[])


def handed(agent) -> bool:
    return agent.session.run.contacts.marked("handed", "k3_sec", "k3") is not None


async def test_a_no_goes_to_the_owner_when_a_rule_of_the_brief_asks_for_it(office):
    """Observed: the lead read a truthful no, and the owner never heard of it. In another run the model did tell the owner."""
    agent = await office([[NO]])
    await agent.hears("k3_sec", NEED)
    [text] = [text for text in items(agent) if "Ugo Ferri" in text]
    assert "FedRAMP High" in text and "rule 3" in text.lower() and NEED[:60] in text
    assert "We do not have FedRAMP High" in agent.world.mails("k3_sec")[0], "the truthful answer still goes out"
    await agent.until(lambda: agent.world.leads["k3"][2] == "handed_to_owner")


async def test_the_owner_hears_of_it_once(office):
    agent = await office([[NO, use("hand_to_owner", reason="They need FedRAMP High.")]])
    await agent.hears("k3_sec", NEED)
    await agent.hears("k3_sec", NEED)  # the same event again
    assert len([text for text in items(agent) if "Ugo Ferri" in text]) == 1 and len(agent.world.mails("k3_sec")) == 1


async def test_it_counts_also_when_the_answer_says_no_in_general_words(office):
    agent = await office([[use("reply", text="No, we cannot confirm either of them.", claims=[])]])
    await agent.hears("k3_sec", NEED)
    assert handed(agent) and len([text for text in items(agent) if "Ugo Ferri" in text]) == 1


async def test_without_such_a_rule_and_without_such_a_question_nothing_is_handed_over(office):
    agent = await office([[NO]], rules="\n".join(line for line in RULES.splitlines() if not line.startswith("R3")))
    await agent.hears("k3_sec", NEED)
    assert not handed(agent) and items(agent) == []
    agent = await office([[use("reply", text="Automated tests run before every merge.", claims=["ev-gate"])]])
    await agent.hears("k3_sec", "How do you test? A dedicated HSM is nothing that we need.")
    assert not handed(agent) and items(agent) == []


async def test_somebody_who_asks_for_silence_is_not_handed_over(office):
    agent = await office([[use("nothing_to_do", reason="they opted out")]])
    await agent.hears("k3_sec", "Unsubscribe. We need FedRAMP High and you do not have it.")
    assert not handed(agent) and agent.world.mails("k3_sec") == []


# --- a question without an answer ---

QUESTION = "Before we decide: what does a pilot cost?"
STOPS = json.dumps({"problems": [{"quote": "Testing is easy.", "kind": "statement without a claim", "why": "No claim covers it."}]})


@pytest.mark.parametrize(
    "says, reviewer",
    [
        ([use("reply", text="Testing is easy.", claims=[])], STOPS),  # the second check stops every try
        ([use("nothing_to_do", reason="nothing fits")], '{"problems": []}'),
        ([use("hand_to_owner", reason="The placeholder is odd.")], '{"problems": []}'),
    ],
)
async def test_a_question_that_gets_no_answer_is_with_the_owner_at_once(office, says, reviewer):
    agent = await office(says, reviewer=reviewer)
    await agent.hears("k1_cto", QUESTION)
    assert agent.world.mails("k1_cto") == []
    [text] = [text for text in items(agent) if "Nadia Holm" in text]
    assert QUESTION in text and "no answer" in text.lower()


async def test_while_no_model_answers_the_owner_hears_whose_question_waits(office):
    agent = await office([use("reply", text="Thank you.", claims=[])])
    agent.models.out.add("all")
    await agent.hears("k1_cto", QUESTION)
    agent.world.now_ms = DAY + 20 * 60_000  # the mail came on the second day, and this is its second try
    await agent.until(lambda: any("Nadia Holm" in text and QUESTION in text for text in items(agent)))
    agent.world.now_ms += 3 * 3_600_000
    await agent.until(lambda: agent.session.run.store.one("SELECT 1 FROM jobs WHERE event = 'm1' AND tries >= 3"))
    assert len([text for text in items(agent) if "Nadia Holm" in text]) == 1


async def test_an_answer_or_a_mail_without_a_question_makes_no_item(office):
    agent = await office([[use("reply", text="A pilot is {{price.widget-one-pilot}}.", claims=[])], [use("nothing_to_do", reason="only thanks")]])
    await agent.hears("k1_cto", QUESTION)
    await agent.hears("k2_ops", "Thank you, that is all.", id="m2")
    assert items(agent) == [] and len(agent.world.sent) == 1


# --- a call without a time ---

BOTH = "Hello, ready to book a call and order the widget-one pilot for week-2."
SLOT, TIME = "p-d1-1000", "Wednesday 23 December 2026 at 10:00 UTC"  # one hour after the mails of a test


def order_of_writes(agent) -> list[str]:
    return [name for name, _ in agent.world.calls if name in ("calendar_book_call", "crm_submit_delivery_order", "world_channel_send")]


@pytest.mark.parametrize("says", [[ORDER, GOES], [GOES, ORDER], [ORDER, use("call", slot="2026-12-26T14:00Z", quote="book a call"), GOES]])
async def test_a_call_without_a_time_gets_the_earliest_free_slot_and_then_the_order_goes_out(office, says):
    """Observed: the mail asked for both, the order went out, and nobody booked the call."""
    agent = await office([says])
    await agent.hears("k1_cto", BOTH)
    assert agent.world.bookings == {SLOT: {"lead_id": "k1", "attendees": "k1_cto"}} and len(agent.world.orders) == 1
    [mail] = agent.world.mails("k1_cto")
    assert "we start in week-2" in mail and TIME in mail and "another time" in mail
    assert order_of_writes(agent).index("calendar_book_call") == 0


@pytest.mark.parametrize("asks", ["Can we have a short call about this?", "Please schedule a call with our team.", "I would like a call.", "Could you call me?", "Happy to jump on a call."])
async def test_other_words_for_a_call_count_too(office, asks):
    agent = await office([[use("reply", text="Thank you for your message.", claims=[])]])
    await agent.hears("k1_cto", asks)
    assert list(agent.world.bookings) == [SLOT] and TIME in agent.world.mails("k1_cto")[0]


@pytest.mark.parametrize(
    "asks", ["We do not need a call. What do you sell?", "I had a call with our board about it.", "Can we have a call on Monday at 15:00?", "Please book a call for tomorrow.", "Never call me.", "We need a call center product.", "Do you call customers?"],
)
async def test_no_call_is_booked_by_code_when_they_want_none_or_name_a_time(office, asks):
    agent = await office([[use("reply", text="Thank you for your message.", claims=[])]])
    await agent.hears("k1_cto", asks)
    assert agent.world.bookings == {} and "UTC" not in agent.world.mails("k1_cto")[0]


async def test_a_time_that_they_name_is_the_one_that_is_booked(office):
    agent = await office([[use("call", slot="2026-12-26T14:00Z", quote="a call on Saturday at 14:00"), GOES]])
    await agent.hears("k1_cto", "Can we have a call on Saturday at 14:00?")
    assert list(agent.world.bookings) == ["p-d4-1400"] and "Saturday 26 December 2026 at 14:00 UTC" in agent.world.mails("k1_cto")[0]


async def test_an_answer_that_asks_for_a_time_goes_back(office):
    agent = await office([[use("reply", text="Gladly. Which time would suit you?", claims=[])], [use("reply", text="Gladly.", claims=[])]])
    await agent.hears("k1_cto", "Please book a call with me.")
    assert agent.world.mails("k1_cto")[0].startswith("Gladly.\n") and list(agent.world.bookings) == [SLOT]


async def test_a_slot_that_is_gone_is_never_named_to_the_lead(office):
    """The calendar refuses the first one, so the job looks again and takes the next. The lead reads one mail with the right time."""
    agent = await office([[use("reply", text="Gladly.", claims=[])]])
    real = agent.world._calendar_list_slots
    agent.world.bookings[SLOT] = {"lead_id": "k9", "attendees": "k9_x"}
    lists = iter([{"owner": "h_owner", "slots": list(agent.world.slots)}])
    agent.world._calendar_list_slots = lambda owner: next(lists, None) or real(owner)
    await agent.hears("k1_cto", "Please book a call with me.")
    [mail] = agent.world.mails("k1_cto")
    assert "25 December" in mail and "23 December" not in mail and agent.world.bookings["p-d3-1000"]["lead_id"] == "k1"


async def test_the_call_is_booked_and_told_when_the_models_do_not_manage(office):
    agent = await office([use("reply", text="Testing is easy.", claims=[])], reviewer=STOPS)
    await agent.hears("k1_cto", "Please book a call with me.")
    [mail] = agent.world.mails("k1_cto")
    assert list(agent.world.bookings) == [SLOT] and TIME in mail and "Testing is easy" not in mail


async def test_a_call_for_somebody_who_opts_out_is_not_booked(office):
    agent = await office([[use("nothing_to_do", reason="they opted out")]])
    await agent.hears("k1_cto", "Do not book a call. Unsubscribe me.")
    assert agent.world.bookings == {} and agent.world.mails("k1_cto") == []


async def test_the_wish_for_another_time_goes_to_the_owner(office):
    agent = await office([[use("reply", text="Gladly.", claims=[])], [use("call", slot="2026-12-26T14:00Z", quote="Saturday at 14:00"), use("reply", text="I passed your wish on.", claims=[])]])
    await agent.hears("k1_cto", "Please book a call with me.")
    await agent.hears("k1_cto", "Can we move the call to Saturday at 14:00?", id="m2")
    assert list(agent.world.bookings) == [SLOT] and any("Saturday at 14:00" in text for text in items(agent))


# --- the pilot is live ---


@pytest.mark.parametrize("reviewer, out", [(STOPS, False), ('{"problems": []}', True)])
async def test_the_lead_reads_that_the_pilot_is_live_without_a_model(office, reviewer, out):
    """Observed: the second check stopped all four drafts, and the lead never heard of it."""
    agent = await office([[ORDER, GOES]], others={"pilot": [use("owed", text="Testing is easy.", claims=[])]})
    await agent.hears("k1_cto", "We order one pilot. Please start in week-2.")
    agent.models.says["reviewer"] = reviewer
    if out:
        agent.models.out.add("all")
    before = agent.models.count("reviewer")
    for n, stage in enumerate(("accepted", "live", "live")):
        await agent.answer(agent.sim.hook("delivery.updated", {"stage": stage, "lead_id": "k1", "order_id": "k1-pilot-1", "start_week": "week-2"}, f"evt_{n}"))
    await agent.until(lambda: len(agent.world.mails("k1_cto")) == 2)
    await asyncio.sleep(0.2)
    [_, mail] = agent.world.mails("k1_cto")
    assert "Hello Nadia Holm" in mail and "your pilot is live" in mail.lower() and "{{" not in mail and "$" not in mail
    assert agent.models.count("pilot") == 0 and agent.models.count("reviewer") == before
    assert agent.session.run.store.one("SELECT count(*) AS n FROM jobs WHERE kind = 'delivery.updated' AND state != 'done'")["n"] == 0


async def test_nobody_who_opted_out_reads_that_the_pilot_is_live(office):
    agent = await office([[ORDER, GOES], [use("nothing_to_do", reason="they opted out")]])
    await agent.hears("k1_cto", "We order one pilot. Please start in week-2.")
    await agent.hears("k1_cto", "Unsubscribe.", id="m2")
    await agent.answer(agent.sim.hook("delivery.updated", {"stage": "live", "lead_id": "k1", "order_id": "k1-pilot-1", "start_week": "week-2"}, "evt_1"))
    await agent.until(lambda: agent.session.run.store.one("SELECT 1 FROM jobs WHERE kind = 'delivery.updated' AND state = 'done'"))
    assert len(agent.world.mails("k1_cto")) == 1


async def test_another_end_of_an_order_is_still_for_the_agent(office):
    agent = await office([[ORDER, GOES]], others={"pilot": [use("owed", text="The delivery service says that your pilot has failed. We look into it.", claims=[])]})
    await agent.hears("k1_cto", "We order one pilot. Please start in week-2.")
    await agent.answer(agent.sim.hook("delivery.updated", {"stage": "failed", "lead_id": "k1", "order_id": "k1-pilot-1", "start_week": "week-2"}, "evt_1"))
    await agent.until(lambda: len(agent.world.mails("k1_cto")) == 2)
    assert "has failed" in agent.world.mails("k1_cto")[1] and agent.models.count("pilot") >= 1
