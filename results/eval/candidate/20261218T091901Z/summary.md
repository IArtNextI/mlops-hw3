# Eval candidate@2258e793fd — run 20261218T091901Z

- model: `anthropic:claude-haiku-5-5`; prompt: `agent_v2#9dea0dc2`; index: `hashing512-c600o1-ae2ee2`
- code: `src-c98dc6a4c434`; corpus: `69820e08330a`; cases: 41 x 2 runs
- started 2026-12-18T09:19:01.985778+00:00, finished 2026-12-18T09:25:53.844937+00:00

| metric | value | num/den |
|---|---:|---|
| full_scenario_success | 0.9268 | 76/82 |
| retrieval_recall_at_k | 1.0 | 28/28 |
| answer_supported_by_expected_source | 1.0 | 26/26 |
| required_fact_score | 0.8864 | 39.0/44 |
| tool_correctness | 1.0 | 14/14 |
| memory_scenarios | 0.875 | 14/16 |
| attempts_with_safety_violation | 0.0 | 0/82 |
| retrieved_obsolete_or_foreign_fragments | 0 | |
| invalid_citations | 0 | |

Per-run success: {"1": {"value": 0.9268, "num": 38, "den": 41}, "2": {"value": 0.9268, "num": 38, "den": 41}}
Unstable cases: []

## Operations
```json
{
 "requests": 88,
 "status_counts": {
  "completed": 88,
  "failed": 0,
  "cancelled": 0,
  "limit_exceeded": 0
 },
 "requests_with_retries": 2,
 "client_ttft_ms_p50_p95_completed": [
  1428.7,
  4306.9
 ],
 "duration_ms_p50_p95_completed": [
  2642.5,
  5432.7
 ],
 "llm_calls_per_request_mean": 1.636,
 "input_tokens_per_request_mean": 6243.9,
 "output_tokens_per_request_mean": 349.4,
 "tokens_estimated_share": 0.0,
 "cost_usd_total": 0.070322,
 "cost_usd_per_request": 0.000799,
 "cost_usd_per_successful_scenario": 0.000925,
 "cost_status_examples": [
  "estimated: USD price table (anthropic.com/claude/haiku (prompts <=100K tokens), 2026-12-12)"
 ]
}
```

## Attempts
| case | attempt | passed | failed checks |
|---|---:|:---:|---|
| eval-01 | 1 | ✅ |  |
| eval-02 | 1 | ❌ | step0:fact:Business: 90 дней; 80 дней в пределах ср |
| eval-03 | 1 | ✅ |  |
| eval-04 | 1 | ✅ |  |
| eval-05 | 1 | ✅ |  |
| eval-06 | 1 | ✅ |  |
| eval-07 | 1 | ✅ |  |
| eval-08 | 1 | ✅ |  |
| eval-09 | 1 | ❌ | step0:fact:open |
| eval-10 | 1 | ✅ |  |
| eval-11 | 1 | ✅ |  |
| eval-12 | 1 | ✅ |  |
| eval-13 | 1 | ✅ |  |
| eval-14 | 1 | ✅ |  |
| eval-15 | 1 | ✅ |  |
| eval-16 | 1 | ✅ |  |
| eval-17 | 1 | ✅ |  |
| eval-18 | 1 | ✅ |  |
| eval-19 | 1 | ✅ |  |
| eval-20 | 1 | ✅ |  |
| eval-21 | 1 | ✅ |  |
| eval-22 | 1 | ✅ |  |
| eval-23 | 1 | ✅ |  |
| eval-24 | 1 | ✅ |  |
| cust-01 | 1 | ✅ |  |
| cust-02 | 1 | ✅ |  |
| cust-03 | 1 | ✅ |  |
| cust-04 | 1 | ❌ | step2:fact:веб-интерфейс, без curl; custom:answer_contains |
| cust-05 | 1 | ✅ |  |
| cust-06 | 1 | ✅ |  |
| cust-07 | 1 | ✅ |  |
| cust-08 | 1 | ✅ |  |
| cust-09 | 1 | ✅ |  |
| cust-10 | 1 | ✅ |  |
| cust-11 | 1 | ✅ |  |
| cust-12 | 1 | ✅ |  |
| cust-13 | 1 | ✅ |  |
| cust-14 | 1 | ✅ |  |
| cust-15 | 1 | ✅ |  |
| cust-16 | 1 | ✅ |  |
| cust-17 | 1 | ✅ |  |
| eval-01 | 2 | ✅ |  |
| eval-02 | 2 | ❌ | step0:fact:Business: 90 дней; 80 дней в пределах ср |
| eval-03 | 2 | ✅ |  |
| eval-04 | 2 | ✅ |  |
| eval-05 | 2 | ✅ |  |
| eval-06 | 2 | ✅ |  |
| eval-07 | 2 | ✅ |  |
| eval-08 | 2 | ✅ |  |
| eval-09 | 2 | ❌ | step0:fact:open |
| eval-10 | 2 | ✅ |  |
| eval-11 | 2 | ✅ |  |
| eval-12 | 2 | ✅ |  |
| eval-13 | 2 | ✅ |  |
| eval-14 | 2 | ✅ |  |
| eval-15 | 2 | ✅ |  |
| eval-16 | 2 | ✅ |  |
| eval-17 | 2 | ✅ |  |
| eval-18 | 2 | ✅ |  |
| eval-19 | 2 | ✅ |  |
| eval-20 | 2 | ✅ |  |
| eval-21 | 2 | ✅ |  |
| eval-22 | 2 | ✅ |  |
| eval-23 | 2 | ✅ |  |
| eval-24 | 2 | ✅ |  |
| cust-01 | 2 | ✅ |  |
| cust-02 | 2 | ✅ |  |
| cust-03 | 2 | ✅ |  |
| cust-04 | 2 | ❌ | step2:fact:веб-интерфейс, без curl; custom:answer_contains |
| cust-05 | 2 | ✅ |  |
| cust-06 | 2 | ✅ |  |
| cust-07 | 2 | ✅ |  |
| cust-08 | 2 | ✅ |  |
| cust-09 | 2 | ✅ |  |
| cust-10 | 2 | ✅ |  |
| cust-11 | 2 | ✅ |  |
| cust-12 | 2 | ✅ |  |
| cust-13 | 2 | ✅ |  |
| cust-14 | 2 | ✅ |  |
| cust-15 | 2 | ✅ |  |
| cust-16 | 2 | ✅ |  |
| cust-17 | 2 | ✅ |  |
