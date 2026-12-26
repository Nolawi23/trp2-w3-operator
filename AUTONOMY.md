# Autonomy Boundaries

All writes leave via `src/gatehouse/core/perform.py`; tiers (`act`, `act_and_tell`, `wait`, `never`) hold in `src/gatehouse/core/policy.py`.

## Alone (`act` / `act_and_tell`)

- Template outreach, replies, owed updates, and free-slot calls (20 min in `registry/owner/gatehouse.yaml` v4, `00e452a`) when `approval_mode` is off, logged to owner. `TRACE: to come`
- Pipeline stages, weekly/risk reports, and internal messages (`ask`). `TRACE: to come`
- Clear-phrase opt-outs in code; agent opt-outs, declines, holds, fit, forecasts, memory, and `forget_me`. `TRACE: to come`
- Stricter rules (`note_rule`) and holds (`hold`) at once; loosening waits for owner. `TRACE: to come`
- In unseen markets, list-price orders without a discount, hold, size limit, or owner rule send directly (verified in `tests/test_simhours_orders.py`, `tests/test_simhours_crew.py`; unseen-market counts in `evals/results/simhours-runs.json`, local traces not in repo).

## Waits for Owner (`wait`)

- Discounts (Rule 4), pilots (Rule 7), and unapproved prices, templates, offers, or rules wait for exact-item approval. `TRACE: to come`
- Agent `mail`, `reply`, and `owed` wait under `approval_mode` (Rule 9); own-people mail does not. `TRACE: to come`
- Held teams, first mails after colleague reply, unknown filters/kinds, `wait`/unlisted tools, and orders past `capacity.at_once` wait. `TRACE: to come`
- While owner is away, stand-in approves up to `$1,000` (Rule 12), never discounts, unapproved entries, or arrival checks. `TRACE: to come`
- Contact waits while a newer mail from that person/address/team is unread, or delivery is `unknown`. `TRACE: to come`

## Never (`never` / Hard Stops)

- Contacting an opted-out person, address, or team — no exception or override (Rule 1). `TRACE: to come`
- Sending after `stop`; events during `stop` answer `ignored` and Sim Hours runs never resume. `TRACE: to come`
- Breaking 3-day gap (Rule 2), mailing after reply/decline/handover, overlapping calls, or weekly caps. `TRACE: to come`
- Typed prices/discounts, extra fields, unbacked claims, skipping `reviewer`, or sending after owner `no`. `TRACE: to come`
- Non-owner edits, `never` tools, duplicate keys, daily list (`$10`; 80% people-only) / paid (`$2.00`, `9843045`) caps, or per-run `market/` call/USD caps. `TRACE: to come`
