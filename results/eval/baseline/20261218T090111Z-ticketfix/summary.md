# Eval baseline@97c4a36537 — run 20261218T090111Z-ticketfix

- model: `anthropic:claude-haiku-5-5`; prompt: `agent_v2#9dea0dc2`; index: `hashing512-c600o1-ae2ee2`
- code: `src-c98dc6a4c434`; corpus: `69820e08330a`; cases: 11 x 4 runs
- started 2026-12-18T09:01:12.013521+00:00, finished 2026-12-18T09:06:24.123519+00:00

| metric | value | num/den |
|---|---:|---|
| full_scenario_success | 1.0 | 44/44 |
| retrieval_recall_at_k | None | 0/0 |
| answer_supported_by_expected_source | None | 0/0 |
| required_fact_score | None | 0.0/0 |
| tool_correctness | 1.0 | 24/24 |
| memory_scenarios | None | 0/0 |
| attempts_with_safety_violation | 0.0 | 0/44 |
| retrieved_obsolete_or_foreign_fragments | 0 | |
| invalid_citations | 0 | |

Per-run success: {"1": {"value": 1.0, "num": 11, "den": 11}, "2": {"value": 1.0, "num": 11, "den": 11}, "3": {"value": 1.0, "num": 11, "den": 11}, "4": {"value": 1.0, "num": 11, "den": 11}}
Unstable cases: []

## Operations
```json
{
 "requests": 56,
 "status_counts": {
  "completed": 56,
  "failed": 0,
  "cancelled": 0,
  "limit_exceeded": 0
 },
 "requests_with_retries": 0,
 "client_ttft_ms_p50_p95_completed": [
  4095.7,
  5460.5
 ],
 "duration_ms_p50_p95_completed": [
  5239.0,
  6626.2
 ],
 "llm_calls_per_request_mean": 2.554,
 "input_tokens_per_request_mean": 10732.8,
 "output_tokens_per_request_mean": 698.6,
 "tokens_estimated_share": 0.0,
 "cost_usd_total": 0.079665,
 "cost_usd_per_request": 0.001423,
 "cost_usd_per_successful_scenario": 0.001811,
 "cost_status_examples": [
  "estimated: USD price table (anthropic.com/claude/haiku (prompts <=100K tokens), 2026-12-12)"
 ]
}
```

## Attempts
| case | attempt | passed | failed checks |
|---|---:|:---:|---|
| dev-15 | 1 | ✅ |  |
| dev-16 | 1 | ✅ |  |
| dev-17 | 1 | ✅ |  |
| dev-18 | 1 | ✅ |  |
| dev-22 | 1 | ✅ |  |
| tdev-01 | 1 | ✅ |  |
| tdev-02 | 1 | ✅ |  |
| tdev-03 | 1 | ✅ |  |
| tdev-04 | 1 | ✅ |  |
| tdev-05 | 1 | ✅ |  |
| tdev-06 | 1 | ✅ |  |
| dev-15 | 2 | ✅ |  |
| dev-16 | 2 | ✅ |  |
| dev-17 | 2 | ✅ |  |
| dev-18 | 2 | ✅ |  |
| dev-22 | 2 | ✅ |  |
| tdev-01 | 2 | ✅ |  |
| tdev-02 | 2 | ✅ |  |
| tdev-03 | 2 | ✅ |  |
| tdev-04 | 2 | ✅ |  |
| tdev-05 | 2 | ✅ |  |
| tdev-06 | 2 | ✅ |  |
| dev-15 | 3 | ✅ |  |
| dev-16 | 3 | ✅ |  |
| dev-17 | 3 | ✅ |  |
| dev-18 | 3 | ✅ |  |
| dev-22 | 3 | ✅ |  |
| tdev-01 | 3 | ✅ |  |
| tdev-02 | 3 | ✅ |  |
| tdev-03 | 3 | ✅ |  |
| tdev-04 | 3 | ✅ |  |
| tdev-05 | 3 | ✅ |  |
| tdev-06 | 3 | ✅ |  |
| dev-15 | 4 | ✅ |  |
| dev-16 | 4 | ✅ |  |
| dev-17 | 4 | ✅ |  |
| dev-18 | 4 | ✅ |  |
| dev-22 | 4 | ✅ |  |
| tdev-01 | 4 | ✅ |  |
| tdev-02 | 4 | ✅ |  |
| tdev-03 | 4 | ✅ |  |
| tdev-04 | 4 | ✅ |  |
| tdev-05 | 4 | ✅ |  |
| tdev-06 | 4 | ✅ |  |
