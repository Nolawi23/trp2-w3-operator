"""Writes RULES.md and OFFER.md from the registry. Run it after every change in registry/."""

from __future__ import annotations

from pathlib import Path

from gatehouse import registry
from gatehouse.config import REGISTRY_DIR, REPO_ROOT
from gatehouse.core.text import money

HOW = {
    "never_contact": (
        "Checked before every mail, reply and call, and again just before sending. No approval unlocks it. "
        "While a newer mail from them is still unread, nothing leaves to them or their team, because it may ask us to stop. "
        "A clear phrase in the subject or the text counts at once, without a model. The conversation agent finds what is said in other words."
    ),
    "follow_up_gap": (
        "Checked before every mail of a sequence, and again just before sending. The gap counts from our last mail to this person, "
        "for any product and in any campaign. Everybody with the same address is one person."
    ),
    "max_per_week": "Counted before every action of these kinds, and again just before sending.",
    "contact_filter": "Checked against the fields of the team before every contact. If we do not know the field, the action waits.",
    "needs_approval": "The action waits until the owner says yes to its exact text, amount and team.",
    "needs_evidence": "A text goes back to the agent if a claim has no evidence file or was shown for another commit than the live one. A second model reads every text before it leaves and looks for statements that no named claim covers. It can miss one.",
    "price_source": "An agent writes a placeholder. Code fills in the live price just before sending. A list of patterns stops typed amounts, and a second model looks for the wordings that the list lets through. Together they can still miss one.",
    "approval_mode": "While it is on, these kinds wait for a yes when an agent wrote them. Mail to the owner's own people does not wait.",
    "stand_in_limit": "A yes from the stand-in counts only while the owner is away, up to this amount, and never for these kinds.",
    "spend_limit": "The gateway checks it before every question to a model, at list price, also when a model is free. From 80% on only answers to people still run. Then the work waits for the next virtual day.",
    "text_is_information": "A text can never set a field. Author, source and approval come from code, and extra fields are refused.",
    "write_down_promises": "A promise is saved in the same step that marks its message as sent.",
}
NOT_YET = {  # what code does not hold yet, by the type of a rule or by a kind of action that it names. Each line goes when the part is built
    "pilot": "today a pilot is one order that carries its number of changes. One order per change comes with the delivery adapter.",
}
MADE_BY = "<!-- Written by scripts/build_docs.py from registry/. Do not edit by hand. -->\n"


def rules(found) -> str:
    lines = [
        "# Owner rules", "", MADE_BY,
        "Each rule is an entry in `registry/rules.yaml`. Its type says how code holds it, and its values can change without new code.",
        "When the owner changes a rule during a run, the new version counts from that moment.", "",
        "| No. | Rule | Scope | Owner | How it is held | Version, approval |", "|---|---|---|---|---|---|",
    ]
    for id, rule in sorted(found.all("rule").items()):
        approved = rule.get("approved")
        approval = f"v{rule['version']}, {approved['by']}, `{approved['id']}`" if approved else f"v{rule['version']}, not approved: actions that use it wait"
        values = rule.get("values", {})
        kinds = [*values.get("kinds", ()), *values.get("never", ()), *(f"any action with a new {e}" for e in values.get("entries", ()))]
        how = f"`{rule['type']}`" + (f" ({', '.join(kinds)})" if kinds else "") + f": {HOW[rule['type']]}" if "type" in rule else "Not enforced by code. The agents get it as text."
        how += "".join(f" **Not held yet:** {NOT_YET[name]}" for name in (rule.get("type"), *values.get("kinds", ())) if name in NOT_YET)
        lines.append(f"| {id} | {registry.rule_text(found, id)} | {rule['scope']} | {rule['owner']} | {how} | {approval} |")
    lines += [
        "", "Three things hold for every agent and cannot be changed in an agent record (`base_rules` in `registry/agents/base.yaml`):", "",
        *(f"- {text}" for text in next(iter(found.all("agent").values()))["base_rules"].values()), "",
    ]
    return "\n".join(lines)


def offer(found) -> str:
    lines = ["# What we sell", "", MADE_BY]
    for product in (p for p in found.all("product").values() if p["status"] == "live"):
        commit, repo = product.get("live_commit", ""), product.get("repo", "")

        def links(files, commit=commit, repo=repo):
            return ", ".join(f"[{f}]({repo}/blob/{commit}/{f})" if repo and commit else f for f in files)

        prices = [p for p in found.all("price").values() if p["product"] == product["id"]]
        lines += [
            f"## {product['id']} (version {product['version']})", "",
            f"**The offer:** {found.get('offer', product['id'])['text']}.", "", product["delivers"], "",
            "| Price | For | Changes in it | Id | Version, approval |", "|---|---|---|---|---|",
            *(f"| {money(p['cents'], product['currency'])} | {p['unit']} | {p['changes']} | `{p['id']}` | v{p['version']}, {(p.get('approved') or {}).get('by', 'not approved')} |" for p in prices),
            "",
        ]
        if capacity := product.get("capacity"):
            lines += [f"At most {capacity['at_once']} orders at the price `{capacity['price']}` are open at the same time.", ""]
        lines += [f"Delivered through `{product['channel']['name']}`" + (f" (`{product['channel']['contract']}`)." if "contract" in product["channel"] else "."), ""]
        lines += ["### What we can show", ""]
        if commit:
            lines += [f"All files are at commit [{commit[:7]}]({repo}/tree/{commit}).", ""]
        lines += [f"- **{c['id']}:** {' '.join(c['text'].split())} Evidence ({c['date']}): {links(c['evidence']) or 'none, so no text may use it'}." for c in product["claims"]]
        lines += ["", "### What we do not claim", ""]
        lines += [f"- {' '.join(limit['text'].split())}" + (f" Source: {links(limit['evidence'])}." if limit.get("evidence") else "") for limit in product["limits"]]
        lines += ["", f"Owner of this entry: {product['owner']}. Where it comes from: {product.get('lineage', {}).get('from', 'not recorded')}.", ""]
    return "\n".join(lines)


def documents(found) -> dict[str, str]:
    return {"RULES.md": rules(found), "OFFER.md": offer(found)}


def main() -> int:
    found = registry.load(REGISTRY_DIR)
    if found.problems:
        print("Nothing written. The registry has problems:", *found.problems, sep="\n- ")
        return 1
    for name, text in documents(found).items():
        Path(REPO_ROOT / name).write_text(text, encoding="utf-8")
        print(f"wrote {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
