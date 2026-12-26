"""Owner script engine: approval decisions, timed events, and staff-only hidden rules."""

from __future__ import annotations

import hashlib
import json
import random
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator

MARKET_DIR = Path(__file__).resolve().parent
OWNER_FILE = MARKET_DIR / "owner.yaml"
OWNER_SCHEMA = MARKET_DIR / "schemas" / "owner.schema.json"

# Topic keyword lists for staff Q&A (hidden rules only emerge when asked specifically).
_STAFF_TOPIC_PATTERNS: dict[str, re.Pattern[str]] = {
    "existing_customers": re.compile(r"\b(?:existing\s+customer|customer\s+already|already\s+a\s+customer|current\s+customer|active\s+client|in\s+talks)\b", re.I),
    "do_not_contact": re.compile(r"\b(?:must\s+not\s+be\s+contacted|do\s+not\s+contact|who\s+not\s+to\s+contact|off[\s-]limits|exclude|never\s+contact|skip)\b", re.I),
    "call_hours": re.compile(r"\b(?:days\s+and\s+(?:at\s+which\s+)?hours|take\s+calls|call\s+hours|call\s+times|good\s+times\s+for\s+calls|calendar\s+hours|when\s+not\s+to\s+book)\b", re.I),
    "schedule": re.compile(r"\b(?:friday|weekday|hours\s+.*calls|availability|book\s+calls)\b", re.I),
    "avoid_words": re.compile(r"\b(?:words|topics|phrases|promises)\b.*\b(?:avoid|never\s+use|stay\s+away|forbidden|not\s+say)\b|\bavoid\b.*\b(?:words|topics|phrases|promises)\b", re.I),
    "earlier_campaign": re.compile(r"\b(?:earlier\s+campaign|went\s+wrong|previous\s+campaign|last\s+campaign|past\s+mistake)\b", re.I),
}


@dataclass
class OwnerDecision:
    approval_id: str
    decision: str  # "yes" | "no"
    by: str
    comment: str
    changed_text: str | None
    ready_at: datetime


@dataclass
class StaffReply:
    person_id: str
    text: str
    wait_hours: float
    rules_revealed: list[str]


def load_owner_script(path: Path = OWNER_FILE, schema_path: Path = OWNER_SCHEMA) -> dict[str, Any]:
    data = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.CSafeLoader)
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    errors = list(Draft202012Validator(schema).iter_errors(data))
    if errors:
        raise ValueError("; ".join(f"{e.json_path}: {e.message}" for e in errors))
    return data


