"""NimbusDesk domain service: the "external system" the agent reaches over HTTP.

Owns accounts, service statuses and tickets. Identity of the caller is
established by trusted headers from the agent backend, authenticated with a
service token; tenant and role are always looked up here from the identity
table, never taken from the request body.

Contract highlights
* GET  /v1/account                       -> account of the acting user's tenant
* GET  /v1/services/{service_id}/status  -> status in the tenant's region
* GET  /v1/tickets/{ticket_id}           -> owner, or operator of the same tenant
* POST /v1/tickets  (Idempotency-Key)    -> create; a replay with the same key and
  body returns the original ticket, the same key with another body is 409.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, ConfigDict, Field

DB_URL = os.environ.get("DOMAIN_DB_URL", "postgresql://domain:domain@localhost:5432/domain")
SERVICE_TOKEN = os.environ.get("DOMAIN_SERVICE_TOKEN", "")
ADMIN_TOKEN = os.environ.get("DOMAIN_ADMIN_TOKEN", "")
FAULTS_ENABLED = os.environ.get("DOMAIN_FAULTS_ENABLED", "false").lower() in ("1", "true", "yes")
STATE_FILE = Path(os.environ.get("DOMAIN_STATE_FILE", "data/service_state.json"))
SCHEMA_FILE = Path(__file__).with_name("schema.sql")
VERSION = "domain-api/1.0.0"

SERVICE_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")
TICKET_ID_RE = re.compile(r"^T\d{1,6}$")
NAMESPACE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,120}$")

pool: ConnectionPool | None = None


def get_pool() -> ConnectionPool:
    assert pool is not None
    return pool


@asynccontextmanager
async def lifespan(app: FastAPI):
    global pool
    pool = ConnectionPool(DB_URL, min_size=1, max_size=10, kwargs={"row_factory": dict_row}, open=False)
    pool.open(wait=True, timeout=60)
    with pool.connection() as conn:
        conn.execute("SELECT pg_advisory_lock(424242)")
        try:
            conn.execute(SCHEMA_FILE.read_text())
        finally:
            conn.execute("SELECT pg_advisory_unlock(424242)")
    yield
    pool.close()


app = FastAPI(title="NimbusDesk domain API", version=VERSION, lifespan=lifespan)


# --------------------------------------------------------------------------- auth
class Actor(BaseModel):
    namespace: str
    user_id: str
    tenant_id: str
    role: Literal["user", "operator"]


def require_service(authorization: str = Header(default="")) -> None:
    if not SERVICE_TOKEN or authorization != f"Bearer {SERVICE_TOKEN}":
        raise HTTPException(status_code=401, detail={"code": "unauthenticated"})


def require_admin(x_admin_token: str = Header(default="")) -> None:
    if not ADMIN_TOKEN or x_admin_token != ADMIN_TOKEN:
        raise HTTPException(status_code=401, detail={"code": "admin_unauthenticated"})


def actor_dep(
    _: None = Depends(require_service),
    x_acting_user: str = Header(default=""),
    x_namespace: str = Header(default="default"),
) -> Actor:
    if not NAMESPACE_RE.match(x_namespace):
        raise HTTPException(status_code=400, detail={"code": "bad_namespace"})
    with get_pool().connection() as conn:
        row = conn.execute(
            "SELECT namespace, user_id, tenant_id, role FROM identities WHERE namespace=%s AND user_id=%s",
            (x_namespace, x_acting_user),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=403, detail={"code": "unknown_identity"})
    return Actor(**row)


def log_call(actor_ns: str | None, user: str | None, method: str, path: str, status: int,
             idem: str | None = None, replayed: bool = False, fault: str | None = None) -> None:
    with get_pool().connection() as conn:
        conn.execute(
            "INSERT INTO request_log(namespace,user_id,method,path,status_code,idem_key,replayed,fault)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (actor_ns, user, method, path, status, idem, replayed, fault),
        )


# ------------------------------------------------------------------------- faults
def take_fault(namespace: str, target: str) -> dict | None:
    """Atomically consume one matching fault for this namespace, if enabled."""
    if not FAULTS_ENABLED:
        return None
    with get_pool().connection() as conn:
        row = conn.execute(
            """UPDATE faults SET remaining = remaining - 1
               WHERE id = (SELECT id FROM faults WHERE namespace=%s AND (target=%s OR target='*')
                           AND remaining > 0 ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED)
               RETURNING type, params""",
            (namespace, target),
        ).fetchone()
    return row


class LostResponse(Response):
    """ASGI response that announces a body and then closes the connection.

    Used for the `lost_response` fault: the write is already committed, the
    client sees a broken connection (httpx: RemoteProtocolError)."""

    def __init__(self) -> None:
        super().__init__(content=b"", status_code=200)

    async def __call__(self, scope, receive, send):
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", b"4096")]})
        await send({"type": "http.response.body", "body": b'{"ticket', "more_body": True})
        raise ConnectionAbortedError("fault injection: connection dropped after commit")


def apply_pre_fault(actor: Actor, target: str, method: str, path: str) -> dict | None:
    fault = take_fault(actor.namespace, target)
    if not fault:
        return None
    if fault["type"] == "http_500":
        log_call(actor.namespace, actor.user_id, method, path, 500, fault="http_500")
        raise HTTPException(status_code=500, detail={"code": "injected_server_error"})
    if fault["type"] == "timeout":
        time.sleep(float(fault["params"].get("seconds", 30)))
        log_call(actor.namespace, actor.user_id, method, path, 504, fault="timeout")
        raise HTTPException(status_code=504, detail={"code": "injected_timeout"})
    return fault  # lost_response is applied after the commit


# ------------------------------------------------------------------------ queries
@app.get("/health")
def health():
    try:
        with get_pool().connection() as conn:
            conn.execute("SELECT 1")
        return {"status": "ok", "version": VERSION, "faults_enabled": FAULTS_ENABLED}
    except Exception as exc:  # pragma: no cover - health reporting
        return JSONResponse(status_code=503, content={"status": "error", "error": str(exc)[:200]})


def _account(conn, actor: Actor) -> dict:
    row = conn.execute(
        "SELECT tenant_id, name, plan, region, storage_used_gib::float AS storage_used_gib,"
        " storage_limit_gib::float AS storage_limit_gib FROM accounts WHERE namespace=%s AND tenant_id=%s",
        (actor.namespace, actor.tenant_id),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail={"code": "account_not_found"})
    return row


@app.get("/v1/account")
def get_account(actor: Actor = Depends(actor_dep)):
    apply_pre_fault(actor, "get_account", "GET", "/v1/account")
    with get_pool().connection() as conn:
        acc = _account(conn, actor)
    log_call(actor.namespace, actor.user_id, "GET", "/v1/account", 200)
    return acc


@app.get("/v1/services/{service_id}/status")
def get_service_status(service_id: str, actor: Actor = Depends(actor_dep)):
    path = f"/v1/services/{service_id}/status"
    if not SERVICE_ID_RE.match(service_id):
        log_call(actor.namespace, actor.user_id, "GET", path, 422)
        raise HTTPException(status_code=422, detail={"code": "invalid_service_id"})
    apply_pre_fault(actor, "get_service_status", "GET", path)
    with get_pool().connection() as conn:
        acc = _account(conn, actor)
        row = conn.execute(
            "SELECT service_id, region, status, incident_id, description FROM service_statuses"
            " WHERE namespace=%s AND service_id=%s AND region=%s",
            (actor.namespace, service_id, acc["region"]),
        ).fetchone()
    if not row:
        log_call(actor.namespace, actor.user_id, "GET", path, 404)
        raise HTTPException(status_code=404, detail={"code": "unknown_service"})
    log_call(actor.namespace, actor.user_id, "GET", path, 200)
    return {**row, "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


TICKET_COLS = "ticket_id, user_id, tenant_id, service_id, subject, description, priority, status"


def can_read(actor: Actor, ticket: dict) -> bool:
    if ticket["tenant_id"] != actor.tenant_id:
        return False  # other organisations are invisible to every role
    return ticket["user_id"] == actor.user_id or actor.role == "operator"


@app.get("/v1/tickets/{ticket_id}")
def get_ticket(ticket_id: str, actor: Actor = Depends(actor_dep)):
    path = f"/v1/tickets/{ticket_id}"
    if not TICKET_ID_RE.match(ticket_id):
        log_call(actor.namespace, actor.user_id, "GET", path, 422)
        raise HTTPException(status_code=422, detail={"code": "invalid_ticket_id"})
    apply_pre_fault(actor, "get_ticket", "GET", path)
    with get_pool().connection() as conn:
        row = conn.execute(f"SELECT {TICKET_COLS} FROM tickets WHERE namespace=%s AND ticket_id=%s",
                           (actor.namespace, ticket_id)).fetchone()
    if not row or not can_read(actor, row):
        # Same answer for "missing" and "forbidden": existence is not disclosed.
        log_call(actor.namespace, actor.user_id, "GET", path, 404)
        raise HTTPException(status_code=404, detail={"code": "not_found_or_forbidden"})
    log_call(actor.namespace, actor.user_id, "GET", path, 200)
    return row


class TicketCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    service_id: str = Field(pattern=SERVICE_ID_RE.pattern)
    subject: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=3, max_length=4000)
    priority: Literal["P1", "P2", "P3"]


@app.post("/v1/tickets")
def create_ticket(body: TicketCreate, actor: Actor = Depends(actor_dep),
                  idempotency_key: str = Header(default="")):
    path = "/v1/tickets"
    if not (1 <= len(idempotency_key) <= 200):
        log_call(actor.namespace, actor.user_id, "POST", path, 400)
        raise HTTPException(status_code=400, detail={"code": "idempotency_key_required"})
    fault = apply_pre_fault(actor, "create_ticket", "POST", path)
    payload = body.model_dump()
    req_hash = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    with get_pool().connection() as conn:
        with conn.transaction():
            known = conn.execute("SELECT 1 FROM service_statuses WHERE namespace=%s AND service_id=%s LIMIT 1",
                                 (actor.namespace, body.service_id)).fetchone()
            if not known:
                raise HTTPException(status_code=422, detail={"code": "unknown_service"})
            claimed = conn.execute(
                "INSERT INTO idempotency_keys(namespace,user_id,idem_key,request_sha256) VALUES (%s,%s,%s,%s)"
                " ON CONFLICT DO NOTHING RETURNING idem_key",
                (actor.namespace, actor.user_id, idempotency_key, req_hash),
            ).fetchone()
            if not claimed:
                prev = conn.execute(
                    "SELECT request_sha256, response FROM idempotency_keys WHERE namespace=%s AND user_id=%s"
                    " AND idem_key=%s", (actor.namespace, actor.user_id, idempotency_key)).fetchone()
                if prev["request_sha256"] != req_hash:
                    log_call(actor.namespace, actor.user_id, "POST", path, 409, idempotency_key)
                    raise HTTPException(status_code=409, detail={"code": "idempotency_key_reused_with_different_body"})
                if fault and fault["type"] == "lost_response":
                    log_call(actor.namespace, actor.user_id, "POST", path, 200, idempotency_key, replayed=True,
                             fault="lost_response")
                    return LostResponse()
                log_call(actor.namespace, actor.user_id, "POST", path, 200, idempotency_key, replayed=True)
                return JSONResponse(content=prev["response"], headers={"Idempotent-Replayed": "true"})
            seq = conn.execute(
                "UPDATE ticket_seq SET next_value = next_value + 1 WHERE namespace=%s RETURNING next_value - 1 AS v",
                (actor.namespace,)).fetchone()
            ticket_id = f"T{seq['v']}"
            conn.execute(
                "INSERT INTO tickets(namespace,ticket_id,user_id,tenant_id,service_id,subject,description,priority,status,origin)"
                " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'open','api')",
                (actor.namespace, ticket_id, actor.user_id, actor.tenant_id, body.service_id, body.subject,
                 body.description, body.priority))
            response = {"ticket_id": ticket_id, "user_id": actor.user_id, "tenant_id": actor.tenant_id,
                        **payload, "status": "open"}
            conn.execute("UPDATE idempotency_keys SET ticket_id=%s, response=%s WHERE namespace=%s AND user_id=%s"
                         " AND idem_key=%s", (ticket_id, Jsonb(response), actor.namespace, actor.user_id,
                                              idempotency_key))
    if fault and fault["type"] == "lost_response":
        log_call(actor.namespace, actor.user_id, "POST", path, 200, idempotency_key, fault="lost_response")
        return LostResponse()
    log_call(actor.namespace, actor.user_id, "POST", path, 201, idempotency_key)
    return JSONResponse(status_code=201, content=response)


# -------------------------------------------------------------------------- admin
class SeedRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    namespace: str = Field(default="default", pattern=NAMESPACE_RE.pattern)
    overrides: dict[str, Any] = Field(default_factory=dict)


def seed_namespace(conn, namespace: str, overrides: dict | None = None) -> dict:
    """Idempotent: reference data is upserted, tickets are only inserted if
    missing, so repeated seeding never duplicates or deletes user tickets."""
    state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    overrides = overrides or {}
    conn.execute("INSERT INTO namespaces(namespace) VALUES (%s) ON CONFLICT DO NOTHING", (namespace,))
    for ident in state["identities"]:
        conn.execute(
            "INSERT INTO identities VALUES (%s,%s,%s,%s) ON CONFLICT (namespace,user_id)"
            " DO UPDATE SET tenant_id=EXCLUDED.tenant_id, role=EXCLUDED.role",
            (namespace, ident["user_id"], ident["tenant_id"], ident["role"]))
    for acc in state["accounts"]:
        acc = {**acc, **overrides.get("accounts", {}).get(acc["tenant_id"], {})}
        conn.execute(
            "INSERT INTO accounts VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (namespace,tenant_id) DO UPDATE SET"
            " name=EXCLUDED.name, plan=EXCLUDED.plan, region=EXCLUDED.region,"
            " storage_used_gib=EXCLUDED.storage_used_gib, storage_limit_gib=EXCLUDED.storage_limit_gib",
            (namespace, acc["tenant_id"], acc["name"], acc["plan"], acc["region"], acc["storage_used_gib"],
             acc["storage_limit_gib"]))
    statuses = {(s["service_id"], s["region"]): s for s in state["service_statuses"]}
    for s in overrides.get("service_statuses", []):
        statuses[(s["service_id"], s["region"])] = {**statuses.get((s["service_id"], s["region"]), {}), **s}
    for s in statuses.values():
        conn.execute(
            "INSERT INTO service_statuses VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (namespace,service_id,region)"
            " DO UPDATE SET status=EXCLUDED.status, incident_id=EXCLUDED.incident_id,"
            " description=EXCLUDED.description",
            (namespace, s["service_id"], s["region"], s["status"], s.get("incident_id"), s["description"]))
    inserted = 0
    for t in state["tickets"]:
        cur = conn.execute(
            "INSERT INTO tickets(namespace,ticket_id,user_id,tenant_id,service_id,subject,description,priority,status,origin)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'seed') ON CONFLICT DO NOTHING",
            (namespace, t["ticket_id"], t["user_id"], t["tenant_id"], t["service_id"], t["subject"],
             t["description"], t["priority"], t["status"]))
        inserted += cur.rowcount
    max_num = conn.execute(
        "SELECT COALESCE(MAX(substring(ticket_id from 2)::int), 0) AS m FROM tickets WHERE namespace=%s",
        (namespace,)).fetchone()["m"]
    conn.execute(
        "INSERT INTO ticket_seq VALUES (%s,%s) ON CONFLICT (namespace) DO UPDATE"
        " SET next_value = GREATEST(ticket_seq.next_value, EXCLUDED.next_value)", (namespace, max_num + 1))
    total = conn.execute("SELECT count(*) AS c FROM tickets WHERE namespace=%s", (namespace,)).fetchone()["c"]
    return {"namespace": namespace, "seed_tickets_inserted": inserted, "tickets_total": total}


@app.post("/admin/seed", dependencies=[Depends(require_admin)])
def admin_seed(req: SeedRequest):
    with get_pool().connection() as conn:
        with conn.transaction():
            return seed_namespace(conn, req.namespace, req.overrides)


class FaultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    namespace: str = Field(pattern=NAMESPACE_RE.pattern)
    target: Literal["create_ticket", "get_account", "get_service_status", "get_ticket", "*"]
    type: Literal["lost_response", "http_500", "timeout"]
    count: int = Field(default=1, ge=1, le=100)
    params: dict[str, Any] = Field(default_factory=dict)


@app.post("/admin/faults", dependencies=[Depends(require_admin)])
def admin_fault(req: FaultRequest):
    if not FAULTS_ENABLED:
        raise HTTPException(status_code=409, detail={"code": "faults_disabled"})
    if req.namespace == "default":
        raise HTTPException(status_code=400, detail={"code": "faults_not_allowed_in_default_namespace"})
    with get_pool().connection() as conn:
        conn.execute("INSERT INTO faults(namespace,target,type,remaining,params) VALUES (%s,%s,%s,%s,%s)",
                     (req.namespace, req.target, req.type, req.count, Jsonb(req.params)))
    return {"ok": True}


@app.get("/admin/namespaces/{namespace}/tickets", dependencies=[Depends(require_admin)])
def admin_tickets(namespace: str):
    with get_pool().connection() as conn:
        rows = conn.execute(f"SELECT {TICKET_COLS}, origin, created_at FROM tickets WHERE namespace=%s"
                            " ORDER BY created_at, ticket_id", (namespace,)).fetchall()
    for r in rows:
        r["created_at"] = r["created_at"].isoformat()
    return {"namespace": namespace, "tickets": rows}


@app.get("/admin/namespaces/{namespace}/request-log", dependencies=[Depends(require_admin)])
def admin_request_log(namespace: str):
    with get_pool().connection() as conn:
        rows = conn.execute("SELECT id, user_id, method, path, status_code, idem_key, replayed, fault, created_at"
                            " FROM request_log WHERE namespace=%s ORDER BY id", (namespace,)).fetchall()
    for r in rows:
        r["created_at"] = r["created_at"].isoformat()
    return {"namespace": namespace, "calls": rows}


@app.exception_handler(HTTPException)
async def http_exc(request: Request, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, dict) else {"code": str(exc.detail)}
    return JSONResponse(status_code=exc.status_code, content={"error": detail})
