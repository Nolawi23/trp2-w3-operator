# Autonomy Boundaries

Every external write passes through one exit (`src/gatehouse/core/perform.py`). Policy tiers (`act`, `act_and_tell`, `wait`, `never`) hold in code (`src/gatehouse/core/policy.py`), never only in prompts.

## Alone (`act` and `act_and_tell`)

- Sends approved-template outreach, prospect replies, owed updates, and free-slot call bookings when `approval_mode` is off, then logs an owner note (`act_and_tell`). `TRACE: to come`
- Writes pipeline stages, weekly/at-risk reports, and internal messages to own people (`ask`). `TRACE: to come`
- Records clear-phrase opt-outs in code without a model; applies agent opt-outs, declines, holds, fit verdicts, forecasts, memory writes, and `forget_me` erasures. `TRACE: to come`
- Records stricter house rules (`note_rule`) and team holds (`hold`) at once; anything that loosens a rule goes to the owner. `TRACE: to come`
- In an unseen external market (`WorldExit`), submits a list-price order without asking when no discount, hold, company-size limit, or owner rule requires approval. `TRACE: to come`

## Waits for the Owner (`wait`)

- Discounts (Rule 4), pilots under Gatehouse rules (Rule 7), and any action using an unapproved price, template, offer, or rule wait for written approval of the exact text, amount, and team. `TRACE: to come`
- Agent-written `mail`, `reply`, and `owed` wait while `approval_mode` is on (Rule 9); internal messages to own people do not wait. `TRACE: to come`
- Teams on `hold`, first mails after a colleague replied, unknown filter fields, unknown action kinds, tools marked `wait`/unlisted, and orders above `capacity.at_once` wait. `TRACE: to come`
- While the owner is away, the stand-in approves up to Rule 12's limit (`$1,000`), never discounts, unapproved entries, or delivery arrival checks. `TRACE: to come`
- Outbound prospect contact waits while a newer mail from that person, address, or team is unread, or when a service cannot confirm delivery (`unknown`). `TRACE: to come`

## Never (`never` and Hard Stops)

- Never contacts an opted-out person, normalized address, or team — no exception, apology, or approval override (Rule 1). `TRACE: to come`
- Never sends after `stop` (kill switch); events arriving during `stop` answer `ignored` and nothing resumes without the owner (and never resumes in Sim Hours). `TRACE: to come`
- Never breaks the Rule 2 follow-up gap (3 virtual days), mails after a reply/decline/handover, double-books a call, or exceeds a weekly cap. `TRACE: to come`
- Never lets an agent type prices/discounts, add extra proposal fields, cite claims without evidence at `live_commit`, skip the second check (`reviewer`), or send after a prior owner `no`. `TRACE: to come`
- Never lets a non-owner change registry entries, lets an agent call a `never` tool, sends twice for one key, or spends past daily list-price (Rule 11, `$10`/day; 80% people-only) or real-money (`$1.00`) caps. `TRACE: to come`
