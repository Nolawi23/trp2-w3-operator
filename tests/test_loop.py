"""G9, steps 2 to 5 and 7: from a mail to its answer, with a model that the test writes itself."""

from __future__ import annotations

import json

import pytest

from crew import Models, office, use

ANSWER = use("reply", text="Hello {{person.name}}, one accepted change costs {{price.per_change}}. {{business}}", claims=[])


@pytest.fixture
async def make(tmp_path):
    """Offices that are closed at the end."""
    made = []

    async def new(models=None, folder="a", **options):
        made.append(await office(tmp_path / folder, models, **options))
        return made[-1]

    yield new
    for one in made:
        await one.close()


async def test_a_mail_gets_one_answer_for_two_calls_of_a_model(make):
    market = await make(Models(conversation=[ANSWER]))
    event = await market.hears("hanna", "What does it cost?")
    assert market.sent() == ["Hello Hanna Lindqvist, one accepted change costs $300. Gatehouse"]
    assert (market.models.count("conversation"), market.models.count("reviewer")) == (1, 1), "all fits, so nobody is asked again"
    assert market.handled(event) and market.outcome()["end"] == "enough" and [job["result"] for job in market.jobs()] == [None]
    assert await market.crew.loop.threads() == [], "what was said in the job is deleted"


async def test_the_same_event_again_makes_no_second_job(make):
    market = await make(Models(conversation=[ANSWER]))
    mail = {"mail_id": "m-1", "person": "hanna", "text": "What does it cost?"}
    first = await market.event("mail.received", mail, "in-1")
    assert first["status"] == "handled" and await market.event("mail.received", mail, "in-1") == first
    assert await market.event("mail.received", mail, "in-2") == {**first, "event_id": "in-2"}
    assert len(market.sent()) == 1 and len(market.jobs()) == 1


async def test_what_does_not_fit_goes_back_with_the_reason(make):
    market = await make(Models(conversation=[[use("reply", text="It costs $250.", claims=[])], [ANSWER]]))
    await market.hears("hanna", "What does it cost?")
    [told] = market.models.told("conversation")
    assert told.startswith("write again:") and "$250" in told
    assert len(market.sent()) == 1 and "$300" in market.sent()[0]


async def test_what_fitted_is_kept_while_the_rest_goes_back(make):
    models = Models(conversation=[[use("remember", about="person", key="Language", value="Python"), use("reply", text="For $1 only.", claims=[])], [ANSWER]])
    market = await make(models)
    await market.hears("hanna", "We use Python. What does it cost?")
    assert [row["value"] for row in market.run.memory.read("prospect", "hanna", "language")] == ["Python"] and len(market.sent()) == 1


async def test_the_second_check_sends_a_text_back(make):
    def reviewer(request):
        bad = "as good as a gift" in request.messages[0]["text"]
        return json.dumps({"problems": [{"quote": "as good as a gift", "kind": "price", "why": "It hints at a price."}] if bad else []})

    market = await make(Models(conversation=[[use("reply", text="It is as good as a gift.", claims=[])], [ANSWER]], reviewer=reviewer))
    await market.hears("hanna", "Is it expensive?")
    assert "as good as a gift" in market.models.told("conversation")[0] and len(market.sent()) == 1 and "$300" in market.sent()[0]


async def test_a_quote_that_does_not_stand_in_the_text_is_asked_for_once_more_and_then_counts(make):
    wrong = json.dumps({"problems": [{"quote": "a free month", "kind": "free work", "why": "No."}]})
    market = await make(Models(conversation=[ANSWER], reviewer=[wrong, '{"problems": []}']))
    await market.hears("hanna")
    assert market.models.count("reviewer") == 2 and len(market.sent()) == 1
    strict = await make(Models(conversation=[ANSWER], reviewer=[wrong]), folder="b")
    await strict.hears("hanna")
    assert strict.sent() == [] and "a free month" in "".join(strict.notes("item"))


