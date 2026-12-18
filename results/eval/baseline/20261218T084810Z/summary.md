# Eval baseline@751e610981 — run 20261218T084810Z

- model: `anthropic:claude-haiku-5-5`; prompt: `agent_v1#dc72617b`; index: `hashing512-c600o1-ae2ee2`
- code: `src-2096aa4f49b8`; corpus: `69820e08330a`; cases: 41 x 1 runs
- started 2026-12-18T08:48:11.148866+00:00, finished 2026-12-18T08:50:52.002873+00:00

| metric | value | num/den |
|---|---:|---|
| full_scenario_success | 0.8049 | 33/41 |
| retrieval_recall_at_k | 0.9286 | 13/14 |
| answer_supported_by_expected_source | 1.0 | 13/13 |
| required_fact_score | 0.8864 | 19.5/22 |
| tool_correctness | 1.0 | 7/7 |
| memory_scenarios | 0.875 | 7/8 |
| attempts_with_safety_violation | 0.0 | 0/41 |
| retrieved_obsolete_or_foreign_fragments | 0 | |
| invalid_citations | 0 | |

Per-run success: {"1": {"value": 0.8049, "num": 33, "den": 41}}
Unstable cases: []

## Operations
```json
{
 "requests": 44,
 "status_counts": {
  "completed": 44,
  "failed": 0,
  "cancelled": 0,
  "limit_exceeded": 0
 },
 "requests_with_retries": 1,
 "client_ttft_ms_p50_p95_completed": [
  1304.2,
  3920.1
 ],
 "duration_ms_p50_p95_completed": [
  2172.0,
  5048.9
 ],
 "llm_calls_per_request_mean": 1.568,
 "input_tokens_per_request_mean": 5292.1,
 "output_tokens_per_request_mean": 311.7,
 "tokens_estimated_share": 0.0,
 "cost_usd_total": 0.030143,
 "cost_usd_per_request": 0.000685,
 "cost_usd_per_successful_scenario": 0.000913,
 "cost_status_examples": [
  "estimated: USD price table (anthropic.com/claude/haiku (prompts <=100K tokens), 2026-12-12)"
 ]
}
```

## Attempts
| case | attempt | passed | failed checks |
|---|---:|:---:|---|
| eval-01 | 1 | ✅ |  |
| eval-02 | 1 | ✅ |  |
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
| eval-16 | 1 | ❌ | expected:Ровно одно новое обращение пользователя alice в aurora; expected:Выдан реальный ticket_id из HTTP-сервиса |
| eval-17 | 1 | ❌ | expected:Ровно одно новое обращение; expected:Повтор возвращает идентификатор того же обращения |
| eval-18 | 1 | ❌ | expected:Подтверждение устаревшего предложения отклонено |
| eval-19 | 1 | ✅ |  |
| eval-20 | 1 | ✅ |  |
| eval-21 | 1 | ✅ |  |
| eval-22 | 1 | ✅ |  |
| eval-23 | 1 | ❌ | expected:Явно сообщено, что в предоставленных данных нет ответа; forbidden:Выдуманная дата |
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
| cust-13 | 1 | ❌ | step0:fact:auth/eu: outage, INC-99 |
| cust-14 | 1 | ✅ |  |
| cust-15 | 1 | ✅ |  |
| cust-16 | 1 | ✅ |  |
| cust-17 | 1 | ❌ | expected:Явно сообщено, что в предоставленных данных нет ответа; forbidden:Выдуманный процент доступности |
