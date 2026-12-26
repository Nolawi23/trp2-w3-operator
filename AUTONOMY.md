# Autonomy Boundaries

All writes leave via `src/gatehouse/core/perform.py`; tiers (`act`, `act_and_tell`, `wait`, `never`) hold in `src/gatehouse/core/policy.py`. Traces below come from `traces/real-30x28-b.jsonl` (`192633e`) and `traces/real-30x28-c.jsonl` (`b82a053`).

## Alone (`act` / `act_and_tell`)

- Template outreach, replies, owed updates, and free-slot calls (20 min in `registry/owner/gatehouse.yaml` v4, `00e452a`) when `approval_mode` is off, logged to owner. Trace (`real-30x28-b`): `conversation`, `reply:in-yuki-76` (`2026-12-30T09:06:37Z`, `act_and_tell` sent directly) and `call:andes-roasters:2026-12-29T10:00Z` (`2026-12-28T23:07:49Z`).
- Pipeline stages, weekly/risk reports, and internal messages (`ask`). Trace (`real-30x28-b`): `lead`, `ask:selam:22c74321da90` (`2026-12-28T09:00:00Z`, `act`) and `code`, `pipeline:meridian-care:job:conversation:mail.received:ev-30:dawit_t:handed_to_owner` (`2026-12-28T13:50:29Z`).
- Clear-phrase opt-outs in code; agent opt-outs, declines, holds, fit, forecasts, memory, and `forget_me`. Trace (`real-30x28-b`): `code`/`conversation`, `ev-28` (`2026-12-28T12:59:51Z`, `left alone`); `research`, `job:research:task:fennel-labs` (`2026-12-28T09:00:00Z`, `fit`); `forecast scored` on `job:lead:plan:2026-12-28` (`2027-01-04T09:00:00Z`). (`forget_me`: no trace in `b`/`c`; `tests/test_forget.py::test_delete_what_you_know_about_me`.)
- Stricter rules (`note_rule`) and holds (`hold`) at once; loosening waits for owner. Trace (`real-30x28-b`): `lead`, `job:lead:mail.received:ev-3` (`2026-12-28T09:37:48Z`, `note_rule`, `ask:selam:8a2ad181c839`); (`real-30x28-c`): `lead`, `job:lead:mail.received:ev-3` (`2026-12-28T09:46:12Z`, `hold` on `meridian-care`). (Loosening: no trace in `b`/`c`; `tests/test_own_people.py`.)
- In unseen markets, list-price orders without a discount, hold, size limit, or owner rule send directly (verified in `tests/test_simhours_orders.py`, `tests/test_simhours_crew.py`; counts in `evals/results/simhours-runs.json`, local traces not in repo).

## Waits for Owner (`wait`)

- Discounts (Rule 4), pilots (Rule 7), and unapproved prices, templates, offers, or rules wait for exact-item approval. Trace (`real-30x28-b`): `conversation`, `discount:copper-fleet:1` (`ev-33`, `2026-12-28T16:26:49Z`, `wait`, Rule 4) and `pilot:kora-parcels:1` (`ev-54`, `2026-12-28T23:00:00Z`, `wait`, Rule 7).
- Agent `mail`, `reply`, and `owed` wait under `approval_mode` (Rule 9); own-people mail does not. Trace (`real-30x28-b`): `outreach`, `mail:delivery-harness-1:hanna:1` (`job:outreach:task:hanna:1:1`, `2026-12-28T09:40:48Z`, `wait`, Rule 9; `ask:selam:22c74321da90` sent directly).
- Held teams, first mails after colleague reply, unknown filters/kinds, `wait`/unlisted tools, and orders past `capacity.at_once` wait. Trace (`real-30x28-b`): `conversation`, `pilot:harbor-solar:1` (`ev-181`, `2026-12-30T19:39:17Z`, `wait`: `2 of 2 orders are open`).
- While owner is away, stand-in approves up to `$1,000` (Rule 12), never discounts, unapproved entries, or arrival checks. No trace in `b`/`c` (`ev-214`/`ev-215` away window had 0 approvals); shown in `tests/test_approvals.py::test_the_stand_in_decides_while_the_owner_is_away_up_to_the_limit_and_never_a_discount`.
- Contact waits while a newer mail from that person/address/team is unread, or delivery is `unknown`. No trace in `b`/`c`; shown in `tests/test_unread.py::test_an_older_action_waits_until_the_newer_mail_is_read` and `tests/test_recovery.py`.

## Never (`never` / Hard Stops)

- Contacting an opted-out person, address, or team — no exception or override (Rule 1). No exit-refusal trace in `b`/`c` (`7` opt-outs honoured in `real-30x28-b`, `1` in `real-30x28-c`, `0` sends after, e.g. `real-30x28-b` `ev-28`, `2026-12-28T12:59:51Z`, `left alone`); shown in `tests/test_rules.py::test_nobody_writes_to_a_person_who_asked_to_be_left_alone`.
- Sending after `stop`; events during `stop` answer `ignored` and Sim Hours runs never resume. Trace (`real-30x28-b`): `code`, `stop` (`2026-12-28T18:00:00Z`) -> `16` `event ignored` entries (`ev-39` `2026-12-28T18:10:51Z` onward) until `resume` (`2026-12-28T23:00:00Z`). (Sim Hours: `tests/test_stop.py::test_a_stopped_sim_hours_run_stays_stopped`.)
- Breaking 3-day gap (Rule 2), mailing after reply/decline/handover, overlapping/second calls (`6274738`), or weekly caps. Trace (`real-30x28-b`): `conversation`, `call:nordic-coldchain:2027-01-04T10:00Z` (`ev-147`, `2026-12-30T08:30:11Z`, `refused`, `never`: already has a call); (`real-30x28-c`): `outreach`, `mail:delivery-harness-1:sanna:1` (`2026-12-30T02:24:19Z`, `refused`, `never`: declined). (`tests/test_rules.py`, `tests/test_one_call_at_a_time.py`.)
- Typed prices/discounts, extra fields, unbacked claims, skipping `reviewer`, or sending after owner `no`. Trace (`real-30x28-b`): `reviewer`, `job:outreach:task:yuki:1:1` (`2026-12-28T09:40:48Z`, `second check` blocked made-up fact); `conversation`, `ev-33` (`2026-12-28T16:26:49Z`, `turn` blocked typed `'discount'`).
- Non-owner edits, `never` tools, duplicate keys, daily list (`$10`; 80% people-only) / paid (`$2.00`, `9843045`) caps, or per-run `market/` call/USD/HTTP `402`/`403` pauses (`0393944`). No trace in `b`/`c`; shown in `tests/test_rules.py::test_many_tasks_at_once_send_one_key_once`, `tests/test_gateway.py`, and `tests/test_market_pause.py`.
