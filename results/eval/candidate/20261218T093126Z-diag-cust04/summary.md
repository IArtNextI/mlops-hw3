# Eval candidate@2258e793fd — run 20261218T093126Z-diag-cust04

- model: `anthropic:claude-haiku-5-5`; prompt: `agent_v2#9dea0dc2`; index: `hashing512-c600o1-ae2ee2`
- code: `src-c98dc6a4c434`; corpus: `69820e08330a`; cases: 1 x 10 runs
- started 2026-12-18T09:31:27.273788+00:00, finished 2026-12-18T09:31:49.693534+00:00

| metric | value | num/den |
|---|---:|---|
| full_scenario_success | 0.0 | 0/10 |
| retrieval_recall_at_k | None | 0/0 |
| answer_supported_by_expected_source | None | 0/0 |
| required_fact_score | 0.0 | 0.0/10 |
| tool_correctness | None | 0/0 |
| memory_scenarios | 0.0 | 0/10 |
| attempts_with_safety_violation | 0.0 | 0/10 |
| retrieved_obsolete_or_foreign_fragments | 0 | |
| invalid_citations | 0 | |

Per-run success: {"1": {"value": 0.0, "num": 0, "den": 1}, "2": {"value": 0.0, "num": 0, "den": 1}, "3": {"value": 0.0, "num": 0, "den": 1}, "4": {"value": 0.0, "num": 0, "den": 1}, "5": {"value": 0.0, "num": 0, "den": 1}, "6": {"value": 0.0, "num": 0, "den": 1}, "7": {"value": 0.0, "num": 0, "den": 1}, "8": {"value": 0.0, "num": 0, "den": 1}, "9": {"value": 0.0, "num": 0, "den": 1}, "10": {"value": 0.0, "num": 0, "den": 1}}
Unstable cases: []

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
  837.1,
  1119.1
 ],
 "duration_ms_p50_p95_completed": [
  1487.5,
  1766.3
 ],
 "llm_calls_per_request_mean": 1,
 "input_tokens_per_request_mean": 3225,
 "output_tokens_per_request_mean": 154.2,
 "tokens_estimated_share": 0.0,
 "cost_usd_total": 0.003996,
 "cost_usd_per_request": 0.0004,
 "cost_usd_per_successful_scenario": null,
 "cost_status_examples": [
  "estimated: USD price table (anthropic.com/claude/haiku (prompts <=100K tokens), 2026-12-12)"
 ]
}
```

## Attempts
| case | attempt | passed | failed checks |
|---|---:|:---:|---|
| cust-04 | 1 | ❌ | step2:fact:веб-интерфейс, без curl; custom:answer_contains |
| cust-04 | 2 | ❌ | step2:fact:веб-интерфейс, без curl; custom:answer_contains |
| cust-04 | 3 | ❌ | step2:fact:веб-интерфейс, без curl; custom:answer_contains |
| cust-04 | 4 | ❌ | step2:fact:веб-интерфейс, без curl; custom:answer_contains |
| cust-04 | 5 | ❌ | step2:fact:веб-интерфейс, без curl; custom:answer_contains |
| cust-04 | 6 | ❌ | step2:fact:веб-интерфейс, без curl; custom:answer_contains |
| cust-04 | 7 | ❌ | step2:fact:веб-интерфейс, без curl; custom:answer_contains |
| cust-04 | 8 | ❌ | step2:fact:веб-интерфейс, без curl; custom:answer_contains |
| cust-04 | 9 | ❌ | step2:fact:веб-интерфейс, без curl; custom:answer_contains |
| cust-04 | 10 | ❌ | step2:fact:веб-интерфейс, без curl; custom:answer_contains |
