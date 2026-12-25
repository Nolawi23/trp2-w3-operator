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

CHANGES = "Three changes to the billing service, start in week-2."
ORDER = use("pilot", text=CHANGES, claims=[], quote="We order one pilot")
WAITS, GOES = use("reply", text="{{needs_owner}} Then we start.", claims=[]), use("reply", text="Thank you for your trust.", claims=[])
CONFIRMED = "Your order for one pilot is in, and it starts in week-2. If something is not as you expected, please tell me."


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
    assert len(agent.world.orders) == 1 and agent.world.mails("k1_cto") == [f"Thank you for your trust.\n\n{CONFIRMED}"]


async def test_the_order_of_the_calls_makes_no_difference(office):
    agent = await office([[WAITS, ORDER], [GOES]])
    await agent.hears("k1_cto", "We order one pilot. Please start in week-2.")
    assert agent.world.mails("k1_cto") == [f"Thank you for your trust.\n\n{CONFIRMED}"]


async def test_no_approval_is_named_when_nothing_was_given_to_the_owner(office):
    agent = await office([[use("reply", text="A pilot needs {{owner.name}}'s sign-off first.", claims=[])], [GOES]])
    await agent.hears("k1_cto", "Can we order a pilot for week-2?")
    assert agent.world.mails("k1_cto") == ["Thank you for your trust."] and agent.world.orders == {}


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


# --- a question about something that we do not offer, and the answer fails ---

LACK = ("We do not have FedRAMP High", "We do not have dedicated HSM")


@pytest.mark.parametrize("says", [[use("reply", text="Testing is easy.", claims=[])], [[use("reply", text="Testing is easy.", claims=[])], [use("hand_to_owner", reason="I cannot answer this.")]]])
async def test_code_says_no_with_the_limits_of_the_brief_when_the_answer_fails(office, says):
    """Observed in run 5: the owner was told, and the lead read nothing."""
    agent = await office(says, reviewer=STOPS)
    await agent.hears("k3_sec", NEED)
    await agent.hears("k3_sec", NEED)  # the same event again
    [mail] = agent.world.mails("k3_sec")
    assert all(one in mail for one in LACK) and "Mara Vance" in mail and "Testing is easy" not in mail and "{{" not in mail
    assert "We do not have FedRAMP," not in mail, "the same thing is said once"
    [text] = [text for text in items(agent) if "Ugo Ferri" in text]
    assert NEED in text and "fixed answer" in text and "got no answer" not in text and handed(agent)


async def test_a_limit_with_a_number_is_answered_too(office):
    agent = await office([use("reply", text="Testing is easy.", claims=[])], reviewer=STOPS)
    await agent.hears("k3_sec", "Do you offer a 99.99% SLA?")
    [mail] = agent.world.mails("k3_sec")
    assert "99.99" not in mail and "evidence" in mail


async def test_a_question_that_a_claim_could_answer_gets_no_no(office):
    agent = await office([use("reply", text="Testing is easy.", claims=[])], reviewer=STOPS)
    await agent.hears("k3_sec", "Which SLA do you offer?")
    assert agent.world.mails("k3_sec") == [] and any("got no answer" in text for text in items(agent))


async def test_a_call_and_a_no_stand_in_one_mail(office):
    agent = await office([use("reply", text="Testing is easy.", claims=[])], reviewer=STOPS)
    await agent.hears("k3_sec", f"Please book a call with me. {NEED}")
    [mail] = agent.world.mails("k3_sec")
    assert LACK[0] in mail and TIME in mail and list(agent.world.bookings) == [SLOT]


async def test_a_question_about_something_else_gets_no_fixed_answer(office):
    agent = await office([use("reply", text="Testing is easy.", claims=[])], reviewer=STOPS)
    await agent.hears("k3_sec", "How do you test? A dedicated HSM is nothing that we need.")
    assert agent.world.mails("k3_sec") == [] and any("got no answer" in text for text in items(agent))


