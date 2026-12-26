# Autonomy Boundaries

All external writes pass through one exit (`src/gatehouse/core/perform.py`); policy tiers (`act`, `act_and_tell`, `wait`, `never`) hold in code (`src/gatehouse/core/policy.py`).

## Alone (`act` / `act_and_tell`)

- Approved-template outreach, prospect replies, owed updates, and free-slot calls when `approval_mode` is off, logged to the owner (`act_and_tell`). `TRACE: to come`
- Pipeline stages, weekly/risk reports, and internal messages to own people (`ask`). `TRACE: to come`
- Clear-phrase opt-outs in code without a model; agent opt-outs, declines, holds, fit verdicts, forecasts, memory writes, and `forget_me` erasures. `TRACE: to come`
- Stricter house rules (`note_rule`) and team holds (`hold`) count at once; anything loosening a rule waits for the owner. `TRACE: to come`
- In an unseen external market, list-price orders without a discount, hold, size limit, or owner rule go out directly. `TRACE: to come`

## Waits for the Owner (`wait`)

- Discounts (Rule 4), pilots under Gatehouse rules (Rule 7), and any unapproved price, template, offer, or rule wait for approval of exact text, amount, and team. `TRACE: to come`
- Agent-written `mail`, `reply`, and `owed` wait while `approval_mode` is on (Rule 9); mail to own people does not. `TRACE: to come`
- Held teams, first mails after a colleague reply, unknown filter fields, unknown kinds, `wait`/unlisted tools, and orders past `capacity.at_once` wait. `TRACE: to come`
- While the owner is away, the stand-in approves up to `$1,000` (Rule 12), never discounts, unapproved entries, or arrival checks. `TRACE: to come`
- Prospect contact waits while a newer mail from that person/address/team is unread, or while delivery is `unknown`. `TRACE: to come`

## Never (`never` / Hard Stops)

- Contacting an opted-out person, normalized address, or team — no exception, apology, or approval override (Rule 1). `TRACE: to come`
- Sending after `stop` (kill switch); events during `stop` answer `ignored` and Sim Hours runs never resume. `TRACE: to come`
- Breaking the 3-day gap (Rule 2), mailing after a reply/decline/handover, double-booking a call, or exceeding a weekly cap. `TRACE: to come`
- Typed prices/discounts, extra proposal fields, claims without evidence at `live_commit`, skipping `reviewer`, or sending after owner `no`. `TRACE: to come`
- Non-owner registry edits, `never` tools, duplicate keys, or exceeding daily list-price (`$10`/day; 80% people-only) or real-money (`$1.00`) caps. `TRACE: to come`
