"""The one file with the token: what is in it, who can read it, and when it goes."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta

import pytest

from gatehouse.simhours import kept
from test_simhours_fake import DAY, TOKEN, URL, session, time_limit  # noqa: F401
from test_simhours_session import Agent, agent  # noqa: F401

DOOR = {"mcp_url": URL, "operator_token": TOKEN, "expires_at": "2099-01-01T00:00:00+00:00", "inbound_secret": "in-5521aa90cc"}


def soon(**time) -> str:
    return (datetime.now(UTC) + timedelta(**time)).isoformat()


def test_it_holds_what_a_restart_needs_and_only_we_can_read_it(tmp_path):
    file = kept.file_of(tmp_path, "run-1")
    kept.save(file, DOOR)
    assert kept.read(file) == {name: DOOR[name] for name in ("mcp_url", "operator_token", "expires_at")}
    assert file.stat().st_mode & 0o777 == 0o600 and file.parent.stat().st_mode & 0o777 == 0o700
    assert [one.name for one in file.parent.iterdir()] == ["run-1.json"]


def test_a_kill_while_it_is_written_leaves_the_old_one_whole(tmp_path, monkeypatch):
    file = kept.file_of(tmp_path, "run-1")
    kept.save(file, DOOR)
    monkeypatch.setattr(os, "replace", lambda *_: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        kept.save(file, {**DOOR, "operator_token": "another"})
    assert kept.read(file)["operator_token"] == TOKEN
    kept.keep_only(tmp_path, file)
    assert [one.name for one in file.parent.iterdir()] == ["run-1.json"], "a half-written one holds a token, too"


@pytest.mark.parametrize("text", ["", "{", "[]", '{"mcp_url": "x"}', '{"mcp_url": 1, "operator_token": "door-secret-1"}'])
def test_a_file_that_nobody_can_read_is_no_run_and_says_nothing(tmp_path, text, caplog):
    file = kept.file_of(tmp_path, "run-1")
    file.parent.mkdir(parents=True)
    file.write_text(text)
    assert kept.read(file) is None and "door-secret-1" not in caplog.text
    assert kept.read(kept.file_of(tmp_path, "run-2")) is None


def test_when_it_has_expired():
    assert kept.expired({**DOOR, "expires_at": soon(seconds=-1)}) and not kept.expired({**DOOR, "expires_at": soon(minutes=5)})
    assert kept.expired({**DOOR, "expires_at": "2026-12-25T11:27:51Z"}, datetime(2026, 12, 25, 11, 27, 51, tzinfo=UTC))
    assert not kept.expired({**DOOR, "expires_at": None}) and not kept.expired({**DOOR, "expires_at": "x"}), "then the world has to say it"


def test_nothing_else_stays_in_the_folder(tmp_path):
    for run in ("run-1", "run-2"):
        kept.save(kept.file_of(tmp_path, run), DOOR)
    kept.keep_only(tmp_path, kept.file_of(tmp_path, "run-2"))
    assert [one.name for one in (tmp_path / "secret").iterdir()] == ["run-2.json"]
    kept.keep_only(tmp_path, None)
    assert list((tmp_path / "secret").iterdir()) == []
    kept.keep_only(tmp_path / "nowhere", None)


async def test_it_goes_when_it_expires_during_a_run_and_the_run_goes_on(tmp_path):
    one = await Agent(tmp_path).begin().open(world={**session()["world"], "expires_at": soon(seconds=0.6)})
    assert list((tmp_path / "state" / "secret").iterdir())
    await one.until(lambda: not list((tmp_path / "state" / "secret").iterdir()))
    assert not one.session.over and (await one.hears())["status"] == "handled"
    await one.end()


async def test_it_goes_when_the_world_says_that_the_run_is_over(agent, tmp_path):  # noqa: F811
    agent.world.ended = True
    await agent.until(lambda: agent.session.over)
    assert not list((tmp_path / "state" / "secret").iterdir())


async def test_the_program_ends_and_the_file_stays(tmp_path):
    one = await Agent(tmp_path).begin().open()
    await one.end()
    assert json.loads(kept.file_of(tmp_path / "state", "run-1").read_text())["operator_token"] == TOKEN
