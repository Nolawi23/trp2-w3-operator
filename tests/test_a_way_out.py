"""A message that sends an agent's words back says what it can write instead. The check itself stays as strict as it was.

Observed in the real run of 30 teams: after a refused discount "a request for a lower price" went back twice, the agent found no other words, and the
customer never heard of the decision.
"""

from __future__ import annotations

import re

import pytest

from crew import QUIET, Models, office, use
from gatehouse.core.words import typed_money

WAY_OUT = re.compile(r'write "([^"]+)"')


@pytest.fixture
async def market(tmp_path):
    def answers(request):
        """Writes the wish as it was, and then only what the message names."""
        told = [message["text"] for message in request.messages if message["role"] == "tool"]
        found = WAY_OUT.search(told[-1]) if told else None
        return [use("reply", text=f"Hello {{{{person.name}}}}, I have passed on {found[1] if found else 'your request for a lower price'}. {{{{needs_owner}}}} {{{{business}}}}", claims=[])]

    made = await office(tmp_path / "a", Models(conversation=answers), files=QUIET)
    yield made
    await made.close()


async def test_the_message_names_words_that_pass(market):
    await market.hears("hanna", "Can we get a lower price?")
    told = market.models.told("conversation")[0]
    assert "'lower price' is typed by you" in told and typed_money(WAY_OUT.search(told)[1], outside=True) == []
    assert len(market.sent()) == 1 and "your question about the price" in market.sent()[0]


@pytest.mark.parametrize("text", ["your request for a lower price", "We can offer a discount.", "It costs 250 dollars.", "You get 10% off."])
def test_the_check_is_as_strict_as_before(text):
    assert typed_money(text, outside=True)


async def test_for_an_amount_the_way_out_is_the_placeholder(tmp_path):
    made = await office(tmp_path / "b", Models(conversation=[[use("reply", text="It costs 250 dollars.", claims=[])], [use("reply", text="It costs {{price.per_change}}.", claims=[])]]), files=QUIET)
    await made.hears("hanna", "What does it cost?")
    assert "use a placeholder" in made.models.told("conversation")[0] and "question about the price" not in made.models.told("conversation")[0]
    await made.close()
