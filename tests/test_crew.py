"""G9, steps 2, 6 and 9: who gets what, who comes first, and what code finds on its own."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import pytest

from crew import FAST_JOBS, Models, office, use
from gatehouse import registry
from gatehouse.config import REGISTRY_DIR
from gatehouse.core.proposals import Origin
from gatehouse.reads import LocalReads
from market import SLOTS, discount, mail, pilot, reply

ANSWER = [use("reply", text="Hello {{person.name}}, happy to explain. {{business}}", claims=[])]
OWED = [use("owed", text="Hello {{person.name}}, here is the news. {{business}}", claims=[])]
FOLLOW_UP = [use("mail", slots=SLOTS[2])]


@pytest.fixture
async def make(tmp_path):
    made = []

    async def new(models=None, folder="a", **options):
        made.append(await office(tmp_path / folder, models, **options))
        return made[-1]

    yield new
    for one in made:
        await one.close()


class Slow:
    """A model that says when it is asked and waits until the test lets it go."""

    def __init__(self, said=ANSWER):
        self.said, self.now, self.most, self.begun, self.go = said, 0, 0, [], asyncio.Event()

    def into(self, models):
        inner = models.answer

        async def answer(candidate, request):
            if request.tools:
                self.begun.append(request.job)
                self.now += 1
                self.most = max(self.most, self.now)
                try:
                    await self.go.wait()
                finally:
                    self.now -= 1
            return await inner(candidate, request)

        models.answer = answer
        return self

    async def has_begun(self, n):
        """Wait until so many are asked, and then a little longer, so that one too many would show."""
        async with asyncio.timeout(10):
            while len(self.begun) < n:
                await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)


async def test_four_teams_at_once_and_never_two_jobs_for_one_team(make):
    market = await make(Models(conversation=ANSWER), timing=replace(FAST_JOBS, call_gives_up_s=20))
    market.run.add_team("fourth", "Fourth", {})
    market.run.add_person("ada", "fourth", "Ada Holm", "ada@fourth.example")
    market.run.add_team("fifth", "Fifth", {})
    market.run.add_person("bo", "fifth", "Bo Lind", "bo@fifth.example")
    slow = Slow().into(market.models)
    hearing = [asyncio.create_task(market.hears(person)) for person in ("hanna", "tomas", "marcus", "yuki", "ada", "bo")]
    await slow.has_begun(4)
    teams = {job["id"]: job["team"] for job in market.jobs()}
    working = [teams[job] for job in slow.begun]
    assert len(working) == 4 and len(set(working)) == 4 and "fifth" not in working
    slow.go.set()
    await asyncio.gather(*hearing)
    assert slow.most == 4 and len(market.sent()) == 6 and all(job["state"] == "done" for job in market.jobs())


async def test_one_place_stays_free_for_people(make):
    models = Models(conversation=ANSWER, outreach=FOLLOW_UP)
    market = await make(timing=replace(FAST_JOBS, call_gives_up_s=20))
    for n in range(5):
        market.run.add_team(f"t{n}", f"Team {n}", {})
        market.run.add_person(f"p{n}", f"t{n}", f"Person {n}", f"p{n}@t{n}.example")
        await market.write(mail(f"p{n}"))
    market.models.says = models.says
    slow = Slow().into(market.models)
    due = asyncio.create_task(market.later(days=3, minutes=1))
    await slow.has_begun(3)
    assert len(slow.begun) == 3 and all("follow_up" in job for job in slow.begun)
    asked = asyncio.create_task(market.hears("hanna", "A question."))
    await slow.has_begun(4)
    assert len(slow.begun) == 4 and "mail.received" in slow.begun[-1]
    slow.go.set()
    await asyncio.gather(due, asked)
    assert len(market.sent()) == 5 + 5 + 1


async def test_a_job_gives_control_back_when_its_time_is_up_and_goes_on_later(make):
    market = await make(Models(conversation=ANSWER), timing=replace(FAST_JOBS, slice_s=0.1, call_gives_up_s=20))
    slow = Slow().into(market.models)
    answer = await market.event("mail.received", {"person": "hanna", "text": "Hello?"}, "in-1")
    assert answer["status"] == "accepted" and not market.handled("in-1") and market.jobs()[0]["tries"] == 0 and market.notes("item") == []
    slow.go.set()
    await market.later(minutes=1)
    assert market.handled("in-1") and len(market.sent()) == 1
    assert json.loads(market.run.store.one("SELECT answer FROM events WHERE id = 'in-1'")["answer"]) == answer


async def test_a_new_agent_is_a_new_file_and_nothing_else(make, tmp_path):
    folder = tmp_path / "agents"
    folder.mkdir()
    for file in (REGISTRY_DIR / "agents").glob("*.yaml"):
        (folder / file.name).write_text(file.read_text())
    (folder / "calls.yaml").write_text(
        "id: calls\nversion: 1\nbase: base v2\nrole: Calls\ngoal: Look after calls.\nbudget_cents_per_day: 50\n"
        "context: {sources: [{id: task, max_tokens: 300}], size_budget_tokens: 2000, kept_out: []}\ntriggers: [{event: call.updated}]\nlineage: {from: test, change: test}\n"
    )
    files = registry.load(REGISTRY_DIR, folder)
    assert files.problems == []
    market = await make(Models(calls=[use("hand_to_owner", reason="They moved the call.")]), files=files)
    await market.event("call.updated", {"person": "hanna", "state": "moved"})
    assert market.models.count("calls") == 1 and any("They moved the call." in item for item in market.notes("item"))


# --- what the heartbeat finds ---


async def test_a_follow_up_goes_out_when_its_gap_is_over(make):
    market = await make(Models(outreach=FOLLOW_UP))
    for person in ("hanna", "marcus"):
        await market.write(mail(person))
    await market.hears("marcus", "We will think about it.")
    await market.later(days=2)
    assert market.models.count("outreach") == 0
    await market.later(days=1, minutes=1)
    assert market.models.count("outreach") == 1 and [text for text in market.sent() if "What happens when a build fails" in text and "Hanna" in text]
    assert "A fair question about software" in market.models.seen("outreach") and "why_it_matters" in market.models.seen("outreach")
    await market.later(hours=1)
    assert market.models.count("outreach") == 1, "the next one has to wait again"


async def test_a_promise_that_is_due_brings_one_message_and_is_kept(make):
    market = await make(Models(conversation=OWED))
    event = "in-1"
    market.models.says["conversation"] = [[use("reply", text="I will send it.", claims=[], promises=[{"text": "Send the example order", "due": "2026-12-30"}])], OWED]
    await market.hears("hanna", id=event)
    await market.later(days=1)
    assert len(market.sent()) == 1
    await market.later(days=1)
    await market.later(days=1)
    assert len(market.sent()) == 2 and "here is the news" in market.sent()[1] and "Send the example order" in market.models.seen("conversation")
    assert market.run.store.one("SELECT kept_at FROM commitments")["kept_at"]


async def test_one_message_keeps_every_promise_to_a_person_that_is_due(make):
    """Whoever writes five times hears "we write again on the 30th" five times. On that day they get one message, not five."""
    market = await make(Models(conversation=OWED))
    said = [[use("reply", text=f"Thank you, number {n}.", claims=[], promises=[{"text": text, "due": due}])] for n, (text, due) in enumerate((("Write again", "2026-12-30"), ("Follow up with them about the desk", "2026-12-30"), ("Send the list", "2027-01-04")))]
    market.models.says["conversation"] = [*said, OWED]
    for n in range(3):
        await market.hears("hanna", f"Here is more, part {n}.")
    await market.later(days=2, hours=1)
    await market.later(hours=6)
    assert len(market.sent()) == 4
    seen = market.models.seen("conversation").partition("## Your job")[2].partition("\n## ")[0]
    assert "Write again" in seen and "Follow up with them about the desk" in seen and "Send the list" not in seen
    kept = {row["text"]: row["kept_at"] for row in market.run.store.every("SELECT * FROM commitments")}
    assert kept["Write again"] and kept["Follow up with them about the desk"] and not kept["Send the list"]


async def test_a_decision_that_we_have_to_ask_for_and_one_that_comes_by_itself_are_one(make):
    market = await make(Models(conversation=OWED, pilot=OWED))
    event = await market.hears("hanna")
    market.models.says["conversation"] = [OWED]
    waiting = await market.run.perform(discount("fennel-labs"), Origin(agent="conversation", trigger=event))
    before = len(market.sent())
    market.reads.decisions[waiting.approval] = {"decision": "yes", "by": "selam", "comment": "Only this once."}
    await market.event("tick", {})
    assert market.run.store.one("SELECT state FROM approvals WHERE id = ?", waiting.approval)["state"] == "yes"
    seen = market.models.seen("conversation")
    assert "Only this once." in seen and f"approved.{waiting.approval}" in seen and len(market.sent()) == before + 1
    await market.decides(waiting.approval, "yes")
    await market.event("tick", {})
    assert len(market.sent()) == before + 1, "one decision, one message"


async def test_news_about_an_order_tell_the_customer_once_each(make):
    market = await make(Models(pilot=OWED))
    event = await market.hears("hanna", "Yes, we want it.")
    waiting = await market.write(pilot("fennel-labs"))
    await market.decides(waiting.approval)
    told = len(market.sent())
    assert "ordered" in market.models.seen("pilot") and market.handled(event)
    market.reads.orders["fennel-labs", 1] = {"state": "working", "changes_done": 1, "note": "The first change is accepted."}
    for _ in range(3):
        await market.event("tick", {})
    assert len(market.sent()) == told + 1 and "The first change is accepted." in market.models.seen("pilot")
    await market.event("delivery.updated", {"team": "fennel-labs", "number": 1, "state": "finished", "changes_done": 3, "note": "All done."})
    market.reads.orders["fennel-labs", 1] = {"state": "finished", "changes_done": 3, "note": "All done."}
    await market.event("tick", {})
    assert len(market.sent()) == told + 2


async def test_teams_that_the_world_names_are_added_once_a_day(make):
    directory = {"nordwerk": {"name": "Nordwerk", "fields": {"employees": 20}, "people": [{"id": "liv", "name": "Liv Dahl", "role": "Head of support", "address": "liv@nordwerk.example"}], "notes": "Three people answer mail."}}
    market = await make(reads=None)
    market.crew.files.reads = LocalReads(lambda: market.run.clock.now(), directory=directory)
    await market.event("tick", {})
    team, person = market.run.contacts.get("team", "nordwerk"), market.run.contacts.get("person", "liv")
    assert team["name"] == "Nordwerk" and team["fields"]["employees"] == 20 and person["team"] == "nordwerk" and person["address"] == "liv@nordwerk.example"
    market.run.leave_alone(person="liv", because="test")
    await market.later(days=1)
    assert market.run.contacts.left_alone("liv", None)


async def test_a_world_that_does_not_answer_stops_nobody(make):
    market = await make(Models(conversation=ANSWER))

    async def broken(*args):
        raise RuntimeError("no such tool")

    for name in ("teams", "decision", "order_status"):
        setattr(market.reads, name, broken)
    await market.hears("hanna")
    assert len(market.sent()) == 1


# --- when something goes wrong ---


async def test_an_agent_that_fails_waits_longer_each_time_and_the_owner_has_two_items(make):
    market = await make(Models(conversation=ANSWER))

    async def broken(state, config):
        raise RuntimeError("something is wrong inside")

    market.crew.loop._reviewer.read = broken
    market.crew.loop._second_check = broken
    await market.hears("hanna")
    for _ in range(40):
        await market.later(hours=6)
    [job] = market.jobs()
    assert job["state"] == "open" and job["tries"] > 6 and len(market.notes("item")) == 2


async def test_the_budget_of_the_day_is_used_up_and_the_answer_goes_first_on_the_next(make):
    market = await make(Models(conversation=ANSWER, outreach=FOLLOW_UP))
    for person in ("marcus", "yuki"):
        await market.write(mail(person))
    await market.later(days=3, minutes=-5)
    market.models.asked.clear()
    limit = market.run.live.get("rule", 11)["values"]["cents_per_day"]
    market.run.store.add("model_calls", agent="lead", **{"class": "writer"}, provider="x", model="m", list_cents=limit, day="2026-12-31", at="x", outcome="answered")
    await market.hears("hanna", "What does it cost?")
    await market.later(minutes=10)
    await market.later(hours=1)
    assert market.models.asked == [] and len([item for item in market.notes("item") if "used up" in item]) == 1
    await market.later(hours=14)
    assert [agent for agent, _, request in market.models.asked if request.tools] == ["conversation", "outreach", "outreach"]


async def test_after_a_stop_no_model_is_asked_and_after_the_resume_the_job_goes_on(make):
    market = await make(Models(conversation=ANSWER), timing=replace(FAST_JOBS, call_gives_up_s=20))
    slow = Slow().into(market.models)
    hearing = asyncio.create_task(market.hears("hanna"))
    await slow.has_begun(1)
    await market.run.stop("test")
    slow.go.set()
    await hearing
    assert market.sent() == [] and len(market.models.asked) == 1, "the answer that was on its way is the last one"
    await market.hears("yuki")
    assert len(market.models.asked) == 1
    await market.run.resume("selam")
    assert len(market.sent()) == 2 and market.models.count("conversation") == 2, "nobody is asked again for what was answered"


async def test_a_slot_that_is_taken_by_now_gets_one_new_attempt(make):
    calls = [[use("call", slot=f"2026-12-29T{hour}:00Z", quote="tomorrow at two"), use("reply", text=f"Hello {{{{person.name}}}}, we talk tomorrow at {hour}:00 UTC. {{{{business}}}}", claims=[])] for hour in (14, 15)]
    market = await make(Models(conversation=calls))
    inner = market.run._exit.perform

    async def somebody_was_faster(proposal, origin):
        if proposal["kind"] == "call" and proposal["slot"] == "2026-12-29T14:00Z":
            market.run._exit.perform = inner
            await market.write({"kind": "call", "person": "yuki", "slot": "2026-12-29T14:00Z"})
        return await inner(proposal, origin)

    market.run._exit.perform = somebody_was_faster
    event = await market.hears("hanna", "Yes, tomorrow at two.")
    assert len(market.sent("calendar")) == 2 and "15:00" in market.sent("calendar")[1] and len(market.sent()) == 1 and market.handled(event)
    assert "this time is taken" in market.models.seen("conversation") and market.jobs()[0]["attempt"] == 2


async def test_an_opt_out_that_comes_in_meanwhile_brings_no_new_attempt(make):
    market = await make(Models(conversation=ANSWER))

    def at(point, key):
        if point == "result_saved":
            market.run.leave_alone(person="hanna", because="phone")

    market.crew._at = at
    event = await market.hears("hanna")
    assert market.sent() == [] and market.handled(event) and market.models.count("conversation") == 1


async def test_two_mails_of_one_team_at_the_same_moment(make):
    count = iter(range(1, 10))
    market = await make(Models(conversation=lambda request: [use("reply", text=f"This is answer {next(count)}.", claims=[])]))
    await asyncio.gather(market.hears("hanna", "One."), market.hears("tomas", "Two."), market.hears("hanna", "Three."))
    assert len(market.sent()) == 3 and all(job["state"] == "done" for job in market.jobs())


async def test_the_answer_to_the_owner_does_not_count_as_a_prospect(make):
    market = await make(Models(lead=[use("nothing_to_do", reason="Thanks.")]))
    await market.event("chat.message", {"message_id": "c-1", "person": "selam", "text": "Good work."})
    assert "Good work." in market.models.seen("lead") and market.run.contacts.get("person", "selam") is None
    assert (await market.write(reply(await market.hears("yuki"), "Hello."))).status == "done"
