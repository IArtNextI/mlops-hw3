# Load baseline@9affe289fc — 20261212T140055Z-sim

model `sim:nimbus-sim-1`, mix of 6 queries, 30 measured requests per level after warm-up

| concurrency | measured | completed | errors | TTFT p50/p95 ms (95% CI p95) | duration p50/p95 ms (95% CI p95) | rps |
|---:|---:|---:|---:|---|---|---:|
| 1 | 30 | 30 | 0  | 180.4/339.0 ([329.4, 368.3]) | 339.2/526.1 ([510.7, 538.8]) | 2.726 |
| 4 | 30 | 30 | 0  | 240.5/414.4 ([382.0, 426.8]) | 392.7/625.6 ([588.4, 641.3]) | 8.741 |
| 8 | 30 | 30 | 0  | 468.2/968.3 ([814.9, 1092.8]) | 594.8/1177.4 ([1016.9, 1317.6]) | 9.848 |
