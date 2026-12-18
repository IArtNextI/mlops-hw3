# Load baseline@9affe289fc — 20261212T140140Z-sim-quota2

model `sim:nimbus-sim-1`, mix of 6 queries, 30 measured requests per level after warm-up

| concurrency | measured | completed | errors | TTFT p50/p95 ms (95% CI p95) | duration p50/p95 ms (95% CI p95) | rps |
|---:|---:|---:|---:|---|---|---:|
| 1 | 30 | 30 | 0  | 185.6/339.8 ([333.9, 345.7]) | 337.6/524.9 ([512.6, 531.0]) | 2.668 |
| 4 | 30 | 28 | 2 {'failed:llm_rate_limit': 2} | 279.1/1899.6 ([413.3, 2252.3]) | 457.7/2061.9 ([608.3, 2425.3]) | 4.824 |
| 8 | 30 | 22 | 8 {'failed:llm_rate_limit': 8} | 252.8/2328.9 ([423.7, 2463.2]) | 387.9/2429.1 ([615.8, 2652.4]) | 3.816 |
