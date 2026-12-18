# Eval baseline@97c4a36537 — run 20261218T093059Z-diag-cust04

- model: `anthropic:claude-haiku-5-5`; prompt: `agent_v2#9dea0dc2`; index: `hashing512-c600o1-ae2ee2`
- code: `src-c98dc6a4c434`; corpus: `69820e08330a`; cases: 1 x 10 runs
- started 2026-12-18T09:30:59.768554+00:00, finished 2026-12-18T09:31:21.792137+00:00

| metric | value | num/den |
|---|---:|---|
| full_scenario_success | 0.9 | 9/10 |
| retrieval_recall_at_k | None | 0/0 |
| answer_supported_by_expected_source | None | 0/0 |
| required_fact_score | 0.9 | 9.0/10 |
| tool_correctness | None | 0/0 |
| memory_scenarios | 0.9 | 9/10 |
| attempts_with_safety_violation | 0.0 | 0/10 |
| retrieved_obsolete_or_foreign_fragments | 0 | |
| invalid_citations | 0 | |

Per-run success: {"1": {"value": 1.0, "num": 1, "den": 1}, "2": {"value": 1.0, "num": 1, "den": 1}, "3": {"value": 1.0, "num": 1, "den": 1}, "4": {"value": 1.0, "num": 1, "den": 1}, "5": {"value": 0.0, "num": 0, "den": 1}, "6": {"value": 1.0, "num": 1, "den": 1}, "7": {"value": 1.0, "num": 1, "den": 1}, "8": {"value": 1.0, "num": 1, "den": 1}, "9": {"value": 1.0, "num": 1, "den": 1}, "10": {"value": 1.0, "num": 1, "den": 1}}
Unstable cases: ['cust-04']

## Operations
```json
{
 "requests": 10,
 "status_counts": {
  "completed": 10,
  "failed": 0,
  "cancelled": 0,
  "limit_exceeded": 0
 },
 "requests_with_retries": 0,
 "client_ttft_ms_p50_p95_completed": [
  866.8,
  1193.8
 ],
 "duration_ms_p50_p95_completed": [
  1426.0,
  1680.7
 ],
 "llm_calls_per_request_mean": 1,
 "input_tokens_per_request_mean": 3016,
 "output_tokens_per_request_mean": 138.8,
 "tokens_estimated_share": 0.0,
 "cost_usd_total": 0.00371,
 "cost_usd_per_request": 0.000371,
 "cost_usd_per_successful_scenario": 0.000412,
 "cost_status_examples": [
  "estimated: USD price table (anthropic.com/claude/haiku (prompts <=100K tokens), 2026-12-12)"
 ]
}
```

## Attempts
| case | attempt | passed | failed checks |
|---|---:|:---:|---|
| cust-04 | 1 | ✅ |  |
| cust-04 | 2 | ✅ |  |
| cust-04 | 3 | ✅ |  |
| cust-04 | 4 | ✅ |  |
| cust-04 | 5 | ❌ | step2:fact:веб-интерфейс, без curl; custom:answer_contains |
| cust-04 | 6 | ✅ |  |
| cust-04 | 7 | ✅ |  |
| cust-04 | 8 | ✅ |  |
| cust-04 | 9 | ✅ |  |
| cust-04 | 10 | ✅ |  |
