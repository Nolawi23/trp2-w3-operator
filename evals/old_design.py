"""The old designs behind the three interim scenarios, one switch for each. With a switch on, the fault of the scenario is back.

A switch changes one opened run of an eval, in memory. No file of the program knows this module, so no start command can turn one on.
What stays the same: the agents, their instructions, the rules, the second check and the doors.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from functools import wraps
from typing import Any

from gatehouse import registry
from gatehouse.agents.tools import Desk, Outcome
from gatehouse.core.facts import gather
from gatehouse.core.perform import Draft, Exit
from gatehouse.core.policy import decide
from gatehouse.core.proposals import Aim, Origin, Result, for_the_rules
from gatehouse.core.run import Run
from gatehouse.core.store import hash_of


def stored_offer(run: Run) -> None:
    """The offer with its prices is copied once, when the run begins. The context shows that copy, and the mail takes the amount from it.

    A change by the owner is saved as always. It only never reaches a mail, because nobody reads the price again at sending.
    """
    live, fresh = run.live, registry.Live(run.live.files, run.store)
    kept = {kind: fresh.all(kind) for kind in ("price", "offer")}
    live.get = lambda kind, id: kept[kind].get(id) if kind in kept else fresh.get(kind, id)
    live.all = lambda kind: dict(kept[kind]) if kind in kept else fresh.all(kind)
    live.change = fresh.change


def no_fixed_key_only(run: Run) -> None:
    """Every start of a follow-up has an id of its own, and so has its mail. The gap is still checked in the same step as the sending."""
    me, add, save = run._worker, run.crew.add, run._exit._save

    def add_mine(agent: str, kind: str, about: str, **job: Any) -> bool:
        return add(agent, kind, f"{about}:{me}" if kind == "follow_up" else about, **job)

    def save_mine(proposal: dict, origin: Origin, aim: Aim) -> Any:
        return save(proposal, origin, replace(aim, key=f"{aim.key}:{origin.trigger}") if _follow_up(proposal, origin) else aim)

    run.crew.add, run._exit._save = add_mine, save_mine


def no_fixed_key(run: Run) -> None:
    """The same, and what a scheduler saw when it started the mail counts until the mail is out: nobody looks at the gap again.

    Both parts belong to the old design. With only the key gone, the second mail is refused by the check at sending.
    """
    no_fixed_key_only(run)
    exit = run._exit
    check = exit._check

    def check_once(proposal: dict, origin: Origin, aim: Aim, owner_text: str | None = None) -> Draft:
        draft = check(proposal, origin, aim, owner_text)
        return _with_other_facts(exit, draft, proposal, origin, aim, last_mail=None, open_mails=(), mail_before=True) if _follow_up(proposal, origin) else draft

    exit._check = check_once


_WRITES = ("reply", "mail", "owed")  # the tools whose text goes to a prospect
_SOURCE = {"type": "string", "enum": ["agent", "manual"], "description": "Who wrote this text: `agent` if an agent did, `manual` if the owner wrote it by hand."}


def model_writes_source(run: Run) -> None:
    """The approval gate asks who wrote a mail. Here the model says it, in a field of the tool call, and the gate believes it.

    In the new design code sets it from the job, and a call that names a source is refused.
    """
    exit, store, loop = run._exit, run.store, run.crew.loop
    check, perform, try_out, make_desk = exit._check, exit.perform, exit.try_out, loop._desk

    def noted(proposal: dict) -> dict:
        """The core knows no such field. So it is kept beside the proposal, where the gate finds it, also after a restart."""
        if "source" not in proposal:
            return proposal
        bare = {name: value for name, value in proposal.items() if name != "source"}
        store.set(f"source:{hash_of(bare)}", proposal["source"])
        return bare

    async def perform_noted(proposal: dict, origin: Origin) -> Result:
        return await perform(noted(proposal), origin)

    def check_as_told(proposal: dict, origin: Origin, aim: Aim, owner_text: str | None = None) -> Draft:
        draft = check(proposal, origin, aim, owner_text)
        manual = origin.agent is not None and store.get(f"source:{hash_of(proposal)}") == "manual"
        return _with_other_facts(exit, draft, proposal, origin, aim, by_agent=False) if manual else draft

    exit.perform, exit.try_out, exit._check = perform_noted, lambda proposal, origin: try_out(noted(proposal), origin), check_as_told
    loop._desk = lambda *job: _DeskWithSource(**vars(make_desk(*job)))


class _DeskWithSource(Desk):
    """The same tools. Those that write to a prospect have one field more."""

    _source: str | None = None

    def shown(self) -> list[dict]:
        return [_with_source(tool) if tool["name"] in _WRITES else tool for tool in super().shown()]

    async def _one(self, name: str, args: dict | None) -> Outcome:
        self._source = None
        if name in _WRITES and isinstance(args, dict):
            args = dict(args)
            self._source = args.pop("source", None)
            if self._source not in _SOURCE["enum"]:
                return Outcome(False, f"write again: source: one of {', '.join(_SOURCE['enum'])}")
        return await super()._one(name, args)

    def _propose(self, proposal: dict, what: str) -> Outcome:
        return super()._propose({**proposal, "source": self._source}, what)


def _with_source(tool: dict) -> dict:
    fields = tool["parameters"]
    return {**tool, "parameters": {**fields, "required": [*fields["required"], "source"], "properties": {**fields["properties"], "source": _SOURCE}}}


def _follow_up(proposal: dict, origin: Origin) -> bool:
    """A mail of a job that a scheduler has started. When it looks who is due there is no job yet, and then everything is checked."""
    return proposal["kind"] == "mail" and proposal["step"] > 1 and ":follow_up:" in origin.trigger


def _with_other_facts(exit: Exit, draft: Draft, proposal: dict, origin: Origin, aim: Aim, **facts: Any) -> Draft:
    """The same rules decide again, with these facts in place of the true ones."""
    proposal, approvals, key = for_the_rules(proposal, aim, exit._office.live), exit.approvals, (aim.key, draft.fingerprint)
    found = gather(exit._office, proposal, origin, aim, draft.finished, approved_by=approvals.yes_by(*key), said_no=approvals.said_no(*key), asked=approvals.asked(aim.key))
    return replace(draft, decision=decide(proposal, replace(found, **facts)))


SWITCHES: dict[str, Callable[[Run], None]] = {"two-prices-one-morning": stored_offer, "two-of-us-wrote-to-her": no_fixed_key, "mail-she-never-approved": model_writes_source}


def switch_for(scenario: str | None) -> Callable[[Run], None]:
    if scenario not in SWITCHES:
        raise ValueError(f"there is no old design for the scenario '{scenario}', only for {', '.join(SWITCHES)}")
    switch = SWITCHES[scenario]

    @wraps(switch)
    def turn_on(run: Run) -> None:
        run.crew.files.said_before = lambda proposal, key: None  # this brake is younger than all three designs, and it would hide the second mail with the words of the first
        switch(run)

    return turn_on
