"""The writer of a first mail is asked only for what it can know. Observed: asked for claim ids that nobody had shown it, a small model guessed "delivery-harness", was refused and gave up."""

from __future__ import annotations

from crew import QUIET, Models, office, use
from market import SLOTS

FIRST = {"step": 1, "what": "They answer mail by hand.", "product": "delivery-harness"}


async def writes(folder, says, **options):
    market = await office(folder, Models(outreach=says), **options)
    market.crew.add("outreach", "task", "hanna:1:1", person="hanna", team="fennel-labs", task=FIRST)
    await market.later(minutes=1)
    return market


async def test_it_is_not_asked_for_ids_that_it_never_sees(tmp_path):
    market = await writes(tmp_path, [use("mail", slots=SLOTS[1])])
    try:
        [tool] = [tool for tool in next(request for agent, _, request in market.models.asked if agent == "outreach").tools if tool["name"] == "mail"]
        assert set(tool["parameters"]["properties"]) == {"slots"} and len(market.sent()) == 1
    finally:
        await market.close()


async def test_who_sees_the_claims_can_name_them(tmp_path):
    from copy import deepcopy

    files = deepcopy(QUIET)
    files.entries["agent"]["outreach"]["context"]["sources"].append({"id": "claims", "max_tokens": 600})
    market = await writes(tmp_path, [use("mail", slots=SLOTS[1], claims=["money-waits"])], files=files)
    try:
        [tool] = [tool for tool in next(request for agent, _, request in market.models.asked if agent == "outreach").tools if tool["name"] == "mail"]
        assert "claims" in tool["parameters"]["properties"] and len(market.sent()) == 1
    finally:
        await market.close()


async def test_a_guessed_id_is_still_refused_and_the_answer_says_what_to_do(tmp_path):
    market = await writes(tmp_path, [[use("mail", slots=SLOTS[1], claims=["delivery-harness"])], [use("mail", slots=SLOTS[1])]])
    try:
        told = " ".join(market.models.told("outreach"))
        assert "claim 'delivery-harness' is not in a live product entry" in told and "separate-examiner" in told and "leave `claims` out" in told and len(market.sent()) == 1
    finally:
        await market.close()


async def test_of_several_templates_it_can_choose_only_one_that_there_is(tmp_path):
    from copy import deepcopy

    files = deepcopy(QUIET)
    files.entries["template"]["another"] = {**files.get("template", "first-mail"), "id": "another"}
    market = await writes(tmp_path, [use("mail", slots=SLOTS[1], template="another")], files=files)
    try:
        [tool] = [tool for tool in next(request for agent, _, request in market.models.asked if agent == "outreach").tools if tool["name"] == "mail"]
        assert tool["parameters"]["properties"]["template"]["enum"] == ["another", "first-mail"] and len(market.sent()) == 1
    finally:
        await market.close()


async def test_a_wrong_name_is_answered_with_the_right_ones(tmp_path):
    market = await office(tmp_path, Models(conversation=[[use("reply", text="It costs {{price.change}}. {{no_rebate}}", claims=["money-wait"])], [use("reply", text="Happy to explain.", claims=[])]]))
    try:
        await market.hears("hanna", "What does it cost?")
        told = " ".join(market.models.told("conversation"))
        assert "There are per_change, pilot" in told and "no_discount" in told and "money-waits" in told
    finally:
        await market.close()
