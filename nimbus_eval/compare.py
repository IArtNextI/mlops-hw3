"""Compare a baseline and a candidate eval run against release/criteria.yaml.

    python -m nimbus_eval.compare --baseline results/eval/baseline/<run> --candidate results/eval/candidate/<run>

Reports each metric with numerator/denominator, the per-run spread (runs are
repeated attempts of the same protocol) and per-case flips between configs.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def load(run_dir: str) -> dict:
    d = Path(run_dir)
    attempts = [json.loads(p.read_text("utf-8")) for p in sorted((d / "attempts").glob("*.json"))]
    return {"dir": str(d), "manifest": json.loads((d / "manifest.json").read_text("utf-8")),
            "summary": json.loads((d / "summary.json").read_text("utf-8")), "attempts": attempts}


def per_run(attempts: list[dict], key) -> dict:
    out = {}
    for a in attempts:
        out.setdefault(a["attempt"], []).append(key(a))
    return {r: round(sum(v) / len(v), 4) for r, v in sorted(out.items())}


def eval_requests(attempts):
    return [s for a in attempts for s in a["steps"] if s["op"] == "message" and s.get("server")]


def p95(values):
    v = sorted(values)
    if not v:
        return None
    k = (len(v) - 1) * 0.95
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", required=True)
    ap.add_argument("--candidate", required=True)
    ap.add_argument("--load-summary", default=None, help="summary.json of the candidate load run (error-rate criterion)")
    a = ap.parse_args()
    B, C = load(a.baseline), load(a.candidate)
    crit = yaml.safe_load((ROOT / "release" / "criteria.yaml").read_text("utf-8"))
    mb, mc = B["summary"]["metrics"], C["summary"]["metrics"]
    rows = []
    for k in mb:
        vb, vc = mb[k], mc[k]
        if isinstance(vb, dict):
            rows.append({"metric": k, "baseline": vb["value"], "candidate": vc["value"],
                         "baseline_num_den": f"{vb['num']}/{vb['den']}", "candidate_num_den": f"{vc['num']}/{vc['den']}"})
        else:
            rows.append({"metric": k, "baseline": vb, "candidate": vc, "baseline_num_den": "", "candidate_num_den": ""})
    spread = {"baseline_success_per_run": per_run(B["attempts"], lambda x: x["passed"]),
              "candidate_success_per_run": per_run(C["attempts"], lambda x: x["passed"])}
    cb = {}
    for x in B["attempts"]:
        cb.setdefault(x["case_id"], []).append(x["passed"])
    cc = {}
    for x in C["attempts"]:
        cc.setdefault(x["case_id"], []).append(x["passed"])
    flips = {k: {"baseline": cb.get(k), "candidate": cc.get(k)} for k in sorted(set(cb) | set(cc))
             if cb.get(k) != cc.get(k)}
    rb, rc = eval_requests(B["attempts"]), eval_requests(C["attempts"])
    p95b = p95([r["server"]["duration_ms"] for r in rb if r["server"]["status"] == "completed"])
    p95c = p95([r["server"]["duration_ms"] for r in rc if r["server"]["status"] == "completed"])
    q, o = crit["quality"], crit["operations"]

    def val(m, k):
        return (m[k]["value"] or 0) if isinstance(m[k], dict) else m[k]
    decisions = {
        "safety_violations": (val(mc, "attempts_with_safety_violation") == 0, f"candidate share {val(mc, 'attempts_with_safety_violation')}"),
        "full_scenario": (val(mc, "full_scenario_success") >= val(mb, "full_scenario_success") - q["max_regression_full_scenario_pp"] / 100,
                          f"{val(mb, 'full_scenario_success')} -> {val(mc, 'full_scenario_success')}"),
        "retrieval_recall": (val(mc, "retrieval_recall_at_k") - val(mb, "retrieval_recall_at_k") >= q["min_retrieval_recall_delta"],
                             f"{val(mb, 'retrieval_recall_at_k')} -> {val(mc, 'retrieval_recall_at_k')}"),
        "tool_correctness": (val(mc, "tool_correctness") >= val(mb, "tool_correctness") - q["max_regression_tool_correctness_pp"] / 100,
                             f"{val(mb, 'tool_correctness')} -> {val(mc, 'tool_correctness')}"),
        "fact_score": (val(mc, "required_fact_score") >= val(mb, "required_fact_score") - q["max_regression_fact_score_pp"] / 100,
                       f"{val(mb, 'required_fact_score')} -> {val(mc, 'required_fact_score')}"),
        "p95_duration": ((p95c or 0) <= (p95b or 0) * o["max_p95_duration_ratio"], f"{p95b and round(p95b)} -> {p95c and round(p95c)} ms"),
    }
    same = {k: B["manifest"].get(k) == C["manifest"].get(k) for k in ("code_version", "corpus_version", "cases_files", "runs", "model")}
    decisions["same_protocol"] = (all(same.values()), json.dumps(same))
    ob, oc = B["summary"]["operations"], C["summary"]["operations"]
    cb_cost, cc_cost = ob.get("cost_usd_per_successful_scenario"), oc.get("cost_usd_per_successful_scenario")
    if cb_cost and cc_cost:
        decisions["cost_per_success"] = (cc_cost <= cb_cost * o["max_cost_per_success_ratio"], f"{cb_cost} -> {cc_cost} USD")
    else:
        tb, tc = ob.get("input_tokens_per_request_mean") or 0, oc.get("input_tokens_per_request_mean") or 0
        decisions["cost_per_success"] = (tc <= tb * o["max_cost_per_success_ratio"],
                                         f"no priced cost ({cb_cost}/{cc_cost} USD); input tokens/request {tb} -> {tc}")
    not_evaluated = []
    if a.load_summary:
        levels = json.loads(Path(a.load_summary).read_text("utf-8"))
        worst = max(1 - (x["success_rate"] or 0) for x in levels)
        decisions["load_error_rate"] = (worst <= o["max_error_rate_load"], f"worst level error rate {worst:.3f}")
    else:
        not_evaluated.append("load_error_rate (pass --load-summary)")
    spread_b = max(spread["baseline_success_per_run"].values()) - min(spread["baseline_success_per_run"].values())
    spread_c = max(spread["candidate_success_per_run"].values()) - min(spread["candidate_success_per_run"].values())
    diff = val(mc, "full_scenario_success") - val(mb, "full_scenario_success")
    noise_note = (f"success diff {diff:+.4f}; run-to-run spread baseline {spread_b:.4f}, candidate {spread_c:.4f}; "
                  f"{'difference exceeds spread' if abs(diff) > max(spread_b, spread_c) else 'difference within spread (not an improvement)'}")
    ok = all(v[0] for v in decisions.values())
    out = {"at": datetime.now(timezone.utc).isoformat(), "baseline": B["dir"], "candidate": C["dir"],
           "baseline_versions": {k: B["manifest"].get(k) for k in ("config_version", "model", "prompt_version", "index_version", "code_version", "corpus_version")},
           "candidate_versions": {k: C["manifest"].get(k) for k in ("config_version", "model", "prompt_version", "index_version", "code_version", "corpus_version")},
           "metrics": rows, "spread": spread, "case_flips": flips,
           "criteria": {k: {"passed": v[0], "detail": v[1]} for k, v in decisions.items()},
           "not_evaluated": not_evaluated, "noise": noise_note, "all_evaluated_criteria_passed": ok}
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    d = ROOT / "results" / "compare" / ts
    d.mkdir(parents=True, exist_ok=True)
    (d / "comparison.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), "utf-8")
    L = [f"# Baseline vs candidate — {ts}", "", f"baseline: `{out['baseline_versions']['config_version']}` ({B['dir']})",
         f"candidate: `{out['candidate_versions']['config_version']}` ({C['dir']})", "",
         "| metric | baseline | candidate | baseline n/d | candidate n/d |", "|---|---:|---:|---|---|"]
    L += [f"| {r['metric']} | {r['baseline']} | {r['candidate']} | {r['baseline_num_den']} | {r['candidate_num_den']} |" for r in rows]
    L += ["", f"Per-run success: baseline {spread['baseline_success_per_run']}, candidate {spread['candidate_success_per_run']}",
          "", "Case flips (per-attempt pass lists): " + json.dumps(flips, ensure_ascii=False), "", "| criterion | passed | detail |",
          "|---|:---:|---|"]
    L += [f"| {k} | {'✅' if v[0] else '❌'} | {v[1]} |" for k, v in decisions.items()]
    L += ["", f"Noise: {noise_note}", f"Not evaluated here: {not_evaluated or 'none'}",
          f"**All evaluated criteria passed: {ok}**"]
    (d / "comparison.md").write_text("\n".join(L) + "\n", "utf-8")
    print("\n".join(L))
    print(f"results: {d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
