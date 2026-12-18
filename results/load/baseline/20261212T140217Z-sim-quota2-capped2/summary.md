# Load baseline@9affe289fc — 20261212T140217Z-sim-quota2-capped2

model `sim:nimbus-sim-1`, mix of 6 queries, 30 measured requests per level after warm-up

| concurrency | measured | completed | errors | TTFT p50/p95 ms (95% CI p95) | duration p50/p95 ms (95% CI p95) | rps |
|---:|---:|---:|---:|---|---|---:|
| 1 | 30 | 30 | 0  | 185.6/342.1 ([334.2, 344.6]) | 336.0/523.4 ([514.4, 533.2]) | 2.68 |
| 4 | 30 | 30 | 0  | 499.6/851.4 ([786.4, 866.8]) | 663.1/1042.1 ([985.7, 1050.6]) | 5.711 |
| 8 | 30 | 30 | 0  | 947.2/1917.6 ([1750.9, 2079.8]) | 1029.5/2104.6 ([1923.9, 2261.6]) | 5.735 |
