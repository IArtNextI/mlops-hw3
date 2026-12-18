"""Budgets enforced before provider calls, and regression tests for review findings."""
import json
import uuid

import httpx


def test_input_token_budget_stops_before_any_llm_call(stack):
    c, info = stack.namespace(config="tinyctx")
    a = info["tokens"]["alice"]
    r = c.send(c.new_dialog(a), "Сколько дней хранится корзина на Team?", token=a)
    assert r["status"] == "limit_exceeded" and r["done"]["stop_reason"] == "input_token_budget"
    assert c.admin_request(r["request_id"])["llm_calls"] == []


def test_cost_budget_checked_before_the_call(stack):
    c, info = stack.namespace(config="costly")
    a = info["tokens"]["alice"]
    r = c.send(c.new_dialog(a), "Сколько дней хранится корзина на Team?", token=a)
    assert r["status"] == "limit_exceeded" and r["done"]["stop_reason"] == "cost_budget"
    assert c.admin_request(r["request_id"])["llm_calls"] == []


def test_provider_call_cap_counts_retries(stack):
    c, info = stack.namespace(config="fewcalls")
    n, a = info["namespace"], info["tokens"]["alice"]
    c.add_fault(n, "llm", "http_500", count=5)
    r = c.send(c.new_dialog(a), "Сколько дней хранится корзина на Team?", token=a)
    assert r["status"] == "limit_exceeded" and r["done"]["stop_reason"] == "provider_call_budget"
    assert len(c.admin_request(r["request_id"])["llm_calls"]) == 2


def test_stale_running_request_does_not_lock_dialog(stack, ns):
    c, info = ns
    n, a = info["namespace"], info["tokens"]["alice"]
    d = c.new_dialog(a)
    rid = str(uuid.uuid4())
    stack.sql("INSERT INTO requests(request_id,dialog_id,namespace,user_id,tenant_id,input_sha256,user_text,status,"
              "config_name,config_version,prompt_version,tool_schema_version,index_version,model)"
              " VALUES (%s,%s,%s,'alice','aurora','x','x','running','baseline','b','p','t','i','m') RETURNING 1",
              (rid, d, n))
    r = c.send(d, "Сколько дней хранится корзина на Team?", token=a)
    assert r["status"] == "completed"
    assert stack.sql("SELECT status, stop_reason FROM requests WHERE request_id=%s", (rid,)) == \
        [("failed", "stale_running_repaired")]


def test_deleted_memory_is_scrubbed_from_dialog_history(stack, ns):
    c, info = ns
    a = info["tokens"]["alice"]
    c.remember("private_note", "PRIVATE-HIST-555", token=a)
    d = c.new_dialog(a)
    first = c.send(d, "Повтори мою сохранённую заметку.", token=a)
    assert "PRIVATE-HIST-555" in first["answer"]  # quoted while it existed
    c.delete_memory("private_note", token=a)
    second = c.send(d, "А что ещё ты помнишь обо мне?", token=a)
    detail = c.admin_request(second["request_id"])
    inputs = [s["attributes"].get("input.value", "") for s in detail["spans"] if s["name"] == "llm.call"]
    assert inputs and all("PRIVATE-HIST-555" not in x for x in inputs)
    hist = next(s for s in detail["spans"] if s["name"] == "history.load")
    assert hist["attributes"]["nimbus.history.scrubbed_retired_memory"] >= 1


def test_replay_returns_proposal_and_dialog_lists_it(stack, ns):
    c, info = ns
    a = info["tokens"]["alice"]
    d = c.new_dialog(a)
    text = "Подготовь обращение: загрузка очень медленная, нужна помощь."
    r1 = c.send(d, text, token=a, idempotency_key="prop-msg-1")
    r2 = c.send(d, text, token=a, idempotency_key="prop-msg-1")
    assert r2["done"]["replayed"] and r2["proposals"][0]["proposal_id"] == r1["proposals"][0]["proposal_id"]
    listed = c.http.get(f"/v1/dialogs/{d}/proposals", headers={"Authorization": f"Bearer {a}"}).json()["proposals"]
    assert listed[0]["proposal_id"] == r1["proposals"][0]["proposal_id"] and listed[0]["status"] == "pending"
    ok = c.confirm(listed[0]["proposal_id"], listed[0]["content_sha256"], "after-replay", token=a)
    assert ok.status_code == 200


def test_pending_memory_is_reindexed(stack, ns):
    c, info = ns
    n, a = info["namespace"], info["tokens"]["alice"]
    mid = c.remember("client_os", "Linux", token=a).json()["memory_id"]
    # simulate a fact written during a vector-store outage
    stack.vsql_exec("DELETE FROM memory_vectors WHERE memory_id=%s", (mid,))
    stack.sql("UPDATE memories SET index_status='pending' WHERE memory_id=%s RETURNING 1", (mid,))
    httpx.post(stack.app.url + "/admin/reindex", params={"what": "pending"},
               headers={"X-Admin-Token": "test-admin-token"}).raise_for_status()
    assert stack.vsql("SELECT count(*) FROM memory_vectors WHERE memory_id=%s", (mid,))[0][0] == 1
    assert stack.sql("SELECT index_status FROM memories WHERE memory_id=%s", (mid,)) == [("indexed",)]


def test_user_id_not_in_model_context_or_trace_user_attribute(stack, ns):
    c, info = ns
    a = info["tokens"]["alice"]
    r = c.send(c.new_dialog(a), "Сколько дней хранится корзина на Team?", token=a)
    detail = c.admin_request(r["request_id"])
    root = next(s for s in detail["spans"] if s["name"] == "agent.request")
    assert root["attributes"]["user.id"].startswith("u_") and "alice" not in root["attributes"]["user.id"]
    llm_in = next(s for s in detail["spans"] if s["name"] == "llm.call")["attributes"]["input.value"]
    assert "user_id=alice" not in llm_in
