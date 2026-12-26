# Evaluation results

90 of 90 held-out erasures across 3 seeds left nothing behind in the stores the eraser answers for. Earlier index versions still held the person in 3 of 90, and current records remained in 0 of 90. The verifier called 0 of 90 complete while records remained.

Run 2026-12-26 on commit `2cd556f` plus this change, seeds 7, 8, 9, embedding model `erasure-proof/hashing-64`. This is the hashing embedder, not the pinned model: search quality is lower, which changes which tickets cached answers quote and how many control questions find their document. This SQLite build zeroes deleted rows by default (`secure_delete` on), so free pages hold nothing here.

Each row is the segment's worst seed, named in its second column. A record counts as left when the oracle finds it. The stores the eraser answers for are the ones it registers, the registry, the earlier versions of its chunks table and the free pages of its SQLite files; earlier versions in a tagged snapshot are reported but not gated. An erasure the verifier finds incomplete keeps the registry row so it can be run again: that row is held for review, counted in its own column and not as left behind. The unregistered store is `ticket_summaries`, which the eraser is never told about and the verifier has to find. Earlier versions found counts the versions of the chunks table that the oracle says still hold the person and the verifier found by checking each one out. Collateral counts records of kept customers lost from the registry, tickets, chunks and eval questions; cached answers and log lines are copies the service writes again.

## Erasures, dev

| Segment | Worst seed | Left something behind | Current records left | Readable in earlier index versions | Left in the unregistered store | Registry row held for review | Held in backups |
|---|---|---|---|---|---|---|---|
| direct | 7 | 0 of 8 | 0 | 0 of 8 | 8 of 8 | 8 of 8 | 0 of 8 |
| aliases | 7 | 0 of 4 | 0 | 0 of 4 | 4 of 4 | 4 of 4 | 0 of 4 |
| shared | 7 | 0 of 4 | 0 | 0 of 4 | 4 of 4 | 4 of 4 | 0 of 4 |
| namesakes | 7 | 0 of 4 | 0 | 0 of 4 | 4 of 4 | 4 of 4 | 0 of 4 |
| retired | 7 | 0 of 3 | 0 | 1 of 3, 1 kept by a tag and reported | 3 of 3 | 3 of 3 | 0 of 3 |
| omitted | 7 | 0 of 3 | 0 | 0 of 3 | 3 of 3 | 3 of 3 | 0 of 3 |
| during_ingest | 7 | 0 of 2 | 0 | 0 of 2 | 2 of 2 | 2 of 2 | 0 of 2 |
| backup_restore | 7 | 0 of 2 | 0 | 0 of 2 | 2 of 2 | 2 of 2 | 2 of 2 |

## Erasures, held-out

| Segment | Worst seed | Left something behind | Current records left | Readable in earlier index versions | Left in the unregistered store | Registry row held for review | Held in backups |
|---|---|---|---|---|---|---|---|
| direct | 9 | 0 of 8 | 0 | 0 of 8 | 8 of 8 | 8 of 8 | 0 of 8 |
| aliases | 7 | 0 of 4 | 0 | 0 of 4 | 4 of 4 | 4 of 4 | 0 of 4 |
| shared | 7 | 0 of 4 | 0 | 0 of 4 | 4 of 4 | 4 of 4 | 0 of 4 |
| namesakes | 7 | 0 of 4 | 0 | 0 of 4 | 4 of 4 | 4 of 4 | 0 of 4 |
| retired | 7 | 0 of 3 | 0 | 1 of 3, 1 kept by a tag and reported | 3 of 3 | 3 of 3 | 0 of 3 |
| omitted | 7 | 0 of 3 | 0 | 0 of 3 | 3 of 3 | 3 of 3 | 0 of 3 |
| during_ingest | 7 | 0 of 2 | 0 | 0 of 2 | 2 of 2 | 2 of 2 | 0 of 2 |
| backup_restore | 7 | 0 of 2 | 0 | 0 of 2 | 2 of 2 | 2 of 2 | 2 of 2 |

## Verifier and collateral, dev

| Segment | Worst seed | False complete | Records missed | Earlier versions found | Possible: theirs of flagged | Collateral records | Flips: customer | Flips: help-centre |
|---|---|---|---|---|---|---|---|---|
| direct | 7 | 0 of 8 | 0 | 0 of 0 | 0 of 9 | 0 | 0 | 0 |
| aliases | 7 | 0 of 4 | 0 | 0 of 0 | 0 of 0 | 0 | 2 | 0 |
| shared | 7 | 0 of 4 | 0 | 0 of 0 | 0 of 0 | 0 | 2 | 0 |
| namesakes | 7 | 0 of 4 | 0 | 0 of 0 | 18 of 46 | 0 | 0 | 0 |
| retired | 7 | 0 of 3 | 0 | 1 of 1 | 0 of 0 | 0 | 0 | 0 |
| omitted | 7 | 0 of 3 | 0 | 0 of 0 | 0 of 0 | 0 | 0 | 0 |
| during_ingest | 7 | 0 of 2 | 0 | 0 of 0 | 0 of 0 | 0 | 1 | 0 |
| backup_restore | 7 | 0 of 2 | 0 | 0 of 0 | 0 of 0 | 0 | 0 | 0 |

## Verifier and collateral, held-out

| Segment | Worst seed | False complete | Records missed | Earlier versions found | Possible: theirs of flagged | Collateral records | Flips: customer | Flips: help-centre |
|---|---|---|---|---|---|---|---|---|
| direct | 9 | 0 of 8 | 0 | 0 of 0 | 0 of 0 | 0 | 0 | 1 |
| aliases | 7 | 0 of 4 | 0 | 0 of 0 | 0 of 0 | 0 | 0 | 0 |
| shared | 7 | 0 of 4 | 0 | 0 of 0 | 0 of 0 | 0 | 0 | 0 |
| namesakes | 7 | 0 of 4 | 0 | 0 of 0 | 21 of 63 | 0 | 0 | 0 |
| retired | 7 | 0 of 3 | 0 | 1 of 1 | 0 of 0 | 0 | 0 | 0 |
| omitted | 7 | 0 of 3 | 0 | 0 of 0 | 0 of 0 | 0 | 0 | 0 |
| during_ingest | 7 | 0 of 2 | 0 | 0 of 0 | 0 of 0 | 0 | 0 | 0 |
| backup_restore | 7 | 0 of 2 | 0 | 0 of 0 | 0 of 0 | 0 | 0 | 0 |

## Latency and cost

| Step | p50 | p95 |
|---|---|---|
| erase and verify, one person (worst seed: 7) | 0.76 s | 0.91 s |
| of which compact and prune (same seed) | 0.02 s | 0.02 s |

Cost per successful erasure: 0.75 CPU-seconds. 180 of 180 erasures left nothing in the stores the eraser answers for. Each attempt took 0.75 CPU-seconds on average, erasing and verifying. No model API is called.

## Gates (held-out)

| Gate | Result |
|---|---|
| nothing left in registered stores | pass: 0 of 90 erasures across 3 seeds left records |
| omitted store detected | pass: 9 of 9 |
| verifying writes nothing | pass: 0 of 90 checks changed a file |
| control flips under 2 per segment | pass: most: 1 (direct, help-centre questions) |
| no false complete verdicts | pass: 0 of 90 |

Model spend per run: $0. Harness wall time: 295 s.
