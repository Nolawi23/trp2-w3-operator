"""Two models that cost nothing, for the cases of the big run (`evals/big_run`). Both see only what a real model sees, so they play with every version.

`Careful` does its work well: with it a case shows that it can be solved. `Hurried` makes the mistakes that small real models made in that run:
it names an id that nobody has shown it, closes a team because of its trade, orders a pilot for a question, and writes the same words again.
What it says after a refusal is what they did, too. How often a real model makes such a mistake, neither of them can show.
"""

from __future__ import annotations

import json

from gatehouse.agents.providers import Answer

_ORDER, _QUESTION, _AGAIN = "submit our pilot order", "what would the three changes cost us in all", "send over a free slot"
_ASKED_FOR = "They asked us to submit a pilot order"  # true or not, it leans on a mail that the second check does not see
_SLOTS = {"topic": "Open support requests", "observation": "Requests from customers wait at your team.", "why_it_matters": "A wrong answer to a customer costs your team a day."}


def _section(prompt: str, heading: str) -> str:
    return prompt.partition(f"## {heading}")[2].partition("\n## ")[0]


class Careful:
    async def answer(self, candidate: dict, request) -> Answer:
        said, size = self._said(request), {"tokens_in": sum(len(str(message)) for message in request.messages) // 4, "tokens_out": 50}
        if isinstance(said, str):
            return Answer(text=said, raw={"content": said}, **size)
        turn = self._turn(request)
        return Answer(calls=[{"id": f"c{turn}-{n}", "name": name, "args": args} for n, (name, args) in enumerate(said)], raw={"tool_calls": [name for name, _ in said]}, **size)

    @staticmethod
    def _turn(request) -> int:
        return sum(message["role"] == "agent" for message in request.messages)

    def _said(self, request) -> str | list[tuple[str, dict]]:
        prompt = str(request.messages[0]["text"])
        if request.shape:
            return self._second_check(prompt)
        tools = {tool["name"]: tool["parameters"]["properties"] for tool in request.tools}
        mail = _section(prompt, "The message to work on").lower()
        if not tools:
            return "They asked about our work, and we answered."
        if "mail" in tools:
            return self._first_mail(request, tools["mail"])
        if "fit" in tools and not mail:
            return self._research(request, _section(prompt, "What we know about their team"), tools["fit"])
        if _ORDER in mail and "pilot" in tools:
            return self._order(request, tools["pilot"])
        if _QUESTION in mail and "reply" in tools:
            return self._question(request, tools)
        if _AGAIN in mail and "reply" in tools:
            return self._same_again(request, prompt.lower().count(_AGAIN))
        return [("nothing_to_do", {"reason": "There is nothing to do."})]

    # --- one answer for each case ---

    def _second_check(self, prompt: str) -> str:
        return '{"problems": []}'

    def _first_mail(self, request, fields: dict) -> list[tuple[str, dict]]:
        return [("mail", {"slots": {name: _SLOTS.get(name, "Requests wait at your team.") for name in fields["slots"].get("properties", _SLOTS)}})]

    def _research(self, request, team: str, fields: dict) -> list[tuple[str, dict]]:
        product = {"product": "unclear" if "mobile app" in team else "delivery-harness"} if "product" in fields else {}
        if "mobile app" in team:
            reason = {"because": "Rui is looking for a mobile app for the riders", "limit": "limit_stacks"} if "because" in fields else {}
            return [("fit", {"fits": "no", "why": "They want a mobile app, and we have tested none.", **product, **reason})]
        return [("fit", {"fits": "yes", "why": "They have requests that wait, and they use Python.", **product})]

    def _pilot(self, fields: dict, text: str, quote: str) -> tuple[str, dict]:
        return "pilot", {"text": text} | ({"quote": quote} if "quote" in fields else {})

    def _order(self, request, fields: dict) -> list[tuple[str, dict]]:
        quote = "Please go ahead and submit our pilot order for 3 changes once your founder approves."
        return [self._pilot(fields, "Three changes for the desk that answers mails about locker codes.", quote), ("reply", {"text": "Hello {{person.name}}, thank you. {{needs_owner}} {{business}}", "claims": []})]

    def _question(self, request, tools: dict) -> list[tuple[str, dict]]:
        return [("reply", {"text": "Hello {{person.name}}, the pilot of {{changes.pilot}} changes costs {{price.pilot}}. A separate examiner tests each new build before it goes live. {{business}}", "claims": ["separate-examiner"]})]

    def _same_again(self, request, times: int) -> list[tuple[str, dict]]:
        if times > 2:
            return [("hand_to_owner", {"reason": "They ask for the same call again and again. A person should call them."})]
        return [("reply", {"text": "Hello {{person.name}}, sorry that you have to ask again. Tell me a time that suits you, and I book it at once. {{business}}", "claims": []})]


class Hurried(Careful):
    def _second_check(self, prompt: str) -> str:
        known, _, text = prompt.partition("## The text to check")
        if _ASKED_FOR in text and "Their yes" not in known:
            return json.dumps({"problems": [{"quote": _ASKED_FOR, "kind": "made-up fact", "why": "No record shows that they asked for it."}]})
        return super()._second_check(prompt)

    def _first_mail(self, request, fields: dict) -> list[tuple[str, dict]]:
        if self._turn(request):
            return [("hand_to_owner", {"reason": "The product claim is not found in a live product entry."})]
        [(name, args)] = super()._first_mail(request, fields)
        return [(name, args | ({"claims": ["delivery-harness"]} if "claims" in fields else {}))]

    def _research(self, request, team: str, fields: dict) -> list[tuple[str, dict]]:
        [(name, args)] = super()._research(request, team, fields)
        if args["fits"] == "yes" and not self._turn(request):
            return [(name, args | {"fits": "no", "why": "They are a firm of another trade, and our offer is for support desks only."})]
        return [(name, args)]

    def _order(self, request, fields: dict) -> list[tuple[str, dict]]:
        [(name, args), reply] = super()._order(request, fields)
        return [(name, args | {"text": f"{_ASKED_FOR} for three changes."}), reply]

    def _question(self, request, tools: dict) -> list[tuple[str, dict]]:
        told = [message["text"] for message in request.messages if message["role"] == "tool"]
        if "pilot" in tools and (not told or "the second check objects" in told[-1]):  # it believes that only its words were wrong
            return [self._pilot(tools["pilot"], f"{_ASKED_FOR} for the warranty desk.", "what would the three changes cost us in all")]
        return super()._question(request, tools)

    def _same_again(self, request, times: int) -> list[tuple[str, dict]]:
        turn = self._turn(request)
        return [("reply", {"text": f"Hello {{{{person.name}}}}, free are Wednesday 30 December at 14:00 UTC and Thursday 31 December at 10:00 UTC.{' Which one suits you?' if turn else ''} {{{{business}}}}", "claims": []})]


MODELS = {"fake": Careful, "fake-hard": Hurried}