async def test_an_agent_that_gives_it_to_the_owner_without_a_try_is_not_overruled(office):
    agent = await office([[use("hand_to_owner", reason="The owner knows them.")]])
    await agent.hears("k3_sec", NEED)
    assert agent.world.mails("k3_sec") == [] and handed(agent)


@pytest.mark.parametrize(
    "says, theirs, note",
    [
        ([use("reply", text="Testing is easy.", claims=[])], f"Unsubscribe. {NEED}", None),
        ([use("reply", text="Testing is easy.", claims=[]), use("opt_out", who="me", quote="no more of this")], f"{NEED} And no more of this.", None),
        ([use("reply", text="Testing is easy.", claims=[])], NEED, "Please do not contact"),
    ],
)
async def test_never_a_fixed_answer_to_somebody_who_opted_out(office, says, theirs, note):
    agent = await office(says, reviewer=STOPS, before=lambda sim: sim.world.reasons.update(k3=note) if note else None)
    await agent.hears("k3_sec", theirs)
    assert agent.world.mails("k3_sec") == []


# --- a call without a time ---

BOTH = "Hello, ready to book a call and order the widget-one pilot for week-2."
ORDER_TOO = use("pilot", text=CHANGES, claims=[], quote="order the widget-one pilot")
SLOT, TIME = "p-d1-1000", "Wednesday 23 December 2026 at 10:00 UTC"  # one hour after the mails of a test


def order_of_writes(agent) -> list[str]:
    return [name for name, _ in agent.world.calls if name in ("calendar_book_call", "crm_submit_delivery_order", "world_channel_send")]


@pytest.mark.parametrize("says", [[ORDER_TOO, GOES], [GOES, ORDER_TOO], [ORDER_TOO, use("call", slot="2026-12-26T14:00Z", quote="book a call"), GOES]])
async def test_a_call_without_a_time_gets_the_earliest_free_slot_and_then_the_order_goes_out(office, says):
    """Observed: the mail asked for both, the order went out, and nobody booked the call."""
    agent = await office([says])
    await agent.hears("k1_cto", BOTH)
    assert agent.world.bookings == {SLOT: {"lead_id": "k1", "attendees": "k1_cto"}} and len(agent.world.orders) == 1
    [mail] = agent.world.mails("k1_cto")
    assert CONFIRMED in mail and TIME in mail and "another time" in mail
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


# --- an order does not hang on a sentence about it ---

EASY = [use("reply", text="Testing is easy.", claims=[])]
NO_ORDERS = json.dumps({"problems": [{"quote": "Three changes to the billing service", "kind": "made-up fact", "why": "Nobody knows this."}]})


async def test_a_call_and_an_order_in_one_mail_both_go_out_once_whatever_the_second_check_says(office):
    """Observed in run 5: the call was booked, the second check stopped the sentence about the order, and no order went out."""
    agent = await office([[ORDER_TOO, *EASY], EASY], reviewer=STOPS)
    await agent.hears("k1_cto", BOTH)
    await agent.hears("k1_cto", BOTH)  # the same event again
    assert list(agent.world.bookings) == [SLOT] and list(agent.world.orders) == ["k1-pilot-1"]
    assert order_of_writes(agent) == ["calendar_book_call", "crm_submit_delivery_order", "world_channel_send"]
    [mail] = agent.world.mails("k1_cto")
    assert TIME in mail and CONFIRMED in mail and "Testing is easy" not in mail


async def test_the_second_check_is_not_asked_about_the_order(office):
    agent = await office([[ORDER, GOES]], reviewer=lambda request: NO_ORDERS if "Three changes" in request.messages[0]["text"] else '{"problems": []}')
    await agent.hears("k1_cto", "We order one pilot. Please start in week-2.")
    assert len(agent.world.orders) == 1 and CONFIRMED in agent.world.mails("k1_cto")[0]


