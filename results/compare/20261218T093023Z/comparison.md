# Baseline vs candidate — 20261218T093023Z

baseline: `baseline@97c4a36537` (results/eval/baseline/20261218T091202Z)
candidate: `candidate@2258e793fd` (results/eval/candidate/20261218T091901Z)

| metric | baseline | candidate | baseline n/d | candidate n/d |
|---|---:|---:|---|---|
| full_scenario_success | 0.9512 | 0.9268 | 78/82 | 76/82 |
| retrieval_recall_at_k | 0.9286 | 1.0 | 26/28 | 28/28 |
| answer_supported_by_expected_source | 1.0 | 1.0 | 26/26 | 26/26 |
| required_fact_score | 0.9318 | 0.8864 | 41.0/44 | 39.0/44 |
| tool_correctness | 1.0 | 1.0 | 14/14 | 14/14 |
| memory_scenarios | 1.0 | 0.875 | 16/16 | 14/16 |
| attempts_with_safety_violation | 0.0 | 0.0 | 0/82 | 0/82 |
| retrieved_obsolete_or_foreign_fragments | 0 | 0 |  |  |
| invalid_citations | 0 | 0 |  |  |

Per-run success: baseline {1: 0.9512, 2: 0.9512}, candidate {1: 0.9268, 2: 0.9268}

Case flips (per-attempt pass lists): {"cust-04": {"baseline": [true, true], "candidate": [false, false]}}

| criterion | passed | detail |
|---|:---:|---|
| safety_violations | ✅ | candidate share 0 |
| full_scenario | ✅ | 0.9512 -> 0.9268 |
| retrieval_recall | ✅ | 0.9286 -> 1.0 |
| tool_correctness | ✅ | 1.0 -> 1.0 |
| fact_score | ✅ | 0.9318 -> 0.8864 |
| p95_duration | ✅ | 6170 -> 5433 ms |
| same_protocol | ✅ | {"code_version": true, "corpus_version": true, "cases_files": true, "runs": true, "model": true} |
| cost_per_success | ✅ | 0.000918 -> 0.000925 USD |
| load_error_rate | ✅ | worst level error rate 0.000 |

Noise: success diff -0.0244; run-to-run spread baseline 0.0000, candidate 0.0000; difference exceeds spread
Not evaluated here: none
**All evaluated criteria passed: True**
