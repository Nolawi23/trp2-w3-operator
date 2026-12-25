"""One mail through the whole program, with real models and local doors: python scripts/one_mail.py hanna "What does it cost?" """

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evals"))

from office import Counted, Office, gateway


async def main(person: str, text: str) -> None:
    folder = Path(tempfile.mkdtemp(prefix="one-mail-"))
    office = await Office(folder, gateway()).open()
    print("answer to the event:", await office.event("mail.received", {"person": person, "text": text}))
    for name in office.doors:
        for message in office.sent(name):
            print(f"\n--- {name}, to {message['recipient']}\n{message['text']}")
    print("\n--- calls to models")
    for row in office.run.store.every("SELECT agent, provider, model, tokens_in, tokens_out, list_cents, paid_cents, seconds, outcome FROM model_calls ORDER BY n"):
        print(dict(row))
    for line in office.trace():
        if line["step"] in ("turn", "second check", "job failed", "begins again"):
            print(line["step"], "|", line.get("reason"))
    print("calls so far, all evals:", Counted(None).count, "| folder:", folder)
    office.run.close()


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:3]))
