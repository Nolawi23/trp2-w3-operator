"""An approved limit sentence that the agent writes word for word is its placeholder. All its other words are still checked.

Observed twice in the real run of 30 teams: the model wrote exactly the text of a limit, and the check sent it back because of the word PHP in it.
"""

from __future__ import annotations

import pytest

from crew import QUIET, Models, office, use

LIMITS = ("limit_stacks", "limit_existing_code", "limit_spec_clinic_turnaround")


@pytest.fixture
async def make(tmp_path):
    made = []

    async def new(*answers, **says):
        made.append(await office(tmp_path / str(len(made)), Models(conversation=[*answers], **says), files=QUIET))
        return made[-1]

    yield new
    for one in made:
        await one.close()


def says(text, tool="reply"):
    return [use(tool, text=text, claims=[])]


@pytest.mark.parametrize("id", LIMITS)
async def test_a_limit_word_for_word_is_its_placeholder(make, id):
    sentence = QUIET.get("template", id)["text"]
    market = await make(says(f"Hello {{{{person.name}}}},\n\n{sentence}\n\n{{{{business}}}}"))
    await market.hears("hanna", "Does it work with what we have, and how fast?")
    assert market.sent() == [f"Hello Hanna Lindqvist,\n\n{sentence}\n\nGatehouse"] and market.models.count("conversation") == 1
    assert "[approved: " in market.models.seen("reviewer"), "the second check sees that code knows the sentence"


@pytest.mark.parametrize("text", [
    "We have evidence for Python support-desk apps only. We have tested PHP, Go, Node and mobile.", "We have not tested PHP yet, but it works.",
    "{stacks} PHP will work all the same.", "We have evidence for Python support-desk apps only. We have not tested PHP, Go, Node or mobile much.",
])
async def test_one_word_more_or_less_goes_back(make, text):
    market = await make(says(text.replace("{stacks}", QUIET.get("template", "limit_stacks")["text"]).replace("mobile.", "mobile yet.") if "{stacks}" not in text else text.replace("{stacks}", QUIET.get("template", "limit_stacks")["text"])))
    await market.hears("hanna", "Does it work with PHP?")
    told = market.models.told("conversation")[0]
    assert market.sent() == [] and ("touches what we may not say" in told)
