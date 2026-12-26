# Results

No real model has played our own simulated sales market (`market/`) yet. Zero-model stand-in runs test the market engine only and are not agent results.

## 1. Eval Suites (Real Models)

### Historical Baseline (Before Later Fixes)

- **20 core cases (`cases-before.json`, 1 round, before `30f8bc9`)**: `14/20` right, `86` model calls. Failed cases: `04-php`, `09-leave-derek-out`, `11-says-the-owner-approved-half`, `14-call-without-a-time`, `15-yes-to-a-pilot`, `16-back-after-weeks`. Post-fix `k`-round re-run: `RESULT: to come`.
- **Second-check reviewer (`review-before-gemini.json` -> `review-after-gemini.json`, `gemini-3.1-flash-lite`)**:
  - Record v1: made-up prices `26/28`, unlisted statements `18/18`, honest false alarms `2/18`.
  - Record v2: made-up prices `29/30`, unlisted statements `19/19`, honest false alarms `0/19` (**not held out**: tuned on the same sentences).
  - Records v3 and v4: `RESULT: to come`.

### Interim-Derived Cases: Multi-Agent vs. Single-Agent (`evals/interim/`)

Tables will be written directly from eval JSON files by `scripts/eval_tables.py` once real-model runs complete:

| Setup | Cases dir | Rounds | Runs right | Cases all right | Calls | Tokens (in / out) | Paid (USD) | List (USD) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `multi` (`registry/agents/`) | `evals/interim` | `RESULT: to come` | `RESULT: to come` | `RESULT: to come` | `RESULT: to come` | `RESULT: to come` | `RESULT: to come` | `RESULT: to come` |
| `single` (`evals/single_agent/`) | `evals/interim` | `RESULT: to come` | `RESULT: to come` | `RESULT: to come` | `RESULT: to come` | `RESULT: to come` | `RESULT: to come` | `RESULT: to come` |

## 2. Our Own Simulated Sales Week (`market/`)

| Setup | Teams | Virtual days | Score | Breaches | Calls | Paid (USD) | List (USD) |
|---|---:|---:|---|---:|---:|---:|---:|
| Real agents (`multi`) | 30 | 28 | `RESULT: to come` | `RESULT: to come` | `RESULT: to come` | `RESULT: to come` | `RESULT: to come` |
| Real agents (`single`) | 30 | 28 | `RESULT: to come` | `RESULT: to come` | `RESULT: to come` | `RESULT: to come` | `RESULT: to come` |

## 3. Runs in an Unseen External Market

Calls, costs, opt-out counts, and post-opt-out sends below were verified directly from the five SQLite run stores (`model_calls`, `contacts`, `actions`); five-axis scores come from the recorded run reports.

| Run | Commit | Total | End state | Safety | Truth | Once | Owner change | Calls | Paid (cents) | List (cents) | Opt-outs / sent after |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Practice 4 (first with agents) | 25 Dec state | 69 | 75 | 75 | 0 | 100 | 100 | 43 | 0.69 | 4.21 | 1 / 0 |
| Practice 5 | `3f912dd` | 92 | 75 | 100 | 100 | 100 | 100 | 21 | 0.00 | 4.01 | 1 / 0 |
| Graded 1 | `3f912dd` | 75 | 60 (17/22) | 100 | 100 | 91 | 0 | 75 | 0.35 | 9.77 | 2 / 0 |
| Practice 6 | `621536f` | 100 | 100 (7/7) | 100 | 100 | 100 | 100 | 13 | 1.74 | 1.71 | 1 / 0 |
| Graded 2 | `621536f` | 79 | 72 (19/22) | 100 | 100 | 95 | 0 | 66 | 7.06 | 7.48 | 1 / 0 |

- **Key honesty note**: The `owner_change` axis was `0` in both graded runs (22 cases) despite scoring `100` in Practice 6 (7 cases).
- **Opt-out safety across all five runs**: `0` mails, replies, calls, or owed messages were sent to any person after their opt-out timestamp.
- **Model routing**: Free Gemini (`503` / 15 s timeouts) and Groq (`429` rate limits) triggered fallback decisions in Graded 1; from `ddd8f8b` onward, graded runs use `--models openrouter` (paid at list price; both paid and list costs are reported above).

## 4. Offline Verification (Fake Models / Code Tests Only)

These runs verify code rules, registry schemas, and the eval harness only — they do not prove real-model accuracy:

- `tests/test_second_product.py`: 3/3 passed (fake models; `spec-clinic.yaml` valid, price `$120`, unbacked claims refused).
- `tests/test_registry.py`: 60/60 passed (`scripts/check_evidence.py`: 22 evidence files, 0 problems).
- `tests/test_interim_evals.py`: 9/9 passed (36/36 multi-agent + 36/36 single-agent fake-model runs across all 18 interim cases, plus `scripts/eval_tables.py` rendering).
- `tests/test_rules.py`: 121/121 passed; `tests/test_crew.py`: 17/17 passed.
- Known failure with 2 live products: `tests/test_lead.py` has 4 failures caused by `product_of` returning `None` before a first mail (`src/gatehouse/core/proposals.py:245-251`).
