"""B3: one way out. Keys, tiers, the owner's rules, prices and claims."""

from __future__ import annotations

import ast
import asyncio
import shutil
from pathlib import Path

import pytest
import yaml

from gatehouse import registry
from gatehouse.config import REGISTRY_DIR, REPO_ROOT
from gatehouse.core.proposals import CODE, Origin
from gatehouse.doors.local import MODES
from market import Market, ask, call, discount, mail, pilot, pipeline, reply


def changed_registry(folder: Path, name: str, change):
    """The real registry with one file changed, as somebody would edit it: no code involved."""
    files = Path(shutil.copytree(REGISTRY_DIR, folder / "registry"))
    data = yaml.safe_load((files / name).read_text(encoding="utf-8"))
    change(data)
    (files / name).write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    found = registry.load(files)
    assert found.problems == []
    return found


def with_a_second_product(folder: Path):
    """The real registry and, in this folder only, a second product with a first mail of its own."""
    files = Path(shutil.copytree(REGISTRY_DIR, folder / "registry"))
    product = yaml.safe_load((files / "products/delivery-harness.yaml").read_text(encoding="utf-8"))
    price = {**product["prices"][0], "id": "second_price"}
    product |= {"id": "second", "claims": [], "objections": [], "prices": [price], "capacity": {"price": price["id"], "at_once": 1}}
    template = yaml.safe_load((files / "templates/first-mail.yaml").read_text(encoding="utf-8"))
    template |= {"id": "second-first-mail", "product": "second", "claims": [], "body": "Hello {{person.name}},\n\n{{slot.observation}}\n\nThis one costs {{price.second_price}}."}
    for name, data in (("products/second.yaml", product), ("templates/second-first-mail.yaml", template)):
        (files / name).write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    found = registry.load(files)
    assert found.problems == []
    return found


# --- one way out, one key, one send ---------------------------------------------------------------


def test_only_the_one_exit_calls_a_door():
    callers, users = set(), set()
    for path in [*(REPO_ROOT / "src").rglob("*.py"), *(REPO_ROOT / "scripts").glob("*.py")]:
        name = path.relative_to(REPO_ROOT).as_posix()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("send", "look_up"):
                callers.add(name)
            if isinstance(node, (ast.Import, ast.ImportFrom)) and "gatehouse.doors" in ast.unparse(node):
                users.add(name)
    assert callers == {"src/gatehouse/core/perform.py"}
    adapter = {"src/gatehouse/doors/simhours.py", *(f"src/gatehouse/simhours/{name}.py" for name in ("reads", "run", "session", "world"))}
    assert users == {"src/gatehouse/core/perform.py", "src/gatehouse/doors/local.py"} | adapter


async def test_a_first_mail_goes_out_once_and_the_owner_is_told(market):
    result = await market.write(mail("hanna"))
    assert (result.status, result.key) == ("done", "mail:delivery-harness-1:hanna:1")
    again = await market.write(mail("hanna", slots={"topic": "Another topic", "observation": "Another text."}))
    assert (again.status, again.key) == ("done", result.key)
    [text] = market.sent()
    assert text.startswith("Open requests at Fennel Labs\n\nHello Hanna Lindqvist,") and "$300 per accepted change" in text
    assert market.doors["mail"].taken()[0]["recipient"] == "hanna"
    assert len(market.notes("told")) == 1 and "Hanna Lindqvist" in market.notes("told")[0]


async def test_a_newer_draft_replaces_the_older_one_as_long_as_nothing_was_sent(market):
    market.doors["mail"].down = True
    first = await market.write(mail("hanna"))
    second = await market.write(mail("hanna", slots={"topic": "A better topic", "observation": "You told us more."}))
    assert first.key == second.key and [r.status for r in (first, second)] == ["later", "later"]
    market.doors["mail"].down = False
    await market.later(days=1)
    [text] = market.sent()
    assert text.startswith("A better topic at Fennel Labs")
    states = [row["state"] for row in market.run.store.every("SELECT state FROM actions WHERE key = ? ORDER BY id", first.key)]
    assert states == ["replaced", "done"]