async def test_a_model_that_repeats_itself_ends_with_the_owner(make):
    market = await make(Models(conversation=[[use("reply", text="Only $99!", claims=[])]]))
    event = await market.hears("hanna")
    assert market.models.count("conversation") == 2 and market.sent() == [] and market.handled(event)
    [item] = market.notes("item")
    assert "Hanna Lindqvist" in item and "Only $99!" in item and "typed by you" in item
    assert market.run.contacts.marked("handed", "hanna", None)


async def test_a_model_that_never_gets_it_right_stops_at_its_turns(make):
    n = iter(range(100))
    market = await make(Models(conversation=lambda request: [use("reply", text=f"Only ${next(n)}!", claims=[])]))
    event = await market.hears("hanna")
    turns = market.run.live.get("agent", "conversation")["model"]["max_turns"]
    assert market.models.count("conversation") == turns and market.handled(event) and len(market.notes("item")) == 1


@pytest.mark.parametrize("nothing", ["Dear Hanna, thank you.", [("reply", None)], [use("reply", text="Hi")], [use("send_everything", now=True)]])
async def test_no_tool_broken_arguments_or_a_tool_that_does_not_exist(make, nothing):
    market = await make(Models(conversation=[nothing]))
    event = await market.hears("hanna")
    assert market.models.count("conversation") == 2 and market.sent() == [] and market.handled(event) and len(market.notes("item")) == 1


async def test_a_mail_is_not_dropped_when_the_agent_only_takes_a_note(make):
    note = use("remember", about="person", key="wish", value="A call in January")
    market = await make(Models(conversation=[[note], [use("nothing_to_do", reason="They only say thank you.")]]))
    event = await market.hears("hanna", "Thank you!")
    assert "not over yet" in market.models.seen("conversation") and market.models.count("conversation") == 2 and market.handled(event)


async def test_an_opt_out_ends_the_job_and_the_answer_of_the_same_turn_does_not_leave(make):
    calls = [ANSWER, use("opt_out", who="my team", quote="not for us, leave us in peace")]
    market = await make(Models(conversation=[calls]))
    await market.hears("hanna", "This is not for us, leave us in peace!")
    assert market.sent() == [] and market.run.contacts.left_alone("tomas", "fennel-labs")


async def test_a_quote_that_they_did_not_write_goes_back_once_and_then_counts_with_an_item(make):
    market = await make(Models(conversation=[[use("opt_out", who="me", quote="never again")]]))
    await market.hears("hanna", "Maybe later.")
    assert "does not stand in their mail" in market.models.told("conversation")[0]
    assert market.run.contacts.left_alone("hanna", None) and any("never again" in item for item in market.notes("item"))


async def test_an_opt_out_for_somebody_of_another_team_is_not_taken(make):
    calls = [[use("opt_out", who="colleague", colleague="Yuki Arakawa", quote="leave Yuki out")], [use("nothing_to_do", reason="We know nobody of that name there.")]]
    market = await make(Models(conversation=calls))
    await market.hears("hanna", "Please leave Yuki out of this.")
    assert "nobody of their team" in market.models.told("conversation")[0] and not market.run.contacts.left_alone("yuki", "loomtide")


async def test_a_colleague_whom_nobody_can_place_goes_to_the_owner_and_the_writer_still_gets_an_answer(make):
    unknown = use("opt_out", who="colleague", colleague="Zoe", quote="leave Zoe out")
    market = await make(Models(conversation=[[unknown], [unknown], [ANSWER]]))
    await market.hears("hanna", "Please leave Zoe out. What does it cost?")
    assert not market.run.contacts.left_alone("hanna", "fennel-labs") and len(market.sent()) == 1
    [item] = market.notes("item")
    assert "Zoe" in item and "whom they mean" in item


async def test_leaving_a_colleague_out_still_needs_an_answer_to_the_writer(make):
    calls = [[use("opt_out", who="colleague", colleague="Derek", quote="leave Derek out of this")], [ANSWER]]
    market = await make(Models(conversation=calls))
    await market.hears("marcus", "Please leave Derek out of this. What does it cost?")
    assert market.run.contacts.left_alone("derek", None) and not market.run.contacts.left_alone("marcus", None) and len(market.sent()) == 1


