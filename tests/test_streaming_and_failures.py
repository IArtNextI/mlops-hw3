"""SSE protocol, request states, cancellation, provider failures, budgets, persistence."""
import json
import threading
import time

import httpx


def stages(r):
    return [e["data"].get("stage") for e in r["events"] if e["type"] == "status"]


def test_sse_event_order_and_ttft_excludes_service_events(stack, ns):
    c, info = ns
    a = info["tokens"]["alice"]
    r = c.send(c.new_dialog(a), "Сколько дней хранится корзина на Team?", token=a)
    types = [e["type"] for e in r["events"]]
    assert types[0] == "request" and types[-1] == "done"
    first_delta = types.index("delta")
    assert "status" in types[:first_delta], "service events precede the answer"
    t_first_delta = r["events"][first_delta]["t_ms"]
    assert all(e["t_ms"] <= t_first_delta for e in r["events"][:first_delta])
    req = c.get_request(r["request_id"], token=a).json()
    assert req["status"] == "completed" and req["ttft_ms"] is not None
    retrieval_started = next(e["t_ms"] for e in r["events"] if e["data"].get("stage") == "retrieval_started")
    assert r["ttft_ms"] > retrieval_started
    assert req["ttft_ms"] <= req["duration_ms"]
    assert r["done"]["sources"][0]["document_id"] == "deleted_retention"


def test_request_records_versions(stack):
    c, info = stack.namespace(config="candidate")
    a = info["tokens"]["alice"]
    r = c.send(c.new_dialog(a), "Сколько дней хранится корзина на Team?", token=a)
    req = c.get_request(r["request_id"], token=a).json()
    assert req["config_version"].startswith("candidate@")
    for k in ("prompt_version", "tool_schema_version", "index_version", "corpus_version", "model"):
        assert req[k], k


def test_llm_429_is_retried_with_retry_after(stack, ns):
    c, info = ns
    n, a = info["namespace"], info["tokens"]["alice"]
    c.add_fault(n, "llm", "http_429", params={"retry_after": 0.3})
    r = c.send(c.new_dialog(a), "Сколько дней хранится корзина на Team?", token=a)
    assert r["status"] == "completed" and "llm_retry" in stages(r)
    detail = c.admin_request(r["request_id"])
    assert detail["request"]["retries"] == 1
    assert [x["status"] for x in detail["llm_calls"]] == ["error", "ok"]


def test_simulator_http_429_and_500(stack, ns):
    c, info = ns
    n, a = info["namespace"], info["tokens"]["alice"]
    stack.sim_fault(n, "http_429", params={"retry_after": 0.2})
    stack.sim_fault(n, "http_500")
    r = c.send(c.new_dialog(a), "Сколько дней хранится корзина на Team?", token=a)
    assert r["status"] == "completed"
    errs = [x["error"] for x in c.admin_request(r["request_id"])["llm_calls"] if x["status"] == "error"]
    assert any(e.startswith("rate_limit") for e in errs) and any(e.startswith("server") for e in errs)


def test_persistent_5xx_fails_cleanly_without_history(stack, ns):
    c, info = ns
    n, a = info["namespace"], info["tokens"]["alice"]
    c.add_fault(n, "llm", "http_500", count=5)
    d = c.new_dialog(a)
    r = c.send(d, "Сколько дней хранится корзина на Team?", token=a)
    assert r["status"] == "failed" and r["done"]["stop_reason"] == "llm_server"
    msgs = c.http.get(f"/v1/dialogs/{d}/messages", headers={"Authorization": f"Bearer {a}"}).json()["messages"]
    assert [m["status"] for m in msgs] == ["orphaned"]
    assert c.admin_request(r["request_id"])["request"]["retries"] == 2  # bounded by max_retries


def test_llm_timeout_respects_deadline(stack):
    c, info = stack.namespace(config="tight")
    a = info["tokens"]["alice"]
    stack.sim_fault(info["namespace"], "timeout", count=5, params={"seconds": 30})
    t0 = time.monotonic()
    r = c.send(c.new_dialog(a), "Сколько дней хранится корзина на Team?", token=a)
    assert time.monotonic() - t0 < 10
    assert r["status"] in ("failed", "limit_exceeded")
    assert r["done"]["stop_reason"] in ("llm_timeout", "deadline")


