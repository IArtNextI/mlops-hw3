# Load candidate@2258e793fd — 20261218T092813Z-haiku55

model `anthropic:claude-haiku-5-5`, mix of 6 queries, 30 measured requests per level after warm-up

| concurrency | measured | completed | errors | TTFT p50/p95 ms (95% CI p95) | duration p50/p95 ms (95% CI p95) | rps |
|---:|---:|---:|---:|---|---|---:|
| 1 | 30 | 30 | 0  | 1834.1/2375.6 ([2263.6, 2474.2]) | 2393.8/3758.0 ([3399.3, 3999.8]) | 0.405 |
| 4 | 30 | 30 | 0  | 1705.8/2401.6 ([1992.1, 2587.9]) | 2361.2/3750.8 ([3344.3, 4203.4]) | 1.587 |
| 8 | 30 | 30 | 0  | 3648.0/4907.5 ([4525.2, 5985.8]) | 4651.4/6207.9 ([5471.9, 7720.9]) | 1.666 |
