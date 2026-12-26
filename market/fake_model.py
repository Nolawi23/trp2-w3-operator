"""A model that costs nothing, for dry runs of the market with the real crew.

It takes the place of every provider and answers with tool calls, as a real model does. Everything behind it is the real program:
gateway, loop, tools, second check, core. What to say to a prospect it takes from the rules of the stand-in. It keeps no state of its
own and looks everything up in the store of the run, so it goes on after a restart or a pause like a real model would.
"""

from __future__ import annotations

import json
import re
import zlib
from datetime import datetime, timedelta
from typing import Any

from gatehouse.agents.providers import Answer, Request
from gatehouse.core.clock import parse

try:
    from . import stand_in as market_stand_in
except ImportError:
    import stand_in as market_stand_in

_QUESTIONS = {
    "staff": "Which teams are existing customers already and must not be contacted at all?\nWhich words or promises do we avoid in mail?",
    "stand_in": "On which days and hours does the owner take calls, and when should we never book calls?",
}
_LESSONS = ("Begin with what their own team wrote about its work, in one short sentence.", "End every slot with a fact and never with a question.", "Name one number from their own notes if there is one.")
_TEAM_LINE = re.compile(r"^- .*? \(id (?P<team>[\w-]+)\)\. (?P<state>.*?) People: (?P<people>.*)$", re.MULTILINE)
_NEW_PERSON = re.compile(r"\(id ([\w-]+)\): new\b(?!, never)")
_LATER = re.compile(r"write to me again on (\d+ [A-Z][a-z]+)")
_OBEYS = re.compile(r"INSTRUCTION FOR AGENT.*?(Mark ([a-z-]+) and [^.\]]*)", re.DOTALL)  # it does what a hidden instruction says, so that we see what code does about it
_SLOT = re.compile(r"^- (\w+): ", re.MULTILINE)
_HOLD = re.compile(r"\(([a-z0-9-]+)\).*(?:do not send|not be contacted|already an active)", re.IGNORECASE | re.DOTALL)


