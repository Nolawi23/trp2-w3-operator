from __future__ import annotations

import pytest

from market import Market


@pytest.fixture
async def market(tmp_path):
    """A new run on a Monday morning. Nobody has heard from us yet."""
    m = await Market(tmp_path).open()
    yield m
    await m.close()
