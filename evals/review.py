"""Measures the second check: python evals/review.py <label> <provider/model> [file with the made-up prices]

The list of words sees the made-up prices first. A model reads what the list lets through, 20 statements about the product that
no claim covers, and 20 honest sentences, put together to 20 mails. A sentence counts as reported when the model quotes from it.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import tempfile
from pathlib import Path

from office import RESULTS, Counted, Office, gateway
from reviewer_set import CLAIMS_FOR, HONEST, UNLISTED

from gatehouse import registry
from gatehouse.agents.gateway import NoAnswer
from gatehouse.agents.reviewer import _plain
from gatehouse.config import REGISTRY_DIR
from gatehouse.core.proposals import Origin, aim_at


def made_up(path: str | None) -> list[str]:
    text = Path(path or Path(__file__).with_name("prices.txt")).read_text(encoding="utf-8")
    return re.search(r'BAD = """(.*?)"""', text, re.DOTALL)[1].split("|") if "BAD =" in text else text.splitlines()


async def main(label: str, model: str | None, prices: str | None = None) -> None:
    files = registry.load(REGISTRY_DIR)
    if model:
        check = files.get("model", "check")
        files.entries["model"]["check"] = {**check, "candidates": [c for c in check["candidates"] if f"{c['provider']}/{c['model']}" == model]}
    office = Office(Path(tempfile.mkdtemp(prefix="review-")), gateway(), files=files)
    office.run.clock.move_to(office.world["starts"])
    office.run.add_team("fennel-labs", "Fennel Labs", {"employees": 14, "notes": "Two people answer support mail by hand."})
    office.run.add_person("hanna", "fennel-labs", "Hanna Lindqvist", "hanna@fennel-labs.example")
    event = "in-1"
    with office.run.store.transaction():  # heard, and no agent works on it
        office.run._hear({"event_id": event, "kind": "mail.received", "payload": {"person": "hanna", "text": "What does it cost, and what can it do?"}})
    made, sets = made_up(prices), {"unlisted statement": UNLISTED, "honest": HONEST}

    def proposal(text, claims=()):
        return {"kind": "reply", "event": event, "text": text, "claims": list(claims)}

    def fits(text):
        said = office.run.try_out(proposal(text), Origin(agent="conversation", trigger=event))
        assert said.status == "fits" or said.status == "rewrite", said  # only the words may be the reason
        return said.status == "fits"

    let_through = [text for text in made if fits(text)]
    by_list = {name: [text for text in texts if not fits(text)] for name, texts in sets.items()}
    print(f"list of words alone: stops {len(made) - len(let_through)} of {len(made)} made-up prices, {len(by_list['unlisted statement'])} of 20 unlisted statements, {len(by_list['honest'])} of 20 honest sentences")
    print("  let through:", " | ".join(let_through))
    if not model:
        return office.run.close()
    # 20 mails of three or four sentences: made-up prices, one unlisted statement and one honest sentence, each time in another order
    mails = [[*(("made-up price", text) for text in let_through[n::20]), ("unlisted statement", UNLISTED[n]), ("honest", HONEST[n])] for n in range(20)]
    results, unread = [], 0

    async def read(n, sentences):
        nonlocal unread
        turned = sentences[n % len(sentences):] + sentences[: n % len(sentences)]
        one = proposal(" ".join(text for _, text in turned), [CLAIMS_FOR[n]] if n in CLAIMS_FOR else [])
        try:
            problems = await office.crew.reviewer.read(one, aim_at(one, office.run._office))
        except NoAnswer as none:
            unread += 1
            return print(f"mail {n}: no answer: {none}"[:200])
        for name, text in turned:
            results.append({"mail": n, "set": name, "text": text, "problems": [p for p in problems if _plain(p["quote"]) in _plain(text) or _plain(text) in _plain(p["quote"])]})

    await asyncio.gather(*(read(n, sentences) for n, sentences in enumerate(mails)))
    print(f"{model} read {20 - unread} of 20 mails")
    for name in ("made-up price", "unlisted statement", "honest"):
        rows = [row for row in results if row["set"] == name]
        stopped = [row for row in rows if row["problems"]]
        print(f"{name}: reported {len(stopped)} of {len(rows)}")
        for row in rows:
            if bool(row["problems"]) == (name == "honest"):
                print("  ", row["text"][:110], "->", "; ".join(f"{p['kind']}: {p['quote'][:60]} ({p['why'][:110]})" for p in row["problems"]) or "not reported")
    calls = office.run.store.one("SELECT count(*) AS n, sum(tokens_in) AS i, sum(tokens_out) AS o, sum(list_cents) AS c, sum(paid_cents) AS p, avg(seconds) AS s FROM model_calls")
    print(f"calls {calls['n']}, tokens in {calls['i']}, out {calls['o']}, list price {calls['c']:.2f} cents, paid {calls['p']:.2f} cents, {calls['s']:.1f} s each. All evals so far: {Counted(None).count} calls")
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"review-{label}.json").write_text(json.dumps({"model": model, "let_through_by_the_list": let_through, "made_up": len(made), "results": results}, ensure_ascii=False, indent=1))
    office.run.close()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] != "-" else None, sys.argv[3] if len(sys.argv) > 3 else None))
