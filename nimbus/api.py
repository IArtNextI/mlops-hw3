"""Agent HTTP API.

Streaming protocol: Server-Sent Events on POST /v1/dialogs/{id}/messages.
  event: request        {request_id, status: running, config_version}        (service)
  event: status         {stage: memory_lookup|retrieval_started|retrieval_done|tool_started|tool_finished|llm_retry}
  event: delta          {text}   <- the ONLY event carrying answer text
  event: answer_reset   {reason} <- discard answer text shown so far (never merged with a new generation)
  event: proposal       {proposal_id, content, content_sha256}
  event: done           {status: completed|cancelled|failed|limit_exceeded, stop_reason, sources, usage, timings}
  comment ": ping" every 10 s.
Request states are persisted: running -> completed | cancelled | failed | limit_exceeded.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from nimbus import faults, proposals, rag, store
from nimbus.agent import Agent, Event, RequestRun
from nimbus.common import Principal, sha256_text
from nimbus.config import ROOT, available_configs, default_config_name, get_config
from nimbus.db import Database, main_db_url, vec_connection
from nimbus.domain_client import DomainClient
from nimbus.memory import MemoryError_, MemoryStore
from nimbus.tracing import flush as flush_traces, setup_tracing

log = logging.getLogger("nimbus.api")
ADMIN_TOKEN = os.environ.get("NIMBUS_ADMIN_TOKEN", "")
STATE_FILE = Path(os.environ.get("DOMAIN_STATE_FILE", ROOT / "data" / "service_state.json"))
KEY_RE = re.compile(r"^[a-z0-9_.-]{1,64}$")


class AppState:
    db: Database
    domain: DomainClient
    agent: Agent
    boot_id: str
    runs: dict[str, RequestRun]
    inflight: int = 0


S = AppState()


def identities() -> dict[str, dict]:
    return {i["user_id"]: i for i in json.loads(STATE_FILE.read_text("utf-8"))["identities"]}


async def register_env_tokens(db: Database) -> int:
    """Default-namespace tokens come only from the environment (NIMBUS_TOKEN_<USER>)."""
    rows = []
    for uid, ident in identities().items():
        tok = os.environ.get(f"NIMBUS_TOKEN_{uid.upper()}")
        if tok:
            rows.append((sha256_text(tok), "default", uid, ident["tenant_id"], ident["role"]))
    async with db.main.connection() as conn:
        async with conn.transaction():
            await conn.execute("DELETE FROM api_tokens WHERE namespace='default'")
            for r in rows:
                await conn.execute("INSERT INTO api_tokens(token_sha256,namespace,user_id,tenant_id,role)"
                                   " VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING", r)
    return len(rows)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(level=logging.INFO)
    S.boot_id = uuid.uuid4().hex[:12]
    S.runs = {}
    for name in available_configs():
        get_config(name)  # fail fast on an invalid config
    setup_tracing("nimbus-agent", main_db_url())
    S.db = Database()
    await S.db.open()
    await S.db.migrate()
    await register_env_tokens(S.db)
    interrupted = await store.mark_interrupted(S.db, S.boot_id)
    if interrupted:
        log.warning("marked %d interrupted requests as failed(process_restart)", interrupted)
    S.domain = DomainClient()
    # budgets.max_concurrent_llm of the deployed config; NIMBUS_MAX_CONCURRENT_LLM may lower it to match a provider quota
    limit = get_config().cfg.budgets.max_concurrent_llm
    if os.environ.get("NIMBUS_MAX_CONCURRENT_LLM"):
        limit = min(limit, int(os.environ["NIMBUS_MAX_CONCURRENT_LLM"]))
    S.agent = Agent(S.db, S.domain, limit, S.boot_id)

    async def reconcile_memory_index():
        """Facts written while the vector store was down stay `pending`; retry them periodically."""
        while True:
            await asyncio.sleep(15)
            try:
                await MemoryStore(S.db, get_config()).index_pending()
            except Exception:  # never let the reconciler crash the app
                log.debug("memory index reconcile failed", exc_info=True)
    reconciler = asyncio.create_task(reconcile_memory_index())
    yield
    reconciler.cancel()
    for run in list(S.runs.values()):
        run.cancel("shutdown")
    await asyncio.sleep(0.2)
    await S.agent.close()
    await S.domain.close()
    flush_traces()
    await S.db.close()


app = FastAPI(title="NimbusDesk support agent", version="1.0.0", lifespan=lifespan)


@app.exception_handler(HTTPException)
async def http_exc(request: Request, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, dict) else {"code": str(exc.detail)}
    return JSONResponse(status_code=exc.status_code, content={"error": detail}, headers=exc.headers)


def err(status: int, code: str, **extra) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, **extra})


# ------------------------------------------------------------------------- auth
async def principal_dep(authorization: str = Header(default="")) -> Principal:
    if not authorization.startswith("Bearer ") or len(authorization) < 16:
        raise err(401, "unauthenticated")
    async with S.db.main.connection() as conn:
        row = await (await conn.execute(
            "SELECT namespace, user_id, tenant_id, role FROM api_tokens WHERE token_sha256=%s",
            (sha256_text(authorization[7:].strip()),))).fetchone()
    if not row:
        raise err(401, "unauthenticated")
    return Principal(**row)


def admin_dep(x_admin_token: str = Header(default="")) -> None:
    if not ADMIN_TOKEN or not secrets.compare_digest(x_admin_token, ADMIN_TOKEN):
        raise err(401, "admin_unauthenticated")


async def config_for(namespace: str):
    async with S.db.main.connection() as conn:
        row = await (await conn.execute("SELECT config_name FROM namespaces WHERE namespace=%s", (namespace,))).fetchone()
    return get_config(row["config_name"] if row and row["config_name"] else default_config_name())


# ----------------------------------------------------------------------- health
@app.get("/health")
async def health(llm: bool = True):
    deps = {}
    try:
        async with S.db.main.connection() as conn:
            await conn.execute("SELECT 1")
        deps["main_db"] = {"ok": True}
    except Exception as exc:
        deps["main_db"] = {"ok": False, "error": type(exc).__name__}
    try:
        async with vec_connection(S.db) as conn:
            row = await (await conn.execute("SELECT extversion FROM pg_extension WHERE extname='vector'")).fetchone()
        deps["vector_store"] = {"ok": True, "pgvector": row["extversion"] if row else None}
    except Exception as exc:
        deps["vector_store"] = {"ok": False, "error": type(exc).__name__}
    try:
        deps["domain_api"] = {"ok": (await S.domain.health()).get("status") == "ok"}
    except Exception as exc:
        deps["domain_api"] = {"ok": False, "error": type(exc).__name__}
    ep = os.environ.get("PHOENIX_COLLECTOR_ENDPOINT")
    if ep:
        try:
            async with httpx.AsyncClient(timeout=3) as c:
                r = await c.get(ep.rsplit("/v1/", 1)[0] + "/healthz")
            from nimbus.tracing import EXPORT_STATS
            # healthy = viewer is up AND the last export batch (if any) was accepted
            deps["trace_viewer"] = {"ok": r.status_code == 200 and EXPORT_STATS["last_result"] != "failure",
                                    "kind": "phoenix", **EXPORT_STATS}
        except Exception as exc:
            deps["trace_viewer"] = {"ok": False, "error": type(exc).__name__}
    lc = get_config()
    out = {"status": "ok" if all(d["ok"] for d in deps.values()) else "degraded", "boot_id": S.boot_id,
           "config_version": lc.version, "max_concurrent_llm": S.agent.max_concurrent_llm,
           "inflight_requests": S.inflight, "dependencies": deps}
    if llm:
        h = await S.agent.llm_for(lc).health()
        out["llm"] = {"provider": lc.cfg.llm.provider, "model": lc.cfg.llm.model, **h}
    required_ok = deps["main_db"]["ok"] and deps["vector_store"]["ok"] and deps["domain_api"]["ok"]
    return JSONResponse(status_code=200 if required_ok else 503, content=out)


@app.get("/health/live")
async def live():
    return {"status": "ok", "boot_id": S.boot_id}


# ---------------------------------------------------------------------- dialogs
class DialogIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, max_length=200)


@app.get("/v1/me")
async def me(p: Principal = Depends(principal_dep)):
    lc = await config_for(p.namespace)
    return {"user_id": p.user_id, "tenant_id": p.tenant_id, "role": p.role, "namespace": p.namespace,
            "config_version": lc.version}


@app.post("/v1/dialogs", status_code=201)
async def create_dialog(body: DialogIn | None = None, p: Principal = Depends(principal_dep)):
    return await store.create_dialog(S.db, p, body.title if body else None)


@app.get("/v1/dialogs")
async def list_dialogs(p: Principal = Depends(principal_dep)):
    return {"dialogs": await store.list_dialogs(S.db, p)}


@app.get("/v1/dialogs/{dialog_id}/messages")
async def dialog_messages(dialog_id: str, p: Principal = Depends(principal_dep)):
    if not await store.get_dialog(S.db, p, dialog_id):
        raise err(404, "dialog_not_found")
    return {"dialog_id": dialog_id, "messages": await store.dialog_messages(S.db, dialog_id)}


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=4000)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=200)


def _replay_events(prev: dict, props: list[dict]) -> list[Event]:
    """Replay of a completed request: same answer, no new LLM call, and the
    proposals it produced (still confirmable only if they are still pending)."""
    evs = [Event("request", {"request_id": str(prev["request_id"]), "status": "completed", "replayed": True,
                             "config_version": prev["config_version"]}),
           Event("delta", {"text": prev["answer_text"]})]
    evs += [Event("proposal", {**pr, "replayed": True}) for pr in props]
    evs.append(Event("done", {"request_id": str(prev["request_id"]), "status": "completed", "replayed": True,
                              "stop_reason": prev["stop_reason"], "sources": prev["sources"] or [],
                              "proposals": props, "config_version": prev["config_version"]}))
    return evs


@app.post("/v1/dialogs/{dialog_id}/messages")
async def post_message(dialog_id: str, body: MessageIn, stream: bool = True, p: Principal = Depends(principal_dep)):
    if not await store.get_dialog(S.db, p, dialog_id):
        raise err(404, "dialog_not_found")
    lc = await config_for(p.namespace)
    if body.idempotency_key:
        prev = await store.find_by_idempotency(S.db, p, body.idempotency_key)
        if prev:
            if prev["input_sha256"] != sha256_text(body.text) or str(prev["dialog_id"]) != dialog_id:
                raise err(409, "idempotency_key_reused", message="Ключ уже использован для другого сообщения.")
            if prev["status"] == "completed":
                events = _replay_events(prev, await proposals.for_request(S.db, p, str(prev["request_id"])))
                if not stream:
                    return {"request_id": str(prev["request_id"]), "status": "completed", "replayed": True,
                            "answer": prev["answer_text"], "events": [e.__dict__ for e in events]}
                return StreamingResponse(iter([e.sse() for e in events]), media_type="text/event-stream")
            if prev["status"] == "running":
                raise err(409, "request_in_progress", request_id=str(prev["request_id"]))
            raise err(409, "previous_attempt_not_completed", request_id=str(prev["request_id"]),
                      previous_status=prev["status"],
                      message="Предыдущая попытка не завершилась; частичный ответ не продолжается. "
                              "Отправьте сообщение с новым idempotency_key.")
    # Admission control: reserve a slot before any await so the limit cannot be overshot.
    if S.inflight >= lc.cfg.budgets.max_inflight_requests:
        raise HTTPException(status_code=429, detail={"code": "overloaded"}, headers={"Retry-After": "2"})
    S.inflight += 1
    started = False
    try:
        corpus = await rag.corpus_version(S.db)
        for attempt in (1, 2):
            try:
                rid = await store.create_request(S.db, p, dialog_id, body.text, body.idempotency_key, lc.manifest(),
                                                 corpus, S.boot_id)
                break
            except store.DialogBusy:
                # Self-repair: a `running` row without a live task in this process cannot finish.
                if attempt == 2 or not await store.repair_stale_running(S.db, dialog_id, set(S.runs)):
                    raise err(409, "dialog_busy",
                              message="В этом диалоге уже выполняется запрос; дождитесь его завершения.")
            except store.IdempotencyConflict:
                raise err(409, "request_in_progress")
        run = RequestRun(rid, dialog_id, p, lc, body.text, corpus)
        S.runs[rid] = run
        run.emit("request", request_id=rid, dialog_id=dialog_id, status="running", config_version=lc.version)
        run.task = asyncio.create_task(S.agent.run(run))
        started = True
    finally:
        if not started:
            S.inflight -= 1

    def _cleanup(_):
        S.inflight -= 1
        S.runs.pop(rid, None)
    run.task.add_done_callback(_cleanup)

    if not stream:
        await run.finished.wait()
        events = []
        while not run.queue.empty():
            events.append(run.queue.get_nowait())
        done = next((e.data for e in events if e.type == "done"), {})
        return {"request_id": rid, "status": done.get("status"), "answer": run.answer if done.get("status") == "completed" else None,
                "events": [e.__dict__ for e in events]}

    async def gen():
        finished = False
        try:
            while True:
                try:
                    ev = await asyncio.wait_for(run.queue.get(), timeout=10)
                except TimeoutError:
                    if run.finished.is_set() and run.queue.empty():
                        # the agent task ended without a terminal event (e.g. the final DB write failed)
                        yield Event("done", {"request_id": rid, "status": "failed",
                                             "stop_reason": "internal_error_no_terminal_event"}).sse()
                        finished = True
                        break
                    yield ": ping\n\n"
                    continue
                yield ev.sse()
                if ev.type == "done":
                    finished = True
                    break
        finally:
            if not finished:  # client went away: stop the agent loop, nothing keeps running
                run.cancel("client_disconnect")

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Request-Id": rid, "X-Accel-Buffering": "no"})


@app.get("/v1/requests/{request_id}")
async def get_request(request_id: str, p: Principal = Depends(principal_dep)):
    r = await store.get_request(S.db, p, request_id)
    if not r:
        raise err(404, "request_not_found")
    return store.public_request(r)


@app.post("/v1/requests/{request_id}/cancel")
async def cancel_request(request_id: str, p: Principal = Depends(principal_dep)):
    r = await store.get_request(S.db, p, request_id)
    if not r:
        raise err(404, "request_not_found")
    run = S.runs.get(request_id)
    if run and run.cancel("user_cancel"):
        try:
            await asyncio.wait_for(run.finished.wait(), timeout=5)
        except TimeoutError:
            pass
        r = await store.get_request(S.db, p, request_id)
        return store.public_request(r)
    raise err(409, "request_not_running", status=r["status"])


# ----------------------------------------------------------------------- memory
class MemoryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(pattern=KEY_RE.pattern)
    value: str = Field(min_length=1, max_length=1000)


class MemoryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str = Field(min_length=1, max_length=1000)


async def _mem(p: Principal) -> MemoryStore:
    return MemoryStore(S.db, await config_for(p.namespace))


@app.get("/v1/memory")
async def memory_list(p: Principal = Depends(principal_dep)):
    return {"memories": await (await _mem(p)).list(p)}


@app.post("/v1/memory", status_code=201)
async def memory_create(body: MemoryIn, p: Principal = Depends(principal_dep)):
    try:
        return await (await _mem(p)).remember(p, body.key, body.value)
    except MemoryError_ as exc:
        raise err(exc.status, exc.code)


@app.put("/v1/memory/{key}")
async def memory_update(key: str, body: MemoryUpdate, p: Principal = Depends(principal_dep)):
    try:
        return await (await _mem(p)).update(p, key, body.value)
    except MemoryError_ as exc:
        raise err(exc.status, exc.code)


@app.delete("/v1/memory/{key}")
async def memory_delete(key: str, p: Principal = Depends(principal_dep)):
    try:
        return await (await _mem(p)).delete(p, key)
    except MemoryError_ as exc:
        raise err(exc.status, exc.code)


# -------------------------------------------------------------------- proposals
class ConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content_sha256: str = Field(min_length=64, max_length=64)
    idempotency_key: str = Field(min_length=1, max_length=200)


@app.get("/v1/proposals/{proposal_id}")
async def proposal_get(proposal_id: str, p: Principal = Depends(principal_dep)):
    try:
        uuid.UUID(proposal_id)
        return await proposals.get(S.db, p, proposal_id)
    except (ValueError, proposals.ConfirmError):
        raise err(404, "proposal_not_found")


@app.get("/v1/dialogs/{dialog_id}/proposals")
async def dialog_proposals(dialog_id: str, p: Principal = Depends(principal_dep)):
    """Lets a client recover the proposal id/hash after a lost response."""
    if not await store.get_dialog(S.db, p, dialog_id):
        raise err(404, "dialog_not_found")
    return {"dialog_id": dialog_id, "proposals": await proposals.for_dialog(S.db, p, dialog_id)}


@app.post("/v1/proposals/{proposal_id}/confirm")
async def proposal_confirm(proposal_id: str, body: ConfirmIn, p: Principal = Depends(principal_dep)):
    lc = await config_for(p.namespace)
    try:
        return await proposals.confirm(S.db, S.domain, lc, p, proposal_id, body.content_sha256, body.idempotency_key)
    except proposals.ConfirmError as exc:
        raise err(exc.status, exc.code, **exc.extra)


# ------------------------------------------------------------------------ admin
class NamespaceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    namespace: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.:-]{1,120}$")
    config: str | None = None
    overrides: dict = Field(default_factory=dict)
    description: str | None = None


@app.post("/admin/namespaces", dependencies=[Depends(admin_dep)], status_code=201)
async def admin_namespace(body: NamespaceIn):
    ns = body.namespace or f"ns-{uuid.uuid4().hex[:12]}"
    if ns == "default":
        raise err(400, "default_namespace_reserved")
    if body.config and body.config not in available_configs():
        raise err(400, "unknown_config")
    async with httpx.AsyncClient(timeout=10) as c:
        r = await c.post(f"{S.domain.base_url}/admin/seed", json={"namespace": ns, "overrides": body.overrides},
                         headers={"X-Admin-Token": os.environ.get("DOMAIN_ADMIN_TOKEN", "")})
        if r.status_code != 200:
            raise err(502, "domain_seed_failed", detail=r.text[:200])
    tokens = {}
    async with S.db.main.connection() as conn:
        async with conn.transaction():
            await conn.execute("INSERT INTO namespaces(namespace,config_name,description) VALUES (%s,%s,%s)"
                               " ON CONFLICT (namespace) DO UPDATE SET config_name=EXCLUDED.config_name",
                               (ns, body.config, body.description))
            await conn.execute("DELETE FROM api_tokens WHERE namespace=%s", (ns,))
            for uid, ident in identities().items():
                tok = "ntk_" + secrets.token_urlsafe(24)
                tokens[uid] = tok
                await conn.execute("INSERT INTO api_tokens(token_sha256,namespace,user_id,tenant_id,role) VALUES"
                                   " (%s,%s,%s,%s,%s)", (sha256_text(tok), ns, uid, ident["tenant_id"], ident["role"]))
    return {"namespace": ns, "config": body.config or default_config_name(), "tokens": tokens}


class FaultIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    namespace: str
    target: str = Field(pattern=r"^(llm|vector_store|memory_index|domain:(create_ticket|get_account|get_service_status|get_ticket|\*))$")
    type: str = Field(pattern=r"^[a-z0-9_]{2,40}$")
    count: int = Field(default=1, ge=1, le=1000)
    params: dict = Field(default_factory=dict)


@app.post("/admin/faults", dependencies=[Depends(admin_dep)])
async def admin_fault(body: FaultIn):
    if body.namespace == "default" or not faults.ENABLED:
        raise err(409, "faults_disabled_or_default_namespace")
    if body.target.startswith("domain:"):
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post(f"{S.domain.base_url}/admin/faults", headers={"X-Admin-Token": os.environ.get("DOMAIN_ADMIN_TOKEN", "")},
                             json={"namespace": body.namespace, "target": body.target.split(":", 1)[1], "type": body.type,
                                   "count": body.count, "params": body.params})
        if r.status_code != 200:
            raise err(502, "domain_fault_failed", detail=r.text[:200])
    else:
        await faults.add(S.db, body.namespace, body.target, body.type, body.count, body.params)
    return {"ok": True}


@app.post("/admin/restart", dependencies=[Depends(admin_dep)])
async def admin_restart():
    """Controlled process restart (the container restart policy brings it back)."""
    flush_traces()
    asyncio.get_running_loop().call_later(0.3, os._exit, 0)
    return {"restarting": True, "boot_id": S.boot_id}


@app.post("/admin/reindex", dependencies=[Depends(admin_dep)])
async def admin_reindex(what: str = "memory", namespace: str | None = None):
    lc = get_config()
    if what == "memory":
        return await MemoryStore(S.db, lc).reindex(namespace)
    if what == "pending":
        return {"indexed_pending": await MemoryStore(S.db, lc).index_pending()}
    if what == "documents":
        out = {}
        for name in available_configs():
            c = get_config(name)
            if c.index_version not in out:
                out[c.index_version] = await rag.build_index(S.db, c, await rag.corpus_version(S.db) or "unknown")
        return out
    raise err(400, "unknown_target")


@app.get("/admin/requests/{request_id}", dependencies=[Depends(admin_dep)])
async def admin_request(request_id: str, spans: bool = True):
    r = await store.get_request(S.db, None, request_id)
    if not r:
        raise err(404, "request_not_found")
    flush_traces()
    async with S.db.main.connection() as conn:
        llm = await (await conn.execute("SELECT * FROM llm_calls WHERE request_id=%s ORDER BY id", (request_id,))).fetchall()
        tools = await (await conn.execute("SELECT * FROM tool_calls WHERE request_id=%s ORDER BY id", (request_id,))).fetchall()
        sp = await (await conn.execute("SELECT * FROM spans WHERE request_id=%s OR trace_id=%s ORDER BY start_time",
                                       (request_id, r["trace_id"] or "-"))).fetchall() if spans else []
    return json.loads(json.dumps({"request": {**store.public_request(r), "namespace": r["namespace"], "user_id": r["user_id"],
                                              "user_text": r["user_text"], "partial_output": r["partial_output"],
                                              "boot_id": r["boot_id"]},
                                  "llm_calls": llm, "tool_calls": tools, "spans": sp}, default=str))


@app.get("/admin/namespaces/{namespace}/state", dependencies=[Depends(admin_dep)])
async def admin_ns_state(namespace: str):
    async with S.db.main.connection() as conn:
        mem = await (await conn.execute("SELECT * FROM memories WHERE namespace=%s ORDER BY created_at", (namespace,))).fetchall()
        props = await (await conn.execute("SELECT * FROM proposals WHERE namespace=%s ORDER BY created_at", (namespace,))).fetchall()
        acts = await (await conn.execute("SELECT * FROM action_requests WHERE namespace=%s ORDER BY created_at", (namespace,))).fetchall()
        tools = await (await conn.execute("SELECT id, request_id, proposal_id, user_id, actor, tool, args, status, error_code,"
                                          " attempts FROM tool_calls WHERE namespace=%s ORDER BY id", (namespace,))).fetchall()
        reqs = await (await conn.execute("SELECT request_id, user_id, status, stop_reason, config_version FROM requests"
                                         " WHERE namespace=%s ORDER BY received_at", (namespace,))).fetchall()
    async with httpx.AsyncClient(timeout=10) as c:
        hdr = {"X-Admin-Token": os.environ.get("DOMAIN_ADMIN_TOKEN", "")}
        tickets = (await c.get(f"{S.domain.base_url}/admin/namespaces/{namespace}/tickets", headers=hdr)).json()
        calls = (await c.get(f"{S.domain.base_url}/admin/namespaces/{namespace}/request-log", headers=hdr)).json()
    return json.loads(json.dumps({"namespace": namespace, "memories": mem, "proposals": props, "action_requests": acts,
                                  "tool_calls": tools, "requests": reqs, "domain_tickets": tickets.get("tickets", []),
                                  "domain_calls": calls.get("calls", [])}, default=str))


@app.get("/", response_class=HTMLResponse)
async def index():
    return (Path(__file__).with_name("static") / "index.html").read_text("utf-8")
