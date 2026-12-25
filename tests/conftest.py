from __future__ import annotations

import pytest

from market import Market

_CRASHES, _COPIES, _JOBS = [], [], []


@pytest.fixture
async def market(tmp_path):
    """A new run on a Monday morning. Nobody has heard from us yet."""
    m = await Market(tmp_path).open()
    yield m
    await m.close()


@pytest.fixture
def crash_table():
    return _CRASHES


@pytest.fixture
def copies_table():
    return _COPIES


@pytest.fixture
def jobs_table():
    return _JOBS


def pytest_terminal_summary(terminalreporter):
    """Counts from the files of the doors, so that a report can show them as they are."""
    if _CRASHES:
        terminalreporter.section("crash test: messages in the file of the door, per round")
        for kind, point, mode, rounds, counts in _CRASHES:
            terminalreporter.write_line(f"{mode:8} {kind:17} killed at {point:8} {rounds} rounds  {counts}")
    if _COPIES:
        terminalreporter.section("two copies at once: how often each mail is in the file of the door")
        for mode, start_lock, rounds, counts in _COPIES:
            terminalreporter.write_line(f"{mode:8} start lock {'on ' if start_lock else 'off'}  {rounds} rounds  {counts}")
    if _JOBS:
        terminalreporter.section("a job killed: what is outside after the restart, and how often the writer's model was asked")
        for script, point, rounds, mails, orders, asked in _JOBS:
            terminalreporter.write_line(f"{script:10} killed at {point:22} {rounds} rounds  mails for this job {mails}  orders {orders}  model asked {asked}")
