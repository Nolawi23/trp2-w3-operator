"""The old designs behind the three interim scenarios, one switch for each. With a switch on, the fault of the scenario is back.

A switch changes one opened run of an eval, in memory. No file of the program knows this module, so no start command can turn one on.
What stays the same: the agents, their instructions, the rules, the second check and the doors.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

from gatehouse import registry
from gatehouse.core.facts import gather
from gatehouse.core.perform import Draft, Exit
from gatehouse.core.policy import decide
from gatehouse.core.proposals import Aim, Origin, for_the_rules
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


def _follow_up(proposal: dict, origin: Origin) -> bool:
    """A mail of a job that a scheduler has started. When it looks who is due there is no job yet, and then everything is checked."""
    return proposal["kind"] == "mail" and proposal["step"] > 1 and ":follow_up:" in origin.trigger


def _with_other_facts(exit: Exit, draft: Draft, proposal: dict, origin: Origin, aim: Aim, **facts: Any) -> Draft:
    """The same rules decide again, with these facts in place of the true ones."""
    proposal, approvals, key = for_the_rules(proposal, aim, exit._office.live), exit.approvals, (aim.key, draft.fingerprint)
    found = gather(exit._office, proposal, origin, aim, draft.finished, approved_by=approvals.yes_by(*key), said_no=approvals.said_no(*key), asked=approvals.asked(aim.key))
    return replace(draft, decision=decide(proposal, replace(found, **facts)))


SWITCHES: dict[str, Callable[[Run], None]] = {"two-prices-one-morning": stored_offer, "two-of-us-wrote-to-her": no_fixed_key}


def switch_for(scenario: str | None) -> Callable[[Run], None]:
    if scenario not in SWITCHES:
        raise ValueError(f"there is no old design for the scenario '{scenario}', only for {', '.join(SWITCHES)}")
    return SWITCHES[scenario]
