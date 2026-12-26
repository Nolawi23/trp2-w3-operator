# Architecture

Agents think; code acts. Models draft replies and propose actions inside a sandboxed loop. Deterministic Python code owns storage, routing, policy checks, live pricing, approvals, and every external door.

## Agents, Roles, and Tools

All records in `registry/agents/` inherit `base.yaml` (base tools `ask`, `hand_to_owner`, `nothing_to_do`, `load_skill`, `approval_request: never`, and three unchangeable base rules: opt-out, evidence, kill switch).

| Agent | Role | Main tools | Blocked (`never`) |
|---|---|---|---|
| `lead` | Daily plans, staff questions, house rules | `assign_task`, `forecast`, `hold`, `note_rule`, `remember`, `pipeline` | `mail`, `reply`, `call`, `pilot`, `discount_request` |
| `conversation` | Prospect replies, opt-outs, calls, owed mail | `reply`, `owed`, `call`, `discount_request` (`wait`), `pilot` (`wait`), `opt_out`, `decline`, `forget_me`, `free_slots`, `read_message`, `remember`, `team_directory`, `pipeline` | `mail` |
| `outreach` | Template-based first mails and follow-ups | `mail`, `team_directory`, `remember` | `reply`, `call`, `pilot`, `discount_request` |
| `pilot` | Pilot approval and delivery updates | `owed`, `order_status`, `remember`, `pipeline` | `pilot`, `mail`, `reply`, `call`, `discount_request` |
| `research` | Directory lookup and fit verdict | `team_directory`, `fit`, `remember`, `pipeline` | `mail`, `reply`, `call`, `pilot`, `discount_request` |
| `reviewer` | Second check on outbound free text | Read-only (problem JSON) | `ask`, `hand_to_owner`, `nothing_to_do`, `load_skill` |

## How Work Moves

1. **Save and read**: Every inbound event is written to SQLite first. Code runs deterministic checks immediately (clear-phrase opt-outs, approval decisions, owner changes, cancelled calls, finished deliveries).
2. **Route and schedule**: Code routes events by registry triggers (no model tokens) and polls for due work (decisions, orders, new teams, promises, follow-ups, reports, daily plans). Up to 4 jobs run at once, never two on the same team or person, keeping 1 slot free for people replies.
3. **Think in a loop**: Each job runs a three-step LangGraph graph (`context -> model -> check`). Tools dry-run against policy and the reviewer checks outbound words. Nothing leaves during the loop.
4. **Act through one exit**: After the job saves its result, code applies opt-outs, notes, and memory, then sends proposals through the single exit (`src/gatehouse/core/perform.py`). The exit validates fields, assigns an idempotent key, fills live prices and claims, re-checks fresh facts, unread mail, and the reviewer verdict under a lock right before sending, and saves sent messages, promises, and owner notes atomically.

## Key Decisions and Trade-offs

| Choice | Why | What it costs |
|---|---|---|
| Agents think, core acts | A crash, retry, or model switch mid-job cannot send anything. | Every new action needs a tool and code rule. |
| Single exit, checked right before sending | One place to enforce opt-outs, live prices, and approvals. | One extra read before each send. |
| Code routing by registry triggers | Zero tokens for routing; no wrong route. | Unmatched events only log a trace line. |
| Six specialist agents vs. one `operator` (`evals/single_agent/`) | Specialists see narrower context and fewer tools; outreach cannot see other prospects and `lead` cannot mail prospects. | Two agents can disagree about one person; single-agent vs. multi-agent effect: `RESULT: to come`. |
| Separate `reviewer` model without `message`/`thread` | Prompt injection in a prospect mail cannot reach both writer and checker. | A second model call per text; occasional false alarms on honest text. |
| LangGraph only to resume jobs (no approval `interrupt()`) | Approvals can take days while prices or opt-outs change; a decision starts a fresh job instead. | One extra job per owner decision. |
| SQLite `sync` checkpoints + deterministic keys | `sync` avoids repeating finished steps; fixed keys stop double sends across crashes. | One extra disk sync per step. |
| One core, two adapters (`market/`, `simhours/`) | Same rules hold in both environments. | External markets can differ (e.g., list-price orders without a brief rule need no approval there). |
| Registry files overlaid with live DB versions | Git-reviewable diffs plus runtime owner changes. | Loader must validate schemas and links on start. |

## Persistence and Recovery

One WAL-mode SQLite file per run (`synchronous=FULL`, `secure_delete=ON`) holds events, actions, send attempts, approvals, contacts, memory, promises, marks, verdicts, jobs, and model calls. Open jobs checkpoint each step to a companion SQLite file (`durability="sync"`), deleted once done. File locks keep two copies off one run and detect dead workers so restarts settle in-flight sends via lookup or ask the owner (`unknown`). In Sim Hours, `state/secret/<run>.json` (mode `0600`) stores only the world URL, token, and expiry so restarting resumes an open, unstopped run without a new start.

## Policy Tiers

Code evaluates four tiers (`act`, `act_and_tell`, `wait`, `never`): `never` runs first (no approval unlocks opt-outs, blocked tools, follow-up gaps, past/overlapping calls, weekly caps, or prior owner `no`), then `wait` (discounts, pilots, approval mode, holds, unapproved entries, unknown kinds, capacity limits), then the stricter of the kind's tier and the agent's tier.

## Extending via Registries

- **Product**: Add a file in `registry/products/` (`product.schema.json`), add any limit sentences in `registry/templates/sentences.yaml`, and run `scripts/build_docs.py`. Current code gap: with two live products and no prior mail to a team, first-mail product selection (`product_of`) returns none, blocking `lead` first-mail assignment and `{{offer}}` in replies; price questions and claim checks work across all live products.
- **Rule**: Add to `registry/rules.yaml` or send an `owner.changed` event; typed rules run in code immediately, untyped rules go to agents as text.
- **Agent**: Add a file in `registry/agents/` (or load an alternate `agents_dir`); it inherits `base.yaml`, cannot change `base_rules`, and joins routing automatically.
