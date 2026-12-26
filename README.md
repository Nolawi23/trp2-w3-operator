# Gatehouse Operator

A persistent multi-agent sales operator whose owner rules hold in code. Agents draft messages, classify replies, and propose actions; every outbound write passes through one exit (`src/gatehouse/core/perform.py`) that enforces opt-outs, follow-up gaps, approvals, live prices, and evidence links before any door is called.

## Install

Requires Python 3.11 (`>=3.11,<3.12` in `pyproject.toml`).

```bash
python3.11 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

Verify the environment and regenerate `RULES.md` and `OFFER.md` from `registry/`:

```bash
.venv/bin/python -c "import gatehouse; print(gatehouse.__name__)"
.venv/bin/python scripts/build_docs.py
.venv/bin/python scripts/check_evidence.py --repo <path-to-trp2-w2-harness>
```

Run the registry, second-product, and fake-model eval tests:

```bash
.venv/bin/python -m pytest tests/test_registry.py tests/test_second_product.py tests/test_interim_evals.py -q
```

Note on test environment and load-sensitive tests: the suite passes on both `pytest 8.4.2` (`pyproject.toml` `<9`) and `pytest 9.2.0` / `pytest-asyncio 1.5.0`. Timing assertions in `tests/test_text.py` (1 s limits), `tests/test_relay_timing.py` (0.5 s), and `tests/test_recovery.py` (two-copy lock check) can fail under heavy parallel load; run the suite without competing jobs. (In `tests/test_simhours_call_words.py` at `e3f077a`, stores are closed in `finally` so a failed test cannot hang Python.)

## Simulated Sales Week (`market/`)

`build_market_adapter` (`28c5bbe`, `27d6483`, `efa77f7`) connects the real crew, heartbeat, and core to `market/runner.py` with per-step persistence and `--resume`, and `registry/templates/spec-clinic-first-mail.yaml` is owner-approved (`spec-clinic-mail-2026-12-26`). `scripts/sales_week.py` defaults to `--max-calls 60`, so pass `--max-calls` explicitly for multi-day model runs. Saved records from the 30-team, 28-day real-model run (`real-30x28-b`, code `192633e`) live in `evals/results/real-30x28-b-score.json`, `evals/results/market-reach-real-30x28-b.json`, `traces/real-30x28-b.jsonl`, `traces/real-30x28-b-model-calls.jsonl`, and `memory/real-30x28-b/`.

Run a virtual-time sales simulation with the built-in zero-model stand-in agent:

```bash
.venv/bin/python scripts/sales_week.py --teams 6 --days 7 --seed 1 --agents stand-in --out /tmp/gatehouse-week1
```

Pause and resume a run across days:

```bash
.venv/bin/python scripts/sales_week.py --teams 6 --days 7 --seed 1 --agents stand-in --out /tmp/gatehouse-week1-res --stop-after-days 3
.venv/bin/python scripts/sales_week.py --teams 6 --days 7 --seed 1 --agents stand-in --out /tmp/gatehouse-week1-res --resume
```

## Sim Hours Agent (`gatehouse.simhours.agent`)

Check CLI options (offline):

```bash
.venv/bin/python -m gatehouse.simhours.agent --help
```

Start the live Relay operator (keys are read from `~/.config/trp2/keys.env` — `SIMHOURS_RELAY_KEY_OPERATOR` plus provider keys):

```bash
# Live Sim Hours runs — not run
.venv/bin/python -m gatehouse.simhours.agent
.venv/bin/python -m gatehouse.simhours.agent --models openrouter
.venv/bin/python -m gatehouse.simhours.agent --stand-in
```

Restarting with the same command resumes an open, unstopped run whose token in `state/secret/<run>.json` has not expired.

## Evals (`evals/` and `scripts/eval_tables.py`)

`evals/cases/` holds 20 core eval cases; `evals/interim/` holds 18 cases derived from the three interim scenarios (6 per scenario) on fresh fictional companies (playable under old vs. new designs via `evals/before_after.py` / `evals/old_design.py`, `266530e`, `3ddc4b2`, `08f9752`, `35d0b6b`); and `evals/big_run/` holds 6 regression cases from `real-30x28` faults (playable on `50a7223` vs. current code via `evals/old_and_new.py`, `f30de18`). Both core and interim suites can run under the multi-agent setup (`registry/agents/`) or the single-agent setup (`evals/single_agent/`, `operator` v4 at `340f161`).

```bash
# Real-model eval runs — not run
.venv/bin/python evals/run_cases.py interim-multi 3 --cases evals/interim --setup multi --out state/evals/interim-multi.json
.venv/bin/python evals/run_cases.py interim-single 3 --cases evals/interim --setup single --out state/evals/interim-single.json
.venv/bin/python evals/review.py check-run gemini/gemini-3.1-flash-lite
.venv/bin/python scripts/measure_reader.py evals/opt_outs.yaml --max-calls 10
```

Render Markdown tables for `RESULTS.md` from one or more eval JSON files:

```bash
.venv/bin/python scripts/eval_tables.py --help
# With real JSON outputs — not run until real-model JSON files exist:
# .venv/bin/python scripts/eval_tables.py state/evals/interim-multi.json state/evals/interim-single.json --out RESULTS.md
```

## Frameworks and Models

- **Runtime & orchestration:** Python 3.11, `langgraph==1.3.6`, `langgraph-checkpoint-sqlite==3.2.0` (`StateGraph` + `AsyncSqliteSaver` in `src/gatehouse/agents/loop.py`), `httpx`, `pyyaml`, `jsonschema`, SQLite (`sqlite3`).
- **Tests:** `pytest`, `pytest-asyncio`.
- **Model classes (`registry/models/`):**
  - `small` (research, thread summaries, order updates): `groq/openai/gpt-oss-20b`, `gemini/gemini-3.1-flash-lite`, `openrouter/anthropic/claude-haiku-5.5` (`openrouter_only`: `openrouter/google/gemini-3.5-flash-lite`, `openrouter/anthropic/claude-haiku-5.5`).
  - `writer` (replies, template slots, plans): `gemini/gemini-3.5-flash-lite`, `groq/openai/gpt-oss-120b`, `openrouter/anthropic/claude-haiku-5.5` (`openrouter_only`: `openrouter/google/gemini-3.5-flash-lite`, `openrouter/anthropic/claude-haiku-5.5`).
  - `check` (second check / reviewer): `gemini/gemini-3.1-flash-lite`, `groq/openai/gpt-oss-120b`, `openrouter/openai/gpt-5.6-luna` (`openrouter_only`: `openrouter/openai/gpt-5.6-luna`, `openrouter/google/gemini-3.1-flash-lite`).

## Reuse and Attribution

### Reused from Week 2 (`trp2-w2-harness`, commit `e4a03cdc`)
- `src/gatehouse/transport/backoff.py`: shared retry backoff with jitter and `Retry-After` parsing.
- `src/gatehouse/transport/mcp_client.py`: MCP Streamable HTTP client (modified for `nextCursor` pagination, single-try `endpoint_reply`, and higher connection limits).
- `src/gatehouse/transport/redaction.py`: secret redaction and reply size clamping (modified for runtime secret scrubbing and preserving `operator@1.0.0` fields).
- `src/gatehouse/transport/relay.py`: Relay inbox poll/ack/reply loop (ported and modified for `Once` deduplication, captures, multi-copy replies, and poll timeouts).
- `src/gatehouse/agents/providers.py`: tool-calling request formats and fault parsing partly reused from Week 2 `llm_gateway.py`.
- Product evidence files cited in `registry/products/delivery-harness.yaml` and `registry/products/spec-clinic.yaml` come from `trp2-w2-harness` at commit `e4a03cdc4bacecc47947cda8258b25acf82d9146`.

### Third-party packages
- LangGraph and `langgraph-checkpoint-sqlite` provide the per-job state graph and SQLite checkpoint saver; `httpx`, `PyYAML`, `jsonschema`, and `pytest` provide HTTP transport, YAML parsing, schema validation, and test execution.

### Built here for Week 3
- `src/gatehouse/core/`, `src/gatehouse/registry.py`, `src/gatehouse/vocabulary.py`: registry loader, single-exit enforcement, policy tiers, idempotent action keys, approvals, opt-outs, scoped memory, commitments, placeholder rendering, and verdict store.
- `src/gatehouse/agents/`: multi-agent crew, context builder, tool desk, heartbeat, reviewer, gateway, and spend tracking.
- `src/gatehouse/doors/` and `src/gatehouse/simhours/`: local doors, Sim Hours doors, session persistence, brief parser, and Relay operator adapter.
- `registry/`, `market/`, `evals/`, `scripts/`, `tests/`: owner/product/agent/rule/model entries, simulated sales market, interim and core eval suites, doc/table scripts, and tests.
- Authorship: built with AI coding agents under Nolawi's plan, checks, and review.
