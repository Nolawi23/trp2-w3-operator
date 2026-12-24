"""B7: the local doors act like services outside, with three kinds of memory and the faults of real ones."""

from __future__ import annotations

import asyncio
import time

import pytest

from gatehouse.doors.base import Message, NotTaken
from gatehouse.doors.local import MODES, local_doors

FIRST = Message("run:mail:1", "hanna", "Hello")
SAME_TEXT = Message("run:mail:2", "hanna", "Hello")


@pytest.fixture(params=MODES)
def mode(request):
    return request.param


def door(tmp_path, mode):
    return local_doors(tmp_path, mode)["mail"]


async def test_the_same_key_twice_is_taken_once_only_by_a_door_that_takes_keys(tmp_path, mode):
    mail = door(tmp_path, mode)
    refs = [await mail.send(FIRST), await mail.send(FIRST), await mail.send(SAME_TEXT)]
    assert mail.takes_key == (mode == "key")
    assert len(mail.taken()) == (2 if mode == "key" else 3)
    assert (refs[0] == refs[1]) == (mode == "key") and refs[2] != refs[0]


async def test_what_a_door_can_look_up(tmp_path, mode):
    mail = door(tmp_path, mode)
    assert mail.can_look_up == (mode != "neither")
    if mode == "neither":
        with pytest.raises(NotImplementedError):
            await mail.look_up(FIRST)
        return
    assert await mail.look_up(FIRST) == []
    ref = await mail.send(FIRST)
    assert await mail.look_up(FIRST) == [ref]
    assert await mail.look_up(SAME_TEXT) == ([] if mode == "key" else [ref]), "without keys two equal messages look the same"
    assert await mail.look_up(Message("run:mail:1x", "hanna", "Hello!")) == []
    assert await mail.look_up(Message("run:mail:1x", "tomas", "Hello")) == []


async def test_a_door_without_keys_does_not_show_a_key(tmp_path, mode):
    mail = door(tmp_path, mode)
    await mail.send(FIRST)
    assert (mail.taken()[0]["key"] is None) == (mode != "key")


async def test_a_door_that_is_down_takes_nothing(tmp_path, mode):
    mail = door(tmp_path, mode)
    mail.down = True
    with pytest.raises(NotTaken):
        await mail.send(FIRST)
    if mode != "neither":
        with pytest.raises(NotTaken):
            await mail.look_up(FIRST)
    assert mail.taken() == []
    mail.down = False
    await mail.send(FIRST)
    assert len(mail.taken()) == 1


async def test_a_silent_door_takes_the_message_and_never_answers(tmp_path, mode):
    mail = door(tmp_path, mode)
    mail.silent = 1
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.05):
            await mail.send(FIRST)
    assert len(mail.taken()) == 1
    await mail.send(SAME_TEXT)
    assert len(mail.taken()) == 2


async def test_a_slow_door_that_is_given_up_took_nothing(tmp_path, mode):
    mail = door(tmp_path, mode)
    mail.slow_s = 0.2
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.05):
            await mail.send(FIRST)
    await asyncio.sleep(0.2)
    assert mail.taken() == []
    before = time.time()
    await mail.send(FIRST)
    assert mail.taken()[0]["at"] >= before + 0.2


async def test_two_programs_see_the_same_service(tmp_path, mode):
    await door(tmp_path, mode).send(FIRST)
    assert [m["text"] for m in door(tmp_path, mode).taken()] == ["Hello"]