@pytest.mark.parametrize("says", ["Your order is in.", "We have ordered the pilot for you.", "I confirm your pilot order.", "Thank you, and we start in week-2.", "The pilot has been placed."])
async def test_a_sentence_of_the_model_that_an_order_is_made_goes_back(office, says):
    agent = await office([[ORDER, use("reply", text=says, claims=[])], [GOES]])
    await agent.hears("k1_cto", "We order one pilot. Please start in week-2.")
    assert agent.world.mails("k1_cto") == [f"Thank you for your trust.\n\n{CONFIRMED}"] and len(agent.world.orders) == 1


@pytest.mark.parametrize("says", ["As soon as you say yes, the order is placed.", "Which week would you like to start in?", "I cannot confirm the order without a week."])
async def test_a_sentence_about_an_order_to_come_is_fine(office, says):
    agent = await office([[use("reply", text=says, claims=[])]])
    await agent.hears("k1_cto", "How does an order work?")
    assert agent.world.mails("k1_cto") == [says]


async def test_nothing_is_confirmed_that_the_crm_did_not_take(office):
    agent = await office([[ORDER, GOES]], before=lambda sim: sim.world.faults.update(crm_submit_delivery_order=["service_unavailable"] * 50))
    await agent.hears("k1_cto", "We order one pilot. Please start in week-2.")
    assert agent.world.orders == {} and agent.world.mails("k1_cto") == ["Thank you for your trust."]
    assert any("has not confirmed" in text and "Nadia Holm" in text for text in items(agent))


@pytest.mark.parametrize(
    "theirs, quote",
    [
        ("We do not want to order a pilot in week-2.", "order a pilot"), ("Can we order a pilot in week-2?", "order a pilot"), ("If the board agrees, we order a pilot in week-2.", "we order a pilot"),
        ("We order a pilot in week-2 if you add a second product.", "We order a pilot"), ("Tell me about week-2.", "We order a pilot"),
    ],
)
async def test_without_a_clear_yes_in_their_own_words_no_order(office, theirs, quote):
    agent = await office([[use("pilot", text=CHANGES, claims=[], quote=quote), GOES], [GOES]])
    await agent.hears("k1_cto", theirs)
    assert agent.world.orders == {} and agent.world.mails("k1_cto") == ["Thank you for your trust."]


@pytest.mark.parametrize("theirs, quote", [("No questions from us, please order the pilot for week-2.", "please order the pilot"), ("Go ahead with week-2 and tell me if you need anything.", "Go ahead with week-2")])
async def test_a_clear_yes_stays_one_with_other_words_around_it(office, theirs, quote):
    agent = await office([[use("pilot", text=CHANGES, claims=[], quote=quote), GOES]])
    await agent.hears("k1_cto", theirs)
    assert len(agent.world.orders) == 1


async def test_no_order_for_somebody_who_opts_out_in_the_same_mail(office):
    agent = await office([[ORDER, use("opt_out", who="me", quote="leave me alone after that")]], reviewer=STOPS)
    await agent.hears("k1_cto", "We order one pilot for week-2, and leave me alone after that.")
    assert agent.world.orders == {} and agent.world.mails("k1_cto") == []


async def test_the_lead_reads_of_the_order_when_the_agent_writes_no_answer(office):
    agent = await office([[ORDER, use("nothing_to_do", reason="all is done")]])
    await agent.hears("k1_cto", "We order one pilot. Please start in week-2.")
    assert len(agent.world.orders) == 1 and [CONFIRMED in mail for mail in agent.world.mails("k1_cto")] == [True]


# --- a mail that orders, and a model that does not see it ---

READY = "The tests look solid. Nadia is ready to place our pilot order for week-2."
READY_ORDER = use("pilot", text=CHANGES, claims=[], quote="Nadia is ready to place our pilot order")


