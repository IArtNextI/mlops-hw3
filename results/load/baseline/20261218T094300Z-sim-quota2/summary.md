# Load baseline@2c76828aa9 — 20261218T094300Z-sim-quota2

model `sim:nimbus-sim-1`, mix of 6 queries, 30 measured requests per level after warm-up

| concurrency | measured | completed | errors | TTFT p50/p95 ms (95% CI p95) | duration p50/p95 ms (95% CI p95) | rps |
|---:|---:|---:|---:|---|---|---:|
| 1 | 30 | 30 | 0  | 275.7/530.6 ([473.5, 567.1]) | 426.3/783.3 ([701.5, 866.2]) | 1.905 |
| 4 | 30 | 28 | 2 {'failed:llm_rate_limit': 2} | 461.4/2074.1 ([1402.7, 2626.3]) | 681.3/2278.9 ([1554.2, 2708.8]) | 3.123 |
| 8 | 30 | 23 | 7 {'failed:llm_rate_limit': 7} | 464.1/2899.6 ([1659.9, 2982.3]) | 690.7/3124.6 ([1742.4, 3177.6]) | 3.289 |