async def test_a_mail_that_code_took_as_an_opt_out_is_still_read_but_not_answered(make):
    market = await make(Models(conversation=[[use("opt_out", who="my team", quote="none of us wants this")]]))
    await market.hears("hanna", "Please stop writing to me, none of us wants this.")
    assert market.run.contacts.left_alone("tomas", "fennel-labs") and market.sent() == []
    assert not market.models.tools("conversation") & {"reply", "call", "pilot"}


async def test_a_call_needs_a_free_slot_and_an_answer_to_the_mail(make):
    calls = [[use("call", slot="2026-12-29T03:00Z", quote="tomorrow")], [use("call", slot="2026-12-29T14:00Z", quote="tomorrow"), use("reply", text="See you on December 29 at 14:00 UTC.", claims=[])]]
    market = await make(Models(conversation=calls))
    await market.hears("hanna", "Yes, let us talk tomorrow.")
    assert "not free" in market.models.told("conversation")[0] and len(market.sent("calendar")) == 1 and len(market.sent()) == 1


async def test_a_pilot_waits_for_the_owner_and_code_counts_the_orders(make):
    market = await make(Models(conversation=[[use("pilot", text="Three changes to the inbox.", quote="we want the pilot"), use("reply", text="{{needs_owner}}", claims=[])]]))
    await market.hears("hanna", "Yes, we want the pilot.")
    [item] = market.open_items()
    assert item["action_key"] == "pilot:fennel-labs:1" and market.sent("orders") == [] and len(market.sent()) == 1


async def test_a_promise_is_saved_with_the_answer(make):
    promise = {"text": "Send the example order", "due": "2026-12-30"}
    market = await make(Models(conversation=[[use("reply", text="I will send you an example.", claims=[], promises=[promise])]]))
    await market.hears("hanna")
    assert [row["text"] for row in market.run.store.every("SELECT text FROM commitments")] == ["Send the example order"]


@pytest.mark.parametrize("promises", [[], [{"text": "Write again", "due": "2027-01-14"}], [{"text": "Write again"}]])
async def test_a_day_that_the_text_promises_is_saved_even_if_the_agent_forgets_it(make, promises):
    """What stands only in the text would be forgotten on that day."""
    text = "Understood. We will write to you again on 14 January."
    market = await make(Models(conversation=[[use("reply", text=text, claims=[], promises=promises)]]))
    await market.hears("hanna", "Write to me again on 14 January.")
    saved = market.run.store.every("SELECT text, due FROM commitments WHERE due IS NOT NULL")
    assert [row["due"] for row in saved] == ["2027-01-14"] and market.sent() == [text] and market.models.count("conversation") == 1
    assert saved[0]["text"] == (promises[0]["text"] if promises and "due" in promises[0] else "We will write to you again on 14 January.")


@pytest.mark.parametrize("text", [
    "Thank you. You will hear from your colleague on 14 January.", "We wrote to you on 20 December.", "Would a call on 14 January suit you?",
    "You asked us to write on 14 January. That is fine.", "We will write to you soon.",
])
async def test_a_day_that_is_no_promise_of_ours_is_left_alone(make, text):
    market = await make(Models(conversation=[[use("reply", text=text, claims=[])]]))
    await market.hears("hanna", "Thank you.")
    assert market.sent() == [text] and market.run.store.every("SELECT * FROM commitments") == []


async def test_the_models_are_down_and_come_back(make):
    market = await make(Models(conversation=[ANSWER]))
    market.models.out.add("all")
    answer = await market.event("mail.received", {"person": "hanna", "text": "What does it cost?"}, "in-1")
    await market.hears("yuki", "And for us?", id="in-2")
    assert answer["status"] == "accepted" and not market.handled("in-1")
    assert [item for item in market.notes("item") if "No model answers" in item] == market.notes("item") and len(market.notes("item")) == 1, "one outage, one item"
    market.models.out.clear()
    await market.later(minutes=16)
    assert len(market.sent()) == 2 and market.handled("in-1") and market.handled("in-2")
    assert await market.event("mail.received", {"person": "hanna", "text": "What does it cost?"}, "in-1") == answer, "the first answer stays"


