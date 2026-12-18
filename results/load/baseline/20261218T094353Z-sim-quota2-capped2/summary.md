# Load baseline@2c76828aa9 — 20261218T094353Z-sim-quota2-capped2

model `sim:nimbus-sim-1`, mix of 6 queries, 30 measured requests per level after warm-up

| concurrency | measured | completed | errors | TTFT p50/p95 ms (95% CI p95) | duration p50/p95 ms (95% CI p95) | rps |
|---:|---:|---:|---:|---|---|---:|
| 1 | 30 | 30 | 0  | 306.5/505.5 ([449.2, 586.8]) | 497.7/740.6 ([668.3, 826.3]) | 1.889 |
| 4 | 30 | 30 | 0  | 623.8/1027.5 ([977.9, 1300.2]) | 877.9/1276.7 ([1210.1, 1524.5]) | 4.1 |
| 8 | 30 | 30 | 0  | 1162.7/2325.3 ([2083.8, 2550.4]) | 1368.4/2594.3 ([2296.7, 2872.6]) | 4.437 |
