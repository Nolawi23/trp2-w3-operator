"""One run of ours in the made-up world, with the adapter's own doors and reads, and no agents: a test is the agent."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from gatehouse.config import REGISTRY_DIR, CoreTiming
from gatehouse.core.proposals import CODE, Origin
from gatehouse.doors.simhours import Desk, world_doors
from gatehouse.simhours import brief
from gatehouse.simhours.ledger import Ledger
from gatehouse.simhours.reads import Directory, SimReads
from gatehouse.simhours.run import WorldRun
from gatehouse.simhours.world import WorldClient, WorldTiming
from test_simhours_fake import ORIGIN, TOKEN, URL, Sim, session, time_limit  # noqa: F401

QUICK = WorldTiming(call_gives_up_s=0.2, question_gives_up_s=1)
FAST = CoreTiming(door_gives_up_s=3, stop_waits_s=0.5)


class Place:
    def __init__(self, folder: Path, **pages: str) -> None:
        self.folder, self.sim, self.pages = Path(folder), Sim(), pages
        self.world = self.sim.world

    async def open(self) -> Place:
        self.client = WorldClient(URL, TOKEN, transport=self.sim.transport(), timing=QUICK)
        self.ledger = Ledger(self.folder / "state", "run-1")
        directory = Directory(self.client, self.ledger)
        view = await directory.load()
        for id, text in self.pages.items():
            self.world.pages[id.replace("_", "-")] = (self.world.pages[id.replace("_", "-")][0], text)
        pages = [{"id": id, "title": title, "updated": "2026-12-20", "text": text} for id, (title, text) in self.world.pages.items()]
        entries = brief.read(REGISTRY_DIR, session(), pages, view, teams=3)
        self.desk, self.reads = Desk(self.client, self.ledger, entries.sold), SimReads(self.client, self.ledger, directory)
        self.run = WorldRun("run-1", entries.files, world_doors(self.desk, TOKEN), state_dir=self.folder / "state", traces_dir=self.folder / "traces", timing=FAST)
        self.desk.join(self.run)
        self.reads.join(self.run)
        directory.introduce(self.run)
        await self.run.start(ORIGIN)
        self.world.calls.clear()
        return self

    async def close(self) -> None:
        self.run.close()
        self.ledger.close()
        await self.client.aclose()

    async def write(self, proposal: dict, agent: str | None = "conversation"):
        return await self.run.perform(proposal, Origin(agent=agent) if agent else CODE)

    async def hears(self, person: str = "k1_cto", text: str = "Please start in week-2.", subject: str = "Our plan", id: str | None = None) -> str:
        id = id or f"mail-{self.run.store.one('SELECT count(*) AS n FROM events')['n'] + 1}"
        team = person.split("_")[0]
        await self.run.handle_event({"event_id": id, "kind": "mail.received", "payload": {"person": person, "team": team, "subject": subject, "text": text}})
        return id

    async def later(self, **time: float) -> None:
        self.run.clock.move_to(self.run.clock.now() + timedelta(**time))
        await self.run.work_due()

    def action(self, key: str) -> dict:
        return dict(self.run.store.one("SELECT * FROM actions WHERE key = ? ORDER BY id DESC LIMIT 1", key))

    def items(self) -> list[str]:
        return [row["text"] for row in self.run.store.every("SELECT text FROM owner_notes WHERE kind = 'item' ORDER BY rowid")]

    def everything_saved(self) -> bytes:
        return b"".join(path.read_bytes() for path in sorted(self.folder.rglob("*")) if path.is_file() and "secret" not in path.parts)