def test_stream_cut_mid_answer_is_reset_not_merged(stack, ns):
    c, info = ns
    n, a = info["namespace"], info["tokens"]["alice"]
    stack.sim_fault(n, "stream_cut", params={"partial_text": "ОБОРВАННЫЙ ЧАСТИЧНЫЙ ОТВЕТ БЕЗ ПРОДОЛЖЕНИЯ ДЛЯ ТЕСТА ПОТОКА"})
    r = c.send(c.new_dialog(a), "Сколько дней хранится корзина на Team?", token=a)
    assert r["status"] == "completed"
    assert r["resets"] == 1 and "ОБОРВАННЫЙ" not in r["answer"]
    req = c.get_request(r["request_id"], token=a).json()
    assert "ОБОРВАННЫЙ" not in req["answer_text"]


def test_client_disconnect_cancels_agent_loop(stack, ns):
    c, info = ns
    n, a = info["namespace"], info["tokens"]["alice"]
    stack.sim_fault(n, "slow", params={"chunk_ms": 400})
    d = c.new_dialog(a)
    r = c.send(d, "Сколько дней хранится корзина на Team?", token=a, stop_after_first_delta=True)
    assert r.get("aborted_by_client")
    for _ in range(50):
        req = c.get_request(r["request_id"], token=a).json()
        if req["status"] != "running":
            break
        time.sleep(0.1)
    assert req["status"] == "cancelled" and req["stop_reason"] == "client_disconnect"
    msgs = c.http.get(f"/v1/dialogs/{d}/messages", headers={"Authorization": f"Bearer {a}"}).json()["messages"]
    assert all(m["role"] != "assistant" for m in msgs)


def test_user_cancel_endpoint(stack, ns):
    c, info = ns
    n, a = info["namespace"], info["tokens"]["alice"]
    stack.sim_fault(n, "slow", params={"chunk_ms": 500})
    d = c.new_dialog(a)
    holder = {}
    t = threading.Thread(target=lambda: holder.update(r=c.send(d, "Сколько дней хранится корзина на Team?", token=a)))
    t.start()
    rid = None
    for _ in range(50):
        time.sleep(0.1)
        rows = stack.sql("SELECT request_id FROM requests WHERE dialog_id=%s", (d,))
        if rows:
            rid = str(rows[0][0])
            break
    time.sleep(0.5)
    res = c.cancel(rid, token=a).json()
    t.join(10)
    assert res["status"] == "cancelled" and res["stop_reason"] == "user_cancel"
    assert holder["r"]["status"] == "cancelled"


def test_same_dialog_second_request_conflicts_other_dialogs_parallel(stack, ns):
    c, info = ns
    n, a = info["namespace"], info["tokens"]["alice"]
    stack.sim_fault(n, "slow", count=3, params={"chunk_ms": 120})
    d1, d2 = c.new_dialog(a), c.new_dialog(a)
    out = {}
    t = threading.Thread(target=lambda: out.update(first=c.send(d1, "Сколько дней хранится корзина на Team?", token=a)))
    t.start()
    time.sleep(0.6)
    second = c.send(d1, "А на Business?", token=a)
    parallel = c.send(d2, "Сколько дней хранится корзина на Team?", token=a)
    t.join(30)
    assert second["http_status"] == 409 and second["error"]["error"]["code"] == "dialog_busy"
    assert parallel["status"] == "completed" and out["first"]["status"] == "completed"


def test_message_idempotency_key(stack, ns):
    c, info = ns
    a = info["tokens"]["alice"]
    d = c.new_dialog(a)
    r1 = c.send(d, "Сколько дней хранится корзина на Team?", token=a, idempotency_key="msg-1")
    r2 = c.send(d, "Сколько дней хранится корзина на Team?", token=a, idempotency_key="msg-1")
    assert r2["done"]["replayed"] and r2["request_id"] == r1["request_id"] and r2["answer"] == r1["answer"]
    r3 = c.send(d, "Другой текст", token=a, idempotency_key="msg-1")
    assert r3["http_status"] == 409 and r3["error"]["error"]["code"] == "idempotency_key_reused"
    assert len(c.admin_request(r1["request_id"])["llm_calls"]) == 1