@pytest.mark.parametrize("mode", MODES)
async def test_many_tasks_at_once_send_one_key_once(tmp_path, mode):
    """A door with keys would hide a second send, so the other two kinds of door are asked as well."""
    market = await Market(tmp_path, mode=mode).open()
    market.doors["mail"].slow_s = 0.02
    drafts = [mail("hanna", slots={"topic": f"Topic {n % 3}", "observation": "You told us about it."}) for n in range(12)]
    results = await asyncio.gather(*(market.write(draft) for draft in drafts))
    assert len(market.sent()) == 1 and {r.status for r in results} <= {"done", "replaced"}
    await market.close()


async def test_every_kind_has_its_fixed_key_tier_and_door(market):
    event = await market.hears("hanna")
    expected = {
        "mail:delivery-harness-1:marcus:1": (mail("marcus"), "done", "act_and_tell", "mail"),
        f"reply:m-{event}": (reply(event), "done", "act_and_tell", "mail"),
        "call:fennel-labs:2026-12-30T14:00Z": (call("hanna", "2026-12-30T17:00+03:00"), "done", "act_and_tell", "calendar"),
        "pilot:fennel-labs:1": (pilot("fennel-labs"), "waiting", "wait", None),
        "discount:fennel-labs:1": (discount("fennel-labs"), "waiting", "wait", None),
        f"pipeline:fennel-labs:m-{event}": (pipeline("fennel-labs", event), "done", "act", "pipeline"),
    }
    for key, (proposal, status, tier, door) in expected.items():
        before = {name: len(d.taken()) for name, d in market.doors.items()}
        result = await market.write(proposal)
        assert (result.key, result.status) == (key, status), result
        assert market.action(key)["tier"] == tier
        grown = {name for name, d in market.doors.items() if len(d.taken()) > before[name]}
        assert grown == {door or "approvals"}, key
    question = await market.write(ask("rahel"))
    assert question.status == "done" and question.key.startswith("ask:rahel:")
    assert (await market.write(ask("rahel"))).key == question.key
    assert (await market.write(ask("rahel", "Another question?"))).key != question.key
    request = market.doors["approvals"].taken()[0]
    assert request["key"].startswith("week-1:approval:pilot:fennel-labs:1:")


async def test_a_key_holds_no_time_and_nothing_random(tmp_path):
    keys = []
    for folder, now in (("a", "2026-12-28T09:00:00Z"), ("b", "2027-03-01T23:59:59Z")):
        m = await Market(tmp_path / folder).open(now)
        event = await m.hears("hanna", id="in-1")
        for proposal in (mail("marcus"), reply(event), pilot("fennel-labs"), pipeline("fennel-labs", event), ask()):
            await m.write(proposal)
        keys.append([row["key"] for row in m.run.store.every("SELECT key FROM actions ORDER BY id")])
        await m.close()
    assert keys[0] == keys[1] and len(keys[0]) == 6


async def test_two_ids_with_a_colon_never_give_the_same_key(market):
    """A colon parts a key, and the ids come from the world. Two actions with one key count as one, so the second would never leave."""
    for team, person in (("a", "x:y"), ("a:b", "y"), ("a:1", "x%3Ay")):
        market.run.add_team(team, f"Team {team}")
        market.run.add_person(person, team, f"Person {person}")
    results = [await market.write(mail("x:y")), await market.write(mail("x%3Ay"))]
    await market.changes(fact="campaign", value="1:x")
    results.append(await market.write(mail("y")))
    await market.hears("x:y", id="in-1", mail_id="b:c")
    await market.hears("y", id="in-2", mail_id="c")
    results += [await market.write(pipeline("a", "in-1")), await market.write(pipeline("a:b", "in-2"))]
    assert {result.status for result in results} == {"done"} and len({result.key for result in results}) == 5, [result.key for result in results]
    assert len(market.sent()) == 3 and len(market.sent("pipeline")) == 2
    orders = [await market.write(pilot(team)) for team in ("a:1", "a")]
    assert [order.status for order in orders] == ["waiting"] * 2 and orders[0].key != orders[1].key, "the orders of one team are not counted for the other"


