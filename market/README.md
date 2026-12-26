# Simulated Market (`market/`)

A self-contained simulated sales market for testing `gatehouse` over multi-week virtual runs. The market itself (prospects, owner, delivery, faults, score) is scripted and asks no model. The agents that play in it are the stand-in, the real crew with fake models, or the real crew with real models.

## Contents

- `market/teams/<id>.yaml` — 30 fictional teams (all addresses end in `.example`), validated against `market/schemas/team.schema.json`. Includes the three interim-world firms (`fennel-labs`, `quayside-freight`, `loomtide`, nine people) plus 27 additional firms across call-possible (10, including 3 pilot-ready), polite-decline (8), not-a-fit (5: PHP, mobile, existing codebase, no budget, outside support desks), and unexpected/difficult (7+) personas.
- `market/owner.yaml` — Scripted owner, stand-in, and staff (`market/schemas/owner.schema.json`): approval rules (including commented no, edited yes, and stand-in limits while away), timed events (approval mode days 0–2, price $300→$360 in week 2, away 2 days, rule 2 gap change in week 3), and three hidden rules known only by staff/stand-in when asked on-topic.
- `market/engine.py` — Deterministic, seed-controlled prospect response engine with rough free-text understanding, hidden facts (`visibility: asked`), 2–3 wording variants per reaction, misunderstood-question counting, and detection of four real-world mistakes (duplicate content, wrong name, two prices, mail after no).
- `market/delivery.py` — Local simulated Factory contract v1 service (`submit_order`, `order_status`) persisted in `delivery.db`. Moves pilots through Factory v1 states (`queued`, `discovering`, `building`, `testing`, `deploying`, `live`, `failed`) over virtual days and lets one change fail. **It builds nothing**: all build/test/deploy transitions are simulated in virtual time.
- `market/reads.py` — What agents may look up in the market (`Reads`, `MarketReads`).
- `market/trouble.py` — Fixed-day operational faults across four weeks: mail service outage, silent service (takes message without answering), duplicate/out-of-order inbound events, and two mid-run restarts.
- `market/stand_in.py` — Simple template-and-rule stand-in agent for exercising the market without model calls.
- `market/runner.py` & `scripts/sales_week.py` — Event-driven virtual-time runner with configurable `--tick-hours`, weekly `memory/week-<n>/` snapshots, finished trace export, and `--stop-after-days` / `--resume`.
- `market/score.py` — Independent scorer that reads only the door SQLite files and run store (never agent self-reports) and writes `score.json` plus a short table.

## Running

```bash
.venv/bin/python scripts/sales_week.py --teams 6 --days 7 --seed 1 --agents stand-in --out /tmp/week1
.venv/bin/python scripts/sales_week.py --teams 30 --days 28 --seed 1 --agents stand-in --out /tmp/four-weeks
```

To pause and resume later (e.g. across model daily quota limits):

```bash
.venv/bin/python scripts/sales_week.py --teams 30 --days 28 --seed 1 --agents stand-in --out /tmp/four-weeks --stop-after-days 14
.venv/bin/python scripts/sales_week.py --teams 30 --days 28 --seed 1 --agents stand-in --out /tmp/four-weeks --resume
```

## The Real Crew

Pass `--agents registry/agents` (`gatehouse.agents.build_market_adapter` joins the crew to the market) and say who answers with `--models`: `fake` and `fake-hard` ask no model, `openrouter` costs real money up to `--max-usd`. Another agent can come in as `--agents pkg.module:factory`, returning an object with `on_event(event, run) -> Work` and `on_tick(now, run) -> None`.

```bash
.venv/bin/python scripts/sales_week.py --teams 6 --days 7 --seed 1 --agents registry/agents --models fake --max-calls 200 --out /tmp/week1-crew
```