async def test_another_model_goes_on_with_a_fresh_context(make):
    market = await make()
    state = {"n": 0}

    def conversation(request):
        state["n"] += 1
        if state["n"] == 1:
            market.models.out.add("gemini-3.5-flash-lite")
            return [use("reply", text="Only $99!", claims=[])]
        assert len(request.messages) == 1, "nothing of the first model is left"
        return [ANSWER]

    market.models.says["conversation"] = conversation
    await market.hears("hanna")
    assert len(market.sent()) == 1 and [model for agent, model, _ in market.models.asked if agent == "conversation"] == ["gemini-3.5-flash-lite", "openai/gpt-oss-120b"]
    assert await market.crew.loop.threads() == []


async def test_the_owners_own_people_get_their_answer_from_the_lead(make):
    market = await make(Models(lead=[use("ask", person="rahel", text="One so far, {{person.name}}.")]))
    await market.hears("rahel", "How many teams did you write to?")
    assert market.sent(to="rahel") == ["One so far, Rahel Mekonnen."] and market.models.count("conversation") == 0


async def test_an_event_without_a_receiver_makes_no_job(make):
    market = await make()
    answer = await market.event("call.updated", {"person": "hanna", "state": "moved"})
    assert answer["status"] == "handled" and market.jobs() == [] and market.models.asked == []
    assert any(line["step"] == "no route" for line in market.trace())


async def test_nothing_due_asks_no_model(make):
    market = await make()
    await market.event("tick", {})
    assert market.models.asked == [] and [line["reason"] for line in market.trace() if line["step"] == "heartbeat"][-1] == "nothing is due"


async def test_the_second_check_reads_what_the_person_will_read(make):
    """It objected to approved prices as long as it saw only the names of the placeholders."""
    text = "Hello {{person.name}}, one change costs {{price.per_change x 3}}. {{limit_stacks}}"
    market = await make(Models(conversation=[[use("reply", text=text, claims=["separate-examiner"])]]))
    await market.hears("hanna")
    seen = market.models.seen("reviewer").split("## The text to check")[1]
    assert "Hello Hanna Lindqvist, one change costs [approved: $900]. [approved: We have evidence for Python" in seen
    assert "separate-examiner: An examiner that is separate" in seen, "a named claim stands there with its words"


async def test_an_objection_to_nothing_but_approved_words_does_not_count(make):
    said = '{"problems": [{"quote": "[approved: $300]", "kind": "price", "why": "-"}, {"quote": "for you only [approved: $300]", "kind": "discount", "why": "Leave out who it is for."}]}'
    market = await make(Models(conversation=[[use("reply", text="It is {{price.per_change}}, for you only {{price.per_change}}.", claims=[])], [ANSWER]], reviewer=[said, '{"problems": []}']))
    await market.hears("hanna")
    [told] = market.models.told("conversation")
    assert told.count("objects to") == 1 and '"for you only {{price.per_change}}"' in told, "the writer reads its own placeholder again"


async def test_a_call_needs_a_time_that_they_named(make):
    """A real model booked the first free time when somebody only asked when it suits us."""
    calls = [[use("call", slot="2026-12-29T14:00Z", quote="When does it suit you?")], [use("call", slot="2026-12-29T14:00Z", quote="Tuesday at two")], [ANSWER]]
    market = await make(Models(conversation=calls))
    await market.hears("hanna", "Yes, a call is fine. When does it suit you?")
    first, second = market.models.told("conversation")
    assert "names no day or time" in first and "does not stand in their mail" in second and market.sent("calendar") == [] and len(market.sent()) == 1


async def test_the_name_of_a_standard_sentence_among_the_claims_is_left_out(make):
    market = await make(Models(conversation=[[use("reply", text="{{limit_stacks}}", claims=["limit_stacks", "stacks"])]]))
    await market.hears("marcus", "Do you work on PHP?")
    assert len(market.sent()) == 1 and market.models.count("conversation") == 1
