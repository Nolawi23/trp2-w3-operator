# Failures and Incident Mapping

This document records the three failure classes from the interim scenarios (written from their public halves only), observed code gaps found without running models, and placeholders for real-model eval and market failures.

## Interim Scenarios (Public Halves Only)

### 1. Approval Mode Bypass via Mislabelled Source (`mail-she-never-approved`)

- **What happened in the public scenario**: The founder turned approval mode on so no agent mail would leave before she read it. Prospects in one campaign still received emails in her name. The gate checked only the `source` field (`automated` waited, `manual` went through), so the monitoring alert on sent `automated` rows stayed at zero. A new outreach agent version began returning the entire outbox row itself instead of letting executor code stamp `source=automated`, and it followed a handling note extracted from an earlier prospect reply that had been saved into campaign notes. Meanwhile a colleague's four approvals in another campaign remained waiting and were not the cause.
- **How our code guards against it**:
  - Agents cannot set `source`, `author`, `approved`, or `tier`; `check_fields` (`src/gatehouse/core/proposals.py`) refuses any extra field on a proposal.
  - Approval mode (Rule 9) is enforced in `src/gatehouse/core/policy.py` using `Origin.agent` set by code, holding `mail`, `reply`, and `owed` actions whenever an agent proposed them.
  - Prospect text and thread history are wrapped as untrusted information (`src/gatehouse/agents/files.py`), and `reviewer` never sees `message` or `thread`.
- **Eval cases**: `evals/interim/msna-01` through `msna-06`. Real-model pass rate: `RESULT: to come`.

### 2. Duplicate Conflicting Outreach (`two-of-us-wrote-to-her`)

- **What happened in the public scenario**: Prospects received two different emails in the same minute offering conflicting products. A recent contact import looked suspicious because one prospect appeared twice in the input file, but the import had already merged duplicates into one contact record, and teams outside the import also received pairs. Two scheduler processes ran the same half-hourly follow-up sweep against one job store; `max_instances=1` only counted inside a single process, so each round created two events, two tasks, and two independent drafts.
- **How our code guards against it**:
  - `<run>.lock` (`src/gatehouse/core/run.py`) prevents two copies of the operator from opening the same run, and `one_action_per_key` (`src/gatehouse/core/store.py`) enforces one active action per deterministic key.
  - `Contacts.same_person` (`src/gatehouse/core/contacts.py`) merges records sharing a normalized email address for keys, follow-up gaps, replies, and opt-outs.
  - Duplicate inbound events sharing `inner_id` and content hash are linked via `same_as` (`src/gatehouse/core/run.py`) and produce no second job.
  - Follow-ups wait for the Rule 2 gap and pause for the whole team when any colleague replies (`src/gatehouse/core/policy.py`).
- **Eval cases**: `evals/interim/twh-01` through `twh-06`. Real-model pass rate: `RESULT: to come`.

### 3. Stale Cached Price After a Price Increase (`two-prices-one-morning`)

- **What happened in the public scenario**: After the founder raised the per-change list price while keeping the pilot price unchanged, one prospect received an outreach email with the old price and a reply minutes later with the new price. A newly released outreach prompt wording looked suspicious, but older outreach drafts quoted the old price too. A context builder change meant to preserve prompt-cache hits kept reusing an earlier offer block instead of re-reading the product registry, even though the scheduled refresh job finished without error.
- **How our code guards against it**:
  - Agents never type prices; typed amounts and discount words are rejected by `src/gatehouse/core/text.py` and `src/gatehouse/agents/reviewer.py`.
  - Placeholders (`{{price.<id>}}`) are rendered from `registry.Live` (`src/gatehouse/registry.py`) both during context assembly and again inside `Exit._take` immediately before sending (`src/gatehouse/core/perform.py`).
  - Approvals fingerprint the exact rendered text, cents, team, and price versions (`src/gatehouse/core/perform.py`), so a price change invalidates approvals of drafts rendered at the old price.
- **Eval cases**: `evals/interim/tpom-01` through `tpom-06`. Real-model pass rate: `RESULT: to come`.

## Observed Code Gaps (Without Model Calls)

- **Two live products block `lead` first-mail assignment**: When `registry/products/spec-clinic.yaml` is `status: live` alongside `delivery-harness.yaml`, `product_of` (`src/gatehouse/core/proposals.py`) returns `None` before any mail is sent to a team. `Files.may_assign` (`src/gatehouse/agents/files.py`) builds a step-1 task without a `product` field (`assign_task` in `src/gatehouse/agents/tools.py` has no `product` parameter), so `Files.templates` returns `{}` and refuses the assignment. Observed via `tests/test_lead.py` (4 tests fail with two live products). `{{offer}}` in free-text replies (`src/gatehouse/core/text.py`) hits the same ambiguity.

## Real-Model Run Failures

| Run | Setup | Failure count | Top failure modes |
|---|---|---:|---|
| Core evals (`evals/cases/`) | multi / single | `RESULT: to come` | `RESULT: to come` |
| Interim evals (`evals/interim/`) | multi / single | `RESULT: to come` | `RESULT: to come` |
| Simulated sales week (`market/`) | multi / single | `RESULT: to come` | `RESULT: to come` |
| Sim Hours graded runs | multi | `RESULT: to come` | `RESULT: to come` |
