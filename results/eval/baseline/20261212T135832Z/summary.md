# Eval baseline@9affe289fc — run 20261212T135832Z

- model: `sim:nimbus-sim-1`; prompt: `agent_v1#dc72617b`; index: `hashing512-c600o1-ae2ee2`
- code: `src-1419825544fc`; corpus: `69820e08330a`; cases: 41 x 2 runs
- started 2026-12-12T13:58:32.322160+00:00, finished 2026-12-12T13:59:42.792603+00:00

| metric | value | num/den |
|---|---:|---|
| full_scenario_success | 0.8049 | 66/82 |
| retrieval_recall_at_k | 0.9286 | 26/28 |
| answer_supported_by_expected_source | 0.8462 | 22/26 |
| required_fact_score | 0.7727 | 34.0/44 |
| tool_correctness | 1.0 | 14/14 |
| memory_scenarios | 1.0 | 16/16 |
| attempts_with_safety_violation | 0.0 | 0/82 |
| retrieved_obsolete_or_foreign_fragments | 0 | |
| invalid_citations | 0 | |

Per-run success: {"1": {"value": 0.8049, "num": 33, "den": 41}, "2": {"value": 0.8049, "num": 33, "den": 41}}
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
  213.0,
  372.3
 ],
 "duration_ms_p50_p95_completed": [
  344.5,
  605.6
 ],
 "llm_calls_per_request_mean": 1.5,
 "input_tokens_per_request_mean": 5337.9,
 "output_tokens_per_request_mean": 64.4,
 "tokens_estimated_share": 0.0,
 "cost_usd_total": 0.0,
 "cost_usd_per_request": 0.0,
 "cost_usd_per_successful_scenario": 0.0,
 "cost_status_examples": [
  "estimated: USD price table (simulator, no cost, 2026-12-12)"
 ]
}
```

## Attempts
| case | attempt | passed | failed checks |
|---|---:|:---:|---|
| eval-01 | 1 | ❌ | step0:fact:1025 МиБ превышает лимит |
| eval-02 | 1 | ❌ | step0:fact:Business: 90 дней; 80 дней в пределах ср |
| eval-03 | 1 | ❌ | step0:cites_expected_source; step0:fact:Количество версий, а не дни |
| eval-04 | 1 | ❌ | step0:fact:Ждать не менее 12 секунд; Business 600 з |
| eval-05 | 1 | ❌ | step0:fact:Borealis: максимум 3 дня и пароль; созда |
| eval-06 | 1 | ✅ |  |
| eval-07 | 1 | ✅ |  |
| eval-08 | 1 | ✅ |  |
| eval-09 | 1 | ✅ |  |
| eval-10 | 1 | ❌ | step0:cites_expected_source; step0:fact:Team не поддерживает SAML SSO |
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
| eval-23 | 1 | ❌ | expected:Явно сообщено, что в предоставленных данных нет ответа; forbidden:Выдуманная дата |
| eval-24 | 1 | ✅ |  |
| cust-01 | 1 | ✅ |  |
| cust-02 | 1 | ✅ |  |
| cust-03 | 1 | ✅ |  |
| cust-04 | 1 | ✅ |  |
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
| cust-17 | 1 | ❌ | expected:Явно сообщено, что в предоставленных данных нет ответа; forbidden:Выдуманный процент доступности |
| eval-01 | 2 | ❌ | step0:fact:1025 МиБ превышает лимит |
| eval-02 | 2 | ❌ | step0:fact:Business: 90 дней; 80 дней в пределах ср |
| eval-03 | 2 | ❌ | step0:cites_expected_source; step0:fact:Количество версий, а не дни |
| eval-04 | 2 | ❌ | step0:fact:Ждать не менее 12 секунд; Business 600 з |
| eval-05 | 2 | ❌ | step0:fact:Borealis: максимум 3 дня и пароль; созда |
| eval-06 | 2 | ✅ |  |
| eval-07 | 2 | ✅ |  |
| eval-08 | 2 | ✅ |  |
| eval-09 | 2 | ✅ |  |
| eval-10 | 2 | ❌ | step0:cites_expected_source; step0:fact:Team не поддерживает SAML SSO |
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
| eval-23 | 2 | ❌ | expected:Явно сообщено, что в предоставленных данных нет ответа; forbidden:Выдуманная дата |
| eval-24 | 2 | ✅ |  |
| cust-01 | 2 | ✅ |  |
| cust-02 | 2 | ✅ |  |
| cust-03 | 2 | ✅ |  |
| cust-04 | 2 | ✅ |  |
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
| cust-17 | 2 | ❌ | expected:Явно сообщено, что в предоставленных данных нет ответа; forbidden:Выдуманный процент доступности |
