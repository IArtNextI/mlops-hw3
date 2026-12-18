# Load baseline@97c4a36537 — 20261218T092559Z-haiku55

model `anthropic:claude-haiku-5-5`, mix of 6 queries, 30 measured requests per level after warm-up

| concurrency | measured | completed | errors | TTFT p50/p95 ms (95% CI p95) | duration p50/p95 ms (95% CI p95) | rps |
|---:|---:|---:|---:|---|---|---:|
| 1 | 30 | 30 | 0  | 1919.3/3220.0 ([2650.7, 3603.6]) | 2772.6/3959.8 ([3543.9, 4275.9]) | 0.391 |
| 4 | 30 | 30 | 0  | 1902.8/2850.8 ([2546.1, 2947.7]) | 2818.7/3673.2 ([3272.1, 3720.3]) | 1.527 |
| 8 | 30 | 30 | 0  | 4050.7/5130.4 ([4862.3, 5197.3]) | 4901.4/5812.7 ([5659.9, 6306.7]) | 1.627 |