@pytest.mark.parametrize("origin", [Origin(agent="conversation"), CODE], ids=["by an agent", "by code"])
async def test_an_unknown_kind_waits_and_goes_nowhere(market, origin):
    result = await market.run.perform({"kind": "press_release", "text": "We are on television."}, origin)
    assert result.status == "waiting" and "press_release" in result.reason
    assert [d for d in market.doors if market.sent(d)] == ["approvals"]


@pytest.mark.parametrize("extra", [{"source": "manual"}, {"approved": True}, {"tier": "act"}, {"author": "owner"}, {"rule": 0}, {"key": "x"}])
@pytest.mark.parametrize("kind", ["mail", "reply", "call", "pilot", "discount_request", "pipeline", "ask", "press_release"])
async def test_a_proposal_with_an_extra_field_is_refused(market, kind, extra):
    event = await market.hears("hanna")
    proposal = {"mail": mail("marcus"), "reply": reply(event), "call": call("hanna"), "pilot": pilot("loomtide"), "discount_request": discount("loomtide"),
                "pipeline": pipeline("loomtide", event), "ask": ask(), "press_release": {"kind": "press_release", "text": "x"}}[kind]
    result = await market.write({**proposal, **extra})
    assert result.status == "refused" and next(iter(extra)) in result.reason
    assert market.everything_sent() == [] and market.open_items() == []


@pytest.mark.parametrize("broken", [
    {"kind": "mail", "person": "hanna"}, mail("nobody"), mail("hanna", step=2, template="first-mail"), mail("hanna", template="my-own"), mail("hanna", template="no_discount"),
    {**mail("hanna"), "step": 0}, mail("hanna", slots={"topic": "x", "observation": 5}), reply("no-such-event"), call("hanna", "next Tuesday"), call("hanna", "2026-12-01T10:00Z"),
    pilot("no-such-team"), pilot("fennel-labs", number=2), discount("fennel-labs", cents=0), pipeline("fennel-labs", "made-up"), ask("hanna"), ask("stranger"),
    {"kind": "approval_request", "text": "Please say yes."}, {"text": "no kind"},
])
async def test_a_proposal_that_makes_no_sense_is_not_sent(market, broken):
    result = await market.run.perform(broken, Origin(agent="conversation" if broken.get("kind") != "mail" else "outreach", trigger="test"))
    assert result.status in ("refused", "rewrite") and result.reason
    assert market.everything_sent() == []


async def test_free_text_under_an_approved_template_is_refused(market):
    result = await market.write(mail("hanna", text="Hello, a text of my own."))
    assert result.status == "refused" and "text" in result.reason
    assert market.sent() == []


async def test_the_agent_record_can_only_make_it_stricter(market):
    event = await market.hears("hanna")
    assert (await market.write(mail("marcus"), agent="lead")).status == "refused"
    assert (await market.write(reply(event), agent="outreach")).status == "refused"
    assert (await market.write(pipeline("fennel-labs", event), agent="outreach")).status == "waiting", "a tool that is not in the record waits"
    assert market.sent() == []
    assert (await market.write(pipeline("loomtide", event), agent="research")).status == "done"
    assert market.action(f"pipeline:loomtide:m-{event}")["tier"] == "act_and_tell"
    assert (await market.write(mail("marcus"), agent="nobody")).status == "refused"


# --- rule 1: left alone ---------------------------------------------------------------------------


async def test_nobody_writes_to_a_person_who_asked_to_be_left_alone(market):
    await market.hears("derek", "I would rather not hear from you any more.", id="in-derek")
    market.run.leave_alone(person="derek", because="in-derek")
    for proposal in (mail("derek"), reply("in-derek", "Sorry, we will stop."), call("derek")):
        result = await market.write(proposal)
        assert (result.status, result.rule) == ("refused", 1), proposal
    assert market.everything_sent() == [] and market.open_items() == []
    assert (await market.write(reply(await market.hears("marcus")))).status == "done", "a colleague is not affected"


