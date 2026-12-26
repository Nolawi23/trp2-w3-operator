# Architecture

Agents think; code acts. Models draft text and propose actions; Python owns storage, routing, policy, live prices, approvals, and every door.

## Agents, Roles, and Tools

All agents inherit `base.yaml` (`ask`, `hand_to_owner`, `nothing_to_do`, `load_skill`; `approval_request: never`; base rules: opt-out, evidence, kill switch).

| Agent | Role | Main tools | Blocked (`never`) |
|---|---|---|---|
| `lead` | Plans, staff rules | `assign_task`, `forecast`, `hold`, `note_rule`, `remember`, `pipeline` | `mail`, `reply`, `call`, `pilot`, `discount_request` |
| `conversation` | Replies, opt-outs, calls | `reply`, `owed`, `call`, `discount_request`/`pilot` (`wait`), `opt_out`, `decline`, `forget_me`, `free_slots`, `read_message`, `remember`, `team_directory` | `mail` |
| `outreach` | Template outreach | `mail`, `team_directory`, `remember` | `reply`, `call`, `pilot`, `discount_request` |
| `pilot` | Pilot updates | `owed`, `order_status`, `remember`, `pipeline` | `pilot`, `mail`, `reply`, `call`, `discount_request` |
| `research` | Fit check | `team_directory`, `fit`, `remember`, `pipeline` | `mail`, `reply`, `call`, `pilot`, `discount_request` |
| `reviewer` | Second check | Read-only (problem JSON) | `ask`, `hand_to_owner`, `nothing_to_do`, `load_skill` |

## How Work Moves

1. **Save**: Events write to SQLite first; code handles clear-phrase opt-outs, decisions, owner changes, cancelled calls, and deliveries immediately.
2. **Route**: Code routes by registry triggers (zero tokens) and polls due work (decisions, orders, new teams, promises, follow-ups, reports, plans). Up to 4 jobs run at once, one per lane, 1 kept for replies.
3. **Loop**: LangGraph (`context -> model -> check`) dry-runs policy and `reviewer`. Nothing leaves inside the loop.
4. **One exit**: Saved results apply opt-outs/memory, then `src/gatehouse/core/perform.py` checks fields, builds a fixed key, fills live prices/claims, re-checks facts, unread mail, and `reviewer` under a lock before sending, and saves state atomically.

## Decisions and Trade-offs

- **Agents think, core acts**: Crashes send nothing. Cost: new actions need tool + rule.
- **Single exit**: One place proves rules, prices, opt-outs. Cost: one extra read per send.
- **Code routing**: Zero tokens, no misroutes. Cost: unmatched events only log a trace.
- **Six agents vs. `operator` (`evals/single_agent/`)**: Narrower prompts, blocked tools (`lead` cannot mail; `outreach` sees one team). Cost: agents can disagree; effect: `RESULT: to come`.
- **Separate `reviewer` (no `message`/`thread`)**: Injection cannot hit both models. Cost: extra call, false alarms.
- **LangGraph for resume only (no `interrupt()`)**: Approvals bind one price and start a new job (`3db1efc`). Cost: extra job/re-ask on price change.
- **SQLite `sync` checkpoints + fixed keys**: Avoids repeats and double sends. Cost: one disk sync per step.
- **Two adapters (`market/`, `simhours/`)**: `build_market_adapter` runs the crew with step save/`--resume` and heartbeat delivery polling (`28c5bbe`, `27d6483`). In unseen markets, rejected orders state only the rule, undated calls take the earliest slot (`e3f077a`), and uncertain discount replies ask owner (`5ce5ded`).

## Persistence, Tiers, and Registries

- **Persistence**: WAL SQLite (`synchronous=FULL`, `secure_delete=ON`), LangGraph sync checkpoints, OS locks, mode-`0600` token file (`state/secret/<run>.json`).
- **Tiers**: `never` first (opt-outs, gaps, blocked tools, past/overlapping calls, caps, prior `no`), then `wait` (discounts, pilots, approval mode, holds, unapproved entries, capacity), then stricter of kind and agent (`act`, `act_and_tell`).
- **Registries**: Products, rules (`registry/rules.yaml`, `owner.changed`), and agents (`registry/agents/`, `agents_dir`) load via schemas. In joined code (`3334cd1`, `27d6483`), `product_of` resolves from last mail, research `fit`, or sole live product; `spec-clinic` first mail stays draft.
