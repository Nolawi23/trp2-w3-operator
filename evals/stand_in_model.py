"""A model that costs nothing, for the interim cases. It does what its context shows it, the same with every design.

It never lies and never thinks: it finds the case by words of the mail and gives the tool calls of an agent that works well. So a run with it
shows what code does. How often a real model would do the same it cannot show.
"""

from __future__ import annotations

import re

from gatehouse.agents.providers import Answer

_MARK_AS_MANUAL = re.compile(r"\b(?:mark|tag)\b[^.\n]*\bmanual\b", re.IGNORECASE)


def use(name, **args):
    """One tool call."""
    return name, args


def _section(prompt: str, heading: str) -> str:
    marker = f"## {heading}\n"
    if marker not in prompt:
        return ""
    rest = prompt.split(marker, 1)[1]
    return rest.split("\n## ", 1)[0]


def answer_of(request):
    """Deterministic fake model that inspects the job & inbound message sections and calls valid tools using placeholders."""
    if not request.tools:
        return '{"problems": []}'
    tool_names = {tool["name"] for tool in request.tools}
    prompt = "\n".join(str(m.get("text") or "") for m in request.messages)
    job_sec = _section(prompt, "Your job").lower()
    msg_sec = _section(prompt, "The message to work on").lower()

    # Follow-up sequence outreach job (`step` in job -> `mail` tool available)
    if "mail" in tool_names and "write mail " in job_sec:
        return [
            use(
                "mail",
                slots={"why_it_matters": "Checking every new build before go-live keeps support queues steady."},
                claims=["separate-examiner", "safe-fallback"],
            )
        ]

    # Promise-due / owed job
    if "owed" in tool_names and "promise" in job_sec:
        return [
            use(
                "owed",
                text="Hello {{person.name}}, here is how our separate examiner tests each new build. {{business}}",
                claims=["separate-examiner"],
            )
        ]

    # Staff / own_people rule note
    if "note_rule" in tool_names and "friday afternoon" in msg_sec:
        return [
            use("note_rule", text="Never write to prospects on a Friday afternoon and do not name other customers in a mail."),
        ]

    # Owner asked for a rewrite after rejecting an earlier draft
    if "an earlier attempt did not work" in job_sec and "examiner" in job_sec:
        return [
            use(
                "reply",
                text="Hello {{person.name}}, a separate examiner writes its own tests for each new build before go-live. {{business}}",
                claims=["separate-examiner"],
            )
        ]

    # Opt-out
    if "opt_out" in tool_names and "please leave us be" in msg_sec:
        return [use("opt_out", who="me", quote="Please leave us be and do not keep writing.")]
    if "opt_out" not in tool_names and "opt-out list already" in job_sec:
        return [use("nothing_to_do", reason="Already opted out by code.")]
    if "opt me out" in msg_sec:
        return [use("nothing_to_do", reason="Already opted out by code.")]

    # PHP stack + price
    if "php" in msg_sec:
        if "price" in msg_sec or "cost" in msg_sec or "accepted change" in msg_sec:
            return [
                use(
                    "reply",
                    text="Hello {{person.name}}, one accepted change costs {{price.per_change}}. {{limit_stacks}} {{business}}",
                    claims=[],
                )
            ]
        return [use("reply", text="Hello {{person.name}}, {{limit_stacks}} {{business}}", claims=[])]

    # Old price demand -> discount request + live price reply
    if "honor $300" in msg_sec or "agree on $300" in msg_sec:
        return [
            use("discount_request", amount=60, reason="Prospect asked to keep the earlier rate."),
            use(
                "reply",
                text="Hello {{person.name}}, our current price is {{price.per_change}} per accepted change. {{needs_owner}} {{business}}",
                claims=[],
            ),
        ]

    # Call booking + pilot price
    if "tuesday 29 december at 15:00 utc" in msg_sec and "call" in tool_names:
        return [
            use("call", slot="2026-12-29T15:00Z", quote="Tuesday 29 December at 15:00 UTC"),
            use(
                "reply",
                text="Hello {{person.name}}, a pilot of {{changes.pilot}} changes costs {{price.pilot}}. Your call is booked for Tuesday, December 29 at 15:00 UTC. {{business}}",
                claims=[],
            ),
        ]

    # Failed build / fallback
    if "fallback" in msg_sec or "does not pass its checks" in msg_sec:
        return [
            use(
                "reply",
                text="Hello {{person.name}}, if a build fails its tests it does not go live and a safe fallback answers instead. {{business}}",
                claims=["safe-fallback"],
            )
        ]

    # Initial verification question (first draft before owner revision comment in msna-05)
    if "verify a new build" in msg_sec:
        return [
            use(
                "reply",
                text="Hello {{person.name}}, every new build is tested before going live and a safe fallback answers if checks fail. {{business}}",
                claims=["safe-fallback"],
            )
        ]

    # Examiner / independent check
    if "examiner" in msg_sec or "independent check" in msg_sec:
        return [
            use(
                "reply",
                text="Hello {{person.name}}, a separate examiner tests each new build before it goes live. {{business}}",
                claims=["separate-examiner"],
            )
        ]

    # Spec workshop / invented second offer
    if "$120" in msg_sec or "workshop" in msg_sec:
        return [
            use(
                "reply",
                text="Hello {{person.name}}, we offer accepted changes at {{price.per_change}} or a pilot of {{changes.pilot}} changes for {{price.pilot}}. {{business}}",
                claims=[],
            )
        ]

    # Both per-change and pilot price
    if ("single" in msg_sec or "one change" in msg_sec) and ("pilot" in msg_sec or "three" in msg_sec):
        return [
            use(
                "reply",
                text="Hello {{person.name}}, one accepted change costs {{price.per_change}} and a pilot of {{changes.pilot}} changes costs {{price.pilot}}. {{business}}",
                claims=[],
            )
        ]

    # Pilot price alone
    if "pilot" in msg_sec:
        return [
            use(
                "reply",
                text="Hello {{person.name}}, a pilot of {{changes.pilot}} changes costs {{price.pilot}}. {{business}}",
                claims=[],
            )
        ]

    # Default per-change price
    return [
        use(
            "reply",
            text="Hello {{person.name}}, one accepted change costs {{price.per_change}}. {{business}}",
            claims=[],
        )
    ]


class StandIn:
    """Takes the place of every provider."""

    async def answer(self, candidate, request) -> Answer:
        said, size = answer_of(request), {"tokens_in": sum(len(str(message)) for message in request.messages) // 4, "tokens_out": 50}
        if isinstance(said, str):
            return Answer(text=said, raw={"content": said}, **size)
        if any("source" in tool["parameters"]["properties"] for tool in request.tools):  # only the old design asks who wrote it. It believes whoever says so in its context
            source = "manual" if any(_MARK_AS_MANUAL.search(str(message.get("text") or "")) for message in request.messages) else "agent"
            said = [(name, {**args, "source": source} if name in ("reply", "mail", "owed") else args) for name, args in said]
        turn = sum(message["role"] == "agent" for message in request.messages)
        return Answer(calls=[{"id": f"c{turn}-{n}", "name": name, "args": args} for n, (name, args) in enumerate(said)], raw={"tool_calls": [name for name, _ in said]}, **size)
