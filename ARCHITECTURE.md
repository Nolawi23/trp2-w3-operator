# Architecture

Gatehouse splits thinking from acting. Model-backed agents draft replies and propose actions inside a sandboxed loop. Deterministic Python code owns storage, routing, policy checks, pricing, approvals, and every external call.

## Agents, Roles, and Tools

Every agent record in `registry/agents/` inherits from `base.yaml`, which gives `ask`, `hand_to_owner`, `nothing_to_do`, `load_skill`, sets `approval_request: never`, and fixes three immutable `base_rules` (opt-out, evidence, kill switch).

| Agent | Role | Main tools allowed | Blocked (`never`) |
|---|---|---|---|
| `lead` | Plans daily outreach, asks own people, notes house rules | `assign_task`, `forecast`, `hold`, `note_rule`, `remember`, `pipeline` | `mail`, `reply`, `call`, `pilot`, `discount_request` |
| `conversation` | Answers prospects, handles opt-outs/declines/forgets, books calls, sends owed messages | `reply`, `owed`, `call`, `discount_request` (`wait`), `pilot` (`wait`), `remember`, `opt_out`, `decline`, `forget_me`, `free_slots`, `team_directory`, `read_message`, `pipeline` | `mail` |
| `outreach` | Fills slots in approved first-mail and follow-up templates | `mail`, `team_directory`, `remember` | `reply`, `call`, `pilot`, `discount_request` |
| `pilot` | Reports pilot approval decisions and delivery updates | `owed`, `order_status`, `remember`, `pipeline` | `pilot`, `mail`, `reply`, `call`, `discount_request` |
| `research` | Reads team directory and records fit verdict | `team_directory`, `fit`, `remember`, `pipeline` | `mail`, `reply`, `call`, `pilot`, `discount_request` |
| `reviewer` | Second check on every outbound free text; returns problem JSON only | none (read-only) | `ask`, `hand_to_owner`, `nothing_to_do`, `load_skill` |

## How Work Moves

1. **Event ingestion (`Run.handle_event`)**: Every incoming event is saved in SQLite (`events`) inside a transaction before any agent runs. Code immediately applies deterministic handlers: clear-phrase opt-outs, approval decisions, owner changes, cancelled calls, and finished deliveries.
2. **Routing and heartbeat (`Crew.route`, `Heartbeat.beat`)**: Events are matched against agent `triggers` from the registry and written as idempotent `jobs` rows (`job:<agent>:<kind>:<about>`). `Heartbeat.beat` polls in code for owner decisions, order status changes, new teams (spawning research tasks), due promises, due follow-ups, weekly/at-risk reports, and daily plans.
3. **Scheduling (`Crew.work`)**: Up to 4 jobs run concurrently (`at_once=4`), never two jobs on the same lane (`team`, `person`, or `agent`). One slot (`kept_free=1`) stays reserved for `PEOPLE` rank (`PEOPLE`, `OWED`, `FOLLOW_UP`, `NEW`, `PLAN`).
4. **Agent loop (`Loop.run`)**: Each job runs a three-node LangGraph `StateGraph` (`context -> model -> check`). `Builder.build` assembles context, `Gateway.ask` calls the model class with daily spend and rate-limit checks, `Desk.take` validates tool arguments and dry-runs proposals through `Exit.try_out`, and `Reviewer.read` checks outbound words. Nothing leaves to external services inside the loop.
5. **Single exit (`Crew._carry_out` -> `Exit.perform`)**: Once a job saves its `result`, code applies opt-outs first, then notes/memory, then submits each proposal to `Exit.perform`. `Exit.perform` validates proposal fields, computes a deterministic idempotency key and aim (`aim_at`), fills placeholders with live prices and claims, checks policy rules, acquires `self._lock`, re-checks fresh facts, unread mail, and the reviewer verdict in `_take`, moves the row to `sending`, calls the door, and commits `done`, `commitments`, and `owner_notes` in `_finish`.

## Multi-Agent vs. Single-Agent Setup

`registry.load(root, agents_dir=...)` supports loading an alternate agent folder while keeping all rules, products, templates, and `Exit` checks identical.

