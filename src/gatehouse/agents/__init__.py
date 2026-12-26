"""The agents think, the core acts. Nothing in here calls a door: a job ends with a saved result, and the core carries it out."""

from __future__ import annotations

from typing import Any


def build_market_adapter(files: Any, reads: Any, gateway: Any) -> Any:
    """The real crew for our own market. `files` is the registry that the run gets: the crew reads it there, as it stands at each moment."""
    from gatehouse.agents.market import MarketAdapter  # here, because every part of this package loads this file first
    from gatehouse.agents.crew import Crew

    return MarketAdapter(Crew(gateway, reads))
