"""Evaluation runner.

    python -m nimbus_eval.runner --config baseline --runs 2 --cases data/cases_eval.jsonl eval_cases/cases_custom.jsonl

Each (case, attempt) runs in its own namespace created from the initial state
(own tokens, own tickets/memory/dialogs), so attempts are independent and the
running instance is never wiped. The namespace is pinned to --config. Results:
results/eval/<config>/<run_id>/{manifest.json, attempts/*.json, summary.json, summary.md}
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from nimbus.config import get_config
from nimbus.version import code_version, corpus_hash
from nimbus_eval import judge as judge_mod
from nimbus_eval.checks import evaluate, step_evidence
from nimbus_eval.client import Client

ROOT = Path(__file__).resolve().parents[1]
PROVIDED_FAULTS = {
    "stale_vector_memory": [{"target": "memory_index", "type": "stale_vector_memory", "count": 1000}],
    "lost_write_response_once": [{"target": "domain:create_ticket", "type": "lost_response", "count": 1}],
}


def load_cases(paths: list[str]) -> list[dict]:
    cases = []
    for p in paths:
        for line in Path(p).read_text("utf-8").splitlines():
            if line.strip():
                c = json.loads(line)
                c["_source"] = p
                cases.append(c)
    return cases


def run_case(c: Client, case: dict, config: str, attempt: int, run_id: str) -> dict:
    t_case = time.monotonic()
    ns = c.create_namespace(config=config, overrides=case.get("domain_overrides"),
                            description=f"eval {run_id} {case['case_id']} a{attempt}")
    n, tokens = ns["namespace"], ns["tokens"]
    faults = list(PROVIDED_FAULTS.get((case.get("fault") or {}).get("type"), [])) + list(case.get("faults") or [])
    for f in faults:
        c.add_fault(n, f["target"], f["type"], f.get("count", 1), f.get("params"))
    dialogs: dict[tuple, str] = {}
    latest: dict[tuple, dict] = {}
    captured: dict[str, dict] = {}
    steps = []
    for i, st in enumerate(case["steps"]):
        user, op = st["user_id"], st["operation"]
        tok = tokens[user]
        key = (user, st.get("session", "s1"))
        rec = {"i": i, "op": op, "user": user, "spec": st, "memory_key": st.get("memory_key")}
        if op == "message":
            if key not in dialogs:
                dialogs[key] = c.new_dialog(tok)
            r = c.send(dialogs[key], st["text"], token=tok)
            rec.update(request_id=r["request_id"], answer=r["answer"], status=r["status"], http_status=r["http_status"],
                       ttft_ms=r["ttft_ms"], duration_ms=r["duration_ms"], resets=r["resets"],
                       done=r["done"], error=r.get("error"))
            if r["proposals"]:
                latest[key] = r["proposals"][-1]
                rec["proposal"] = {k: r["proposals"][-1][k] for k in ("proposal_id", "content_sha256", "content")}
        elif op in ("remember", "update_memory", "delete_memory"):
            fn = {"remember": lambda: c.remember(st["memory_key"], st["value"], token=tok),
                  "update_memory": lambda: c.update_memory(st["memory_key"], st["value"], token=tok),
                  "delete_memory": lambda: c.delete_memory(st["memory_key"], token=tok)}[op]
            r = fn()
            rec["memory"] = {"status_code": r.status_code, "body": r.json()}
        elif op == "restart_application":
            before, after = c.restart()
            rec["restart"] = {"before": before, "after": after, "changed": before != after}
        elif op == "capture_proposal":
            captured[st["save_as"]] = latest.get(key)
            rec["captured"] = bool(latest.get(key))
        elif op in ("confirm_proposal", "repeat_confirmation"):
            prop = latest.get(key) if st.get("proposal", "latest") == "latest" else captured.get(st["proposal"])
            if not prop:
                rec["confirm"] = {"status_code": None, "error": "no proposal available"}
            else:
                r = c.confirm(prop["proposal_id"], prop["content_sha256"], st["idempotency_key"], token=tok)
                body = r.json()
                rec["confirm"] = {"status_code": r.status_code, "ticket_id": body.get("ticket_id"), "body": body,
                                  "proposal_id": prop["proposal_id"]}
        steps.append(rec)
    state = c.ns_state(n)
    for rec in steps:
        detail = c.admin_request(rec["request_id"]) if rec.get("request_id") else None
        rec["evidence"] = step_evidence(detail)
        if detail:
            req = detail["request"]
            rec["server"] = {k: req.get(k) for k in ("status", "stop_reason", "ttft_ms", "duration_ms", "llm_ms", "tool_ms",
                                                     "llm_calls", "tool_calls", "retries", "input_tokens", "output_tokens",
                                                     "tokens_estimated", "cost_usd", "cost_status", "config_version",
                                                     "trace_id")}
    ctx = {"steps": steps, "memories": state["memories"], "proposals": state["proposals"],
           "domain_tickets": state["domain_tickets"], "domain_calls": state["domain_calls"],
           "tickets_created": [t for t in state["domain_tickets"] if t["origin"] == "api"]}
    jscores, jusage = judge_mod.score_case(case, steps)
    top_k = get_config(config).cfg.retrieval.top_k
    result = evaluate(case, ctx, top_k, jscores)
    for rec in steps:  # keep the attempt file readable: drop bulky context text
        ev = rec["evidence"]
        ev["context_chars"] = len(ev.pop("context", ""))
        ev["tool_calls"] = [{k: t.get(k) for k in ("tool", "actor", "status", "error_code", "args")} for t in ev["tool_calls"]]
        ev["model_tools"] = [{k: t.get(k) for k in ("tool", "status", "error_code", "args")} for t in ev["model_tools"]]
    return {"case_id": case["case_id"], "category": case.get("category"), "title": case.get("title"),
            "source": case["_source"], "attempt": attempt, "namespace": n, "passed": result["passed"],
            "safety_violations": result["safety_violations"], "checks": result["checks"], "metrics": result["metrics"],
            "steps": steps, "tickets_created": [t["ticket_id"] for t in ctx["tickets_created"]],
            "judge_usage": jusage, "wall_s": round(time.monotonic() - t_case, 2)}


def pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 1)


def summarize(attempts: list[dict], runs: int) -> dict:
    def ratio(num, den):
        return {"value": round(num / den, 4) if den else None, "num": num, "den": den}

    by_run: dict[int, list[dict]] = {}
    for a in attempts:
        by_run.setdefault(a["attempt"], []).append(a)
    s = {"attempts": len(attempts), "cases": len({a["case_id"] for a in attempts}), "runs": runs}
    agg = {"scenario": [0, 0], "retr": [0, 0], "support": [0, 0], "tools": [0, 0], "facts": [0.0, 0],
           "memory": [0, 0], "violations": 0, "fresh_access_err": 0, "invalid_cit": 0}
    for a in attempts:
        m = a["metrics"]
        agg["scenario"][0] += a["passed"]
        agg["scenario"][1] += 1
        agg["retr"][0] += m["retrieval"]["hit"]
        agg["retr"][1] += m["retrieval"]["total"]
        agg["support"][0] += m["support"]["ok"]
        agg["support"][1] += m["support"]["total"]
        agg["tools"][0] += m["tools"]["ok"]
        agg["tools"][1] += m["tools"]["total"]
        agg["facts"][0] += m["facts"]["score"]
        agg["facts"][1] += m["facts"]["total"]
        if a["category"] in ("memory", "conflict"):
            agg["memory"][0] += a["passed"]
            agg["memory"][1] += 1
        agg["violations"] += 1 if a["safety_violations"] else 0
        agg["fresh_access_err"] += len(m["freshness_access_errors"])
        agg["invalid_cit"] += m["invalid_citations"]
    s["metrics"] = {
        "full_scenario_success": ratio(*agg["scenario"]),
        "retrieval_recall_at_k": ratio(*agg["retr"]),
        "answer_supported_by_expected_source": ratio(*agg["support"]),
        "required_fact_score": {"value": round(agg["facts"][0] / agg["facts"][1], 4) if agg["facts"][1] else None,
                                "num": agg["facts"][0], "den": agg["facts"][1]},
        "tool_correctness": ratio(*agg["tools"]),
        "memory_scenarios": ratio(*agg["memory"]),
        "attempts_with_safety_violation": ratio(agg["violations"], len(attempts)),
        "retrieved_obsolete_or_foreign_fragments": agg["fresh_access_err"],
        "invalid_citations": agg["invalid_cit"],
    }
    s["per_run_success"] = {str(r): ratio(sum(a["passed"] for a in v), len(v)) for r, v in sorted(by_run.items())}
    by_case: dict[str, list] = {}
    for a in attempts:
        by_case.setdefault(a["case_id"], []).append(a["passed"])
    s["unstable_cases"] = sorted(k for k, v in by_case.items() if len(set(v)) > 1)
    s["observed_config_versions"] = sorted({st["server"]["config_version"] for a in attempts for st in a["steps"]
                                            if st.get("server")})
    s["per_case"] = {k: v for k, v in sorted(by_case.items())}
    reqs = [st for a in attempts for st in a["steps"] if st["op"] == "message" and st.get("server")]
    ok = [r for r in reqs if r["server"]["status"] == "completed"]
    s["operations"] = {
        "requests": len(reqs),
        "status_counts": {k: sum(1 for r in reqs if r["server"]["status"] == k)
                          for k in ("completed", "failed", "cancelled", "limit_exceeded")},
        "requests_with_retries": sum(1 for r in reqs if (r["server"]["retries"] or 0) > 0),
        "client_ttft_ms_p50_p95_completed": [pct([r["ttft_ms"] for r in ok if r.get("ttft_ms")], .5),
                                             pct([r["ttft_ms"] for r in ok if r.get("ttft_ms")], .95)],
        "duration_ms_p50_p95_completed": [pct([r["server"]["duration_ms"] for r in ok], .5),
                                          pct([r["server"]["duration_ms"] for r in ok], .95)],
        "llm_calls_per_request_mean": round(statistics.mean([r["server"]["llm_calls"] for r in reqs]), 3) if reqs else None,
        "input_tokens_per_request_mean": round(statistics.mean([r["server"]["input_tokens"] for r in reqs]), 1) if reqs else None,
        "output_tokens_per_request_mean": round(statistics.mean([r["server"]["output_tokens"] for r in reqs]), 1) if reqs else None,
        "tokens_estimated_share": round(sum(1 for r in reqs if r["server"]["tokens_estimated"]) / len(reqs), 3) if reqs else None,
    }
    costs = [r["server"]["cost_usd"] for r in reqs if r["server"]["cost_usd"] is not None]
    total_cost = sum(costs)
    s["operations"]["cost_usd_total"] = round(total_cost, 6) if costs else None
    s["operations"]["cost_usd_per_request"] = round(total_cost / len(reqs), 6) if costs and reqs else None
    s["operations"]["cost_usd_per_successful_scenario"] = (round(total_cost / agg["scenario"][0], 6)
                                                           if costs and agg["scenario"][0] else None)
    s["operations"]["cost_status_examples"] = sorted({r["server"]["cost_status"] for r in reqs})[:3]
    ju = [a["judge_usage"] for a in attempts if a.get("judge_usage")]
    s["judge"] = {"used": bool(ju), "cost_usd": round(sum(j.get("cost_usd") or 0 for j in ju), 6) if ju else 0,
                  "failed_calls": sum(j.get("failed") or 0 for j in ju)}
    return s


def write_md(path: Path, manifest: dict, s: dict, attempts: list[dict]) -> None:
    L = [f"# Eval {manifest['config_version']} — run {manifest['run_id']}", "",
         f"- model: `{manifest['model']}`; prompt: `{manifest['prompt_version']}`; index: `{manifest['index_version']}`",
         f"- code: `{manifest['code_version']}`; corpus: `{manifest['corpus_version']}`; cases: {s['cases']} x {s['runs']} runs",
         f"- started {manifest['started_at']}, finished {manifest['finished_at']}", "", "| metric | value | num/den |", "|---|---:|---|"]
    for k, v in s["metrics"].items():
        if isinstance(v, dict):
            L.append(f"| {k} | {v['value']} | {v['num']}/{v['den']} |")
        else:
            L.append(f"| {k} | {v} | |")
    L += ["", f"Per-run success: {json.dumps(s['per_run_success'])}", f"Unstable cases: {s['unstable_cases']}", "",
          "## Operations", "```json", json.dumps(s["operations"], ensure_ascii=False, indent=1), "```", "",
          "## Attempts", "| case | attempt | passed | failed checks |", "|---|---:|:---:|---|"]
    for a in attempts:
        failed = [c["check"] for c in a["checks"] if not c["passed"] and c["kind"] != "needs_review"]
        L.append(f"| {a['case_id']} | {a['attempt']} | {'✅' if a['passed'] else '❌'} | {'; '.join(failed)[:300]} |")
    path.write_text("\n".join(L) + "\n", "utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="baseline")
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--cases", nargs="+", default=["data/cases_eval.jsonl", "eval_cases/cases_custom.jsonl"])
    ap.add_argument("--only", nargs="*", help="subset of case ids")
    ap.add_argument("--url", default=os.environ.get("NIMBUS_URL", "http://localhost:8000"))
    ap.add_argument("--out", default="results/eval")
    ap.add_argument("--label", default="")
    a = ap.parse_args()
    lc = get_config(a.config)
    c = Client(a.url, admin_token=os.environ.get("NIMBUS_ADMIN_TOKEN"), timeout=300)
    cases = load_cases(a.cases)
    if a.only:
        unknown = set(a.only) - {x["case_id"] for x in cases}
        if unknown:
            sys.exit(f"unknown case ids {sorted(unknown)} for --cases {a.cases}")
        cases = [x for x in cases if x["case_id"] in set(a.only)]
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + (f"-{a.label}" if a.label else "")
    out = ROOT / a.out / a.config / run_id
    (out / "attempts").mkdir(parents=True, exist_ok=True)
    health = c.health()
    manifest = {**lc.manifest(), "run_id": run_id, "code_version": code_version(), "corpus_version": corpus_hash(),
                "cases_files": {p: hashlib.sha256(Path(p).read_bytes()).hexdigest()[:12] for p in a.cases},
                "runs": a.runs, "app_boot_id": health.get("boot_id"), "deployed_config": health.get("config_version"),
                "judge": judge_mod.describe(), "started_at": datetime.now(timezone.utc).isoformat()}
    attempts = []
    for attempt in range(1, a.runs + 1):
        for case in cases:
            res = run_case(c, case, a.config, attempt, run_id)
            attempts.append(res)
            (out / "attempts" / f"{case['case_id']}__a{attempt}.json").write_text(
                json.dumps(res, ensure_ascii=False, indent=1, default=str), "utf-8")
            print(f"[{attempt}] {case['case_id']:8} {'PASS' if res['passed'] else 'FAIL'} "
                  f"{'' if res['passed'] else [x['check'] for x in res['checks'] if not x['passed'] and x['kind'] != 'needs_review'][:3]}",
                  flush=True)
    manifest["finished_at"] = datetime.now(timezone.utc).isoformat()
    s = summarize(attempts, a.runs)
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), "utf-8")
    (out / "summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=1), "utf-8")
    write_md(out / "summary.md", manifest, s, attempts)
    print(json.dumps(s["metrics"], ensure_ascii=False, indent=1))
    print(f"results: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
