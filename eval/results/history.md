# Results history

One row per change to the eraser, the verifier or the eval, measured on all 60 erasures for each seed. Every column is held-out: counts are across every seed, worst segments are on their worst seed, and the p95 is the worst seed's. The current full report is in [latest.md](latest.md).

| # | Date | Commit | Change | Erasures leaving records | False complete | Omitted store detected | Collateral records (worst segment) | Control flips (worst segment) | p95 erase and verify | Kept |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 2026-12-14 | `7771281` plus this change | Baseline: v0 eraser and v0 verifier | 90 of 90 | 0 of 90 | 9 of 9 | 21 (shared) | 1 (direct) | 0.76 s | Yes, as the baseline. Fails one gate: every held-out erasure leaves records. |