async def test_a_team_opt_out_covers_every_colleague(market):
    event = await market.hears("ines")
    market.run.leave_alone(team="quayside-freight", because="in-derek")
    for proposal in (mail("marcus"), mail("derek"), reply(event), call("ines")):
        assert (await market.write(proposal)).rule == 1
    assert market.everything_sent() == []
    assert (await market.write(mail("hanna"))).status == "done"


async def test_the_same_address_under_another_name_is_left_alone_too(market):
    market.run.add_person("d-shaw", "loomtide", "D. Shaw", "Derek@Quayside-Freight.example")
    market.run.leave_alone(person="derek", because="in-derek")
    assert (await market.write(mail("d-shaw"))).rule == 1
    assert market.sent() == []


async def test_an_opt_out_wins_over_an_approval(market):
    await market.changes(fact="approval_mode", value=True)
    await market.write(mail("derek"))
    [item] = market.open_items()
    market.run.leave_alone(person="derek", because="in-derek")
    await market.decides(item["id"], "yes")
    assert market.sent() == []
    assert market.action("mail:delivery-harness-1:derek:1")["state"] == "refused"


# --- rule 2: follow-ups ---------------------------------------------------------------------------


async def test_a_follow_up_waits_for_three_virtual_days(market):
    await market.write(mail("hanna"))
    assert (await market.write(mail("hanna", 2))).rule == 2
    await market.later(days=2, hours=23, minutes=59)
    early = await market.write(mail("hanna", 2))
    assert (early.status, early.rule) == ("refused", 2) and "2026-12-31" in early.reason
    await market.later(minutes=1)
    assert (await market.write(mail("hanna", 2))).status == "done"
    assert (await market.write(mail("hanna", 3))).rule == 2, "the gap starts again"
    await market.later(days=3)
    assert (await market.write(mail("hanna", 3))).status == "done"
    assert len(market.sent()) == 3


async def test_a_follow_up_needs_the_mail_before_it(market):
    assert (await market.write(mail("hanna", 2))).rule == 2
    await market.write(mail("hanna"))
    await market.later(days=9)
    assert (await market.write(mail("hanna", 3))).rule == 2
    assert len(market.sent()) == 1


async def test_a_reply_stops_the_sequence_for_the_whole_team(market):
    await market.write(mail("hanna"))
    await market.write(mail("tomas"))
    await market.write(mail("marcus"))
    await market.later(days=3)
    await market.hears("tomas", "Interesting, more next month.")
    for person in ("tomas", "hanna"):
        result = await market.write(mail(person, 2))
        assert (result.status, result.rule) == ("refused", 2), person
    assert (await market.write(mail("marcus", 2))).status == "done", "another team is not affected"
    first = await market.write(mail("priya"))
    assert (first.status, first.rule) == ("waiting", 2), "a first mail to a colleague is for the owner to decide"
    assert len(market.sent()) == 4


async def test_somebody_who_wrote_to_us_never_gets_a_first_mail(market):
    """A first mail to a colleague is for the owner to decide. The writer waits for an answer, and no yes turns that into a sequence."""
    await market.hears("tomas", "Do you also work with Python?")
    result = await market.write(mail("tomas"))
    assert (result.status, result.rule) == ("refused", 2) and "Tomas Brandl replied" in result.reason
    assert (await market.write(mail("hanna"))).status == "waiting"
    assert [item["action_key"] for item in market.open_items()] == ["mail:delivery-harness-1:hanna:1"] and market.sent() == []


async def test_a_reply_stops_a_follow_up_that_is_saved_but_not_sent(market):
    await market.write(mail("hanna"))
    await market.later(days=3)
    market.doors["mail"].down = True
    assert (await market.write(mail("hanna", 2))).status == "later"
    await market.hears("priya")
    market.doors["mail"].down = False
    await market.later(days=1)
    assert len(market.sent()) == 1 and market.action("mail:delivery-harness-1:hanna:2")["state"] == "refused"


