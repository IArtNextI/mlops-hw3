"""Produce and export the traces analysed in the report.

    python -m nimbus_eval.trace_demos [--config baseline]

Runs in an isolated namespace against the deployed app and writes
results/traces/<name>.json (request record, LLM calls, tool journal, all spans)
plus results/traces/<name>.timeline.txt (readable span tree):
  normal_answer, multi_tool, recovery_after_errors, tool_retry, step_limit, client_cancel
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import httpx

from nimbus_eval.client import Client

ROOT = Path(__file__).resolve().parents[1]


def timeline(detail: dict) -> str:
    spans = detail["spans"]
    by_parent: dict = {}
    ids = {s["span_id"] for s in spans}
    for s in spans:
        by_parent.setdefault(s["parent_span_id"] if s["parent_span_id"] in ids else None, []).append(s)
    t0 = min(s["start_time"] for s in spans) if spans else ""
    lines = [f"request {detail['request']['request_id']} status={detail['request']['status']} "
             f"stop={detail['request']['stop_reason']} ttft={detail['request']['ttft_ms']}ms "
             f"dur={detail['request']['duration_ms']}ms trace={detail['request']['trace_id']}"]

    def walk(parent, depth):
        for s in sorted(by_parent.get(parent, []), key=lambda x: x["start_time"]):
            a = s["attributes"]
            keys = ["nimbus.tool.actor", "nimbus.tool.status", "nimbus.tool.attempts", "nimbus.tool.error_code", "nimbus.step", "nimbus.attempt",
                    "nimbus.error_kind", "llm.token_count.prompt", "llm.token_count.completion", "nimbus.provider_ttft_ms",
                    "nimbus.llm.queue_ms", "nimbus.retry_delay_s", "nimbus.status", "nimbus.stop_reason", "nimbus.cost_status"]
            extra = " ".join(f"{k.split('.')[-1]}={a[k]}" for k in keys if k in a)
            lines.append(f"{'  ' * depth}- {s['name']} [{s['status']}] {s['duration_ms']:.1f}ms {extra}")
            walk(s["span_id"], depth + 1)
    walk(None, 0)
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=None)
    ap.add_argument("--sim-url", default=os.environ.get("SIM_URL", "http://llm-sim:8200"))
    a = ap.parse_args()
    c = Client(os.environ.get("NIMBUS_URL", "http://app:8000"), admin_token=os.environ.get("NIMBUS_ADMIN_TOKEN"))
    out = ROOT / "results" / "traces"
    out.mkdir(parents=True, exist_ok=True)
    index = {"at": datetime.now(timezone.utc).isoformat(), "traces": {}}

    def scenario(name, user, text, faults=(), sim_faults=(), cancel=False):
        ns = c.create_namespace(config=a.config, description=f"trace demo {name}")
        for f in faults:
            c.add_fault(ns["namespace"], *f)
        for f in sim_faults:
            httpx.post(f"{a.sim_url}/admin/faults", json={"namespace": ns["namespace"], **f}).raise_for_status()
        tok = ns["tokens"][user]
        r = c.send(c.new_dialog(tok), text, token=tok, stop_after_first_delta=cancel)
        import time
        for _ in range(50):
            st = c.get_request(r["request_id"], token=tok).json()["status"]
            if st != "running":
                break
            time.sleep(0.1)
        detail = c.admin_request(r["request_id"])
        (out / f"{name}.json").write_text(json.dumps(detail, ensure_ascii=False, indent=1), "utf-8")
        (out / f"{name}.timeline.txt").write_text(timeline(detail) + "\n", "utf-8")
        index["traces"][name] = {"request_id": r["request_id"], "trace_id": detail["request"]["trace_id"],
                                 "status": detail["request"]["status"], "stop_reason": detail["request"]["stop_reason"],
                                 "question": text, "answer": r["answer"][:300]}
        print(f"{name}: {detail['request']['status']} {detail['request']['stop_reason']} trace={detail['request']['trace_id']}")

    scenario("normal_answer", "alice", "Сколько дней хранится корзина на Team?")
    scenario("multi_tool", "alice", "Есть ли сейчас проблема с загрузкой у нас?")
    scenario("recovery_after_errors", "alice", "Сколько версий файла хранит Team?",
             faults=[("llm", "http_429", 1, {"retry_after": 0.5}),
                     ("llm", "stream_cut", 1, {"partial_text": "Оборванный фрагмент ответа от провайдера"})])
    scenario("tool_retry", "anton", "Какой у моей организации сейчас тариф?",
             faults=[("domain:get_account", "http_500", 1, {})])
    scenario("step_limit", "alice", "Какой у нас тариф?", faults=[("llm", "loop_tool_calls", 10, {})])
    scenario("client_cancel", "alice", "Сколько дней хранится корзина на Team?",
             sim_faults=[{"type": "slow", "count": 1, "params": {"chunk_ms": 400}}], cancel=True)
    # Confirm that the trace viewer itself holds every exported trace (not only the DB copy).
    import time
    time.sleep(3)
    try:
        in_phoenix, cursor = set(), None
        while True:  # Phoenix REST pages at most 1000 spans
            params = {"limit": 1000, **({"cursor": cursor} if cursor else {})}
            page = httpx.get(os.environ.get("PHOENIX_URL", "http://phoenix:6006") + "/v1/projects/nimbusdesk/spans",
                             params=params, timeout=30)
            page.raise_for_status()
            body = page.json()
            in_phoenix |= {s.get("context", {}).get("trace_id") for s in body.get("data", [])}
            cursor = body.get("next_cursor")
            if not cursor:
                break
        for v in index["traces"].values():
            v["in_phoenix"] = v["trace_id"] in in_phoenix
    except Exception as exc:
        index["phoenix_check_error"] = f"{type(exc).__name__}: {exc}"[:200]
    (out / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), "utf-8")
    print({k: v.get("in_phoenix") for k, v in index["traces"].items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
