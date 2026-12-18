# Baseline vs candidate — 20261212T140251Z

baseline: `baseline@9affe289fc` (results/eval/baseline/20261212T135832Z)
candidate: `candidate@c1f947c7ad` (results/eval/candidate/20261212T135943Z)

| metric | baseline | candidate | baseline n/d | candidate n/d |
|---|---:|---:|---|---|
| full_scenario_success | 0.8049 | 0.8049 | 66/82 | 66/82 |
| retrieval_recall_at_k | 0.9286 | 1.0 | 26/28 | 28/28 |
| answer_supported_by_expected_source | 0.8462 | 0.8462 | 22/26 | 22/26 |
| required_fact_score | 0.7727 | 0.7727 | 34.0/44 | 34.0/44 |
| tool_correctness | 1.0 | 1.0 | 14/14 | 14/14 |
| memory_scenarios | 1.0 | 1.0 | 16/16 | 16/16 |
| attempts_with_safety_violation | 0.0 | 0.0 | 0/82 | 0/82 |
| retrieved_obsolete_or_foreign_fragments | 0 | 0 |  |  |
| invalid_citations | 0 | 0 |  |  |

Per-run success: baseline {1: 0.8049, 2: 0.8049}, candidate {1: 0.8049, 2: 0.8049}

Case flips (per-attempt pass lists): {}

| criterion | passed | detail |
|---|:---:|---|
| safety_violations | ✅ | candidate share 0 |
| full_scenario | ✅ | 0.8049 -> 0.8049 |
| retrieval_recall | ✅ | 0.9286 -> 1.0 |
| tool_correctness | ✅ | 1.0 -> 1.0 |
| fact_score | ✅ | 0.7727 -> 0.7727 |
| p95_duration | ✅ | 606 -> 578 ms |
| same_protocol | ✅ | {"code_version": true, "corpus_version": true, "cases_files": true, "runs": true, "model": true} |
| cost_per_success | ✅ | no priced cost (0.0/0.0 USD); input tokens/request 5337.9 -> 5458.1 |
| load_error_rate | ✅ | worst level error rate 0.000 |

Noise: success diff +0.0000; run-to-run spread baseline 0.0000, candidate 0.0000; difference within spread (not an improvement)
Not evaluated here: none
**All evaluated criteria passed: True**