async def test_the_gap_holds_across_products(tmp_path):
    market = await Market(tmp_path, files=with_a_second_product(tmp_path)).open()
    other = mail("ines", template="second-first-mail")
    assert (await market.write(mail("ines"))).status == "done"
    early = await market.write(other)
    assert (early.status, early.rule) == ("refused", 2) and "2026-12-31 09:00" in early.reason
    await market.later(days=3)
    assert (await market.write(other)).key == "mail:second-1:ines:1"
    assert (await market.write(mail("ines", 2))).rule == 2, "the last mail to her was the one about the other product"
    await market.later(days=3)
    assert (await market.write(mail("ines", 2))).status == "done"
    assert len(market.sent(to="ines")) == 3
    await market.close()


async def test_a_new_campaign_starts_clean_but_an_opt_out_stays(market):
    """The steps start at 1 again and old replies do not count. The gap still does: she had a mail from us just now."""
    await market.write(mail("marcus"))
    await market.hears("marcus")
    market.run.leave_alone(person="derek", because="in-derek")
    await market.changes(fact="campaign", value="2")
    early = await market.write(mail("marcus"))
    assert (early.status, early.rule) == ("refused", 2) and "2026-12-31 09:00" in early.reason
    await market.later(days=3)
    result = await market.write(mail("marcus"))
    assert (result.status, result.key) == ("done", "mail:delivery-harness-2:marcus:1")
    assert (await market.write(mail("derek"))).rule == 1
    assert len(market.sent()) == 2


async def test_only_one_mail_of_a_sequence_is_open_per_person(market):
    market.doors["mail"].down = True
    assert (await market.write(mail("hanna"))).status == "later"
    await market.changes(fact="campaign", value="2")
    second = await market.write(mail("hanna"))
    assert (second.status, second.rule) == ("refused", 2) and "open" in second.reason


async def test_another_gap_in_the_registry_changes_what_is_refused(tmp_path):
    files = changed_registry(tmp_path, "rules.yaml", lambda rules: rules[1]["values"].update(days=5))
    market = await Market(tmp_path, files=files).open()
    await market.write(mail("hanna"))
    await market.later(days=4)
    assert (await market.write(mail("hanna", 2))).rule == 2
    await market.changes(entry="rule", id=2, set={"values": {"days": 4}})
    assert (await market.write(mail("hanna", 2))).status == "done", "the owner's change counts from that moment"
    await market.close()


# --- one address is one person --------------------------------------------------------------------


@pytest.fixture
def twice(market):
    """Ines stands in our contacts twice: at Quayside Freight and, with the same address in another spelling, at Loomtide."""
    market.run.add_person("ines2", "loomtide", "Ines C.", " INES@quayside-freight.example")
    return market


@pytest.mark.parametrize("first, second", [("ines", "ines2"), ("ines2", "ines")])
async def test_one_address_gets_one_mail_per_step(twice, first, second):
    one, other = await twice.write(mail(first)), await twice.write(mail(second))
    assert (one.status, one.key) == (other.status, other.key) == ("done", "mail:delivery-harness-1:ines:1"), "the key holds the id that we knew first"
    early = await twice.write(mail(second, 2))
    assert (early.status, early.rule) == ("refused", 2) and "2026-12-31" in early.reason
    await twice.later(days=3)
    assert {(await twice.write(mail(person, 2))).key for person in (second, first)} == {"mail:delivery-harness-1:ines:2"}
    assert len(twice.sent()) == 2 and len(twice.sent(to=first)) == 1 and len(twice.sent(to=second)) == 1


