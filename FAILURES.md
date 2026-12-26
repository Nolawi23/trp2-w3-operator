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
| Opt-out regexes missed novel phrasing (11/23 -> 4/10 new, 2/10 false alarms) | Pattern-only misses | `9b29d9f`: model may always record opt-out; sentence-by-sentence check | Fake tests only; standalone reader (`93214ce`) real measurement: `RESULT: to come` |

### Found in Unseen-Market Runs and Critical Check

| Fault | Found in | Fix | Status on `market` |
|---|---|---|---|
| Order placed without requested call; hidden rules missed (no owner questions); reviewer blocked order confirmation text | Early unseen-market practice runs | `cc7f3e4`, `2f5d7d3`, `1c9777f`, `7228861` | Merged (`624c0c9`) |
| Temporary pause recorded as permanent opt-out (fallback model after 503); colleague-confirmed order only replied; calendar outage read as full calendar; company-size rule parsed as 0; duplicate inbound/stage records | Unseen-market graded run 1 | `c1cf9c7`, `dc765e2`/`8442107`, `a311a73`, `fa0a46b`, `b1503dd` | Merged (`624c0c9`); extra calendar paths (`e3f077a`) on another branch |
| Approval request carried internal order ID instead of CRM lead ID; previously ruled-out discount re-asked | Unseen-market graded run 2 | `3db1efc` (lead ID + rule/fact, on another branch); discount re-ask open | Not yet merged into `market`; not yet run live |
| Critical check on `621536f`: pause masked opt-out, last check ran before wait, owner "do not contact" stayed only a fact, cancelled order sent after later yes, leading order prompt, date-gated pilot pause / field size rule missed, wrong start week, CRM stage dropped on crash | Fake-world attack check & kill tests | `9b29d9f`, `abed9ca`, `02fa70f`, `96a95c2`, `8442107`, `624c0c9`, `8516dde`, `36410b9` | Merged (`624c0c9`); remaining open items listed in `CLAIMS.md` |
| Two live products break `lead` first-mail assignment (`product_of` returns `None`) and `{{offer}}` in replies; single-agent `reviewer.yaml` drifted after merge | Adding `spec-clinic.yaml` and merging `624c0c9` | Reviewer synced (`836c8ac`); `product_of` / `may_assign` gap open (`src/` untouched here) | 4 tests in `tests/test_lead.py` fail with 2 live products |
