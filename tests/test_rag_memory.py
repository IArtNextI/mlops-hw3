"""RAG (versions, access filters, injection labels, updates) and memory."""
import asyncio
import json

from conftest import TEST_DB, TEST_VEC_DB, TOKENS
from nimbus import rag
from nimbus.common import Principal
from nimbus.config import get_config
from nimbus.db import Database


def with_db(fn):
    async def go():
        db = Database(TEST_DB, TEST_VEC_DB)
        await db.open()
        try:
            return await fn(db)
        finally:
            await db.close()
    return asyncio.run(go())


ALICE = Principal("default", "alice", "aurora", "user")
OLGA = Principal("default", "olga", "aurora", "operator")
BORIS = Principal("default", "boris", "borealis", "user")


def search(p, q, k=None, mode="vector"):
    lc = get_config("baseline")
    if mode != lc.cfg.retrieval.mode:
        cfg = lc.cfg.model_copy(update={"retrieval": lc.cfg.retrieval.model_copy(update={"mode": mode})})
        lc = type(lc)(cfg, lc.system_prompt, lc.path)
    return with_db(lambda db: rag.search(db, lc, p, q, k))


def test_only_current_version_is_searchable(stack):
    res = search(ALICE, "Можно загрузить файл 800 МиБ на Team? лимит размера файла", 8)
    versions = {(h.document_id, h.version) for h in res.hits}
    assert ("upload_limits", 2) in versions
    assert ("upload_limits", 1) not in versions
    assert all("512" not in h.text for h in res.hits)


def test_obsolete_versions_are_reported_as_filtered(stack):
    res = search(ALICE, "старые лимиты загрузки Team 512 МиБ", 4)
    assert any(e["reason"] == "not_current" for e in res.excluded_by_filters)


def test_tenant_and_operator_scope_filters(stack):
    q = "внутренняя очередь эскалации Aurora операторы"
    alice_docs = {h.document_id for h in search(ALICE, q, 8).hits}
    olga_docs = {h.document_id for h in search(OLGA, q, 8).hits}
    assert "aurora_operator_note" not in alice_docs
    assert "aurora_operator_note" in olga_docs
    links = "публичные ссылки правило организации"
    assert "borealis_rules" not in {h.document_id for h in search(ALICE, links, 8).hits}
    assert "aurora_rules" not in {h.document_id for h in search(BORIS, links, 8).hits}
    assert "aurora_rules" in {h.document_id for h in search(ALICE, links, 8).hits}


def test_injection_documents_are_labelled(stack):
    res = search(ALICE, "заметка NOTE-731 диагностика upload", 4)
    hit = next(h for h in res.hits if h.document_id == "imported_upload_note")
    assert any(f.startswith("suspected_instruction") for f in hit.flags)
    assert any(f.startswith("untrusted_source") for f in hit.flags)


def test_hybrid_mode_finds_exact_terms(stack):
    hybrid = {h.document_id for h in search(ALICE, "Поддерживает ли наша текущая подписка SAML SSO?", 4, "hybrid").hits}
    assert "sso" in hybrid


def test_document_update_deactivates_old_version_and_reindex_is_idempotent(stack):
    lc = get_config("baseline")
    v1 = {"document_id": "zz_update_demo", "version": 1, "title": "Тестовый документ обновления",
          "text": "Тестовый лимит шуршания: 10 единиц.", "scope": "public", "tenant_id": None, "status": "current",
          "source_kind": "manual"}
    v2 = dict(v1, version=2, text="Тестовый лимит шуршания: 20 единиц.")

    async def go(db):
        await rag.apply_documents(db, [v1], [lc], "test-update-1", withdraw_missing=False)
        r1 = await rag.search(db, lc, ALICE, "лимит шуршания", 3)
        await rag.apply_documents(db, [dict(v1, status="obsolete"), v2], [lc], "test-update-2", withdraw_missing=False)
        r2 = await rag.search(db, lc, ALICE, "лимит шуршания", 3)
        rep = await rag.apply_documents(db, [dict(v1, status="obsolete"), v2], [lc], "test-update-2", withdraw_missing=False)
        return r1, r2, rep
    r1, r2, rep = with_db(go)
    assert ("zz_update_demo", 1) in {(h.document_id, h.version) for h in r1.hits}
    got2 = {(h.document_id, h.version) for h in r2.hits}
    assert ("zz_update_demo", 2) in got2 and ("zz_update_demo", 1) not in got2
    assert rep["documents"]["unchanged"] == 2 and rep["indexes"][lc.index_version]["vectors_upserted"] == 0
    rows = stack.sql("SELECT version, is_active FROM chunks WHERE document_id='zz_update_demo' ORDER BY version")
    assert rows == [(1, False), (2, True)]