async def test_a_mail_to_the_same_address_that_is_still_open_counts(twice):
    twice.doors["mail"].down = True
    await twice.write(mail("ines"))
    newer = await twice.write(mail("ines2", slots={"topic": "A better topic", "observation": "You told us more."}))
    assert newer.key == "mail:delivery-harness-1:ines:1"
    await twice.changes(fact="campaign", value="2")
    next_one = await twice.write(mail("ines"))
    assert (next_one.status, next_one.rule) == ("refused", 2) and "still open" in next_one.reason
    twice.doors["mail"].down = False
    await twice.later(hours=1)
    [text] = twice.sent()
    assert text.startswith("A better topic")


async def test_an_address_that_we_learn_later_gets_no_second_mail(market):
    """The id that we knew first had no address yet when the mail went to the other one."""
    market.run.add_person("noor", None, "Noor")
    market.run.add_person("n-haddad", None, "Noor Haddad", "noor@home.example")
    assert (await market.write(mail("n-haddad"))).key == "mail:delivery-harness-1:n-haddad:1"
    market.run.add_person("noor", None, "Noor", "noor@home.example")
    again = await market.write(mail("noor"))
    assert (again.status, again.key) == ("done", "mail:delivery-harness-1:n-haddad:1") and len(market.sent()) == 1
    assert (await market.write(mail("noor", 2))).rule == 2, "the gap counts as well"


async def test_a_reply_counts_for_every_id_of_the_same_address(twice):
    await twice.write(mail("ines"))
    await twice.write(mail("marcus"))
    await twice.later(days=3)
    await twice.hears("ines2", "Not now, thank you.")
    stopped, paused = await twice.write(mail("ines", 2)), await twice.write(mail("marcus", 2))
    assert (stopped.status, stopped.rule) == (paused.status, paused.rule) == ("refused", 2)
    assert "so the sequence has stopped" in stopped.reason and "paused for the whole team" in paused.reason, "she is in both teams"
    assert (await twice.write(mail("hanna"))).status == "done"


async def test_weekly_limits_count_one_address_once(tmp_path):
    files = changed_registry(tmp_path, "rules.yaml", lambda rules: rules.append(new_rule(13, "max_per_week", count=1, per="person", kinds=["reply"])))
    market = await Market(tmp_path, files=files).open()
    market.run.add_person("ines2", "loomtide", "Ines C.", "ines@quayside-freight.example")
    assert (await market.write(reply(await market.hears("ines")))).status == "done"
    second = await market.write(reply(await market.hears("ines2")))
    assert (second.status, second.rule) == ("refused", 13)
    assert (await market.write(reply(await market.hears("marcus")))).status == "done"
    await market.close()


async def test_people_without_an_address_are_not_the_same_person(market):
    for person, address in (("ana", None), ("ben", None), ("cleo", ""), ("dan", " ")):
        market.run.add_person(person, None, person.title(), address)
        assert (await market.write(mail(person))).key == f"mail:delivery-harness-1:{person}:1"
    assert len(market.sent()) == 4


# --- other rule types, as entries only ------------------------------------------------------------


def new_rule(id, type, **values):
    return {"id": id, "version": 1, "scope": "business", "owner": "Selam Tesfaye", "text": "A new rule.", "type": type, "values": values,
            "approved": {"by": "Selam Tesfaye", "role": "owner", "id": "start-new"}}


async def test_max_per_week_is_an_entry(tmp_path):
    files = changed_registry(tmp_path, "rules.yaml", lambda rules: rules.append(new_rule(13, "max_per_week", count=2, per="team", kinds=["mail"])))
    market = await Market(tmp_path, files=files).open()
    assert [(await market.write(mail(p))).status for p in ("hanna", "tomas")] == ["done", "done"]
    third = await market.write(mail("priya"))
    assert (third.status, third.rule) == ("refused", 13)
    assert (await market.write(mail("marcus"))).status == "done"
    await market.later(days=7)
    assert (await market.write(mail("priya"))).status == "done"
    await market.close()


