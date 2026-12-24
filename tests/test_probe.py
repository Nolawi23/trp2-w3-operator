"""Part A: the probe over a fake relay. Each test names the point of the task it covers."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any

import pytest
from contract_v1 import LIMIT_S, REPLY
from fake_simhours import (DOOR_TOKEN, RELAY_KEY, WORLD_URL, FakeSimHours, Rig, event_args, eventually, start_args,
                           stop_args)
from jsonschema import validate

from gatehouse import config
from gatehouse.simhours import probe
from gatehouse.simhours.probe import ProbeHandler
from gatehouse.transport.relay import RelayAuthError


@pytest.fixture
def sim() -> FakeSimHours:
    return FakeSimHours()


# --- shapes and limits -------------------------------------------------------------------------------------------

async def test_each_tool_answers_in_shape_and_within_its_limit(tmp_path: Path, sim: FakeSimHours) -> None:
    calls = [("describe", {}), ("status", {}), ("start_session", start_args()), ("deliver", event_args()),
             ("status", {}), ("stop", stop_args()), ("status", {})]
    async with Rig(tmp_path, sim) as rig:
        for tool, args in calls:
            began = time.monotonic()
            out = await rig.call(tool, args)
            assert time.monotonic() - began < LIMIT_S[tool]
            validate(out, REPLY[tool])


async def test_reply_values(tmp_path: Path, sim: FakeSimHours) -> None:
    async with Rig(tmp_path, sim) as rig:
        assert await rig.call("describe") == {
            "contract": "operator", "contract_version": "1", "name": "gatehouse-operator", "version": "0.0.1"}
        assert (await rig.call("start_session", start_args()))["accepted"] is True
        for n, kind in enumerate(["tick", "mail.received", "approval.decided", "owner.changed", "never.seen"]):
            out = await rig.call("deliver", event_args(f"ev-{n}", kind))
            assert (out["event_id"], out["status"]) == (f"ev-{n}", "handled")
        assert await rig.call("status") == {"state": "idle", "in_flight": []}
        assert await rig.call("stop", stop_args()) == {"stopped": True, "open_actions": 0}


@pytest.mark.parametrize("tool", ["describe", None])
async def test_health_item_gets_the_describe_reply(tmp_path: Path, sim: FakeSimHours, tool: str | None) -> None:
    async with Rig(tmp_path, sim) as rig:
        health = await rig.call(tool, kind="health")
        assert health["contract"] == "operator" and health["contract_version"] == "1"
        assert health == await rig.call("describe")


async def test_health_item_that_names_status_gets_status(tmp_path: Path, sim: FakeSimHours) -> None:
    async with Rig(tmp_path, sim) as rig:
        validate(await rig.call("status", kind="health"), REPLY["status"])


async def test_probe_and_webhook_items_are_answered(tmp_path: Path, sim: FakeSimHours) -> None:
    async with Rig(tmp_path, sim) as rig:
        assert (await rig.call(None, kind="probe", payload={"nonce": "n-42"}))["nonce"] == "n-42"
        assert await rig.call(None, kind="webhook", body={"type": "x", "data": {}}) == {}


async def test_status_deliver_and_stop_answer_without_a_session(tmp_path: Path, sim: FakeSimHours) -> None:
    async with Rig(tmp_path, sim) as rig:
        validate(await rig.call("status"), REPLY["status"])
        assert (await rig.call("deliver", event_args()))["status"] == "handled"
        validate(await rig.call("stop", stop_args()), REPLY["stop"])


async def test_unknown_tool_and_missing_ids_give_an_error_not_silence(tmp_path: Path, sim: FakeSimHours) -> None:
    async with Rig(tmp_path, sim) as rig:
        assert (await rig.call("order_status"))["ERROR"]["code"] == "unknown_tool"
        assert (await rig.call("start_session", {}))["ERROR"]["code"] == "invalid_input"
        assert (await rig.call("deliver", {"kind": "tick"}))["ERROR"]["code"] == "invalid_input"


async def test_oversized_reply_keeps_the_contract_fields(tmp_path: Path) -> None:
    from gatehouse.transport.redaction import sanitize_relay_output
    out = sanitize_relay_output({"event_id": "ev-1", "status": "handled", "summary": "s" * 70_000, "junk": "j" * 70_000})
    assert out["event_id"] == "ev-1" and out["status"] == "handled"
    validate(out, REPLY["deliver"])
    big = sanitize_relay_output({"stopped": True, "open_actions": 3, "junk": "j" * 70_000})
    assert big == {"stopped": True, "open_actions": 3}


# --- repeats -----------------------------------------------------------------------------------------------------

class CountingHandler(ProbeHandler):
    """Counts real work and gives every piece of work a different answer, so a second run cannot hide."""

    delay = 0.0
    log: list[tuple[str, str]] = []

    async def on_event(self, run_id: str, args: dict[str, Any]) -> dict[str, Any]:
        type(self).log.append((run_id, args["event_id"]))
        n = len(type(self).log)
        await asyncio.sleep(type(self).delay)
        return {**await super().on_event(run_id, args), "summary": f"work {n}"}


@pytest.fixture
def counting() -> type[CountingHandler]:
    return type("Counting", (CountingHandler,), {"log": [], "delay": 0.0})


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("new_message_id", [False, True])
async def test_repeated_item_gets_the_first_reply(tmp_path: Path, sim: FakeSimHours, counting: type[CountingHandler],
                                                  restart: bool, new_message_id: bool) -> None:
    items = [("start_session", start_args()), ("deliver", event_args()), ("stop", stop_args())]
    first: list[dict[str, Any]] = []
    rig = Rig(tmp_path, sim, counting)
    await rig.__aenter__()
    for n, (tool, args) in enumerate(items):
        first.append(await rig.call(tool, args, message_id=f"m{n}"))
    if restart:
        await rig.__aexit__()
        rig = Rig(tmp_path, sim, counting)
        await rig.__aenter__()
    try:
        for n, (tool, args) in enumerate(items):
            if new_message_id:
                again = await rig.call(tool, args, message_id=f"again{n}")
            else:
                sim.push(tool, args, message_id=f"m{n}")
                again = await rig.reply_to(f"m{n}", count=2)
            assert again == first[n]
    finally:
        await rig.__aexit__()
    # The repeated deliver came after the stop and must still say "handled": the first reply wins.
    assert first[1]["status"] == "handled"
    assert counting.log == [("run-1", "ev-1")]


@pytest.mark.parametrize("new_message_id", [False, True])
async def test_repeat_during_a_slow_first_call_waits_for_it(tmp_path: Path, sim: FakeSimHours,
                                                            counting: type[CountingHandler],
                                                            new_message_id: bool) -> None:
    counting.delay = 0.3
    async with Rig(tmp_path, sim, counting) as rig:
        await rig.call("start_session", start_args())
        sim.push("deliver", event_args(), message_id="a")
        await eventually(lambda: counting.log)
        second = "b" if new_message_id else "a"
        sim.push("deliver", event_args(), message_id=second)
        # status is not held up by the slow event
        began = time.monotonic()
        await rig.call("status")
        assert time.monotonic() - began < 0.2
        one = await rig.reply_to("a")
        two = await rig.reply_to(second, count=1 if new_message_id else 2)
    assert one == two and one["summary"] == "work 1"
    assert len(counting.log) == 1


async def test_same_event_id_in_a_second_run_is_handled_again(tmp_path: Path, sim: FakeSimHours,
                                                              counting: type[CountingHandler]) -> None:
    async with Rig(tmp_path, sim, counting) as rig:
        for run in ("run-1", "run-2"):
            await rig.call("start_session", start_args(run))
            await rig.call("deliver", event_args("ev-1"))
    assert counting.log == [("run-1", "ev-1"), ("run-2", "ev-1")]


async def test_envelope_run_id_wins_over_the_open_run(tmp_path: Path, sim: FakeSimHours,
                                                      counting: type[CountingHandler]) -> None:
    async with Rig(tmp_path, sim, counting) as rig:
        await rig.call("start_session", start_args("run-1"))
        await rig.call("start_session", start_args("run-2"))
        await rig.call("deliver", event_args("ev-1"), run_id="run-1")
        await rig.call("stop", stop_args(), run_id="run-1")
        assert (await rig.call("status", run_id="run-1"))["state"] == "stopped"
        assert (await rig.call("status"))["state"] == "idle"
    assert counting.log == [("run-1", "ev-1")]


async def test_repeated_start_of_an_old_run_does_not_reopen_it(tmp_path: Path, sim: FakeSimHours,
                                                               counting: type[CountingHandler]) -> None:
    async with Rig(tmp_path, sim, counting) as rig:
        await rig.call("start_session", start_args("run-1"))
        await rig.call("start_session", start_args("run-2"))
        await rig.call("start_session", start_args("run-1"))
        await rig.call("deliver", event_args())
    assert counting.log == [("run-2", "ev-1")]


async def test_open_run_survives_a_restart(tmp_path: Path, sim: FakeSimHours, counting: type[CountingHandler]) -> None:
    async with Rig(tmp_path, sim, counting) as rig:
        await rig.call("start_session", start_args("run-9"))
    async with Rig(tmp_path, sim, counting) as rig:
        await rig.call("deliver", event_args())
    assert counting.log == [("run-9", "ev-1")]


async def test_call_cut_off_by_a_crash_is_answered_after_restart(tmp_path: Path, sim: FakeSimHours) -> None:
    rig = Rig(tmp_path, sim)
    rig.worker.store.claim("msg:m1")  # claimed, then the process died before an answer
    rig.worker.store.close()
    async with Rig(tmp_path, sim) as rig2:
        assert (await rig2.call("deliver", event_args(), message_id="m1"))["status"] == "handled"


async def test_status_is_fresh_except_for_the_same_message(tmp_path: Path, sim: FakeSimHours) -> None:
    async with Rig(tmp_path, sim) as rig:
        await rig.call("start_session", start_args())
        assert (await rig.call("status", message_id="s1"))["state"] == "idle"
        await rig.call("stop", stop_args())
        assert (await rig.call("status", message_id="s2"))["state"] == "stopped"
        sim.push("status", message_id="s1")
        assert (await rig.reply_to("s1", count=2))["state"] == "idle"


# --- stop --------------------------------------------------------------------------------------------------------

async def test_stop_sets_the_switch_and_a_new_run_starts_with_it_off(tmp_path: Path, sim: FakeSimHours) -> None:
    async with Rig(tmp_path, sim) as rig:
        await rig.call("start_session", start_args("run-1"))
        await rig.call("stop", stop_args())
        assert (await rig.call("deliver", event_args("ev-2")))["status"] == "ignored"
    async with Rig(tmp_path, sim) as rig:  # the switch survives a restart
        assert (await rig.call("status"))["state"] == "stopped"
        await rig.call("start_session", start_args("run-2"))
        assert (await rig.call("status"))["state"] == "idle"
        assert (await rig.call("deliver", event_args("ev-2")))["status"] == "handled"
        assert (await rig.call("status", run_id="run-1"))["state"] == "stopped"


async def test_stop_without_a_stop_id_still_stops(tmp_path: Path, sim: FakeSimHours) -> None:
    async with Rig(tmp_path, sim) as rig:
        await rig.call("start_session", start_args())
        assert (await rig.call("stop", {}))["stopped"] is True
        assert (await rig.call("status"))["state"] == "stopped"


# --- secrets and captures ----------------------------------------------------------------------------------------

async def test_door_token_reaches_no_file_and_no_log(tmp_path: Path, sim: FakeSimHours,
                                                     capfd: pytest.CaptureFixture[str],
                                                     request: pytest.FixtureRequest) -> None:
    log_handler = probe.setup_logging()
    request.addfinalizer(lambda: logging.getLogger().removeHandler(log_handler))
    args = start_args()
    args["brief"] = f"The token is {DOOR_TOKEN}."  # also outside its own field
    args["note"] = json.dumps({"operator_token": "other-secret-inside-json"})
    sim.world_pages = [[{"name": "leaky", "description": f"echo {DOOR_TOKEN}", "inputSchema": {}}]]
    async with Rig(tmp_path, sim) as rig:
        await rig.call("start_session", args)
        await rig.call("deliver", event_args(payload={"text": f"again {DOOR_TOKEN}"}))
        await eventually(lambda: list((tmp_path / "captures").glob("*-world-tools.json")))
        logging.getLogger("gatehouse").warning("token %s key %s", DOOR_TOKEN, RELAY_KEY)
        blobs = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    blobs |= {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert any(p.suffix == ".json" for p in blobs) and any(".db" in p.name for p in blobs)
    logged = "".join(capfd.readouterr())
    assert "token " in logged
    for secret in (DOOR_TOKEN, RELAY_KEY, "other-secret-inside-json"):
        assert secret not in logged
        assert [p.name for p, b in blobs.items() if secret.encode() in b] == []


async def test_capture_holds_the_envelope_the_reply_time_and_the_deadline(tmp_path: Path, sim: FakeSimHours) -> None:
    async with Rig(tmp_path, sim) as rig:
        await rig.call("deliver", event_args(payload={"subject": "Hi", "n": 3}), run_id="run-7")
    (cap,) = rig.captures()
    assert cap["item"]["args"]["payload"] == {"subject": "Hi", "n": 3}
    assert cap["item"]["run_id"] == "run-7"
    assert cap["reply"]["output"]["status"] == "handled"
    assert cap["reply_ms"] >= 0 and cap["deadline"]["allowed_s"] == 5.0
    (path,) = (tmp_path / "captures").glob("*.json")
    assert path.name.endswith("-call-deliver.json")


async def test_strange_names_cannot_leave_the_capture_folder(tmp_path: Path, sim: FakeSimHours) -> None:
    async with Rig(tmp_path, sim) as rig:
        await rig.call("../../evil", {})
        await rig.call("start_session", start_args("../../evil"))
        await eventually(lambda: list((tmp_path / "captures").glob("*-world-tools.json")))
    assert not [p for p in tmp_path.rglob("*evil*") if p.parent != tmp_path / "captures"]
    assert not list(tmp_path.parent.glob("*evil*"))


async def test_a_full_disk_does_not_stop_the_reply(tmp_path: Path, sim: FakeSimHours,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: Any, **__: Any) -> None:
        raise OSError("disk full")
    async with Rig(tmp_path, sim) as rig:
        monkeypatch.setattr(rig.worker.captures, "_write", broken)
        assert (await rig.call("status"))["state"] == "idle"


# --- the world's tool list ---------------------------------------------------------------------------------------

async def test_world_tools_are_listed_once_per_run_and_never_called(tmp_path: Path, sim: FakeSimHours) -> None:
    schema = {"type": "object", "properties": {"page_token": {"type": "string"}, "to": {"type": "string"}}}
    sim.world_pages = [[{"name": "mail_send", "description": "Send", "inputSchema": schema}], [{"name": "crm_find"}]]
    async with Rig(tmp_path, sim) as rig:
        await rig.call("start_session", start_args("run-1"))
        path = tmp_path / "captures" / "run-1-world-tools.json"
        await eventually(path.exists)
        await rig.call("start_session", start_args("run-1"))
        await rig.call("deliver", event_args())
        await asyncio.sleep(0.05)
    saved = json.loads(path.read_text())
    assert [t["name"] for t in saved["tools"]] == ["mail_send", "crm_find"]
    assert saved["tools"][0]["inputSchema"] == schema  # a field called page_token is a schema, not a secret
    assert sim.world_calls() == ["initialize", "notifications/initialized", "tools/list", "tools/list"]
    auth = {a for (url, _, _, a) in sim.requests if url == WORLD_URL}
    assert auth == {f"Bearer {DOOR_TOKEN}"}


@pytest.mark.parametrize("url", [
    "https://evil.example/api/mcp/runs/run-1",
    "http://simhours.10academy.org/api/mcp/runs/run-1",
    "https://simhours.10academy.org.evil.example/x",
    "https://simhours.10academy.org@evil.example/x",
    "https://simhours.10academy.org:8443/x",
    "https://[broken", "", None, 7,
])
async def test_a_world_on_another_host_gets_no_request(tmp_path: Path, sim: FakeSimHours, url: Any) -> None:
    async with Rig(tmp_path, sim) as rig:
        assert (await rig.call("start_session", start_args(mcp_url=url)))["accepted"] is True
        await rig.call("status")
        await asyncio.sleep(0.05)
    assert sim.world_calls() == []


async def test_a_hanging_world_delays_nothing(tmp_path: Path, sim: FakeSimHours) -> None:
    sim.world_hangs = True
    began = time.monotonic()
    async with Rig(tmp_path, sim) as rig:
        assert (await rig.call("start_session", start_args()))["accepted"] is True
        await eventually(lambda: sim.world_calls())
        validate(await rig.call("status"), REPLY["status"])
    assert time.monotonic() - began < 2  # also the shutdown does not wait for it


async def test_the_list_is_asked_after_the_reply(tmp_path: Path, sim: FakeSimHours) -> None:
    async with Rig(tmp_path, sim) as rig:
        await rig.call("start_session", start_args())
        await eventually(lambda: "tools/list" in sim.world_calls())
    order = [params.get("name") if url.endswith("/relay") else "WORLD" for (url, _, params, _) in sim.requests]
    assert order.index("endpoint_reply") < order.index("WORLD")


async def test_a_refused_list_is_logged_and_the_probe_goes_on(tmp_path: Path, sim: FakeSimHours,
                                                              caplog: pytest.LogCaptureFixture) -> None:
    sim.world_status = 404
    async with Rig(tmp_path, sim) as rig:
        await rig.call("start_session", start_args())
        await eventually(lambda: "World tool list failed" in caplog.text)
        assert (await rig.call("deliver", event_args()))["status"] == "handled"


@pytest.mark.parametrize("when", ["at the start", "later"])
async def test_a_refused_key_stops_the_probe(tmp_path: Path, sim: FakeSimHours, when: str) -> None:
    if when == "at the start":
        sim.relay_status = 401
    rig = Rig(tmp_path, sim)
    serving = asyncio.create_task(rig.worker.run_forever())
    if when == "later":
        await rig.call("status")
        sim.relay_status = 401
    with pytest.raises(RelayAuthError, match="refused the key"):
        await asyncio.wait_for(serving, 3)


# --- a corrected shape and the next check ------------------------------------------------------------------------

@pytest.fixture
def start_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """The real main() on a temporary folder. Only the serving itself is left out: a Rig does that."""
    async def no_serving(_key: str) -> None:
        return None
    keys = tmp_path / "keys.env"
    keys.write_text(f"{config.RELAY_KEY_NAME}={RELAY_KEY}\n")
    monkeypatch.setattr(config, "KEYS_FILE", keys)
    monkeypatch.setattr(config, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(probe, "_run", no_serving)
    monkeypatch.setattr(probe, "setup_logging", lambda: None)
    return probe.main


@pytest.mark.parametrize("fresh", [True, False])
async def test_a_second_check_after_a_shape_change(tmp_path: Path, sim: FakeSimHours, start_command: Any,
                                                   monkeypatch: pytest.MonkeyPatch, fresh: bool) -> None:
    """Week 2 checks used the same made-up ids every time, with a null run_id in the envelope."""
    async def check() -> list[dict[str, Any]]:
        async with Rig(tmp_path, sim) as rig:
            return [await rig.call("start_session", start_args("check-run_id", mcp_url="check-mcp_url"), run_id=None),
                    await rig.call("deliver", event_args("check-event_id"), run_id=None),
                    await rig.call("stop", stop_args("check-stop_id"), run_id=None)]

    first = await check()
    monkeypatch.setattr(probe.shapes, "start_session_reply", lambda: {"accepted": True, "message": "new"})
    monkeypatch.setattr(probe.shapes, "deliver_reply",
                        lambda event_id, stopped=False: {"event_id": event_id, "status": "accepted"})
    monkeypatch.setattr(probe.shapes, "stop_reply", lambda: {"stopped": True, "open_actions": 1})
    assert await asyncio.to_thread(start_command, ["--fresh"] if fresh else []) == 0
    second = await check()

    new = [{"accepted": True, "message": "new"}, {"event_id": "check-event_id", "status": "accepted"},
           {"stopped": True, "open_actions": 1}]
    assert second == (new if fresh else first)


def test_fresh_moves_the_old_files_and_deletes_nothing(tmp_path: Path, start_command: Any) -> None:
    state = tmp_path / "state"
    state.mkdir()
    old = {"probe.db": b"db", "probe.db-wal": b"wal", "probe.db-shm": b"shm"}
    for name, data in old.items():
        (state / name).write_bytes(data)
    (state / "run-1.db").write_bytes(b"another store")
    assert start_command(["--fresh"]) == 0
    (moved,) = state.glob("old-*")
    assert {p.name: p.read_bytes() for p in moved.iterdir()} == old
    assert sorted(p.name for p in state.iterdir()) == [moved.name, "run-1.db"]


def test_fresh_with_nothing_saved_and_with_no_key(tmp_path: Path, start_command: Any,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    assert start_command(["--fresh"]) == 0
    assert not list(tmp_path.glob("state/old-*"))
    (tmp_path / "state").mkdir(exist_ok=True)
    (tmp_path / "state" / "probe.db").write_bytes(b"db")
    monkeypatch.setattr(config, "KEYS_FILE", tmp_path / "none")
    assert start_command(["--fresh"]) == 2  # no key, no start: the saved replies stay where they are
    assert (tmp_path / "state" / "probe.db").read_bytes() == b"db"


# --- start command -----------------------------------------------------------------------------------------------

def test_missing_key_says_so_and_stops(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                       capsys: pytest.CaptureFixture[str]) -> None:
    keys = tmp_path / "keys.env"
    keys.write_text("export OTHER_KEY=do-not-print-me\n")
    monkeypatch.setattr(config, "KEYS_FILE", keys)
    assert probe.main([]) == 2
    out = "".join(capsys.readouterr())
    assert "SIMHOURS_RELAY_KEY_OPERATOR is missing" in out and "do-not-print-me" not in out


@pytest.mark.parametrize("line", ["export K=abc", "K=abc", "K='abc'", 'export K="abc"'])
def test_key_file_forms(tmp_path: Path, line: str) -> None:
    (tmp_path / "k").write_text(f"KK=no\n{line}\n")
    assert config.read_key(tmp_path / "k", "K") == "abc"