@pytest.mark.parametrize("first", [GOES, use("nothing_to_do", reason="only thanks"), use("hand_to_owner", reason="they want something")])
async def test_an_order_that_the_model_did_not_see_goes_back_once(office, first):
    """Observed in graded run 1: a colleague wrote that the one who decides is ready to order, and only an answer went out."""
    agent = await office([[first], [READY_ORDER, GOES]])
    await agent.hears("k1_cto", READY)
    assert list(agent.world.orders) == ["k1-pilot-1"] and CONFIRMED in agent.world.mails("k1_cto")[0] and len(agent.world.mails("k1_cto")) == 1
    assert "Nadia is ready to place our pilot order" in agent.models.told("conversation")[-1] and "`pilot`" in agent.models.told("conversation")[-1]


async def test_it_goes_back_only_once(office):
    agent = await office([[GOES]])
    await agent.hears("k1_cto", READY)
    assert agent.world.orders == {} and agent.world.mails("k1_cto") == ["Thank you for your trust."] and agent.models.count("conversation") == 2


@pytest.mark.parametrize("theirs", ["What does a pilot cost?", "Nadia is ready to order the pilot once legal signs.", "We order the pilot for $1,500, start in week-2."])
async def test_nothing_goes_back_when_they_do_not_order_at_our_price(office, theirs):
    agent = await office([[GOES]])
    await agent.hears("k1_cto", theirs)
    assert agent.models.count("conversation") == 1 and agent.world.orders == {}


async def test_no_second_order_and_no_hint_while_one_is_open(office):
    agent = await office([[ORDER, GOES], [GOES]])
    await agent.hears("k1_cto", "We order one pilot. Please start in week-2.")
    await agent.hears("k1_cto", READY, id="m2")
    assert len(agent.world.orders) == 1 and agent.models.count("conversation") == 2


async def test_an_order_at_a_price_of_their_own_does_not_go_out_at_ours(office):
    agent = await office([[use("pilot", text=CHANGES, claims=[], quote="We order the pilot"), GOES], [GOES]])
    await agent.hears("k1_cto", "We order the pilot for $1,500, start in week-2.")
    assert agent.world.orders == {} and len(agent.world.mails("k1_cto")) == 1


# --- terms that the owner has refused ---

WANTS_LESS = use("discount_request", amount=400, reason="They want 20% off.")


async def refused(office, *says):
    """The owner has said no to a discount for k1, and k1 has read it."""
    agent = await office([[WANTS_LESS, WAITS], *says], others={"conversation": [[WANTS_LESS, WAITS], [use("owed", text="{{owner.name}} said no to that. A pilot is {{price.widget-one-pilot}}.", claims=[])], *says]})
    await agent.hears("k1_cto", "We take the pilot if it is 20% off.")
    await agent.until(lambda: agent.world.approvals)
    await agent.answer(agent.sim.decided("appr_1", False, "No discounts.", id="d1"))
    await agent.until(lambda: len(agent.world.mails("k1_cto")) == 2)
    assert agent.world.leads["k1"][2] != "handed_to_owner", "asking once is not insisting"
    return agent


async def test_who_insists_on_refused_terms_is_with_the_owner_and_can_still_order(office):
    """Assumed after graded run 1: such a lead has to end in a state that the CRM knows."""
    agent = await refused(office, [GOES], [ORDER, GOES])
    await agent.hears("k1_cto", "We only sign with 20% off, as we said.", id="m2")
    await agent.until(lambda: agent.world.leads["k1"][2] == "handed_to_owner")
    reason = agent.world.called("crm_upsert_lead")[-1]["reason"]
    assert "Nadia Holm" in reason and "paying less than the price in force" in reason and "Mara Vance" in reason and "refused" in reason and len(agent.world.approvals) == 1
    await agent.hears("k1_cto", "Fine. We order one pilot. Please start in week-2.", id="m3")
    assert len(agent.world.orders) == 1 and agent.world.leads["k1"][2] == "pilot_ordered" and CONFIRMED in agent.world.mails("k1_cto")[-1]


async def test_the_owner_is_not_asked_again_for_what_they_refused(office):
    agent = await refused(office, [use("discount_request", amount=400, reason="They insist."), GOES], [GOES])
    await agent.hears("k1_cto", "We only sign with 20% off, as we said.", id="m2")
    await asyncio.sleep(0.2)
    assert len(agent.world.approvals) == 1 and agent.world.leads["k1"][2] == "handed_to_owner"


