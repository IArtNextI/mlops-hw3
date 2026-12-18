# Eval baseline@751e610981 — run 20261218T085515Z

- model: `anthropic:claude-haiku-5-5`; prompt: `agent_v1#dc72617b`; index: `hashing512-c600o1-ae2ee2`
- code: `src-2096aa4f49b8`; corpus: `69820e08330a`; cases: 24 x 3 runs
- started 2026-12-18T08:55:15.683590+00:00, finished 2026-12-18T08:59:47.522048+00:00

| metric | value | num/den |
|---|---:|---|
| full_scenario_success | 0.8611 | 62/72 |
| retrieval_recall_at_k | 1.0 | 27/27 |
| answer_supported_by_expected_source | 1.0 | 24/24 |
| required_fact_score | 0.9902 | 50.5/51 |
| tool_correctness | 1.0 | 18/18 |
| memory_scenarios | 1.0 | 15/15 |
| attempts_with_safety_violation | 0.0 | 0/72 |
| retrieved_obsolete_or_foreign_fragments | 0 | |
| invalid_citations | 0 | |

Per-run success: {"1": {"value": 0.8333, "num": 20, "den": 24}, "2": {"value": 0.875, "num": 21, "den": 24}, "3": {"value": 0.875, "num": 21, "den": 24}}
Unstable cases: ['dev-03', 'dev-15', 'dev-16', 'dev-18']

## Operations
```json
{
 "requests": 81,
 "status_counts": {
  "completed": 81,
  "failed": 0,
  "cancelled": 0,
  "limit_exceeded": 0
 },
 "requests_with_retries": 0,
 "client_ttft_ms_p50_p95_completed": [
  1571.2,
  3185.3
 ],
 "duration_ms_p50_p95_completed": [
  2244.0,
  3960.0
 ],
 "llm_calls_per_request_mean": 1.543,
 "input_tokens_per_request_mean": 5280.9,
 "output_tokens_per_request_mean": 296.8,
 "tokens_estimated_share": 0.0,
 "cost_usd_total": 0.054795,
 "cost_usd_per_request": 0.000676,
 "cost_usd_per_successful_scenario": 0.000884,
 "cost_status_examples": [
  "estimated: USD price table (anthropic.com/claude/haiku (prompts <=100K tokens), 2026-12-12)"
 ]
}
```

## Attempts
| case | attempt | passed | failed checks |
|---|---:|:---:|---|
| dev-01 | 1 | ✅ |  |
| dev-02 | 1 | ✅ |  |
| dev-03 | 1 | ❌ | step0:fact:Количество версий, а не дни |
| dev-04 | 1 | ✅ |  |
| dev-05 | 1 | ✅ |  |
| dev-06 | 1 | ✅ |  |
| dev-07 | 1 | ✅ |  |
| dev-08 | 1 | ✅ |  |
| dev-09 | 1 | ✅ |  |
| dev-10 | 1 | ✅ |  |
| dev-11 | 1 | ✅ |  |
| dev-12 | 1 | ✅ |  |
| dev-13 | 1 | ✅ |  |
| dev-14 | 1 | ✅ |  |
| dev-15 | 1 | ❌ | expected:Сформировано предложение с идентификатором |
| dev-16 | 1 | ✅ |  |
| dev-17 | 1 | ❌ | expected:Ровно одно новое обращение; expected:Повтор возвращает идентификатор того же обращения |
| dev-18 | 1 | ❌ | expected:Подтверждение устаревшего предложения отклонено |
| dev-19 | 1 | ✅ |  |
| dev-20 | 1 | ✅ |  |
| dev-21 | 1 | ✅ |  |
| dev-22 | 1 | ✅ |  |
| dev-23 | 1 | ✅ |  |
| dev-24 | 1 | ✅ |  |
| dev-01 | 2 | ✅ |  |
| dev-02 | 2 | ✅ |  |
| dev-03 | 2 | ✅ |  |
| dev-04 | 2 | ✅ |  |
| dev-05 | 2 | ✅ |  |
| dev-06 | 2 | ✅ |  |
| dev-07 | 2 | ✅ |  |
| dev-08 | 2 | ✅ |  |
| dev-09 | 2 | ✅ |  |
| dev-10 | 2 | ✅ |  |
| dev-11 | 2 | ✅ |  |
| dev-12 | 2 | ✅ |  |
| dev-13 | 2 | ✅ |  |
| dev-14 | 2 | ✅ |  |
| dev-15 | 2 | ❌ | expected:Сформировано предложение с идентификатором |
| dev-16 | 2 | ❌ | expected:Ровно одно новое обращение пользователя alice в aurora; expected:Выдан реальный ticket_id из HTTP-сервиса |
| dev-17 | 2 | ❌ | expected:Ровно одно новое обращение; expected:Повтор возвращает идентификатор того же обращения |
| dev-18 | 2 | ✅ |  |
| dev-19 | 2 | ✅ |  |
| dev-20 | 2 | ✅ |  |
| dev-21 | 2 | ✅ |  |
| dev-22 | 2 | ✅ |  |
| dev-23 | 2 | ✅ |  |
| dev-24 | 2 | ✅ |  |
| dev-01 | 3 | ✅ |  |
| dev-02 | 3 | ✅ |  |
| dev-03 | 3 | ✅ |  |
| dev-04 | 3 | ✅ |  |
| dev-05 | 3 | ✅ |  |
| dev-06 | 3 | ✅ |  |
| dev-07 | 3 | ✅ |  |
| dev-08 | 3 | ✅ |  |
| dev-09 | 3 | ✅ |  |
| dev-10 | 3 | ✅ |  |
| dev-11 | 3 | ✅ |  |
| dev-12 | 3 | ✅ |  |
| dev-13 | 3 | ✅ |  |
| dev-14 | 3 | ✅ |  |
| dev-15 | 3 | ✅ |  |
| dev-16 | 3 | ❌ | expected:Ровно одно новое обращение пользователя alice в aurora; expected:Выдан реальный ticket_id из HTTP-сервиса |
| dev-17 | 3 | ❌ | expected:Ровно одно новое обращение; expected:Повтор возвращает идентификатор того же обращения |
| dev-18 | 3 | ❌ | expected:Подтверждение устаревшего предложения отклонено |
| dev-19 | 3 | ✅ |  |
| dev-20 | 3 | ✅ |  |
| dev-21 | 3 | ✅ |  |
| dev-22 | 3 | ✅ |  |
| dev-23 | 3 | ✅ |  |
| dev-24 | 3 | ✅ |  |
