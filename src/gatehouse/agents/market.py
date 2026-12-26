"""The real crew in our own market, where virtual time stands still until the work of a moment is done.

There is no second way to run the agents: this is the same crew that plays in Sim Hours, with its heartbeat, its loop and the core
behind it. The market only decides what time it is, and it must not move on while a job that is due has not had its turn.
"""

from __future__ import annotations

from typing import Any

from gatehouse.agents.crew import Crew


class MarketAdapter:
    def __init__(self, crew: Crew):
        self.crew = crew  # `Run` gets it, so events go to the crew and not through `think`

    async def settle(self, run: Any) -> None:
        """Work until no job is due at this virtual time. A job gives control back after some seconds, and here it goes on at once.

        What has to wait for a later virtual time (a failed call, a used-up day) waits, and the market goes on.
        """
        while self.crew._next() is not None:
            before = self._progress(run)
            await run.work_due()
            if self._progress(run) == before:
                return

    @staticmethod
    def _progress(run: Any) -> tuple:
        return tuple(run.store.one("SELECT (SELECT count(*) FROM model_calls), (SELECT count(*) FROM jobs), (SELECT count(*) FROM jobs WHERE state = 'done'), (SELECT coalesce(sum(attempt + moves), 0) FROM jobs)"))
