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
4. **One exit** (for mails, replies, calls, orders, CRM records; exception in `CLAIMS.md` gap 21): Saved results apply opt-outs/memory, then `src/gatehouse/core/perform.py` checks fields, builds a fixed key, fills live prices/claims, checks weekdays/reader/facts/unread/`reviewer` under lock, sends, and saves atomically.

## Decisions and Trade-offs

- **Agents think, core acts + single exit + code routing**: Crashes send nothing; one exit proves rules/prices/opt-outs; routing uses zero tokens. Cost: new actions need tool + rule; extra read per send; unmatched events only trace.
- **Six agents vs. `operator` (`evals/single_agent/`)**: Narrower prompts and blocked tools (`lead` cannot mail; `outreach` v10 sees one team and cites only reader-known sources, `cad6219`). `operator` v5 (`340f161`, `cad6219`) matches all five agents' instructions and largest limits. Cost: handoff friction; real-model effect on v5 is not yet measured (gap; see `RESULTS.md`).
- **Separate `reviewer` v8 (`d8931c4`, `e800145`, `ac865ee`, `7583368`)**: `message` and `thread` stay out so full mail injection cannot hit both models. Code passes team `decision`, code-written `approved_order`, `booked_call` (calls are booked before any text mentions them, `e800145`), live `calendar` free times and call length (`7583368`, `market/` only), `delivery`, and since v7 (`ac865ee`) up to 300 chars of a code-verified customer pilot-ordering sentence (`their_yes`, wrapped as information). Cost: extra call, false alarms, narrow `their_yes` surface.
- **LangGraph for resume only**: Approvals bind one price and start a new job (`3db1efc`). Cost: extra job/re-ask on price change.
- **SQLite `sync` + fixed keys + `alike` + repeat brake (`9223136`, `2307acd`, `b228180`)**: Stops double sends and repeated staff questions (>=70% match). The brake (`2307acd`, `agents/circles.py`) blocks sending identical words twice to one person (including due promises since `b228180`, which also stops saving appointments as promises; forcing rewrite, bare fact, or owner handoff) and hands 3 non-new customer mails in a row to the owner (`in circles`). Cost: disk sync; reworded repeats pass; first 2 customer repeats still spend 2 calls.
- **No forgotten teams, existing-customer holds, call guardrails, & bounded `fit: no` (`9df90ca`, `d3ee1b7`, `d437190`, `6cbb52c`, `192633e`, `e6e1429`, `6274738`, `18f6495`)**: `lead` plans daily while teams wait (2 no-mail tries -> owner); `ask-first` v2 (`e6e1429`) asks every own person who is already a customer and holds the whole team on any colleague's notice (`ours.py`, `e4a9daa`, `033eaea`); `calls.py` (`6274738`, `ae5665b`) keeps one call at a time (>=24 h offer lead time, confirmation required, <=2 passed calls before owner); `away.py` (`18f6495`) schedules one follow-up for OOO return requests; `research` v4 marks `fit: no` only with quoted file limits/refusals. Cost: owner sees more stuck/rescheduling teams; relative OOO dates (`"day 5"`) fall back to the 3-day gap.
- **Weekly learning loop (`5a79417`, `5246f68`, `50a7223`)**: Scores forecasts (weeks 1–3); if off by >=2 and >=50%, `lead` proposes 1 instruction edit for an active agent, tested by evals (sharing run caps via `Desk.another`) before owner approval (last 3 kept; never tools/limits/reviewer). Cost: 1 run/case.
- **Two adapters (`market/`, `simhours/`)**: `build_market_adapter` runs step save/`--resume`, proactive mail (`a10efbf`), kill switch (`1d36f20`), promise/compaction (`54b25e3`, `0a4f459`), HTTP `402`/`403` empty-key pause (`0393944`), and heartbeat polling (`28c5bbe`, `27d6483`). Unseen markets omit free times (`6560ff8`), book earliest undated slot (`e3f077a`), state only rules on rejected orders, and ask owner on uncertain discounts (`5ce5ded`).

## Persistence, Tiers, and Registries

- **Persistence**: WAL SQLite (`synchronous=FULL`, `secure_delete=ON`), LangGraph sync checkpoints, OS locks, mode-`0600` token file (`state/secret/<run>.json`).
- **Tiers**: `never` first (opt-outs, gaps, blocked tools, past/overlapping calls, caps, prior `no`), then `wait` (discounts, pilots, approval mode, holds, unapproved entries, capacity), then stricter of kind/agent.
- **How a run goes on**: Every event, job, and action is a row with its state. After a stop, crash, or cap the same command (`--resume` in `market/`) opens the same run, finishes open jobs from their checkpoint, and tries open actions again under the same key. A door that can look up is asked first whether the first try arrived. An action that nobody can confirm becomes `unknown` and goes to the owner.
- **A new product, rule, or agent is a new entry**: one YAML file in `registry/products/` (prices, claims with evidence files, limits), one entry in `registry/rules.yaml` (its `type` says how code holds it; without a type agents only read it, and `RULES.md` says that code does not enforce it), or one YAML file in `registry/agents/` (context, tools with tiers, triggers; it inherits `base.yaml` and cannot loosen it). The loader checks each entry against its schema, and an unapproved entry waits for the owner. Shown by `spec-clinic.yaml` (`tests/test_second_product.py`), `tests/test_crew.py::test_a_new_agent_is_a_new_file_and_nothing_else`, and `tests/test_rules.py::test_a_new_rule_from_the_owner_counts_at_once`.
- **Registries**: Products, rules, agents, and owner (`gatehouse.yaml` v4, 20-minute calls matching approved templates, `00e452a`) load via schemas. `product_of` checks last mail, `fit`, or sole live product (`3334cd1`); `spec-clinic` first mail is approved (`efa77f7`, `spec-clinic-mail-2026-12-26`).