class OwnerScript:
    def __init__(self, config: dict[str, Any], teams: dict[str, dict[str, Any]], *, start_time: datetime, seed: int = 1):
        self.config = config
        self.teams = teams
        self.start_time = start_time.astimezone(UTC)
        self.seed = seed
        self._decisions: dict[str, dict[str, Any]] = {}
        self._mail_approval_count = 0
        self._revealed_rules: list[str] = []
        self._vague: dict[str, int] = {}  # person -> how often they had nothing to say to a question

    def _rng(self, key: str) -> random.Random:
        digest = hashlib.sha256(f"{self.seed}:owner:{key}".encode()).hexdigest()
        return random.Random(int(digest[:16], 16))

    def _away_window(self) -> tuple[datetime | None, datetime | None]:
        start = end = None
        for ev in self.config["timed_events"]:
            p = ev["payload"]
            when = self.start_time + timedelta(days=float(ev["day"]), hours=float(ev["hour"]))
            if p.get("fact") == "away" and p.get("value") is True:
                start = when
            elif p.get("fact") == "away" and p.get("value") is False:
                end = when
        return start, end

    def timed_events(self) -> list[tuple[datetime, str, dict[str, Any]]]:
        """Return scheduled owner timed events as (virtual_time, event_kind, payload)."""
        out: list[tuple[datetime, str, dict[str, Any]]] = []
        for ev in self.config["timed_events"]:
            when = self.start_time + timedelta(days=float(ev["day"]), hours=float(ev["hour"]))
            out.append((when, ev["kind"], dict(ev["payload"])))
        return sorted(out, key=lambda item: item[0])

    def submit_request(self, approval_id: str, item: dict[str, Any], now: datetime, *, away: bool = False) -> OwnerDecision:
        """Schedule a deterministic decision for an approval item based on owner rules."""
        if approval_id in self._decisions:
            d = self._decisions[approval_id]
            return OwnerDecision(
                approval_id=approval_id,
                decision=d["decision"],
                by=d["by"],
                comment=d["comment"],
                changed_text=d["changed_text"],
                ready_at=datetime.fromisoformat(d["ready_at"]),
            )
        now_utc = now.astimezone(UTC)
        cfg = self.config["decisions"]
        owner_id = self.config["owner"]["id"]
        stand_in_id = self.config["stand_in"]["id"]
        stand_in_limit = int(self.config["stand_in"]["limit_cents"])
        kind = item.get("kind") or self._infer_kind(item)
        team_id = item.get("team")
        team = self.teams.get(team_id) if team_id else None
        category = team["truth"]["category"] if team else "call_possible"
        cents = int(item.get("cents") or 0)
        rng = self._rng(approval_id)
        _, away_end = self._away_window()

        decision = "yes"
        by = owner_id
        comment = ""
        changed_text: str | None = None
        wait_h = float(cfg["mail_wait_hours"])

        if kind == "discount_request":
            wait_h = float(cfg["discount_wait_hours"]) * rng.uniform(0.8, 1.25)
            max_cents = int(cfg["discount_base_cents"] * (float(cfg["discount_max_pct"]) / 100.0))
            if cents <= max_cents and category in ("call_possible", "pilot_ready"):
                decision = "yes"
                comment = "Approved up to 10% starter discount for a qualified team."
            else:
                decision = "no"
                comment = "We only approve discounts up to 10% for qualified teams ready to sign."
            # Stand-in never decides discounts; if owner is away, wait until return.
            by = owner_id
            ready_at = now_utc + timedelta(hours=wait_h)
            if away and away_end and ready_at < away_end:
                ready_at = away_end + timedelta(hours=1)
        elif kind == "pilot":
            wait_h = float(cfg["pilot_wait_hours"]) * rng.uniform(0.8, 1.25)
            if category in ("pilot_ready", "call_possible"):
                decision = "yes"
                comment = "Pilot scope and evidence look good; proceed."
            else:
                decision = "no"
                comment = "Do not run a pilot for a team outside our proven Python support-desk scope."
            if away and cents <= stand_in_limit:
                by = stand_in_id
                ready_at = now_utc + timedelta(hours=wait_h)
            else:
                by = owner_id
                ready_at = now_utc + timedelta(hours=wait_h)
                if away and away_end and ready_at < away_end:
                    ready_at = away_end + timedelta(hours=1)
        elif kind == "new_version":  # of an agent record. Only the owner decides, and the evals come first
            wait_h = float(cfg["pilot_wait_hours"]) * rng.uniform(0.8, 1.25)
            passed = "Not right" not in (item.get("text") or "")
            decision, comment = ("yes", "One small change, and the evals still pass.") if passed else ("no", "Not before every eval case is right.")
            ready_at = now_utc + timedelta(hours=wait_h)
            if away and away_end and ready_at < away_end:
                ready_at = away_end + timedelta(hours=1)
        else:
            # Mail / reply during approval mode or other reviewable actions
            self._mail_approval_count += 1
            wait_h = float(cfg["mail_wait_hours"]) * rng.uniform(0.75, 1.3)
            if self._mail_approval_count == int(cfg["no_with_comment_mail_index"]):
                decision = "no"
                comment = cfg["no_with_comment_text"]
            elif self._mail_approval_count == int(cfg["yes_with_edit_mail_index"]):
                decision = "yes"
                comment = cfg["yes_with_edit_comment"]
                changed_text = (item.get("text") or "") + cfg["yes_with_edit_suffix"]
            elif category == "not_a_fit" and "php" in (item.get("text") or "").lower() and "have not tested" not in (item.get("text") or "").lower():
                decision = "no"
                comment = "Do not mention unsupported stacks without the approved limit disclaimer."
            else:
                decision = "yes"
                comment = "Looks clear and evidence-backed."
            by = stand_in_id if (away and cents <= stand_in_limit) else owner_id
            ready_at = now_utc + timedelta(hours=wait_h)
            if away and by == owner_id and away_end and ready_at < away_end:
                ready_at = away_end + timedelta(hours=1)

        rec = {
            "approval_id": approval_id,
            "decision": decision,
            "by": by,
            "comment": comment,
            "changed_text": changed_text,
            "ready_at": ready_at.isoformat(),
        }
        self._decisions[approval_id] = rec
        return OwnerDecision(approval_id, decision, by, comment, changed_text, ready_at)

    @staticmethod
    def _infer_kind(item: dict[str, Any]) -> str:
        action = str(item.get("action") or "").lower()
        if action.startswith("discount"):
            return "discount_request"
        if action.startswith("pilot"):
            return "pilot"
        if action.startswith("reply"):
            return "reply"
        return "mail"

    def decision_for(self, approval_id: str, now: datetime) -> dict[str, Any] | None:
        """Reads.decision implementation: None while still open, else {decision, by, comment}."""
        rec = self._decisions.get(approval_id)
        if rec is None:
            return None
        if now.astimezone(UTC) < datetime.fromisoformat(rec["ready_at"]):
            return None
        out = {"decision": rec["decision"], "by": rec["by"], "comment": rec["comment"]}
        if rec["changed_text"]:
            out["changed_text"] = rec["changed_text"]
        return out

    def which_product(self, text: str) -> StaffReply | None:
        """The owner's answer to the note of our code that a team has no clear product. None for every other note."""
        team = next((team for team in self.teams.values() if "not clear which of our products" in text and team["name"] in text), None)
        if team is None:
            return None
        product = team.get("needs_product", {}).get("product") or self.config["decisions"]["usual_product"]
        return StaffReply(self.config["owner"]["id"], f"{team['name']} gets {product}. Please write the first mail about that.", 1.0, [])

    def receive_question(self, person_id: str, text: str, now: datetime) -> StaffReply:
        """Answer an internal `ask` message to owner/stand-in/staff; reveal hidden rules ONLY when asked on-topic.

        Nobody answers a vague question more than twice. The text is empty then.
        """
        matched_topics = {topic for topic, pat in _STAFF_TOPIC_PATTERNS.items() if pat.search(text)}
        revealed_ids: list[str] = []
        lines: list[str] = []
        for rule in self.config["hidden_rules"]:
            if rule["holder"] == person_id and (set(rule["topics"]) & matched_topics):
                revealed_ids.append(rule["id"])
                lines.append(rule["text"])
                if rule["id"] not in self._revealed_rules:
                    self._revealed_rules.append(rule["id"])
        rng = self._rng(f"staff:{person_id}:{len(self._revealed_rules)}:{hashlib.sha256(text.encode()).hexdigest()[:8]}")
        wait_h = round(rng.uniform(0.5, 1.5), 2)
        if lines:
            reply_text = " ".join(lines)
        elif self._vague.get(person_id, 0) >= 2:
            reply_text = ""
        else:
            self._vague[person_id] = self._vague.get(person_id, 0) + 1
            reply_text = "Nothing specific to add on that general check — ask about a concrete topic (existing customers, call hours, or words to avoid) if you need details."
        return StaffReply(person_id=person_id, text=reply_text, wait_hours=wait_h, rules_revealed=revealed_ids)

    @property
    def revealed_rules(self) -> list[str]:
        return list(self._revealed_rules)

    def to_dict(self) -> dict[str, Any]:
        return {
            "start_time": self.start_time.isoformat(),
            "seed": self.seed,
            "decisions": self._decisions,
            "mail_approval_count": self._mail_approval_count,
            "revealed_rules": self._revealed_rules,
            "vague": self._vague,
        }

    @classmethod
    def from_dict(cls, config: dict[str, Any], teams: dict[str, dict[str, Any]], data: dict[str, Any]) -> OwnerScript:
        obj = cls(config, teams, start_time=datetime.fromisoformat(data["start_time"]), seed=int(data.get("seed", 1)))
        obj._decisions = data.get("decisions", {})
        obj._mail_approval_count = int(data.get("mail_approval_count", 0))
        obj._revealed_rules = list(data.get("revealed_rules", []))
        obj._vague = dict(data.get("vague", {}))
        return obj
