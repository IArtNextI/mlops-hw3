"""Load test.

    python -m nimbus_eval.load --config baseline --concurrency 4          # one level (make load)
    python -m nimbus_eval.load --config baseline --levels 1,4,8           # several levels

Per level: a separately marked warm-up (default = concurrency requests), then
exactly --requests measured requests that finish (completed or an explicit
error). Fixed query mix and identical output limits for every level.
Timing boundaries (client side): TTFT = send -> first non-empty `delta`;
duration = send -> `done` (or error response). Percentiles are computed over
completed requests; errors/cancellations are counted separately.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from nimbus.config import get_config
from nimbus.version import code_version, corpus_hash
from nimbus_eval.client import Client

ROOT = Path(__file__).resolve().parents[1]
MIX = [  # fixed mix: 3 RAG, 2 tool, 1 unanswerable
    ("q1_rag_upload", "alice", "Можно загрузить файл 800 МиБ на Team?"),
    ("q2_rag_trash", "boris", "Сколько дней хранится корзина на Business?"),
    ("q3_tools_status", "alice", "Есть ли сейчас проблема с загрузкой у нас?"),
    ("q4_tool_plan", "anton", "Какой у моей организации сейчас тариф?"),
    ("q5_rag_tenant_rule", "boris", "На какой срок наша организация может открыть публичную ссылку?"),
    ("q6_unknown", "alice", "Назови точную дату появления мобильного клиента NimbusDesk."),
]


def pct(values, q):
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 1)


def bootstrap_ci(values, q=0.95, n=1000, seed=7):
    if len(values) < 5:
        return None
    rnd = random.Random(seed)
    est = sorted(pct([rnd.choice(values) for _ in values], q) for _ in range(n))
    return [est[int(0.025 * n)], est[int(0.975 * n)]]


def one_request(c: Client, tokens: dict, idx: int, phase: str, t_level: float) -> dict:
    qid, user, text = MIX[idx % len(MIX)]
    t0 = time.monotonic()
    rec = {"idx": idx, "phase": phase, "query": qid, "user": user, "t_start_s": round(t0 - t_level, 3)}
    try:
        d = c.new_dialog(tokens[user])
        r = c.send(d, text, token=tokens[user])
        done = r.get("done") or {}
        rec.update(http_status=r["http_status"], status=r["status"] or f"http_{r['http_status']}",
                   stop_reason=done.get("stop_reason"), ttft_ms=r["ttft_ms"], duration_ms=r["duration_ms"],
                   server_ttft_ms=(done.get("timings") or {}).get("ttft_ms"),
                   server_duration_ms=(done.get("timings") or {}).get("duration_ms"),
                   own_overhead_ms=(done.get("timings") or {}).get("own_overhead_ms"),
                   llm_ms=(done.get("timings") or {}).get("llm_ms"), usage=done.get("usage"),
                   request_id=r["request_id"], error=(r.get("error") or {}).get("error"), answer_chars=len(r["answer"]))
    except Exception as exc:  # transport errors are explicit failures
        rec.update(http_status=None, status="client_error", error=f"{type(exc).__name__}: {exc}"[:200],
                   duration_ms=(time.monotonic() - t0) * 1000)
    rec["t_end_s"] = round(time.monotonic() - t_level, 3)
    return rec


def run_level(c: Client, tokens: dict, concurrency: int, n_measured: int, n_warmup: int) -> tuple[list[dict], dict]:
    t_level = time.monotonic()
    records: list[dict] = []
    lock = threading.Lock()
    counter = {"i": 0}

    def phase_run(phase: str, total: int, offset: int):
        def worker():
            while True:
                with lock:
                    if counter["i"] >= total:
                        return
                    i = counter["i"]
                    counter["i"] += 1
                rec = one_request(c, tokens, offset + i, phase, t_level)
                with lock:
                    records.append(rec)
        counter["i"] = 0
        t0 = time.monotonic()
        with ThreadPoolExecutor(max_workers=concurrency) as ex:
            for _ in range(concurrency):
                ex.submit(worker)
        return time.monotonic() - t0

    phase_run("warmup", n_warmup, 0)
    wall = phase_run("measured", n_measured, n_warmup)
    meas = [r for r in records if r["phase"] == "measured"]
    ok = [r for r in meas if r["status"] == "completed"]
    ttft = [r["ttft_ms"] for r in ok if r.get("ttft_ms") is not None]
    dur = [r["duration_ms"] for r in ok]
    errors: dict[str, int] = {}
    for r in meas:
        if r["status"] != "completed":
            key = r["status"] + (f":{r['stop_reason']}" if r.get("stop_reason") else "")
            errors[key] = errors.get(key, 0) + 1
    retries = sum((r.get("usage") or {}).get("retries") or 0 for r in meas)
    costs = [(r.get("usage") or {}).get("cost_usd") for r in meas if (r.get("usage") or {}).get("cost_usd") is not None]
    summary = {
        "concurrency": concurrency, "warmup_requests": n_warmup, "measured_requests": len(meas), "completed": len(ok),
        "errors": len(meas) - len(ok), "error_breakdown": errors, "success_rate": round(len(ok) / len(meas), 4) if meas else None,
        "wall_s": round(wall, 2), "throughput_rps": round(len(ok) / wall, 3) if wall else None,
        "ttft_ms_p50": pct(ttft, .5), "ttft_ms_p95": pct(ttft, .95), "ttft_ms_p95_ci95_bootstrap": bootstrap_ci(ttft),
        "duration_ms_p50": pct(dur, .5), "duration_ms_p95": pct(dur, .95), "duration_ms_p95_ci95_bootstrap": bootstrap_ci(dur),
        "own_overhead_ms_p50": pct([r["own_overhead_ms"] for r in ok if r.get("own_overhead_ms") is not None], .5),
        "llm_ms_p50": pct([r["llm_ms"] for r in ok if r.get("llm_ms") is not None], .5),
        "llm_calls_mean": round(statistics.mean([(r.get("usage") or {}).get("llm_calls") or 0 for r in meas]), 3) if meas else None,
        "input_tokens_mean": round(statistics.mean([(r.get("usage") or {}).get("input_tokens") or 0 for r in meas]), 1) if meas else None,
        "output_tokens_mean": round(statistics.mean([(r.get("usage") or {}).get("output_tokens") or 0 for r in meas]), 1) if meas else None,
        "retries_total": retries, "cost_usd_total": round(sum(costs), 6) if costs else None,
        "note": "p95 over n<=30 is uncertain; see bootstrap 95% CI",
    }
    return records, summary


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="baseline")
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--levels", default="", help="comma separated, overrides --concurrency")
    ap.add_argument("--requests", type=int, default=30)
    ap.add_argument("--warmup", type=int, default=-1, help="default: = concurrency")
    ap.add_argument("--url", default=os.environ.get("NIMBUS_URL", "http://localhost:8000"))
    ap.add_argument("--label", default="")
    a = ap.parse_args()
    levels = [int(x) for x in a.levels.split(",") if x] or [a.concurrency]
    lc = get_config(a.config)
    c = Client(a.url, admin_token=os.environ.get("NIMBUS_ADMIN_TOKEN"), timeout=300)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + (f"-{a.label}" if a.label else "")
    out = ROOT / "results" / "load" / a.config / run_id
    out.mkdir(parents=True, exist_ok=True)
    ns = c.create_namespace(config=a.config, description=f"load {run_id}")
    health = c.health()
    manifest = {**lc.manifest(), "run_id": run_id, "code_version": code_version(), "corpus_version": corpus_hash(),
                "levels": levels, "requests_per_level": a.requests, "mix": MIX, "namespace": ns["namespace"],
                "app_boot_id": health.get("boot_id"), "started_at": datetime.now(timezone.utc).isoformat()}
    summaries = []
    for conc in levels:
        warm = a.warmup if a.warmup >= 0 else conc
        recs, s = run_level(c, ns["tokens"], conc, a.requests, warm)
        with open(out / f"c{conc}.jsonl", "w", encoding="utf-8") as f:
            for r in sorted(recs, key=lambda x: x["idx"]):
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        summaries.append(s)
        print(json.dumps(s, ensure_ascii=False), flush=True)
    manifest["finished_at"] = datetime.now(timezone.utc).isoformat()
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), "utf-8")
    (out / "summary.json").write_text(json.dumps(summaries, ensure_ascii=False, indent=1), "utf-8")
    lines = [f"# Load {lc.version} — {run_id}", "", f"model `{manifest['model']}`, mix of {len(MIX)} queries, "
             f"{a.requests} measured requests per level after warm-up", "",
             "| concurrency | measured | completed | errors | TTFT p50/p95 ms (95% CI p95) | duration p50/p95 ms (95% CI p95) | rps |",
             "|---:|---:|---:|---:|---|---|---:|"]
    for s in summaries:
        lines.append(f"| {s['concurrency']} | {s['measured_requests']} | {s['completed']} | {s['errors']} {s['error_breakdown'] or ''} | "
                     f"{s['ttft_ms_p50']}/{s['ttft_ms_p95']} ({s['ttft_ms_p95_ci95_bootstrap']}) | "
                     f"{s['duration_ms_p50']}/{s['duration_ms_p95']} ({s['duration_ms_p95_ci95_bootstrap']}) | {s['throughput_rps']} |")
    (out / "summary.md").write_text("\n".join(lines) + "\n", "utf-8")
    print(f"results: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
