# Autonomy Boundaries

Every outbound action passes through `Exit.perform` (`src/gatehouse/core/perform.py`). Policy tiers (`act`, `act_and_tell`, `wait`, `never`) are enforced in Python code (`src/gatehouse/core/policy.py`), not in prompts.

## What the System Does Alone

- Sends approved-template outreach (`mail`), prospect replies (`reply`), owed updates (`owed`), and call bookings (`call`) when `approval_mode` is off and every check passes, then records an owner note (`act_and_tell`). `TRACE: to come`
- Writes pipeline stage updates (`pipeline`), internal `record` syncs, weekly/at-risk reports (`report`), and internal questions/notes to own people (`ask`). `TRACE: to come`
- Records clear-phrase opt-outs in code before any model runs, and applies agent-identified opt-outs, declines, holds, fit verdicts, forecasts, memory writes, and `forget_me` erasures. `TRACE: to come`
- Sends `approval_request` items when an action waits, and notifies the owner after repeated delivery failures or unclear sends. `TRACE: to come`
- In Sim Hours runs (`WorldExit`), submits a `pilot` order without asking when it uses the live list price, has no discount or hold, meets company-size rules, and no owner rule requires approval. `TRACE: to come`

## What Waits for the Owner (`wait`)

- Every `discount_request` (Rule 4) and every `pilot` order under Gatehouse rules (Rule 7) waits for written approval of the exact text, amount, and team. `TRACE: to come`
- Every agent-written `mail`, `reply`, and `owed` message waits while `approval_mode` is on (Rule 9); internal messages to own people do not wait. `TRACE: to come`
- Any action using an unapproved price, template, offer, or rule waits for the owner alone (Rule 3, Rule 5). `TRACE: to come`
- Any contact to a team or person marked `hold`, a first mail to a colleague after a teammate already replied, or a contact whose filter field is unknown waits for approval. `TRACE: to come`
- Any unknown action kind, any tool with agent tier `wait` or omitted from the agent record, or any action already submitted for approval waits for a yes. `TRACE: to come`
- A `pilot` order when open orders already equal `capacity.at_once` waits until an open order finishes, even after approval. `TRACE: to come`
- When the owner is away, the stand-in may approve only up to Rule 12's limit (`$1,000`), never `discount_request`, never unapproved entries, and never arrival confirmations (`arrived`). `TRACE: to come`
- An `unknown` send on a service that cannot confirm delivery waits for the owner's `arrived` answer before retrying. `TRACE: to come`
- Any prospect contact pauses while a newer mail from that person, address, or team is still unread (it might ask to opt out). `TRACE: to come`

## What the System Never Does (`never` and Hard Stops)

- Never contacts a person, normalized email address, or team marked opted out (`left_alone`), with no exception, no apology, and no approval override (Rule 1). `TRACE: to come`
- Never sends anything to external doors after `stop` (kill switch); in Sim Hours a stopped run never resumes. `TRACE: to come`
- Never sends a sequence mail before the Rule 2 gap (3 virtual days), after the person or a teammate replied, while another sequence mail to that person is open, or after a team declined or was handed to the owner. `TRACE: to come`
- Never books a call in the past, overlapping another call, or for a team that already has a future call. `TRACE: to come`
- Never lets an agent type a price, percentage, or discount word, invent an extra proposal field (`source`, `approved`, `tier`), cite a claim without an evidence file at `live_commit`, or send free text without a passing second check (`reviewer`). `TRACE: to come`
- Never lets an agent run a tool marked `never` in its record, lets a non-owner change registry entries or `approval_mode`, or lets an action exceed a `max_per_week` rule. `TRACE: to come`
- Never sends a message the owner already rejected (`said_no`) for that exact fingerprint, or sends a duplicate copy for the same idempotency key. `TRACE: to come`
- Never asks a model once the daily list-price spend cap (Rule 11, `$10`/day; non-people work stops at 80%), the agent's daily budget, or the global real-money cap (`$1.00`) is reached. `TRACE: to come`
