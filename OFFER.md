# What we sell

<!-- Written by scripts/build_docs.py from registry/. Do not edit by hand. -->

## delivery-harness (version 5)

**The offer:** a Python support-desk automation built by our harness, and changes to it.

A small support-desk app in Python that our harness builds from a written order, and changes to that app.

| Price | For | Changes in it | Id | Version, approval |
|---|---|---|---|---|
| $300 | accepted change | 1 | `per_change` | v1, Selam Tesfaye |
| $900 | pilot | 3 | `pilot` | v1, Selam Tesfaye |

At most 2 orders at the price `pilot` are open at the same time.

Delivered through `harness-front-door` (`factory@1.0.0`).

### What we can show

All files are at commit [e4a03cd](https://github.com/Nolawi23/trp2-w2-harness/tree/e4a03cdc4bacecc47947cda8258b25acf82d9146).

- **repeat-safe-orders:** It takes orders over the Factory v1 contract. The same order id sent again in a run gets the first answer, so nothing is ordered twice. Evidence (2026-12-19): [src/harness/front_door.py](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/src/harness/front_door.py), [CLAIMS.md](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/CLAIMS.md).
- **separate-examiner:** An examiner that is separate from the builder writes its own tests for each new build. It repeats the tests on money and approvals three times and plants faults to see whether the tests catch them. Evidence (2026-12-19): [CLAIMS.md](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/CLAIMS.md), [DESIGN.md](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/DESIGN.md).
- **safe-fallback:** A build that fails its tests does not go live. A safe fallback answers instead. It moves no money and hands the case to a person. Evidence (2026-12-19): [src/harness/safe_fallback.py](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/src/harness/safe_fallback.py), [CLAIMS.md](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/CLAIMS.md).
- **money-waits:** Money actions above a limit wait for a person's approval. Evidence (2026-12-19): [DESIGN.md](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/DESIGN.md), [CLAIMS.md](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/CLAIMS.md).

### What we do not claim

- That every release passes. In our nine Larkspur runs no build has served a whole shift without trouble yet. The safe fallback took over in runs 1 and 3 to 7, run 2 was lost to an outage, and run 8 was stopped after a test blocked a correct build. In run 9 the build passed its tests and went live, then its deliveries timed out. We have not found the cause. The fallback only helps before a build goes live. After that nothing switches to it by itself. Source: [RESULTS.md](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/RESULTS.md), [CLAIMS.md](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/CLAIMS.md), [evidence/runs/01a28f85-ea62-7656-a78e-a70dde045fd8/worker-log-excerpt.txt](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/evidence/runs/01a28f85-ea62-7656-a78e-a70dde045fd8/worker-log-excerpt.txt).
- That the examiner tests every change. A change that only touches settings goes live after code has validated the settings and the app has answered a health check. In runs 1, 5 and 6 a second version with new code passed only 2 of 11, 1 of 16 and 1 of 15 checks, so it did not go live. Source: [DESIGN.md](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/DESIGN.md), [RESULTS.md](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/RESULTS.md), [src/harness/autonomous_worker.py](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/src/harness/autonomous_worker.py).
- That it works on an existing codebase. The evidence covers Python support-desk apps that the harness built itself. Source: [DESIGN.md](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/DESIGN.md).
- That it was tested on PHP, Go, Node or mobile.
- Any Sim Hours score as proven by the repository. The repository stores none. Source: [CLAIMS.md](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/CLAIMS.md), [RESULTS.md](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/RESULTS.md).

Owner of this entry: Selam Tesfaye. Where it comes from: Interim world 1.0.3, kb-product-delivery-harness, v3 (2026-12-20).

## spec-clinic (version 1)

**The offer:** a written review of one change order that returns open questions and testable acceptance points.

A written review of a team's written order for a change, returning the open questions and testable acceptance points.

| Price | For | Changes in it | Id | Version, approval |
|---|---|---|---|---|
| $120 | spec clinic | 0 | `spec_clinic` | v1, Selam Tesfaye |

Delivered through `written-review`.

### What we can show

All files are at commit [e4a03cd](https://github.com/Nolawi23/trp2-w2-harness/tree/e4a03cdc4bacecc47947cda8258b25acf82d9146).

- **typed-mold-defaults:** Our discovery process records explicit defaults for unanswered points, each with a reason and a risk-if-wrong note, in typed Mold files. Evidence (2026-12-19): [src/harness/discovery_mold.py](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/src/harness/discovery_mold.py), [CLAIMS.md](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/CLAIMS.md).

### What we do not claim

- That we have delivered a standalone spec clinic for an outside team. Our evidence covers discovery molds from our own harness runs only. Source: [CLAIMS.md](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/CLAIMS.md), [DESIGN.md](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/DESIGN.md).
- Any fixed turnaround time or fixed session length for a standalone spec clinic. The repository holds no timing evidence for standalone reviews. Source: [CLAIMS.md](https://github.com/Nolawi23/trp2-w2-harness/blob/e4a03cdc4bacecc47947cda8258b25acf82d9146/CLAIMS.md).

Owner of this entry: Selam Tesfaye. Where it comes from: Week 2 discovery mold workflow (trp2-w2-harness e4a03cd).
