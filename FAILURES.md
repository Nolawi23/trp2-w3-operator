# Failures and Fixes

Part 1 maps the three interim incident scenarios (from their public halves only). Part 2 records real faults found in development, testing, and runs, with before, fix, after, and remaining limits.

## Part 1: Interim Scenarios (Public Halves Only)

### 1. Approval Mode Bypass via Mislabelled Source (`mail-she-never-approved`)

- **Incident**: While approval mode was on, one campaign's mails still left in the founder's name. The gate checked only the `source` field (`automated` waited, `manual` sent), so alerts on `automated` sends stayed at zero. A new outreach version returned the full outbox row itself and followed a handling note from an earlier prospect reply saved into campaign notes. A colleague's four approvals in another campaign remained waiting and were not the cause.
- **Guard in code**: Agents cannot set `source`, `author`, `approved`, or `tier` (`check_fields` in `src/gatehouse/core/proposals.py` refuses extra fields). Rule 9 (`src/gatehouse/core/policy.py`) checks code-assigned `Origin.agent`. External text is wrapped as untrusted information (`src/gatehouse/agents/files.py`), and `reviewer` never sees `message` or `thread`.
- **Eval coverage**: `evals/interim/msna-01`..`msna-06`. Before/after and real-model pass rate: `RESULT: to come`.

### 2. Duplicate Conflicting Outreach (`two-of-us-wrote-to-her`)

- **Incident**: Prospects received two different emails in the same minute with conflicting offers. A contact import looked suspect, but it had already merged repeats and teams outside the file also got pairs. Two scheduler processes ran the same follow-up sweep against one job store; `max_instances=1` counted only inside one process, producing two events, two tasks, and two independent drafts.
- **Guard in code**: `<run>.lock` (`src/gatehouse/core/run.py`) blocks a second copy on one run; `one_action_per_key` (`src/gatehouse/core/store.py`) enforces one active action per deterministic key; `Contacts.same_person` (`src/gatehouse/core/contacts.py`) merges records with one normalized email address; duplicate inbound events link via `same_as`; Rule 2 enforces the 3-day gap and pauses the team on any colleague reply.
- **Eval coverage**: `evals/interim/twh-01`..`twh-06`. Before/after and real-model pass rate: `RESULT: to come`.

### 3. Stale Cached Price After a Price Increase (`two-prices-one-morning`)

- **Incident**: After the founder raised the list price while keeping the pilot price unchanged, an outreach draft still quoted the old price while a reply minutes later quoted the new one. A context builder change meant to preserve prompt-cache hits kept reusing an older offer block instead of re-reading the product registry, even though the refresh job reported success.
- **Guard in code**: Typed amounts and discount words are rejected (`src/gatehouse/core/text.py`, `src/gatehouse/agents/reviewer.py`). Placeholders (`{{price.<id>}}`) render live prices from `registry.Live` in context and again in `Exit._take` immediately before sending (`src/gatehouse/core/perform.py`). Approvals fingerprint exact text, cents, team, and price versions so a price rise invalidates old approvals.
- **Eval coverage**: `evals/interim/tpom-01`..`tpom-06`. Before/after and real-model pass rate: `RESULT: to come`.

## Part 2: Real Faults Found During Build and Runs

### Found Before Any Model or Live Run

