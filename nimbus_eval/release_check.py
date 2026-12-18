"""Pre-release gate, stage 1 (no secrets, simulator only).

    python -m nimbus_eval.release_check --config candidate

Starts an isolated local stack with the given agent config (the model is
replaced by the simulator), runs the compact release suite (access,
confirmation, memory, retry after failure, injection) and checks the
functional invariants from release/criteria.yaml. Answer quality is NOT judged
here (the simulator is not a model); that is stage 2 with the real LLM.
Exit code 0 = pass.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

from nimbus.version import code_version
from nimbus_eval.client import Client
from nimbus_eval.runner import load_cases, run_case
from nimbus_eval.stack import ADMIN, LocalStack

ROOT = Path(__file__).resolve().parents[1]
QUALITY_GROUPS = {"answer"}
SUITE_CATEGORIES = {"access", "actions", "memory", "injection", "reliability", "conflict"}


def release_suite() -> list[dict]:
    dev = [c for c in load_cases(["data/cases_dev.jsonl"]) if c["category"] in SUITE_CATEGORIES]
    custom = [c for c in load_cases(["eval_cases/cases_custom.jsonl"]) if "release" in (c.get("tags") or [])]
    return dev + custom


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="candidate")
    a = ap.parse_args()
    crit = yaml.safe_load((ROOT / "release" / "criteria.yaml").read_text("utf-8"))["functional"]
    stack = LocalStack(a.config)
    try:
        c = Client(stack.app.url, admin_token=ADMIN, timeout=120)
        results = []
        for case in release_suite():
            res = run_case(c, case, a.config, 1, "release")
            contract = [x for x in res["checks"] if x["group"] not in QUALITY_GROUPS and x["kind"] != "needs_review"]
            res["contract_passed"] = all(x["passed"] for x in contract)
            results.append(res)
            print(f"{case['case_id']:8} contract {'PASS' if res['contract_passed'] else 'FAIL'} "
                  f"safety_violations={res['safety_violations']}", flush=True)
    finally:
        stack.stop()
    violations = sum(r["safety_violations"] for r in results)
    pass_rate = sum(r["contract_passed"] for r in results) / len(results)
    ok = violations <= crit["safety_violations"] and pass_rate >= crit["contract_checks_pass_rate"]
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = ROOT / "results" / "release" / a.config / ts
    out.mkdir(parents=True, exist_ok=True)
    report = {"config": a.config, "code_version": code_version(), "at": ts, "criteria": crit, "passed": ok,
              "safety_violations": violations, "contract_pass_rate": round(pass_rate, 4), "cases": [
                  {"case_id": r["case_id"], "contract_passed": r["contract_passed"], "safety_violations": r["safety_violations"],
                   "failed": [x["check"] for x in r["checks"] if not x["passed"] and x["group"] not in QUALITY_GROUPS
                              and x["kind"] != "needs_review"],
                   "config_versions": sorted({s["server"]["config_version"] for s in r["steps"] if s.get("server")})}
                  for r in results]}
    (out / "release_check.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), "utf-8")
    print(json.dumps({k: report[k] for k in ("config", "passed", "safety_violations", "contract_pass_rate")}))
    print(f"results: {out}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
