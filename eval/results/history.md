# Results history

One row per change to the eraser, the verifier or the eval, measured on all 60 erasures for each seed. Every column is held-out: counts are across every seed, collateral and flips are the most any one segment had on any one seed, and the p95 is the worst seed's. The current full report is in [latest.md](latest.md).

| # | Date | Commit | Change | Erasures leaving records | False complete | Omitted store detected | Earlier versions found by the verifier | Collateral records (worst segment) | Control flips (worst segment) | p95 erase and verify | Kept |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 2026-12-14 | `7771281` plus this change | Baseline: v0 eraser and v0 verifier | 90 of 90 | 0 of 90 | 9 of 9 | not probed | 21 (shared) | 1 (shared) | 0.76 s | Yes, as the baseline. Fails one gate: every held-out erasure leaves records. |
| 2 | 2026-12-15 | `116e162` plus this change | Compaction and pruning: optimize with a zero window and deleted rows rewritten; tags kept and reported; SQLite vacuumed | 29 of 90 | 0 of 90 | 9 of 9 | not probed | 21 (shared) | 1 (shared) | 0.71 s | Yes, merged in pull request 8. Fails one gate: 29 of 90 held-out erasures leave records. |
| 3 | 2026-12-15 | `86c210b` plus this change | Old-version probes: the verifier checks out every earlier LanceDB version and probes it | 29 of 90 | 0 of 90 | 9 of 9 | 3 of 3 | 21 (shared) | 1 (shared) | 0.71 s | Yes, merged in pull request 9. Fails one gate: 29 of 90 held-out erasures leave records. |
| 4 | 2026-12-15 | `4f55576` plus this change | Cache provenance tags: each cached answer carries the customers it names or retrieved, and the cache is erased by them | 29 of 90 | 0 of 90 | 9 of 9 | 3 of 3 | 21 (shared) | 1 (shared) | 0.66 s | Yes, merged in pull request 10. Fails one gate: 29 of 90 held-out erasures leave records. |
| 5 | 2026-12-15 | `7fd59b6` plus this change | Redaction through plan_update: shared tickets lose only the erased person and go back in as a new doc_version; every tagged row of every version is deleted | 20 of 90 | 0 of 90 | 9 of 9 | 3 of 3 | 0 (shared) | 1 (direct) | 0.83 s | Pending review |
