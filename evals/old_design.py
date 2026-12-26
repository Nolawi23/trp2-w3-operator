"""The old designs behind the three interim scenarios, one switch for each. With a switch on, the fault of the scenario is back.

A switch changes one opened run of an eval, in memory. No file of the program knows this module, so no start command can turn one on.
What stays the same: the agents, their instructions, the rules, the second check and the doors.
"""

from __future__ import annotations

from collections.abc import Callable

from gatehouse import registry
from gatehouse.core.run import Run


def stored_offer(run: Run) -> None:
    """The offer with its prices is copied once, when the run begins. The context shows that copy, and the mail takes the amount from it.

    A change by the owner is saved as always. It only never reaches a mail, because nobody reads the price again at sending.
    """
    live, fresh = run.live, registry.Live(run.live.files, run.store)
    kept = {kind: fresh.all(kind) for kind in ("price", "offer")}
    live.get = lambda kind, id: kept[kind].get(id) if kind in kept else fresh.get(kind, id)
    live.all = lambda kind: dict(kept[kind]) if kind in kept else fresh.all(kind)
    live.change = fresh.change


SWITCHES: dict[str, Callable[[Run], None]] = {"two-prices-one-morning": stored_offer}


def switch_for(scenario: str | None) -> Callable[[Run], None]:
    if scenario not in SWITCHES:
        raise ValueError(f"there is no old design for the scenario '{scenario}', only for {', '.join(SWITCHES)}")
    return SWITCHES[scenario]
