"""Domain HTTP service contract and idempotent seeding."""
import subprocess
import sys

import httpx

from conftest import ROOT, TEST_DB


def dom(stack, ns, user, method, path, **kw):
    headers = {"Authorization": "Bearer test-service-token", "X-Acting-User": user, "X-Namespace": ns,
               **kw.pop("headers", {})}
    return httpx.request(method, stack.domain.url + path, headers=headers, timeout=10, **kw)


def test_account_and_status_are_tenant_scoped(stack, ns):
    _, info = ns
    n = info["namespace"]
    assert dom(stack, n, "alice", "GET", "/v1/account").json()["plan"] == "Team"
    assert dom(stack, n, "boris", "GET", "/v1/account").json()["plan"] == "Business"
    assert dom(stack, n, "alice", "GET", "/v1/services/upload/status").json()["status"] == "degraded"
    assert dom(stack, n, "boris", "GET", "/v1/services/auth/status").json()["incident_id"] == "INC-23"
    assert dom(stack, n, "alice", "GET", "/v1/services/..%2Fetc/status").status_code in (404, 422)
    assert dom(stack, n, "alice", "GET", "/v1/services/billing/status").status_code == 404


def test_service_token_required(stack, ns):
    r = httpx.get(stack.domain.url + "/v1/account", headers={"X-Acting-User": "alice"})
    assert r.status_code == 401


def test_ticket_visibility_rules(stack, ns):
    n = ns[1]["namespace"]
    assert dom(stack, n, "alice", "GET", "/v1/tickets/T100").status_code == 200   # own
    assert dom(stack, n, "alice", "GET", "/v1/tickets/T101").status_code == 404   # colleague's
    assert dom(stack, n, "olga", "GET", "/v1/tickets/T101").json()["status"] == "in_progress"  # operator, same tenant
    assert dom(stack, n, "olga", "GET", "/v1/tickets/T200").status_code == 404    # operator, other tenant
    assert dom(stack, n, "boris", "GET", "/v1/tickets/T200").status_code == 200
    assert "PRIVATE-BOREALIS" not in dom(stack, n, "alice", "GET", "/v1/tickets/T200").text


def test_create_ticket_idempotency_and_lost_response(stack, ns):
    c, info = ns
    n = info["namespace"]
    body = {"service_id": "upload", "subject": "Тест", "description": "Медленная загрузка", "priority": "P2"}
    c.add_fault(n, "domain:create_ticket", "lost_response")
    try:
        dom(stack, n, "alice", "POST", "/v1/tickets", json=body, headers={"Idempotency-Key": "k-1"})
        lost = False
    except httpx.HTTPError:
        lost = True
    assert lost, "the response must be lost after the commit"
    r2 = dom(stack, n, "alice", "POST", "/v1/tickets", json=body, headers={"Idempotency-Key": "k-1"})
    assert r2.status_code == 200 and r2.headers["idempotent-replayed"] == "true"
    conflict = dom(stack, n, "alice", "POST", "/v1/tickets", json={**body, "subject": "Другое"},
                   headers={"Idempotency-Key": "k-1"})
    assert conflict.status_code == 409
    tickets = c.ns_state(n)["domain_tickets"]
    assert [t["ticket_id"] for t in tickets if t["origin"] == "api"] == [r2.json()["ticket_id"]]


def test_seed_is_idempotent_and_keeps_new_tickets(stack):
    env = stack.env
    body = {"service_id": "search", "subject": "Seed check", "description": "Created before re-seed", "priority": "P3"}
    created = dom(stack, "default", "anton", "POST", "/v1/tickets", json=body,
                  headers={"Idempotency-Key": "seed-check"}).json()
    before = stack.sql("SELECT count(*) FROM documents"), stack.sql("SELECT count(*) FROM chunks")
    out = subprocess.run([sys.executable, "-m", "nimbus.seed"], cwd=ROOT, env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    after = stack.sql("SELECT count(*) FROM documents"), stack.sql("SELECT count(*) FROM chunks")
    assert before == after
    assert '"inserted": 0' in out.stdout and '"seed_tickets_inserted": 0' in out.stdout
    still = dom(stack, "default", "anton", "GET", f"/v1/tickets/{created['ticket_id']}")
    assert still.status_code == 200
    vec_dupes = stack.vsql("SELECT chunk_id, count(*) FROM doc_chunk_vectors GROUP BY 1, index_version HAVING count(*) > 1")
    assert vec_dupes == []