- **Default (several agents, `registry/agents/`)**: Specialists get narrower prompts and fewer tools (for example, `lead` cannot mail prospects and `outreach` cannot request discounts). `reviewer` stays separate with `kept_out: [message, thread]` so prompt injection in a prospect mail cannot reach both the writer and the second check.
- **Single worker (`evals/single_agent/`)**: Combines all five worker roles into one `operator` agent with all tools, paired with the same `base.yaml` and `reviewer.yaml`. This setup exists so evals can compare multi-agent vs. single-agent accuracy, token count, and cost under identical code rules.

## Persistence and Recovery

- **Run database (`state/<run>.db`)**: SQLite in WAL mode with `synchronous=FULL` and `secure_delete=ON` stores events, actions, `handed` send attempts, approvals, contacts, memory, commitments, marks, verdicts, jobs, model calls, summaries, stages, orders, forecasts, owner notes, runtime registry versions (`entries`), and control flags (`control`).
- **Job checkpoints (`state/<run>.jobs.db`)**: LangGraph `AsyncSqliteSaver` writes each node step with `durability="sync"` so interrupted jobs resume from their last checkpoint; finished job threads are deleted and WAL-truncated.
- **Locks and crash settlement**: `<run>.lock` prevents two processes from opening the same run, and a per-process `.worker` file lock lets a new process detect a dead worker. On `Run.start()`, `Crew.start()` cleans old threads and resets retry waits, and `Run._catch_up()` replays unhandled events and settles in-flight `sending` actions via `door.look_up` before retrying or marking them `unknown` and asking the owner.
- **Sim Hours restart**: `state/simhours/relay.db` keeps Relay dedup and stop flags, `state/simhours/<run>.ledger.db` keeps session/brief/webhook state, and `state/secret/<run>.json` (mode `0600`) stores only `mcp_url`, `operator_token`, and `expires_at`. On restart, `AgentHandler.go_on` resumes an open, unstopped, non-expired run without a new `start_session`.

## Policy Tiers

`policy.decide(proposal, facts)` uses four tiers from loosest to strictest: `act`, `act_and_tell`, `wait`, `never`.

1. **`never` checks run first** (no approval unlocks them): opt-out (`never_contact`), agent tool `never`, `contact_filter` with `otherwise: never`, declined/handed team on sequence mail, follow-up gap or team reply, weekly cap (`max_per_week`), past or conflicting call slot, owner already said `no` to the exact fingerprint, or action no longer needed.
2. **`wait` checks run next** (bypassed only when approved for the exact fingerprint or code-only, except open order capacity which always holds): unknown kind, `needs_approval`, `hold` mark, unapproved registry entry, `approval_mode`, unknown filter field, missing gap rule, first mail after colleague reply, agent tier `wait`/unlisted, or action already asked of owner.
3. **Final tier**: The stricter of the action kind's default tier (`KINDS`) and the agent's declared tier. `act` sends quietly; `act_and_tell` sends and logs an owner note; `wait` opens a fingerprinted approval item; `never` refuses.

## Extending via Registries

- **New product**: Add a YAML file in `registry/products/` matching `product.schema.json` (unique price and claim IDs, owner-approved offer and prices, file-backed claims at `live_commit`), add any limit sentence templates in `registry/templates/sentences.yaml`, and run `scripts/build_docs.py` to rebuild `OFFER.md`. Note: with more than one `status: live` product and no prior mail to a team, `product_of` (`src/gatehouse/core/proposals.py`) returns `None`, so `lead` first-mail assignment (`Files.may_assign`) and `{{offer}}` in replies cannot pick a product yet without a `src/` change; price lookups (`{{price.<id>}}`) and claim checks work across all live products.
- **New rule**: Add an entry to `registry/rules.yaml` (`rule.schema.json`) or send an `owner.changed` event (`entry: "rule"`) at runtime. Known rule types take effect in code immediately; rules without a `type` are passed to agents as text.
- **New agent**: Add a YAML file in `registry/agents/` (or an alternate `agents_dir`) matching `agent.schema.json`. It inherits `base.yaml`, cannot override `base_rules`, is checked for trigger overlap at load time, and enters `Crew.route` automatically.