def test_failed_attempt_with_same_key_is_not_continued(stack, ns):
    c, info = ns
    n, a = info["namespace"], info["tokens"]["alice"]
    c.add_fault(n, "llm", "http_500", count=3)
    d = c.new_dialog(a)
    r1 = c.send(d, "Сколько дней хранится корзина на Team?", token=a, idempotency_key="msg-f")
    assert r1["status"] == "failed"
    r2 = c.send(d, "Сколько дней хранится корзина на Team?", token=a, idempotency_key="msg-f")
    assert r2["http_status"] == 409 and r2["error"]["error"]["code"] == "previous_attempt_not_completed"


def test_domain_tool_failure_is_reported_not_crashed(stack, ns):
    c, info = ns
    n, a = info["namespace"], info["tokens"]["alice"]
    c.add_fault(n, "domain:get_account", "http_500", count=10)
    r = c.send(c.new_dialog(a), "Какой у моей организации сейчас тариф?", token=a)
    assert r["status"] == "completed"
    j = c.admin_request(r["request_id"])["tool_calls"]
    acc = [t for t in j if t["tool"] == "get_account"][0]
    assert acc["status"] == "error" and acc["error_code"] == "http_500"
    assert "По данным API" not in r["answer"] and "ошибк" in r["answer"]


def test_restart_keeps_dialogs_and_marks_interrupted(stack, ns):
    c, info = ns
    n, a = info["namespace"], info["tokens"]["alice"]
    d = c.new_dialog(a)
    c.send(d, "Сколько дней хранится корзина на Team?", token=a)
    stack.sim_fault(n, "slow", params={"chunk_ms": 2000})
    holder = {}
    t = threading.Thread(target=lambda: holder.update(r=_safe_send(c, d, a)))
    t.start()
    time.sleep(1.0)
    stack.restart_app()
    t.join(15)
    msgs = c.http.get(f"/v1/dialogs/{d}/messages", headers={"Authorization": f"Bearer {a}"}).json()["messages"]
    assert [m["status"] for m in msgs[:2]] == ["final", "final"]
    assert msgs[2]["status"] == "orphaned"
    last = stack.sql("SELECT status, stop_reason FROM requests WHERE dialog_id=%s ORDER BY received_at DESC LIMIT 1", (d,))
    assert last[0] == ("failed", "process_restart")


def _safe_send(c, d, a):
    try:
        return c.send(d, "А на Business сколько?", token=a)
    except httpx.HTTPError as exc:
        return {"error": type(exc).__name__}


def test_admission_control_and_admin_auth(stack):
    assert httpx.post(stack.app.url + "/admin/namespaces", json={}).status_code == 401
    assert httpx.post(stack.app.url + "/admin/faults", json={"namespace": "default", "target": "llm", "type": "http_500"},
                      headers={"X-Admin-Token": "test-admin-token"}).status_code == 409


def test_traces_are_linked_and_contain_no_secrets(stack, ns):
    c, info = ns
    a = info["tokens"]["alice"]
    r = c.send(c.new_dialog(a), "Есть ли сейчас проблема с загрузкой у нас?", token=a)
    detail = c.admin_request(r["request_id"])
    names = [s["name"] for s in detail["spans"]]
    for required in ("agent.request", "history.load", "memory.retrieve", "tool.search_knowledge", "context.build",
                     "llm.call", "tool.get_account", "tool.get_service_status", "result.commit"):
        assert required in names, required
    assert len({s["trace_id"] for s in detail["spans"]}) == 1
    llm = next(s for s in detail["spans"] if s["name"] == "llm.call")
    for attr in ("llm.model_name", "llm.token_count.prompt", "llm.token_count.completion", "nimbus.prompt_version",
                 "llm.invocation_parameters", "nimbus.cost_status", "input.value"):
        assert attr in llm["attributes"], attr
    dump = json.dumps(detail, ensure_ascii=False)
    for secret in [*info["tokens"].values(), "test-service-token", "test-admin-token"]:
        assert secret not in dump
