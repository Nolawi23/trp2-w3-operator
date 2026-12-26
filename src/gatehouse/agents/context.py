"""What an agent sees. Its record names the sources, how much of each and what stays out. Nothing else decides about it.

Every shared fact is read here, at this moment, from the one place where it stands: prices, claims and rules from the registry,
promises, open requests and opt-outs from their own tables. Those are never shortened and never come out of a summary.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from gatehouse.agents import calls, yes
from gatehouse.agents.files import Files, harmless, outside
from gatehouse.agents.job import Job
from gatehouse.core.clock import parse
from gatehouse.core.memory import EDITS
from gatehouse.core.proposals import Aim, due_together
from gatehouse.core.text import money
from gatehouse.core.verdicts import HOUSE_RULES, calls_with
from gatehouse.registry import is_approved, rule_text

_WHOLE = ("task", "promises", "decision", "owner_rules", "offer", "approved_order", "booked_call", "their_yes")  # never shortened
_SHRINK_FIRST = ("thread", "stages", "owner_edits", "team_file", "prospect_file", "skills", "message")  # when all together is too much


def tokens_in(text: str) -> int:
    """Our own guess. The books have the real number that the provider reports."""
    return len(text) // 4 + 1


@dataclass
class Context:
    system: str
    text: str
    sources: list[dict] = field(default_factory=list)  # {id, tokens, version}, for the trace

    @property
    def tokens(self) -> int:
        return tokens_in(self.system) + tokens_in(self.text)


@dataclass
class Part:
    title: str
    text: str
    version: int | str | None = None


@dataclass
class Builder:
    files: Files
    job: Job
    record: dict
    loaded: tuple[str, ...] = ()  # skills that are there from the start
    summarize: Callable[[str], Awaitable[str]] | None = None  # for a long thread
    parts: dict[str, Part] = field(default_factory=dict)

    async def build(self) -> Context:
        limits = {source["id"]: source["max_tokens"] for source in self.record["context"]["sources"]}
        for id, most in limits.items():
            part = await self._thread(most) if id == "thread" else await self._calendar(most) if id == "calendar" else getattr(self, f"_{id}")()
            if part and part.text.strip():
                part.text = part.text if id in _WHOLE else shorten(part.text, most)
                self.parts[id] = part
        system = self._system()
        over = tokens_in(system) + sum(tokens_in(part.text) for part in self.parts.values()) - self.record["context"]["size_budget_tokens"]
        for id in _SHRINK_FIRST:
            if over > 0 and id in self.parts:
                has = tokens_in(self.parts[id].text)
                self.parts[id].text = shorten(self.parts[id].text, max(60, has - over))
                over -= has - tokens_in(self.parts[id].text)
        text = "\n\n".join(f"## {part.title}\n{part.text.strip()}" for part in self.parts.values())
        return Context(system, text, [{"source": id, "tokens": tokens_in(part.text), "version": part.version} for id, part in self.parts.items()])

    def _system(self) -> str:
        record, live = self.record, self.files.live
        lines = [f"You are the agent \"{record['role']}\" of {live.owner['business']}. {record['goal']}", "", *(f"- {line}" for line in record["instructions"])]
        lines += ["", "These rules hold always. Code enforces them:", *(f"- {rule}" for rule in record["base_rules"].values())]
        return "\n".join(lines)

    # --- the job ---

    def _task(self) -> Part:
        job, files, now = self.job, self.files, self.files.clock.now()
        who, team = files.name(job.person), files.contacts.name("team", job.team)
        about = f"{who} ({team})" if who and team else who or team or "nobody in particular"
        lines = [f"Now it is {now:%A, %Y-%m-%d %H:%M} UTC.", f"This job is about: {about}."]
        if job.kind == "mail.received":
            lines.append("Read the mail below and do everything that it needs.")
            if files.contacts.left_alone(job.person, job.team):
                lines.append("Their address is on the opt-out list already, because of this mail. Do not answer. Look only whether they also speak for others, or want their data deleted. If not, use `nothing_to_do`.")
            elif sent := [one for one in files.wrote(job.person) if one["proposal"].get("event") == job.event]:
                lines.append(f"Your answer to this mail has gone out already: \"{' '.join(sent[0]['text'].split())[:300]}\" Do only what is still missing.")
        if "step" in job.task:
            lines.append(f"Write mail {job.task['step']} of the sequence to {who}." + (f" It is about {job.task['product']}, that is decided." if job.task.get("product") else ""))
        if answers := job.task.get("answers"):
            lines.append({"promise": "Something that we promised is due. Write the one message that keeps the promise.", "decision": "The owner has decided. Write the one message that tells them.", "delivery": "There is news about their order. Write the one message that tells them."}[answers.partition(":")[0]])
        if answers and answers.startswith("promise:"):
            for made in due_together(files.store, answers.partition(":")[2]):
                lines.append(f"The promise, made on {made['made_at'][:10]}: \"{made['text']}\"" + (f", due on {made['due'][:10]}." if made["due"] else "."))
        lines += [f"{job.task['what']}"] if job.task.get("what") else []
        lines += [f"What stands below about {team} is all that the directory says."] if files.has_directory(job) else []
        lines += [f"An earlier attempt did not work: {job.task['last_time']}"] if job.task.get("last_time") else []
        return Part("Your job", "\n".join(lines))

    def _message(self) -> Part | None:
        row = self.files.store.one("SELECT * FROM events WHERE id = ?", self.job.event) if self.job.event else None
        if row is None or row["kind"] not in ("mail.received", "chat.message"):
            return None
        said = json.loads(row["payload"])
        subject, text = (value if isinstance(value := said.get(name), str) else "" for name in ("subject", "text"))
        own = self.files.their_words(row["person"], text)
        body = "\n".join(filter(None, [f"Subject: {subject}" if subject else "", own or text, "[They quote an older mail. It is left out.]" if own and own != text.strip() else ""]))
        return Part("The message to work on", outside(f"{self.files.name(row['person'])} wrote on {row['at'][:16]}", body), row["n"])

    async def _thread(self, most: int) -> Part | None:
        """The whole conversation with this person before this message. What does not fit is told by a summary."""
        now = self.files.store.one("SELECT n FROM events WHERE id = ?", self.job.event) if self.job.event else None
        messages = sorted((*self.files.heard(self.job.person, before=now["n"] if now else None), *self.files.wrote(self.job.person)), key=lambda one: one["at"])
        messages = [one for one in messages if one["theirs"] or one["proposal"].get("event") != self.job.event or not self.job.event]
        shown = [self._as_text(one) for one in messages]
        older = 0
        while older < len(shown) - 1 and sum(map(tokens_in, shown[older:])) > (most if older == 0 else most * 2 // 3):
            older += 1
        if not shown:
            return None
        if older == 0:
            return Part("Earlier messages, the oldest first", "\n\n".join(shown), messages[-1]["id"])
        told = await self._summary(messages[:older], shown[:older])
        return Part("Earlier messages, the oldest first", "\n\n".join([f"Summary of the first {older} messages (use `read_message` for one in full, ids: {', '.join(one['id'] for one in messages[:older])}):\n{told}", *shown[older:]]), messages[-1]["id"])

    def _as_text(self, one: dict) -> str:
        if one["theirs"]:
            return outside(f"{self.files.name(one['person'])} wrote on {one['at'][:16]}", f"{one['subject']}\n{self.files.their_words(one['person'], one['text']) or one['text']}")
        return f"We wrote on {one['at'][:16]}:\n{harmless(one['text'])}"

    async def _summary(self, covers: list[dict], shown: list[str]) -> str:
        """Written once for exactly these messages. Without one the thread is only shorter: nothing that counts stands here alone."""
        store, ids = self.files.store, json.dumps([one["id"] for one in covers])
        if row := store.one("SELECT text FROM summaries WHERE person = ? AND covers = ?", self.job.person, ids):
            return outside("Summary", row["text"])
        text = await self.summarize("\n\n".join(shown)) if self.summarize else ""
        if text:
            store.run("INSERT OR IGNORE INTO summaries (person, covers, text, at) VALUES (?, ?, ?, ?)", self.job.person, ids, text, self.files.clock.now().isoformat())
            self.files.office.trace.write("compacted", trigger=self.job.trigger, agent=self.job.agent, person=self.job.person, reason=f"{len(covers)} older messages are told by a summary", tokens={"before": sum(map(tokens_in, shown)), "after": tokens_in(text)})
        return outside("Summary", text) if text else "[not available]"

    # --- people ---

    def _memory(self, scope: str, *subjects: str | None) -> list[str]:
        """Only what the record may read."""
        if scope not in self.record["memory"]["reads"]:
            return []
        rows = [row for subject in dict.fromkeys(filter(None, subjects)) for row in self.files.memory.read(scope, subject)]
        return [f"- {harmless(row['key'])}: {harmless(row['value'])} (noted {(row['source_time'] or row['recorded_at'])[:10]})" for row in rows]

    def _prospect_file(self) -> Part | None:
        person = self.files.contacts.get("person", self.job.person)
        if person is None:
            return None
        marks = [f"- {text}: {mark['because']}" for what, text in (("declined", "They said no"), ("handed", "The owner has taken over")) if (mark := self.files.contacts.marked(what, self.job.person, self.job.team))]
        role = person["fields"].get("role")
        lines = [f"- {harmless(person['name'])}" + (f", {harmless(str(role))}" if role else ""), *marks, *self._memory("prospect", *self.files.contacts.same_person(self.job.person))]
        return Part("What we know about this person", "\n".join(lines))

    async def _calendar(self, most: int) -> Part | None:
        """For an answer to their mail: the call that is booked, and the free times by day. Nothing if the calendar does not answer."""
        files, job = self.files, self.job
        if job.kind != "mail.received" or job.person in files.live.own_people or files.contacts.left_alone(job.person, job.team) or not getattr(files.reads, "agents_name_times", False):
            return None
        ahead, passed = files.calls_of(job.person)
        lines = [f"A call with them was booked for {at:%A %Y-%m-%d at %H:%M} UTC. That time has passed." for at in passed[-2:]]
        lines += [f"A call with them is booked already: {at:%A %Y-%m-%d at %H:%M} UTC. If they agree to this time, there is nothing to book: confirm it and name it." for at in ahead]
        if ahead and not files.moves_the_call(job, ahead):
            lines.append("They do not ask to move it, so offer no other time.")
        elif files.no_more_calls(job.person):
            lines.append("Offer and book no further call: the owner has to talk to them. If they ask for one, use `hand_to_owner`.")
        else:
            lines += await self._free_times(tokens_in("\n".join(lines)), most, offers=True)
        return Part("The calendar", "\n".join(lines)) if lines else None

    async def _free_times(self, used: int, most: int, without: Iterable[datetime] = (), *, offers: bool = False) -> list[str]:
        """The free times by day, as long as they fit. Nothing if the calendar does not answer. `without`: times that this job has just taken.
        `offers`: for the writer, who offers no time that has passed before they answer."""
        days: dict[str, list[str]] = {}
        free = [at for at in map(parse, await self.files.read("free_slots", default=[]) or []) if at not in without]
        shown = calls.without_the_near_ones(free, self.files.clock.now()) if offers else free
        for at in shown:
            days.setdefault(f"{at:%A %Y-%m-%d}", []).append(f"{at:%H:%MZ}")
        lines = ["Free for a call, read just now, all in UTC:"] if days else []
        if len(shown) < len(free):
            lines[0] = "Free for a call, read just now, all in UTC. Times in the next 24 hours are left out. If they name one of those, try `call` with it:"
        for day, times in days.items():
            if used + tokens_in("\n".join([*lines, line := f"- {day}: {', '.join(times)}"])) > most:
                break
            lines.append(line)
        return lines

    def _team_file(self) -> Part | None:
        team = self.files.contacts.get("team", self.job.team)
        if team is None:
            return None
        fields = [f"- {harmless(str(name))}: {harmless(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))}" for name, value in team["fields"].items() if value not in (None, "", [], {})]
        roles = {id: (self.files.contacts.get("person", id) or {"fields": {}})["fields"].get("role") for id in self.files.people_of(team["id"])}
        people = [f"- {harmless(name)} (id {id})" + (f", {harmless(roles[id])}" if roles[id] else "") for id, name in self.files.people_of(team["id"]).items() if id != self.job.person]
        lines = [f"- {harmless(team['name'])} (id {team['id']})", *fields, *self._memory("prospect", team["id"]), *self._memory("work", team["id"])]
        return Part("What we know about their team", "\n".join(lines + (["Others in the team:", *people] if people else [])))

    def _promises(self) -> Part | None:
        """All of it, always. It comes from its own tables, so a summary cannot lose it."""
        store, job = self.files.store, self.job
        ids = self.files.contacts.same_person(job.person) or [job.person]
        promises = store.every(f"SELECT * FROM commitments WHERE person IN ({', '.join('?' * len(ids))}) OR team = ? ORDER BY made_at", *ids, job.team)
        lines = []
        for made in promises:
            when, state = f"due {made['due'][:10]}" if made["due"] else "no date", "kept" if made["kept_at"] else "open"
            lines.append(f"- We promised {self.files.name(made['person'])}: \"{made['text']}\" ({when}, {state})")
        for row in store.every("SELECT * FROM approvals WHERE team = ? AND (state = 'open' OR kind = 'discount_request' AND state = 'yes') ORDER BY rowid", job.team):
            if row["state"] == "open":
                lines.append(f"- Waits for the owner's decision: {json.loads(row['item'])['action']}")
            elif left := self.files.exit.approvals.discount(row["id"], job.team):
                used = " It is used in an order already." if left["order"] else ""
                lines.append(f"- The owner approved a discount of {money(left['cents'], left['currency'])} for this team. Write {{{{approved.{row['id']}}}}} to name it.{used}")
        for call in store.every(f"SELECT text FROM actions WHERE kind = 'call' AND state = 'done' AND finished_at IS NULL AND (team = ? OR person IN ({', '.join('?' * len(ids))}))", job.team, *ids):
            lines.append(f"- In the calendar: {call['text']}")
        for row in store.every("SELECT kind, name FROM contacts WHERE left_alone_since IS NOT NULL AND (kind = 'team' AND id = ? OR kind = 'person' AND (team = ? OR id = ?))", job.team, job.team, job.person):
            lines.append(f"- {harmless(row['name'])} asked to be left alone{' (the whole team)' if row['kind'] == 'team' else ''}. We never write there, and we do not speak about it.")
        return Part("Promises, open requests and opt-outs", "\n".join(lines))

    # --- the owner ---

    def _owner_profile(self) -> Part:
        owner = self.files.live.owner
        people = [f"- {person['name']} (id {person['id']}), {role}" for person, role in ((owner["owner"], "the owner"), (owner.get("stand_in"), "stands in while the owner is away"), *((one, "staff") for one in owner["staff"])) if person]
        lines = [f"{owner['business']}. {owner.get('about', '')}".strip(), f"Tone: {owner['tone']}", f"A call lasts {owner['call_minutes']} minutes.", "Our own people:", *people]
        return Part("The owner", "\n".join(lines), owner["version"])

    def _asked(self) -> Part | None:
        """Without it an agent asks the same again: it never sees its earlier jobs."""
        if self.job.kind in ("plan", "lesson"):
            return None
        asked: dict[tuple[str, str], dict[str, None]] = {}
        for one in self.files.asked():
            asked.setdefault((one["person"], "answered" if one["answered"] else "no answer yet"), {})[one["question"]] = None
        lines = [f"- {self.files.name(person)}, {state}: {' | '.join(map(harmless, all_of))}" for (person, state), all_of in asked.items()]
        return Part("What we asked the owner's own people already. Ask nobody the same again", "\n".join(lines))

    def _owner_rules(self) -> Part:
        live = self.files.live
        lines = [f"{id}. {rule_text(live, id)}" for id in sorted(live.all("rule"))]
        told = self.files.memory.read(*HOUSE_RULES)
        lines += ["What the owner's people told us, and what counts just as much:", *(f"- {harmless(row['value'])}" for row in told)] if told else []
        return Part("Rules of the owner", "\n".join(lines), sum(rule["version"] for rule in live.all("rule").values()))

    def _owner_edits(self) -> Part | None:
        rows = self.files.memory.read(*EDITS)[-10:]
        return Part("What the owner changed or refused in other mails. Learn the style. The facts in them are about others, so never use them", "\n".join(f"- {harmless(row['value'])}" for row in rows))

    def _goal(self) -> Part:
        numbers = self.numbers(self.files)
        goal = self.files.live.owner["goal"]
        lines = [f"{goal['text']} (measure: {goal['measure']})", f"So far: {numbers['calls']} of {goal['target']}. Day {numbers['day']} of {numbers['days']}. At this pace: {numbers['pace']:g} at the end."]
        lines += [f"Expected: {row['what']}: {row['number']:g} until {row['until']}" for row in self.files.store.every("SELECT * FROM forecasts ORDER BY rowid DESC LIMIT 5")]
        return Part("The goal", "\n".join(lines), self.files.live.owner["version"])

    @staticmethod
    def numbers(files: Files) -> dict[str, Any]:
        """Where we stand, counted from the store."""
        goal, now = files.live.owner["goal"], files.clock.now()
        begun = parse(files.store.get("began_at") or now)
        days, gone = goal["weeks"] * 7, max((now - begun) / timedelta(days=1), 0)
        calls = files.store.one("SELECT count(*) AS n FROM actions WHERE kind = 'call' AND state = 'done' AND finished_at IS NULL")["n"]
        return {"calls": calls, "target": goal["target"], "day": min(int(gone) + 1, days), "days": days, "gone": gone / days, "pace": round(calls / gone * days, 1) if gone >= 1 else float(calls)}

    def _stages(self) -> Part:
        """Every team in one line, for the plan. Whom it can choose stands first. The lines get shorter until all of them fit:
        observed, the cut in the middle of a long list took out six teams, and two that fitted never got a mail."""
        most = next(source["max_tokens"] for source in self.record["context"]["sources"] if source["id"] == "stages")
        choices = self.files.choices() if self.job.kind == "plan" else {}
        for width in (200, 120, 60, 0):
            text = "\n".join(self._team_lines(choices, width))
            if tokens_in(text) <= most:
                break
        return Part("The teams", text)

    def _team_lines(self, openings: dict[str, list[str]], width: int) -> list[str]:
        """`width`: how much of the directory stands in a line, and more or less how much of a reason."""
        store, contacts, lines = self.files.store, self.files.contacts, []
        stages = {row["person"]: row["stage"] for row in store.every("SELECT person, stage FROM stages")}
        teams = {row["id"]: row for row in store.every("SELECT id, name FROM contacts WHERE kind = 'team' ORDER BY rowid")}
        for team in (teams[id] for id in dict.fromkeys([*openings, *teams])):
            quiet = contacts.left_alone(None, team["id"]) or next((f"{text}: {mark['because']}" for what, text in (("hold", "on hold"), ("handed", "the owner has it"), ("declined", "said no")) if (mark := contacts.marked(what, None, team["id"]))), None)
            names = self.files.people_of(team["id"])
            known_people = {id: names[id] for id in dict.fromkeys([*openings.get(team["id"], ()), *names])}  # in the order in which the plan can choose them
            people = [f"{harmless(name)} (id {id}): {stages.get(id, 'new')}" + (", never write there" if contacts.left_alone(id, None) else "") for id, name in known_people.items()]
            known = self.files.memory.read("prospect", team["id"], "fit")
            asked = store.one("SELECT 1 FROM jobs WHERE team = ? AND kind = 'task' AND state != 'done'", team["id"])
            fields = "; ".join(f"{name} {value}" for name, value in (contacts.get("team", team["id"]) or {"fields": {}})["fields"].items() if isinstance(value, (str, int, float)))[:width]
            can = f" Can get a first mail: {', '.join(f'{harmless(self.files.name(id))} (id {id})' for id in openings[team['id']])}." if team["id"] in openings else ""
            fit = harmless(known[0]["value"]) if known else "not looked at yet"
            state = quiet or (f"Closed: {fit}" if self.files.closed(team["id"]) else f"Fit: {fit}")
            state = state if width == 200 or len(state) <= width + 80 else f"{state[:width + 80].rstrip()}..."
            tried = "".join(f" No mail came of it on {one['at'][:10]} for {harmless(self.files.name(one['person']))}: {harmless(one['why'][:width + 60])}" for one in self.files.tries(team["id"])[-2:] if one["person"]) if team["id"] in openings else ""
            lines.append(f"- {harmless(team['name'])} (id {team['id']}). {state}. {harmless(fields)}{' A task is open.' if asked else ''}{tried}{can} People: {'; '.join(people) or 'nobody known'}")
        return lines

    # --- the offer ---

    def _products(self) -> list[dict]:
        return [product for product in self.files.live.all("product").values() if product["status"] == "live"]

    def _offer(self) -> Part:
        live, lines = self.files.live, []
        for product in self._products():
            offer = live.get("offer", product["id"])
            lines.append(f"{product['id']}: {offer['text']}")
            for price in live.all("price").values():
                if price["product"] == product["id"]:
                    note = "" if is_approved(price) else " (not approved yet)"
                    lines.append(f"- {{{{price.{price['id']}}}}} is {money(price['cents'], product['currency'])} today, for one {price['unit']}" + (f" with {{{{changes.{price['id']}}}}} = {price['changes']} changes" if price["changes"] > 1 else "") + note)
            lines += [f"- If they say \"{one['they_say']}\": {', '.join(one['answer_with'])}" for one in product.get("objections", ())]
        limits = {limit["sentence"] for product in self._products() for limit in product["limits"]}
        lines += [f"- {{{{{id}}}}} writes: {t['text']}" for id, t in live.all("template").items() if t["kind"] == "sentence" and id not in limits]
        lines += ["- {{business}}, {{owner.name}}, {{person.name}} and {{team.name}} write the names.", "- {{evidence}} writes the files that show the claims you name, with a link."]
        lines += self._quoted_before()
        return Part("The offer. Write the placeholders, code fills in the amounts", "\n".join(lines), sum(price["version"] for price in live.all("price").values()))

    def _quoted_before(self) -> list[str]:
        """An amount in an earlier mail to this team that is not today's price any more."""
        live, lines = self.files.live, []
        for action in self.files.store.every("SELECT versions, done_at FROM actions WHERE state IN ('done', 'unknown') AND team = ? AND kind IN ('mail', 'reply', 'owed') ORDER BY id", self.job.team):
            for name, version in json.loads(action["versions"] or "{}").items():
                kind, _, id = name.partition(" ")
                today = live.get("price", id) if kind == "price" else None
                if today is None or today["version"] == version or (old := self._price_then(id, version)) is None or old["cents"] == today["cents"]:
                    continue
                currency = live.get("product", today["product"])["currency"]
                lines.append(f"- On {(action['done_at'] or '')[:10]} we wrote {money(old['cents'], currency)} per {old['unit']} to this team. Today it is {money(today['cents'], currency)}. Only today's price counts. Keeping the old one is a discount.")
        return list(dict.fromkeys(lines))

    def _price_then(self, id: str, version: int) -> dict | None:
        in_file = self.files.live.files.get("price", id)
        if in_file and in_file["version"] == version:
            return in_file
        row = self.files.store.one("SELECT data FROM entries WHERE kind = 'price' AND id = ? AND version = ?", json.dumps(id), version)
        return json.loads(row["data"]) if row else None

    def _claims(self) -> Part:
        lines = [f"- {claim['id']}: {claim['text']}" for product in self._products() for claim in product["claims"]]
        return Part("What we can show. Name the id in `claims`", "\n".join(lines), sum(product["version"] for product in self._products()))

    def _limits(self) -> Part:
        live = self.files.live
        lines = [f"- {{{{{limit['sentence']}}}}} writes: {(live.get('template', limit['sentence']) or {'text': limit['text']})['text']}" for product in self._products() for limit in product["limits"]]
        return Part("What we cannot claim. Never say otherwise, and use the sentence when they ask", "\n".join(lines), sum(product["version"] for product in self._products()))

    def _template(self) -> Part | None:
        if "step" not in self.job.task:
            return None
        lines, version = [], 0
        for id, template in self.files.templates(self.job).items():
            version = max(version, template["version"])
            lines += [f"Template {id}:", f"Subject: {template['subject']}", template["body"].strip(), "Slots that you fill:" if template["slots"] else "It has no slots. Call `mail` with empty slots.", *(f"- {name}: {what}" for name, what in template["slots"].items())]
        return Part("The approved mail. Everything outside the slots stays as it is", "\n".join(lines), version)

    def _approved_order(self) -> Part | None:
        rows = self.files.store.every("SELECT * FROM actions WHERE kind = 'pilot' AND team = ? AND state NOT IN ('replaced') ORDER BY id DESC LIMIT 3", self.job.team)
        states = {"done": "ordered", "refused": "not ordered", "waiting": "waits for the owner", "saved": "being ordered", "approved": "being ordered", "sending": "being ordered", "unknown": "perhaps ordered"}
        return Part("Their orders", "\n".join(f"- Pilot {json.loads(row['proposal'])['number']}, {states[row['state']]}{', finished' if row['finished_at'] else ''}: {self._order_text(row)}" for row in rows))

    def _order_text(self, row: Any) -> str:
        return row["text"]

    def _booked_call(self) -> Part | None:
        """The calls with this team, written by code. `accepted` are those of a job that is still at work."""
        calls = calls_with(self.files.office, Aim("", "", self.job.person, self.job.team), self.job.task.get("accepted", ()))
        lines = [f"- With {harmless(self.files.name(person))}: {parse(at):%A}, {parse(at).day} {parse(at):%B %Y, %H:%M} UTC. State: {state}" for person, at, state in calls]
        return Part("Our calls with them", "\n".join(lines)) if lines else None

    def _their_yes(self) -> Part | None:
        """The words of a customer that order a pilot. Code has found them in the saved mail, and only the sentences that order come along."""
        quote = self.job.task.get("quote")
        said = self.files.their_yes(self.job.team, quote) if quote else None
        if said is None or said["taken_back"] or yes.no_order(said["text"], quote, self.files.live.own_people.values()):
            return None
        return Part("Their yes to an order, found by code in their mail", outside(f"{self.files.name(said['person'])} wrote on {said['at'][:16]}", yes.that_order(said["text"], quote)))

    def _delivery(self) -> Part | None:
        rows = self.files.store.every("SELECT * FROM events WHERE kind = 'delivery.updated' AND json_extract(payload, '$.team') = ? ORDER BY n DESC LIMIT 5", self.job.team)
        told = [{name: value for name, value in json.loads(row["payload"]).items() if name not in ("team", "delivery_id")} | {"at": row["at"][:16]} for row in rows]
        return Part("What the delivery service says, the newest first", outside("The delivery service", "\n".join(json.dumps(one, ensure_ascii=False) for one in told))) if told else None

    def _decision(self) -> Part | None:
        what, _, id = self.job.task.get("answers", "").partition(":")
        row = self.files.exit.approvals.get(id) if what == "decision" else None
        if row is None or row["state"] not in ("yes", "no"):
            return None
        event = self.files.store.one("SELECT payload FROM events WHERE id = ?", row["event"])
        comment = json.loads(event["payload"]).get("comment") if event else None
        lines = [f"{self.files.live.own_people.get(row['by'], row['by'])} said {row['state']} to: {json.loads(row['item'])['action']}."]
        lines += [f"In their words: \"{harmless(str(comment))}\""] if comment else []
        if row["kind"] == "discount_request":
            lines.append(f"Name the discount with {{{{approved.{id}}}}}. It comes off one order." if row["state"] == "yes" else "So the price stays as it is. Do not name the amount that they asked for.")
        return Part("The decision", "\n".join(lines))

    def _skills(self) -> Part | None:
        live, named = self.files.live, [self.files.live.get("skill", id) for id in self.record["skills"]]
        lines = [f"### {skill['id']}\n{skill['text']}" for id in self.loaded if (skill := live.get("skill", id))]
        lines += ["More, for `load_skill`:", *(f"- {skill['id']}: {skill['when']}" for skill in named if skill and skill["id"] not in self.loaded)] if any(skill and skill["id"] not in self.loaded for skill in named) else []
        return Part("Know-how", "\n".join(lines))


def shorten(text: str, most: int) -> str:
    """The beginning and, a bit less, the end. The marks around words from outside stay."""
    if tokens_in(text) <= most:
        return text
    room = max(most * 4 - 60, 40)
    head, tail = text[: room * 2 // 3], text[len(text) - room // 3 :]
    cut = f"{head}\n[... shortened ...]\n{tail}"
    return cut if cut.count("<<<") == cut.count(">>>") else cut + "\n>>>" if cut.count("<<<") > cut.count(">>>") else "<<<\n" + cut