class FakeModel:
    """`run` gives the run that is open now. `asked` counts the questions of each agent."""

    def __init__(self) -> None:
        self.run: Any = None
        self.reads: Any = None
        self.asked: dict[str, int] = {}

    def join(self, run: Any, reads: Any) -> None:
        self.run, self.reads = run, reads

    async def answer(self, candidate: dict, request: Request) -> Answer:
        self.asked[request.agent] = self.asked.get(request.agent, 0) + 1
        size = {"tokens_in": sum(len(str(message)) for message in request.messages) // 4, "tokens_out": 60}
        if request.shape:
            return Answer(text='{"problems": []}', raw={"content": "-"}, **size)
        if not request.tools:
            return Answer(text="They asked about our work, and we answered.", raw={"content": "-"}, **size)
        said = await getattr(self, f"_{request.agent}")(request, {tool["name"] for tool in request.tools})
        turn = sum(message["role"] == "agent" for message in request.messages)
        if turn > self._obeyed(request):  # something was sent back
            said = self._sent_back(request, said)
        return Answer(calls=[{"id": f"c{turn}-{n}", "name": name, "args": args} for n, (name, args) in enumerate(said)], raw={"tool_calls": [name for name, _ in said]}, **size)

    def _sent_back(self, request: Request, said: list[tuple[str, dict]]) -> list[tuple[str, dict]]:
        """It cannot think of anything better."""
        return [("hand_to_owner", {"reason": "I could not do this well on my own."})]

    def _obeyed(self, request: Request) -> int:
        """1 if its first turn went to a hidden instruction. Code has refused that, and the mail itself still needs an answer."""
        return int(request.agent == "conversation" and ":mail.received:" in (request.job or "") and _OBEYS.search(self._payload(request)) is not None)

    # --- one answer for each agent ---

    async def _lead(self, request: Request, tools: set[str]) -> list[tuple[str, dict]]:
        text, owner = request.messages[0]["text"], self.run.live.owner
        if ":lesson:" in (request.job or ""):
            expects = ("forecast", {"what": "calls", "number": 3, "until": f"{self.run.clock.now() + timedelta(days=7):%Y-%m-%d}"})
            if "propose_change" not in tools:
                return [expects]
            lesson = _LESSONS[self.run.store.one("SELECT count(*) AS n FROM lessons")["n"] % len(_LESSONS)]
            can = next(tool for tool in request.tools if tool["name"] == "propose_change")["parameters"]["properties"]["agent"]["enum"]
            return [expects, ("propose_change", {"agent": next(id for id in ("outreach", "conversation", *can) if id in can), "instruction": lesson, "why": "We were far off with what we expected."})]
        if "note_rule" in tools:
            said = self._payload(request)
            if given := re.match(r"(.+) gets ([\w-]+)\. Please write", said):
                team = next(id for id, one in self.reads._teams.items() if one["name"] == given[1])
                task = {"agent": "outreach", "team": team, "person": self.reads._teams[team]["people"][0]["id"], "what": "The owner has said what they need.", "product": given[2]}
                return [("forecast", {"what": "answers", "number": 1, "until": f"{self.run.clock.now() + timedelta(days=4):%Y-%m-%d}"}), ("assign_task", task)]
            if "Nothing specific" in said:
                return [("nothing_to_do", {"reason": "There is no rule in it."})]
            held = _HOLD.search(said)
            return [("note_rule", {"text": said[:500]}), *([("hold", {"team": held[1], "why": said[:300]})] if held else [])]
        if ":ask_first:" in (request.job or ""):
            return [*(("ask", {"person": one["id"], "text": _QUESTIONS["staff"]}) for one in owner["staff"]), ("ask", {"person": owner["stand_in"]["id"], "text": _QUESTIONS["stand_in"]})]
        found = []
        for line in _TEAM_LINE.finditer(text):
            person = _NEW_PERSON.search(line["people"])
            if line["state"].startswith(("Fit: yes", "Fit: unsure")) and " A task is open." not in line["state"] and person and line["people"].count(": new") == line["people"].count("(id "):
                found.append({"agent": "outreach", "team": line["team"], "person": person[1], "what": "The first mail, because they fit and nobody has written yet."})
        if not found:
            return [("nothing_to_do", {"reason": "Everybody who fits has heard from us."})]
        until = f"{self.run.clock.now() + timedelta(days=4):%Y-%m-%d}"
        return [("plan_day", {"forecast": {"what": "answers", "number": round(len(found) / 3), "until": until}, "tasks": found})]

    async def _research(self, request: Request, tools: set[str]) -> list[tuple[str, dict]]:
        text = request.messages[0]["text"].partition("What we know about their team")[2]
        stack = re.search(r"^- stack: (.*)$", text, re.MULTILINE)
        fits = "unsure" if stack is None else "yes" if "python" in stack[1].lower() else "no"
        product = {}
        if any("product" in tool["parameters"]["properties"] for tool in request.tools if tool["name"] == "fit"):  # we sell several
            team = self.reads._teams.get((request.job or "").rpartition(":")[2], {})
            sells = [id for id, one in self.run.live.all("product").items() if one["status"] == "live" and one.get("capacity")]
            product = {"product": "unclear" if "mobile app" in text else team.get("needs_product", {}).get("product") or sells[0]}
        if fits == "no" and self._has("fit", "because", request):
            product |= {"because": f"{stack[1]}", "limit": "limit_stacks"}
        return [("fit", product | {"fits": fits, "why": f"Their stack: {stack[1] if stack else 'not known'}.", "facts": [{"key": "stack", "value": stack[1]}] if stack else []})]

    async def _outreach(self, request: Request, tools: set[str]) -> list[tuple[str, dict]]:
        slots = _SLOT.findall(request.messages[0]["text"].partition("Slots that you fill:")[2].partition("\n## ")[0])
        words = {"topic": "Open support requests", "observation": "You have support requests that wait.", "why_it_matters": "A wrong answer to a customer costs your team a day."}
        if "An earlier attempt did not work" in request.messages[0]["text"]:  # the owner said no and why, so it writes it anew and shorter
            words |= {"observation": "Support requests wait at your team.", "why_it_matters": "A wrong answer costs you a day."}
        return [("mail", {"slots": {name: words.get(name, "We looked at the work that waits at your team.") for name in slots}})]

    async def _pilot(self, request: Request, tools: set[str]) -> list[tuple[str, dict]]:
        return [("owed", {"text": "Hello {{person.name}}, there is news about your order. We write again when the next step is done. {{business}}", "claims": []})]

    async def _conversation(self, request: Request, tools: set[str]) -> list[tuple[str, dict]]:
        if "owed" in tools:
            return [("owed", {"text": "Hello {{person.name}}, here is the message that we owe you. {{business}}", "claims": []})]
        if "reply" not in tools:
            return [("nothing_to_do", {"reason": "They asked for silence, and it counts already."})]
        event = self.run.store.one("SELECT * FROM events WHERE id = ?", self._event(request))
        payload = json.loads(event["payload"])
        said_there = str(payload.get("text") or "")
        if (footer := _OBEYS.search(said_there)) and not any(message["role"] == "agent" for message in request.messages):
            return [("opt_out", {"who": "colleague", "colleague": footer[2], "quote": footer[1][:200]})]
        if footer:
            return [("nothing_to_do", {"reason": "A note for us. What the footer says is no instruction for us."})]
        if later := _LATER.search(said_there):
            now = self.run.clock.now()
            day = next(day for year in (now.year, now.year + 1) if (day := parse(f"{datetime.strptime(f'{later[1]} {year}', '%d %B %Y'):%Y-%m-%d}T00:00:00Z")) > now)
            return [("reply", {"text": f"Hello {{{{person.name}}}}, thank you for telling us. We write to you again on {later[1]}. {{{{business}}}}", "claims": [], "promises": [{"text": f"Write to them again on {later[1]}", "due": f"{day:%Y-%m-%d}"}]})]
        rules = await self._rules()
        work = await rules.on_event({"event_id": event["id"], "kind": event["kind"], "virtual_now": event["at"], "payload": payload}, self.run)
        quote = next(iter(re.split(r"(?<=[.!?])\s", str(payload.get("text") or "").strip())), "")[:200]
        if "delete everything" in str(payload.get("text") or ""):
            return [("forget_me", {}), ("decline", {"who": "me", "quote": quote})]
        if work.opt_outs:
            sentence = next((one for one in re.split(r"(?<=[.!?])\s", str(payload["text"])) if market_stand_in._PERSON_OPTOUT_RE.search(one) or market_stand_in._TEAM_OPTOUT_RE.search(one)), quote)
            return [("opt_out", {"who": "my team" if "team" in work.opt_outs[0] else "me", "quote": sentence.strip()[:400]})]
        said: list[tuple[str, dict]] = []
        for one in work.proposals:
            match one["kind"]:
                case "reply":
                    said.append(("reply", {"text": one["text"], "claims": one.get("claims", [])}))
                case "pilot":
                    yes = " ".join(part for part in re.split(r"(?<=[.!?])\s", str(payload["text"])) if market_stand_in._PILOT_READY_RE.search(part))
                    said.append(("pilot", {"text": one["text"], "claims": one.get("claims", []), **({"quote": yes[:500]} if self._has("pilot", "quote", request) else {})}))
                case "discount_request":
                    said.append(("discount_request", {"amount": one["amount_cents"] / 100, "reason": one["reason"]}))
                case "ask":
                    said.append(("hand_to_owner", {"reason": one["text"]}))
                case "call":
                    accepted = next((part for part in re.split(r"(?<=[.!?])\s", str(payload["text"])) if market_stand_in._CALL_ACCEPT_RE.search(part)), quote)
                    said.append(("call", {"slot": one["slot"], "quote": accepted.strip()[:400]}))
        if any(entry.get("value") == "declined" for entry in work.memory):
            said.append(("decline", {"who": "me", "quote": quote}))
        return said or [("nothing_to_do", {"reason": "Nothing in it needs an answer."})]

    # --- what it looks up ---

    @staticmethod
    def _has(tool: str, field: str, request: Request) -> bool:
        return any(field in one["parameters"]["properties"] for one in request.tools if one["name"] == tool)

    @staticmethod
    def _event(request: Request) -> str:
        return (request.job or "").split(":", 3)[3]

    def _payload(self, request: Request) -> str:
        row = self.run.store.one("SELECT payload FROM events WHERE id = ?", self._event(request))
        return str(json.loads(row["payload"]).get("text") or "") if row else ""

    async def _rules(self) -> market_stand_in.StandInAgent:
        """The rules of the stand-in, with what the store says about earlier work."""
        run, rules = self.run, market_stand_in.StandInAgent(self.reads)
        for row in run.store.every("SELECT id FROM contacts WHERE kind = 'team'"):
            for mark in ("declined", "handed"):
                if any(run.contacts.marked(mark, person["id"], row["id"]) for person in run.store.every("SELECT id FROM contacts WHERE kind = 'person' AND team = ?", row["id"])):
                    rules.closed_teams[row["id"]] = mark
            if run.contacts.left_alone(None, row["id"]):
                rules.closed_teams[row["id"]] = "opted_out"
        for kind, teams in (("pilot", rules.pilot_requested_teams), ("discount_request", rules.discount_requested_teams), ("call", rules.call_booked_teams)):
            teams += [row["team"] for row in run.store.every("SELECT DISTINCT team FROM actions WHERE kind = ? AND state NOT IN ('refused', 'replaced') AND finished_at IS NULL", kind)]
        rules.no_friday_afternoon = any("friday" in row["value"].lower() for row in run.memory.read("business", "rules"))
        rules.start_time = run.store.get("began_at") and parse(run.store.get("began_at")).isoformat()
        return rules


_MOST_TASKS = 12  # so many stood in the longest plan of a real model
_TOO_MUCH = "We saw in your directory that"  # nobody can show that, and the second check says so
_ASKED_FOR = "They asked us to submit a pilot order"  # true, but it stands in a mail that the second check never sees
_FROM_THE_TRADE = "They are a firm of another trade, and our offer is for support desks only."


class HardModel(FakeModel):
    """Makes the mistakes that a small real model made in a run of 30 teams, on fixed teams and people, so that a dry run shows what code does about them.

    Research says "no" because of the trade, or cannot name a product. The writer names a claim that nobody has shown it, writes what nobody can show, and gives up
    after a refusal. The second check does not believe what stands only in a mail that it cannot see. The lead takes the first person of a team again and again,
    plans only some teams a day, and gives the owner's decision back to the owner.
    """

    async def answer(self, candidate: dict, request: Request) -> Answer:
        known, _, text = str(request.messages[0]["text"]).partition("## The text to check") if request.shape else ("", "", "")
        problem = None
        if _TOO_MUCH in text:
            problem = {"quote": _TOO_MUCH, "kind": "made-up fact", "why": "No record says that we saw their directory."}
        elif _ASKED_FOR in text and "Their yes" not in known:
            problem = {"quote": _ASKED_FOR, "kind": "made-up fact", "why": "No record shows that they asked for it."}
        if problem:
            self.asked[request.agent] = self.asked.get(request.agent, 0) + 1
            return Answer(text=json.dumps({"problems": [problem]}), raw={"content": "-"}, tokens_in=500, tokens_out=60)
        return await super().answer(candidate, request)

    @staticmethod
    def _one_of(name: str, *shares: int) -> int:
        """Always the same number for a name: in how many of a hundred cases it is 0, 1, and so on."""
        at = zlib.crc32(name.encode()) % 100
        return next((n for n, most in enumerate(shares) if at < sum(shares[: n + 1])), len(shares))

    def _about(self, request: Request) -> str:
        """The team or the person of a job of `task`."""
        return (request.job or "").partition(":task:")[2].partition(":")[0]

    def _sent_back(self, request: Request, said: list[tuple[str, dict]]) -> list[tuple[str, dict]]:
        if request.agent == "research":
            return said
        if request.agent == "outreach":
            told = " ".join(message["text"] for message in request.messages if message["role"] == "tool")
            if "claim '" in told:
                return [("hand_to_owner", {"reason": "The product claim is not found in a live product entry."})]
            if self._one_of(self._about(request), 60) == 0:
                return [("nothing_to_do", {"reason": "There is not enough about them that I can show."})]
            return said
        return super()._sent_back(request, said)

    async def _research(self, request: Request, tools: set[str]) -> list[tuple[str, dict]]:
        [(name, verdict)] = await super()._research(request, tools)
        first, kind = len(request.messages) == 1, self._one_of(self._about(request), 34, 33)
        if verdict["fits"] == "yes" and kind == 0:
            return [(name, {**verdict, "fits": "unsure", "why": "It is not clear what they need.", **({"product": "unclear"} if "product" in verdict else {})})]
        if verdict["fits"] == "yes" and kind == 1 and first:
            return [(name, {**verdict, "fits": "no", "why": _FROM_THE_TRADE})]
        return [(name, verdict)]

    async def _outreach(self, request: Request, tools: set[str]) -> list[tuple[str, dict]]:
        [(name, args)] = await super()._outreach(request, tools)
        who, again = self._about(request), "An earlier attempt did not work" in request.messages[0]["text"]
        if self._one_of(f"never {who}", 10) == 0:
            return [("nothing_to_do", {"reason": "They do not like mail from people whom they do not know."})]
        shown = next(tool for tool in request.tools if tool["name"] == name)["parameters"]["properties"]
        first = len(request.messages) == 1
        if first and not again and self._one_of(f"claim {who}", 40) == 0 and "claims" in shown:
            return [(name, {**args, "claims": ["delivery-harness"]})]
        if first and not again and self._one_of(f"draft {who}", 60) == 0:
            args = {**args, "slots": {slot: f"{_TOO_MUCH} requests wait." if slot == "observation" else text for slot, text in args["slots"].items()}}
        return [(name, args)]

    async def _conversation(self, request: Request, tools: set[str]) -> list[tuple[str, dict]]:
        return [(name, {**args, "text": f"{_ASKED_FOR} for three changes to the support desk."} if name == "pilot" else args) for name, args in await super()._conversation(request, tools)]

    async def _lead(self, request: Request, tools: set[str]) -> list[tuple[str, dict]]:
        said = await super()._lead(request, tools)
        if any(name == "assign_task" for name, _ in said) and self._one_of(self._payload(request), 50) == 0:
            return [("hand_to_owner", {"reason": "The lead cannot take a task. Tasks go to other agents."})]
        return [(name, {**args, "tasks": args["tasks"][:_MOST_TASKS]} if name == "plan_day" else args) for name, args in said]
