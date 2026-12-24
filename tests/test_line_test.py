"""scripts/line_test.py: compares networks without using up a health check."""

from __future__ import annotations

import asyncio
import re
from typing import Any

import pytest
import line_test
from line_test import ItemCameBack, Question, report

NUMBERS = {"seconds": 0.5, "every_s": 0.1, "second_after_s": 0.05, "gives_up_s": 0.3}


async def measure(line: Any, **numbers: Any) -> list[Question]:
    async with asyncio.timeout(3):  # a hang is a failure, not an endless test
        return await line_test.measure(line, **numbers)


class FakeLine:
    """Answers the n-th call after the n-th delay. None never answers, an exception is raised."""

    def __init__(self, *script: Any, item: dict[str, Any] | None = None, item_at: int = 0) -> None:
        self.script, self.item, self.item_at = list(script), item, item_at
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call_tool(self, name: str, args: dict[str, Any], **_: Any) -> dict[str, Any]:
        n = len(self.calls)
        self.calls.append((name, args))
        delay = self.script[n] if n < len(self.script) else 0.0
        if isinstance(delay, Exception):
            raise delay
        await (asyncio.Event().wait() if delay is None else asyncio.sleep(delay))
        return {"item": self.item if self.item and n == self.item_at else None}


async def test_it_only_asks_the_inbox_without_waiting() -> None:
    line = FakeLine()
    questions = await measure(line, **NUMBERS)
    assert len(questions) == 5
    assert {(name, args["wait_s"]) for name, args in line.calls} == {("endpoint_inbox_next", 0)}  # never an ack
    assert not any(q.second_sent for q in questions)


async def test_a_second_copy_goes_out_when_the_first_is_slow() -> None:
    # Question 1: the first copy needs 0.2 s, the second one 0.01 s. Question 2: the first copy never answers.
    line = FakeLine(0.2, 0.01, None, 0.01)
    questions = await measure(line, **{**NUMBERS, "seconds": 0.2})
    slow, lost = questions
    assert slow.second_sent and slow.first_s == pytest.approx(0.2, abs=0.04)
    assert slow.second_s == pytest.approx(0.06, abs=0.04)  # counted from the question, not from the second copy
    assert lost.first_s is None and lost.second_s == pytest.approx(0.06, abs=0.04)


async def test_a_slow_answer_does_not_delay_the_next_question() -> None:
    line = FakeLine(None, None)
    assert len(await measure(line, **NUMBERS)) == 5


async def test_an_error_is_a_failure_and_not_the_end() -> None:
    questions = await measure(FakeLine(RuntimeError("HTTP 503"), RuntimeError("HTTP 503")), **NUMBERS)
    assert len(questions) == 5
    assert questions[0].first_s is None and questions[0].second_sent


async def test_an_item_ends_the_test_and_is_not_acknowledged() -> None:
    line = FakeLine(item={"message_id": "m", "kind": "call", "tool": "status"}, item_at=2)
    with pytest.raises(ItemCameBack, match="call status"):
        await measure(line, **NUMBERS)
    assert {name for name, _ in line.calls} == {"endpoint_inbox_next"} and len(line.calls) == 3


def test_the_report_counts_a_failure_as_too_slow() -> None:
    questions = [Question(0.2), Question(0.4), Question(2.0, 1.7, True), Question(4.0, 1.8, True), Question(None, 1.9, True)]
    text = report(questions)
    rows = {line.split("  ")[0].strip(): re.findall(r"[\d.]+(?= s| %|$|\s{2,})", line.split("  ", 1)[1]) for line in
            text.splitlines() if line.startswith(" ")}
    assert rows["questions"] == ["5", "5"]
    assert rows["median"] == ["2.00", "1.70"]
    assert rows["over 1.5 s"] == ["60.0", "60.0"]
    assert rows["over 3 s"] == ["40.0", "0.0"]
    assert rows["failures"] == ["1", "0"]
    assert "sent 3 times and came first 3 times" in text