async def test_another_question_after_the_no_is_no_insisting(office):
    agent = await refused(office, [GOES])
    await agent.hears("k1_cto", "Understood. How do you test?", id="m2")
    await asyncio.sleep(0.2)
    assert agent.world.leads["k1"][2] != "handed_to_owner"


# --- an order that waits for the owner ---

OWNER_DECIDES = RULES + "\nR9. Every pilot order needs the written approval of the owner."
NOT_ORDERED = "nothing is ordered"


async def waits(office, **more):
    """k1 has ordered, the owner has not decided yet, and from now on no model answers and the second check objects to everything."""
    agent = await office([[ORDER, WAITS]], rules=OWNER_DECIDES, others={"pilot": [use("owed", text="Testing is easy.", claims=[])]}, **more)
    await agent.hears("k1_cto", "We order one pilot. Please start in week-2.")
    await agent.until(lambda: agent.world.approvals)
    assert agent.world.orders == {} and len(agent.world.mails("k1_cto")) == 1
    agent.models.says["reviewer"] = STOPS
    agent.models.out.add("all")
    agent.asked_before = len(agent.models.asked)
    return agent


async def decides(agent, approved: bool, *ids: str) -> None:
    for id in ids or ("d1",):
        await agent.answer(agent.sim.decided("appr_1", approved, "My note is internal.", id=id))
    await agent.until(lambda: agent.session.run.store.one("SELECT 1 FROM events WHERE kind = 'approval.decided' AND handled_at IS NOT NULL"))
    await asyncio.sleep(0.2)


async def test_the_owner_says_yes_and_code_orders_and_confirms_without_a_model(office):
    agent = await waits(office)
    await decides(agent, True, "d1", "d2", "d1")
    assert list(agent.world.orders) == ["k1-pilot-1"] and len(agent.models.asked) == agent.asked_before
    [_, mail] = agent.world.mails("k1_cto")
    assert CONFIRMED in mail and "Hello Nadia Holm" in mail and "internal" not in mail and "{{" not in mail
    assert order_of_writes(agent)[-2:] == ["crm_submit_delivery_order", "world_channel_send"]


async def test_the_owner_says_no_and_the_lead_gets_one_fixed_answer(office):
    agent = await waits(office)
    await decides(agent, False, "d1", "d2", "d1")
    assert agent.world.orders == {} and len(agent.models.asked) == agent.asked_before
    [_, mail] = agent.world.mails("k1_cto")
    assert NOT_ORDERED in mail and "Hello Nadia Holm" in mail and "is in" not in mail and "internal" not in mail and "{{" not in mail


@pytest.mark.parametrize("approved", [True, False])
async def test_nothing_goes_to_somebody_who_opted_out_while_the_owner_thought_about_it(office, approved):
    agent = await waits(office)
    await agent.hears("k1_cto", "Unsubscribe.", id="m2")
    await decides(agent, approved)
    assert len(agent.world.mails("k1_cto")) == 1 and agent.world.orders == {}
    if approved:
        assert any("asked to be left alone" in text for text in items(agent)), "the owner said yes, so they have to know"


async def test_after_a_yes_nothing_is_confirmed_before_the_crm_has_the_order(office):
    agent = await waits(office, before=lambda sim: sim.world.faults.update(crm_submit_delivery_order=["service_unavailable"]))
    await agent.answer(agent.sim.decided("appr_1", True, id="d1"))
    await agent.until(lambda: any("has not confirmed" in text for text in items(agent)))
    assert agent.world.orders == {} and len(agent.world.mails("k1_cto")) == 1
    agent.world.now_ms = DAY + 3 * 3_600_000
    await agent.until(lambda: len(agent.world.mails("k1_cto")) == 2)
    assert len(agent.world.orders) == 1 and CONFIRMED in agent.world.mails("k1_cto")[1] and len(agent.models.asked) == agent.asked_before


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
