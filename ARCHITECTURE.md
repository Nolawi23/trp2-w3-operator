# Architecture

Agents think; code acts. Models draft text and propose actions; Python owns storage, routing, policy, live prices, approvals, and every door.

## Agents, Roles, and Tools

All agents inherit `base.yaml` (`ask`, `hand_to_owner`, `nothing_to_do`, `load_skill`; `approval_request: never`; base rules: opt-out, evidence, kill switch).

| Agent | Role | Main tools | Blocked (`never`) |
|---|---|---|---|
| `lead` | Plans, staff rules | `plan_day`/`assign_task`, `forecast`, `hold`, `note_rule`, `remember`, `pipeline` | `mail`, `reply`, `call`, `pilot`, `discount_request` |
| `conversation` | Replies, opt-outs, calls | `reply`, `owed`, `call`, `discount_request`/`pilot` (`wait`), `opt_out`, `decline`, `forget_me`, `free_slots`, `read_message`, `remember` | `mail` |
| `outreach` | Template outreach | `mail`, `remember` | `reply`, `call`, `pilot`, `discount_request` |
| `pilot` | Pilot updates | `owed`, `order_status`, `remember`, `pipeline` | `pilot`, `mail`, `reply`, `call`, `discount_request` |
| `research` | Fit check | `fit`, `remember`, `pipeline` | `mail`, `reply`, `call`, `pilot`, `discount_request` |
| `reviewer` | Second check | Read-only (problem JSON) | `ask`, `hand_to_owner`, `nothing_to_do`, `load_skill` |

## How Work Moves

1. **Save**: Events write to SQLite first; code handles clear-phrase opt-outs, decisions, owner changes, cancelled calls, and deliveries immediately.
2. **Route**: Code routes by registry triggers (zero tokens) and polls due work (decisions, orders, teams, promises, follow-ups, reports, plans). Up to 4 jobs run at once, 1 per lane, 1 kept for replies.
3. **Loop**: LangGraph (`context -> model -> check`) dry-runs policy and `reviewer`. Nothing leaves inside the loop.
4. **One exit**: Saved results apply opt-outs/memory, then `src/gatehouse/core/perform.py` checks fields, builds a fixed key, fills live prices/claims, checks weekdays/reader/facts/unread/`reviewer` under lock, sends, and saves atomically.

## Decisions and Trade-offs

- **Agents think, core acts + single exit + code routing**: Crashes send nothing; one exit proves rules/prices/opt-outs; routing uses zero tokens. Cost: new actions need tool + rule; extra read per send; unmatched events only trace.
- **Six agents vs. `operator` (`evals/single_agent/`)**: Narrower prompts, blocked tools (`lead` cannot mail; `outreach` sees one team). Cost: disagreement; effect: `RESULT: to come`.
- **Separate `reviewer` (no `message`/`thread`)**: Injection cannot hit both models; sees decision/order/delivery (`d8931c4`). Cost: extra call, false alarms.
- **LangGraph for resume only**: Approvals bind one price and start a new job (`3db1efc`). Cost: extra job/re-ask on price change.
- **SQLite `sync` + fixed keys + `alike`**: Stops repeats, double sends, and duplicate staff questions (>=70% match, `9223136`). Cost: disk sync; reworded questions pass.
- **Weekly learning loop (`5a79417`, `5246f68`)**: Scores forecasts (weeks 1–3); if off by >=2 and >=50%, `lead` proposes 1 instruction edit for an active agent, tested by evals (sharing run caps via `Desk.another`) before owner approval (last 3 kept; never tools/limits/reviewer). Cost: 1 run/case.
- **Two adapters (`market/`, `simhours/`)**: `build_market_adapter` runs step save/`--resume`, proactive mail (`a10efbf`), kill switch (`1d36f20`), promise/compaction (`54b25e3`, `0a4f459`), heartbeat polling (`28c5bbe`, `27d6483`). Unseen markets omit free times (`6560ff8`), book earliest undated slot (`e3f077a`), state only rules on rejected orders, and ask owner on uncertain discounts (`5ce5ded`).

## Persistence, Tiers, and Registries

- **Persistence**: WAL SQLite (`synchronous=FULL`, `secure_delete=ON`), LangGraph sync checkpoints, OS locks, mode-`0600` token file (`state/secret/<run>.json`).
- **Tiers**: `never` first (opt-outs, gaps, blocked tools, past/overlapping calls, caps, prior `no`), then `wait` (discounts, pilots, approval mode, holds, unapproved entries, capacity), then stricter of kind/agent.
- **Registries**: Products, rules, agents load via schemas. Joined code (`3334cd1`, `efa77f7`): `product_of` checks last mail, `fit`, or sole live product; `spec-clinic` first mail is approved (`spec-clinic-mail-2026-12-26`).
