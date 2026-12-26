# Architecture

Agents think; code acts. Models draft text and propose actions inside a loop. Python code owns storage, routing, policy checks, live prices, approvals, and every external door.

## Agents, Roles, and Tools

Every agent in `registry/agents/` inherits `base.yaml` (`ask`, `hand_to_owner`, `nothing_to_do`, `load_skill`; `approval_request: never`; three fixed base rules: opt-out, evidence, kill switch).

| Agent | Role | Main tools | Blocked (`never`) |
|---|---|---|---|
| `lead` | Daily plans, staff rules | `assign_task`, `forecast`, `hold`, `note_rule`, `remember`, `pipeline` | `mail`, `reply`, `call`, `pilot`, `discount_request` |
| `conversation` | Prospect replies, opt-outs, calls | `reply`, `owed`, `call`, `discount_request` (`wait`), `pilot` (`wait`), `opt_out`, `decline`, `forget_me`, `free_slots`, `read_message`, `remember`, `team_directory` | `mail` |
| `outreach` | Template outreach | `mail`, `team_directory`, `remember` | `reply`, `call`, `pilot`, `discount_request` |
| `pilot` | Pilot updates | `owed`, `order_status`, `remember`, `pipeline` | `pilot`, `mail`, `reply`, `call`, `discount_request` |
| `research` | Team fit check | `team_directory`, `fit`, `remember`, `pipeline` | `mail`, `reply`, `call`, `pilot`, `discount_request` |
| `reviewer` | Second check on text | Read-only (problem JSON) | `ask`, `hand_to_owner`, `nothing_to_do`, `load_skill` |

## How Work Moves

1. **Save**: Inbound events write to SQLite first; code runs clear-phrase opt-outs, decisions, owner changes, cancelled calls, and delivery updates at once.
2. **Route**: Code routes events by registry triggers (zero tokens) and polls due work (decisions, orders, new teams, promises, follow-ups, reports, plans). Up to 4 jobs run at once, never two per team/person, keeping 1 slot free for replies.
3. **Loop**: Each job runs a three-step LangGraph graph (`context -> model -> check`). Tools dry-run against policy and `reviewer` checks outbound text. Nothing leaves during the loop.
4. **One exit**: Saved results run opt-outs first, then memory, then `src/gatehouse/core/perform.py`: checks fields, builds a fixed key, fills live prices/claims, re-checks fresh facts, unread mail, and the reviewer verdict under a lock right before sending, and saves sent mail, promises, and owner notes atomically.

## Key Decisions and Trade-offs

- **Agents think, core acts**: Mid-job crashes or retries cannot send anything. Cost: every new action needs a tool and code rule.
- **Single exit checked right before send**: One place proves rules, prices, and opt-outs. Cost: one extra read per send.
- **Code routing by triggers**: Zero routing tokens, no misroutes. Cost: unmatched events only log a trace line.
- **Six agents vs. one `operator` (`evals/single_agent/`)**: Specialists see narrower prompts and fewer tools (outreach sees no other teams; `lead` cannot mail prospects). Cost: two agents can disagree on one person; measured effect vs. one agent: `RESULT: to come`.
- **Separate `reviewer` without `message`/`thread`**: Prompt injection in a mail cannot reach both models. Cost: extra call per text and occasional false alarms.
- **LangGraph only to resume jobs (no approval `interrupt()`)**: Approvals take days while prices/opt-outs change; decisions start a new job. Cost: one extra job per decision.
- **SQLite `sync` checkpoints + fixed keys**: `sync` avoids repeating steps; fixed keys stop double sends. Cost: one disk sync per step.
- **One core, two adapters (`market/`, `simhours/`)**: Same rules hold in both. Cost: external markets differ (list-price orders need no approval there unless a brief rule asks).

## Persistence, Policy Tiers, and Registries

- **Persistence**: WAL SQLite DB per run (`synchronous=FULL`, `secure_delete=ON`), LangGraph sync checkpoints per open job, OS file locks, and a mode-`0600` token file (`state/secret/<run>.json`) so Sim Hours restarts resume open runs.
- **Policy tiers**: `act`, `act_and_tell`, `wait`, `never`. `never` runs first (opt-outs, gaps, blocked tools, past/overlapping calls, weekly caps, prior owner `no`), then `wait` (discounts, pilots, approval mode, holds, unapproved entries, capacity), then the stricter of kind and agent tier.
- **Registries**: Products (`registry/products/`), rules (`registry/rules.yaml` or `owner.changed`), and agents (`registry/agents/` or `agents_dir`) load via schemas. Current gap: with two live products and no prior mail, first-mail product lookup returns none, blocking `lead` first-mail assignment and `{{offer}}` in replies; price questions and claim checks work for both.