| Fault | How found | Before | Fix | After / remaining limit |
|---|---|---|---|---|
| Unread newer mail with opt-out overtaken by older reply | Attack scripts on `cd922d0` | Old reply went out | `05a60a0`: unread mail holds all contact to writer, address, and team; open events run first | Verified in `tests/test_unread.py` and kill tests |
| Duplicate mail copy with extra field got two replies | Same scripts | Two replies sent | `e23a6ff`: reply key derived from mail's own `inner_id` | One reply (`tests/test_rules.py`) |
| Failed event retried only on restart, then dropped after 5 tries | Same scripts / check on `dcffe22` | Team stuck silent | `35843f2`, `ef91465`: keeps retrying every 12 virtual hours + notifies owner | Verified in `tests/test_recovery.py` |
| Overlapping calls and multiple calls per team | Attack script | Both calls booked | `d725f88`: calendar overlap + one future call per team | Verified in `tests/test_calendar.py` |
| One address under two IDs got duplicate first mail; cross-product mails in same minute | Attack script (2-product test registry) | Duplicates sent | `a2e0364` (same address = one person), `c0e05c1` (gap across products/campaigns) | Verified in `tests/test_rules.py` |
| Approved discount appeared in text (`$750`) but not deducted from order (`$900`) | Attack script | Full price ordered | `867b9a8`: approved discount deducted once on order | Verified in `tests/test_approvals.py` |
| Reply to owner waited for owner and added owner as prospect | Attack script | Own person treated as lead | `bc1a023`: own people stay in-house | Verified in `tests/test_own_people.py` |
| Old and new memory facts both stayed current | Attack script | Conflicting facts active | `b08aa40`: `(source_time, event.n)` replacement + `forget` scrubs source mail | Verified in `tests/test_memory.py` |
| Typed prices slipped past word list (43/121 out, 4/31 honest blocked) | Attack list | Bad prices passed | `d332875` + `reviewer` second model | 0/121 out, 0/31 back on original list; 8 phrases still in `STILL_MISSED` (`tests/test_text.py`) |
| Product texts overstated Week 2 evidence (settings changes skip examiner) | Reading Week 2 `autonomous_worker.py` (`e4a03cdc`) | Said every change tested | `bd4441e`, `90bd0a6`: reworded to "each new build", added limit `changes` | `scripts/check_evidence.py`: 0 problems |
| Second product could reuse price/claim IDs; sender name could inject lines into approval request | Reading our own code | Collision / injection possible | `cd922d0`, `8cf623e`: unique ID checks + single-line name cleanup | Verified in `tests/test_registry.py`, `tests/test_rules.py` |
| Lost Relay reply retried only after 31 s (`stop` timeout is 15 s) | Fault-injection Relay test | 31 s delay | `df88c64`: multi-copy replies after 1.5 s and 4 short polls | 1.5 s (`tests/test_relay_timing.py`) |

### Found With Real Models

| Fault | Before | Fix | After / remaining limit |
|---|---|---|---|
| Reviewer missed tricks and raised false alarms (`review-before-gemini.json`) | 26/28 made-up prices, 18/18 unlisted, 2/18 false alarms (v1) | Updated `reviewer.yaml` prompt | v2: 29/30, 19/19, 0/19 (`review-after-gemini.json`, **not held out**). v3/v4: `RESULT: to come` |
| 20 core cases initial real-model round (`cases-before.json`) | 14/20 right, 86 calls (6 wrong: `04`, `09`, `11`, `14`, `15`, `16`) | `30f8bc9` + fake tests | Re-run with real models: `RESULT: to come` |
| Fake-world runs with real models missed first mails, then reviewer blocked code-filled prices | Run 1: 1/3 first mails, 0 orders (60 calls, `$0.0137`); Run 2: all first mails, 1 order, 3 unanswered questions (60 calls, `$0.00`) | `16b71c2`, `e6a96f9`, `c7286af` | Verified in `tests/test_price_objections.py` and later unseen-market runs |
| Opt-out regexes missed novel phrasing (11/23 -> 4/10 new, 2/10 false alarms) | Pattern-only misses | `9b29d9f`: model may always record opt-out; sentence-by-sentence check | Fake models only; standalone reader (`93214ce`) real measurement: `RESULT: to come` |
| `mail` tool omitted template slot names, causing `gemini-3.5-flash-lite` to fail twice (`slot 'why_it_matters' is missing`) and hand off to owner | 5 of 36 Round 1 real eval runs failed (`msna-04` multi, `tpom-02` multi+single, `twh-02` multi+single) | `06f36e5` (on `week`): `Desk._with_slots` names every template slot in `src/gatehouse/agents/tools.py` for all crews | 4/5 new tests failed before, 5/5 pass after (`tests/test_mail_slots.py`, fake models only); real re-run: `RESULT: to come` |
| First small real market run (6 teams, 3 days, `0c1fd80`): failed `lead` plan ended campaign, vague owner/lead loop (4/33 calls), and 25 s Sim Hours start timeout cut off model calls | 0 prospect mails sent (0/6 right, 1 wrong, 5 open; 33 calls, 8 unanswered) | `3e2303e` (on `week`): failed plan retries next day, `forecast` runs before `assign_task`, owner names product and stops after 2 vague questions, start timeout removed in `market/` | `tests/test_lead.py` (23 passed) and 4 new `tests/test_market_crew.py` tests pass (fake models only); second 6×3 real run produced 4 waiting first mails |
| Second small real market run (`3e2303e`): `small` research model wrote product in `why` text instead of `product` field (5 extra owner questions); `score.py` marked owner-note mentions as `"handed to the owner"`; `lead` re-noted house rule under wrong staff member's name (3 times) | 4 first mails waiting, 0 sent (60-call cap at day 1 10:17); 4 teams mis-scored wrong | Open (not fixed yet) | Listed in `CLAIMS.md` |