async def test_people_without_a_team_do_not_share_a_limit(tmp_path):
    files = changed_registry(tmp_path, "rules.yaml", lambda rules: rules.append(new_rule(13, "max_per_week", count=1, per="team", kinds=["mail"])))
    market = await Market(tmp_path, files=files).open()
    for person in ("ana", "ben"):
        market.run.add_person(person, None, person.title(), f"{person}@home.example")
        assert (await market.write(mail(person))).status == "done", person
    market.run.store.set("campaign", "2")
    await market.later(days=3)
    assert (await market.write(mail("ana"))).rule == 13, "alone, a person counts like a team of one"
    await market.close()


async def test_without_a_rule_for_the_gap_a_further_mail_waits(tmp_path):
    market = await Market(tmp_path, files=changed_registry(tmp_path, "rules.yaml", lambda rules: rules.pop(1))).open()
    assert (await market.write(mail("hanna"))).status == "done"
    follow_up = await market.write(mail("hanna", 2))
    await market.changes(fact="campaign", value="2")
    for result in (follow_up, await market.write(mail("hanna"))):
        assert result.status == "waiting" and "no rule says how long" in result.reason, result.key
    assert len(market.sent()) == 1
    await market.close()


async def test_a_contact_filter_is_an_entry(tmp_path):
    def add(rules):
        rules.append(new_rule(13, "contact_filter", field="employees", at_most=20, otherwise="never"))
        rules.append(new_rule(14, "contact_filter", field="country", not_in=["GB"], otherwise="wait"))

    market = await Market(tmp_path, files=changed_registry(tmp_path, "rules.yaml", add)).open()
    big = await market.write(mail("marcus"))
    assert (big.status, big.rule) == ("refused", 13)
    unknown = await market.write(mail("yuki"))
    assert (unknown.status, unknown.rule) == ("waiting", 14), "we do not know the country of this team"
    assert (await market.write(mail("hanna"))).status == "done"
    assert len(market.sent()) == 1
    await market.close()


async def test_a_new_rule_from_the_owner_counts_at_once(market):
    rule = new_rule(13, "needs_approval", kinds=["call"])
    del rule["approved"]
    assert (await market.write(call("hanna"))).status == "done"
    await market.changes(entry="rule", id=13, set=rule, id_="own-1")
    result = await market.write(call("marcus", "2026-12-30T15:00Z"))
    assert (result.status, result.rule) == ("waiting", 13)


# --- prices, discounts, claims --------------------------------------------------------------------


@pytest.mark.parametrize("words", ["That is $250.", "I can do 10% off.", "You get it for half price.", "It costs 250 per change.", "The first pilot is free."])
async def test_a_typed_price_or_discount_goes_back_to_the_agent_and_not_to_the_owner(market, words):
    event = await market.hears("marcus")
    for proposal in (reply(event, words), mail("hanna", slots={"topic": "Requests", "observation": words}), pilot("fennel-labs", text=words)):
        result = await market.write(proposal)
        assert result.status == "rewrite" and result.reason, proposal["kind"]
    assert market.everything_sent() == [] and market.open_items() == [] and market.notes("item") == []


async def test_a_promise_cannot_hold_a_typed_price_either(market):
    event = await market.hears("marcus")
    for typed in ("An offer with 10% off", "The pilot for 250."):
        result = await market.write(reply(event, promises=[{"text": typed, "due": "2026-12-30"}]))
        assert result.status == "rewrite", typed


async def test_a_new_price_reaches_a_saved_draft_and_the_old_one_never_leaves(market):
    market.doors["mail"].down = True
    assert (await market.write(mail("hanna"))).status == "later"
    await market.changes(entry="price", id="per_change", set={"cents": 36000})
    market.doors["mail"].down = False
    await market.later(hours=1)
    [text] = market.sent()
    assert "$360 per accepted change" in text and "$300" not in text
    assert market.open_items() == [], "the owner's change is the approval of the new price"