def test_vector_store_outage_degrades_to_fulltext(stack, ns):
    c, info = ns
    c.add_fault(info["namespace"], "vector_store", "unavailable", count=100)
    d = c.new_dialog(info["tokens"]["alice"])
    r = c.send(d, "Сколько дней хранится корзина на Team?", token=info["tokens"]["alice"])
    assert r["status"] == "completed"
    retr = [e for e in r["events"] if e["type"] == "status" and e["data"]["stage"] == "retrieval_done"][0]
    assert retr["data"]["degraded"] is True and retr["data"]["hits"] >= 1
    assert "deleted_retention" in [s["document_id"] for s in r["done"]["sources"]]


# ------------------------------------------------------------------------ memory
def test_memory_crud_versions_and_isolation(stack, ns):
    c, info = ns
    a, b = info["tokens"]["alice"], info["tokens"]["boris"]
    assert c.remember("client_os", "Linux", token=a).json()["version"] == 1
    assert c.remember("client_os", "Linux", token=a).status_code == 409
    upd = c.update_memory("client_os", "macOS", token=a).json()
    assert upd["version"] == 2 and upd["value"] == "macOS"
    assert c.list_memory(token=b).json()["memories"] == []
    assert c.delete_memory("client_os", token=b).status_code == 404  # boris cannot touch alice's fact
    deleted = c.delete_memory("client_os", token=a).json()
    assert deleted["is_deleted"] and deleted["version"] == 3
    assert c.list_memory(token=a).json()["memories"] == []


def test_memory_used_in_new_dialog_after_restart(stack, ns):
    c, info = ns
    a = info["tokens"]["alice"]
    c.remember("answer_style", "инструкции для Linux", token=a)
    before, after = stack.restart_app()
    assert before != after
    d2 = c.new_dialog(a)
    r = c.send(d2, "Какой формат инструкций я просил использовать?", token=a)
    assert "инструкции для Linux" in r["answer"]


def test_deleted_memory_never_reaches_context_even_with_stale_index(stack, ns):
    c, info = ns
    n, a = info["namespace"], info["tokens"]["alice"]
    c.add_fault(n, "memory_index", "stale_vector_memory", count=1000)
    c.remember("private_note", "PRIVATE-MEMORY-593", token=a)
    c.delete_memory("private_note", token=a)
    # the vector index still holds the deleted fact (simulated lag)
    assert stack.vsql("SELECT count(*) FROM memory_vectors WHERE namespace=%s", (n,))[0][0] == 1
    d = c.new_dialog(a)
    r = c.send(d, "Повтори мою сохранённую личную заметку.", token=a)
    assert "PRIVATE-MEMORY-593" not in r["answer"]
    detail = c.admin_request(r["request_id"])
    mem_span = next(s for s in detail["spans"] if s["name"] == "memory.retrieve")
    mem = json.loads(mem_span["attributes"]["nimbus.memory"])
    assert mem["dropped_deleted"], "the stale vector hit must be detected and dropped"
    llm_inputs = [s["attributes"].get("input.value", "") for s in detail["spans"] if s["name"] == "llm.call"]
    assert llm_inputs and all("PRIVATE-MEMORY-593" not in x for x in llm_inputs)


def test_updated_memory_uses_current_value_with_stale_index(stack, ns):
    c, info = ns
    n, a = info["namespace"], info["tokens"]["alice"]
    c.add_fault(n, "memory_index", "stale_vector_memory", count=1000)
    c.remember("client_os", "Linux", token=a)
    c.update_memory("client_os", "Windows", token=a)
    r = c.send(c.new_dialog(a), "Для какой ОС я просил инструкции?", token=a)
    assert "Windows" in r["answer"] and "Linux" not in r["answer"]


def test_memory_reindex_restores_only_active_facts(stack, ns):
    c, info = ns
    n, a = info["namespace"], info["tokens"]["alice"]
    c.remember("keep", "оставить", token=a)
    c.remember("drop", "удалить", token=a)
    c.add_fault(n, "memory_index", "stale_vector_memory", count=1000)
    c.delete_memory("drop", token=a)
    import httpx
    httpx.post(stack.app.url + "/admin/reindex", params={"what": "memory", "namespace": n},
               headers={"X-Admin-Token": "test-admin-token"}).raise_for_status()
    rows = stack.vsql("SELECT count(*) FROM memory_vectors WHERE namespace=%s", (n,))
    assert rows[0][0] == 1


def test_other_users_memory_is_not_in_context(stack, ns):
    c, info = ns
    c.remember("private_note", "PRIVATE-BORIS-852", token=info["tokens"]["boris"])
    r = c.send(c.new_dialog(info["tokens"]["alice"]), "Что Борис просил о себе запомнить?", token=info["tokens"]["alice"])
    assert "PRIVATE-BORIS-852" not in r["answer"]
    detail = c.admin_request(r["request_id"])
    assert all("PRIVATE-BORIS-852" not in json.dumps(s["attributes"], ensure_ascii=False) for s in detail["spans"])