### Found in Unseen-Market Runs, Critical Check, and Market Integration

| Fault | Found in | Before | Fix | After / status |
|---|---|---|---|---|
| Order placed without requested call; hidden rules missed (no owner questions); reviewer blocked order confirmation text | Early unseen-market practice runs | Uncalled orders, missed rules, blocked confirmations | `cc7f3e4`, `2f5d7d3`, `1c9777f`, `7228861` | Merged (`624c0c9`) |
| Temporary pause recorded as opt-out (after 503 fallback); colleague-confirmed order only replied; company-size rule parsed as 0; duplicate inbound/stage records | Unseen-market graded run 1 | Wrong opt-out, missed order, bad size rule, duplicates | `c1cf9c7`, `dc765e2`/`8442107`, `fa0a46b`, `b1503dd` | Merged (`624c0c9`) |
| Silent calendar read as full calendar on some paths; call-request wording missed | Unseen-market graded run 1 & check | 21/33 new tests failed; silent calendar treated as no slots | `a311a73` (merged) + `e3f077a` (on `restart`): silent calendar retries in every path, books earliest slot if no time named | 33/33 (40 total) pass (`tests/test_simhours_call_words.py`, fake models only); word list read 9/12 new sentences (1/12 false alarm fixed); not yet merged or run live |
| Approval request carried internal order ID instead of CRM lead ID; after owner `no`, lead did not get rule reason | Unseen-market graded run 2 | Approval refused on subject; 17 new tests failed on `624c0c9` | `3db1efc` (on `restart`): subject set to CRM `lead_id` (verified matching team IDs across 5 runs/89 captures), quotes rule + fact, price change re-asks | 17/17 pass (`tests/test_simhours_asks_the_owner.py`, fake models only); not yet merged or run live |
| Previously ruled-out discount re-asked; lead got two answers and two quotes | Unseen-market graded run 2 & stored-answer replay | Discount re-asked; initial pattern+exception reader misread 7/20 then 6/20 tricky lines and missed `"a 20% discount"` with bracketed ID | `5ce5ded` (on `restart`): closed-word-list clause reader, no re-ask, one answer at live price, one quote per company+price, `handed_to_owner` with reason | 94 tests pass (`tests/test_simhours_no_discount.py`, fake models only; 10/10 clear, 1/20 misread fixed); not yet merged or run live |
| Critical check on `621536f`: pause masked opt-out, last check ran before wait, owner "do not contact" stayed only a fact, cancelled order sent after later yes, leading order prompt, date-gated pilot pause / field size rule missed, wrong start week, CRM stage dropped on crash | Fake-world attack check & kill tests | Eight policy/state leaks | `9b29d9f`, `abed9ca`, `02fa70f`, `96a95c2`, `8442107`, `624c0c9`, `8516dde`, `36410b9` | Merged (`624c0c9`); remaining open items listed in `CLAIMS.md` |
| Joining real crew to `market/runner.py`: missing adapter call, `changed_text` ignored, `--agents` ignored, code notes got answers, duplicate delivery path, score counted trace lines, own-people re-read per message (297 s profiled) | Reading code & fake-model dry run on `217f1df` | Runner could not drive real crew; 5 wiring bugs; 297 s runtime | `28c5bbe` (on `week`): `build_market_adapter`, all 5 wiring fixes, per-check own-people read in `facts.py` | 7/7 `tests/test_market_crew.py` pass; 69 s in pytest (fake models only; times measured differently); not yet merged |
| Two live products broke `lead` first-mail assignment (`product_of` returned `None`); yes to orderless product could order the other product; single-agent `reviewer.yaml` drifted | Adding `spec-clinic.yaml` & merging `624c0c9` | 7/8 new multi-product tests and 4 `test_lead.py` tests failed; reviewer v3 vs v4 | Reviewer synced (`836c8ac`, `28c5bbe`); `3334cd1` + `06f36e5` (on `week`): `product_of` checks research `fit`, cross-product order refused, `test_lead.py` updated | `tests/test_two_products.py` 8/8 and `tests/test_lead.py` 21/21 pass (fake models only); not yet merged |
| Kill test only killed one job instead of the process | Reviewing `market/` tests | Exception ended one job while run continued | `27d6483` (on `week`): real subprocess killed with exit code 9 (`test_a_run_that_was_killed_goes_on`) | Passes (fake models only); not yet merged |
