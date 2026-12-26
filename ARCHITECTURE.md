# Architecture

Agents think; code acts. Models draft replies and propose actions inside a sandboxed loop. Deterministic Python code owns storage, routing, policy checks, live prices, approvals, and every external door.

## Agents, Roles, and Tools

Every agent in `registry/agents/` inherits `base.yaml` (base tools `ask`, `hand_to_owner`, `nothing_to_do`, `load_skill`; `approval_request: never`; immutable base rules for opt-out, evidence, and kill switch).

| Agent | Role | Allowed tools (beyond base) | Blocked (`never`) |
|---|---|---|---|
| `lead` | Daily plans, staff rules | `assign_task`, `forecast`, `hold`, `note_rule`, `remember`, `pipeline` | `mail`, `reply`, `call`, `pilot`, `discount_request` |
| `conversation` | Prospect replies, opt-outs, calls, owed | `reply`, `owed`, `call`, `discount_request` (`wait`), `pilot` (`wait`), `opt_out`, `decline`, `forget_me`, `free_slots`, `read_message`, `remember`, `team_directory`, `pipeline` | `mail` |
| `outreach` | Template first mails, follow-ups | `mail`, `team_directory`, `remember` | `reply`, `call`, `pilot`, `discount_request` |
| `pilot` | Pilot approval/delivery updates | `owed`, `order_status`, `remember`, `pipeline` | `pilot`, `mail`, `reply`, `call`, `discount_request` |
| `research` | Directory check, fit verdict | `team_directory`, `fit`, `remember`, `pipeline` | `mail`, `reply`, `call`, `pilot`, `discount_request` |
| `reviewer` | Second check on free text | Read-only (problem JSON) | `ask`, `hand_to_owner`, `nothing_to_do`, `load_skill` |

## How Work Moves

1. **Save**: Inbound events write to SQLite first; code immediately runs clear-phrase opt-outs, approval decisions, owner changes, cancelled calls, and finished deliveries.
2. **Route**: Code routes events by registry triggers (zero tokens) and polls due work (decisions, orders, new teams, promises, follow-ups, reports, plans). Up to 4 jobs run at once, never two on one team/person, keeping 1 slot free for replies.
3. **Loop**: Each job runs a three-node LangGraph graph (`context -> model -> check`). Tools dry-run against policy and `reviewer` checks outbound text. Nothing leaves during the loop.
4. **One exit**: Saved results run opt-outs first, then memory, then `src/gatehouse/core/perform.py`, which validates fields, assigns an idempotent key, fills live prices/claims, re-checks fresh facts, unread mail, and the reviewer verdict under a lock right before sending, and saves sent mail, promises, and owner notes atomically.

## Key Decisions and Trade-offs

- **Agents think, core acts**: Crashes or retries mid-job cannot send anything. Cost: every new action needs a tool and code rule.
- **Single exit checked right before send**: One place proves rules, prices, and opt-outs. Cost: one extra read per send.
- **Code routing by triggers**: Zero routing tokens, no misroutes. Cost: unmatched events only log a trace line.
- **Six agents vs. one `operator` (`evals/single_agent/`)**: Specialists get narrower prompts and blocked tools (outreach sees no other prospects; `lead` cannot mail prospects). Cost: two agents can disagree about one person; measured effect vs. one agent: `RESULT: to come`.
- **Separate `reviewer` model without `message`/`thread`**: Prompt injection in a mail cannot reach both models. Cost: extra call per text and occasional false alarms.
- **LangGraph for job resume only (no approval `interrupt()`)**: Approvals can take days while prices or opt-outs change; a decision starts a new job. Cost: one extra job per decision.
- **SQLite `sync` checkpoints + fixed keys**: `sync` prevents repeating steps; fixed keys prevent duplicate sends. Cost: one disk sync per step.
- **One core, two adapters (`market/`, `simhours/`)**: Same rules hold in both. Cost: external markets differ (list-price orders without a brief rule need no approval there).

## Persistence, Policy Tiers, and Registries

- **Persistence**: One WAL SQLite DB per run (`synchronous=FULL`, `secure_delete=ON`), LangGraph sync checkpoints per open job, OS file locks against duplicate processes, and a mode-`0600` token file (`state/secret/<run>.json`) so Sim Hours restarts resume open runs without a new start.
- **Policy tiers**: `act`, `act_and_tell`, `wait`, `never`. `never` runs first (no approval unlocks opt-outs, gaps, blocked tools, past/overlapping calls, weekly caps, or owner `no`), then `wait` (discounts, pilots, approval mode, holds, unapproved entries, capacity), then the stricter of kind and agent tier.
- **Registries**: New products (`registry/products/`), rules (`registry/rules.yaml` or `owner.changed`), and agents (`registry/agents/` or `agents_dir`) load through JSON schemas without changing code. Current code gap: with two live products and no prior mail, first-mail product selection (`product_of`) returns none, blocking `lead` first-mail assignment and `{{offer}}` in replies; price questions and claim checks work across all live products.