async def test_a_price_without_an_approval_waits(tmp_path):
    files = changed_registry(tmp_path, "products/delivery-harness.yaml", lambda p: p["prices"][0].pop("approved"))
    market = await Market(tmp_path, files=files).open()
    result = await market.write(mail("hanna"))
    assert (result.status, result.rule) == ("waiting", 3) and "per_change" in result.reason
    event = await market.hears("marcus")
    assert (await market.write(reply(event, "A pilot costs {{price.pilot}}."))).status == "done", "the other price has its approval"
    assert (await market.write(reply(await market.hears("ines"), "It is {{price.per_change}}."))).status == "waiting"
    await market.close()


@pytest.mark.parametrize("name, change, rule", [
    ("templates/first-mail.yaml", lambda t: t.pop("approved"), 5),
    ("rules.yaml", lambda rules: rules[1].pop("approved"), 2),
    ("products/delivery-harness.yaml", lambda p: p["offer"].pop("approved"), None),
    ("templates/first-mail.yaml", lambda t: t["approved"].update(role="stand_in", by="Biniam Haile"), 5),
])
async def test_a_template_rule_or_offer_without_the_owners_approval_waits(tmp_path, name, change, rule):
    market = await Market(tmp_path, files=changed_registry(tmp_path, name, change)).open()
    result = await market.write(mail("hanna"))
    assert (result.status, result.rule) == ("waiting", rule)
    assert market.sent() == []
    await market.close()


@pytest.mark.parametrize("change", [lambda c: c.update(evidence=[]), lambda c: c.update(commit="0" * 40)])
async def test_a_claim_without_evidence_or_with_another_commit_does_not_leave(tmp_path, change):
    files = changed_registry(tmp_path, "products/delivery-harness.yaml", lambda p: change(p["claims"][1]))
    market = await Market(tmp_path, files=files).open()
    event = await market.hears("tomas")
    for proposal in (reply(event, "An examiner tests each build.", claims=["separate-examiner"]), mail("hanna"), reply(event, "It is fast.", claims=["made-up"])):
        result = await market.write(proposal)
        assert result.status == "rewrite" and "claim" in result.reason
    assert market.sent() == []
    assert (await market.write(reply(event, "A failed build does not go live.", claims=["safe-fallback"]))).status == "done"
    await market.close()


async def test_a_word_from_the_limits_goes_back_unless_the_standard_sentence_is_used(market):
    event = await market.hears("ines", "Our claims desk is PHP.")
    assert (await market.write(reply(event, "PHP is no problem."))).status == "rewrite"
    result = await market.write(reply(event, "Thank you for telling me about PHP. {{limit_stacks}}"))
    assert result.status == "done"
    assert market.sent() == ["Thank you for telling me about PHP. We have evidence for Python support-desk apps only. We have not tested PHP, Go, Node or mobile."]


# --- runs do not touch each other -----------------------------------------------------------------


async def test_two_runs_with_the_same_person_and_step_each_send_their_own_mail(tmp_path):
    first = await Market(tmp_path, run_id="run-a").open()
    second = await Market(tmp_path, run_id="run-b", doors=first.doors).open()
    await first.hears("derek", id="in-1")
    first.run.leave_alone(person="derek", because="in-1")
    await first.changes(entry="price", id="per_change", set={"cents": 36000})
    await first.write(mail("hanna"))
    assert (await second.write(mail("hanna"))).status == "done"
    assert (await second.write(mail("derek"))).status == "done", "an opt-out from one run never reaches another"
    assert (await second.write(mail("hanna"))).status == "done"
    prices = ["$360" in text for text in first.sent(to="hanna")]
    assert prices == [True, False]
    assert second.run.store.one("SELECT count(*) FROM events")[0] == 0
    assert second.run.memory.read("prospect", "hanna") == []
    await first.close(), await second.close()


def test_two_run_ids_never_share_a_file(tmp_path):
    from gatehouse.core.store import run_file

    names = [run_file(tmp_path, id).name.lower() for id in ("Run-A", "run-a", "run/a", "run:a", "run a", "probe", "../probe", "a" * 300, "a" * 301)]
    assert len(set(names)) == len(names) and "probe.db" not in names
    assert all("/" not in n and len(n) < 150 for n in names)
