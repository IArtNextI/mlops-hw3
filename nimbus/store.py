"""Persistence of dialogs, requests, messages and LLM call records."""
from __future__ import annotations

import uuid

import psycopg
from psycopg.types.json import Jsonb

from nimbus.common import Principal, sha256_text


class DialogBusy(Exception):
    pass


class IdempotencyConflict(Exception):
    def __init__(self, code: str, request: dict | None = None):
        super().__init__(code)
        self.code, self.request = code, request


async def create_dialog(db, p: Principal, title: str | None = None) -> dict:
    did = uuid.uuid4()
    async with db.main.connection() as conn:
        row = await (await conn.execute(
            "INSERT INTO dialogs(dialog_id,namespace,user_id,tenant_id,title) VALUES (%s,%s,%s,%s,%s) RETURNING *",
            (did, p.namespace, p.user_id, p.tenant_id, title))).fetchone()
    return {"dialog_id": str(row["dialog_id"]), "title": row["title"], "created_at": row["created_at"].isoformat()}


async def get_dialog(db, p: Principal, dialog_id: str) -> dict | None:
    try:
        uuid.UUID(dialog_id)
    except ValueError:
        return None
    async with db.main.connection() as conn:
        return await (await conn.execute(
            "SELECT * FROM dialogs WHERE dialog_id=%s AND namespace=%s AND user_id=%s",
            (dialog_id, p.namespace, p.user_id))).fetchone()


async def list_dialogs(db, p: Principal) -> list[dict]:
    async with db.main.connection() as conn:
        rows = await (await conn.execute(
            "SELECT dialog_id, title, created_at FROM dialogs WHERE namespace=%s AND user_id=%s ORDER BY created_at",
            (p.namespace, p.user_id))).fetchall()
    return [{"dialog_id": str(r["dialog_id"]), "title": r["title"], "created_at": r["created_at"].isoformat()} for r in rows]


async def dialog_messages(db, dialog_id) -> list[dict]:
    async with db.main.connection() as conn:
        rows = await (await conn.execute(
            "SELECT m.id, m.role, m.content, m.status, m.request_id, m.created_at, r.config_version"
            " FROM messages m JOIN requests r USING (request_id) WHERE m.dialog_id=%s ORDER BY m.id",
            (dialog_id,))).fetchall()
    return [{"id": r["id"], "role": r["role"], "content": r["content"], "status": r["status"],
             "request_id": str(r["request_id"]), "config_version": r["config_version"],
             "created_at": r["created_at"].isoformat()} for r in rows]


async def history(db, dialog_id, max_turns: int) -> list[dict]:
    """Only messages of completed requests are history (pending/orphaned never are)."""
    async with db.main.connection() as conn:
        rows = await (await conn.execute(
            "SELECT role, content FROM (SELECT id, role, content FROM messages WHERE dialog_id=%s AND status='final'"
            " ORDER BY id DESC LIMIT %s) t ORDER BY id", (dialog_id, max_turns * 2))).fetchall()
    return [{"role": r["role"], "content": r["content"]} for r in rows]


async def find_by_idempotency(db, p: Principal, key: str) -> dict | None:
    async with db.main.connection() as conn:
        return await (await conn.execute(
            "SELECT * FROM requests WHERE namespace=%s AND user_id=%s AND idempotency_key=%s",
            (p.namespace, p.user_id, key))).fetchone()


async def create_request(db, p: Principal, dialog_id: str, text: str, key: str | None, manifest: dict,
                         corpus_version: str | None, boot_id: str) -> str:
    rid = uuid.uuid4()
    try:
        async with db.main.connection() as conn:
            async with conn.transaction():
                await conn.execute(
                    """INSERT INTO requests(request_id,dialog_id,namespace,user_id,tenant_id,idempotency_key,input_sha256,
                         user_text,status,config_name,config_version,prompt_version,tool_schema_version,index_version,
                         corpus_version,model,git_commit,boot_id)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'running',%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (rid, dialog_id, p.namespace, p.user_id, p.tenant_id, key, sha256_text(text), text,
                     manifest["config_name"], manifest["config_version"], manifest["prompt_version"],
                     manifest["tool_schema_version"], manifest["index_version"], corpus_version, manifest["model"],
                     manifest["git_commit"], boot_id))
                await conn.execute("INSERT INTO messages(dialog_id,request_id,role,content,status) VALUES"
                                   " (%s,%s,'user',%s,'pending')", (dialog_id, rid, text))
    except psycopg.errors.UniqueViolation as exc:
        if "requests_one_running_per_dialog" in str(exc):
            raise DialogBusy() from exc
        if "requests_idempotency" in str(exc):
            raise IdempotencyConflict("idempotency_race") from exc
        raise
    return str(rid)


async def set_trace(db, request_id: str, trace_id: str) -> None:
    async with db.main.connection() as conn:
        await conn.execute("UPDATE requests SET trace_id=%s WHERE request_id=%s", (trace_id, request_id))


async def record_llm_call(db, request_id: str, step: int, attempt: int, provider: str, model: str,
                          prompt_version: str, params: dict, status: str, error: str | None, finish_reason: str | None,
                          input_tokens, output_tokens, estimated: bool, ttft_ms, duration_ms, cost, cost_status) -> None:
    async with db.main.connection() as conn:
        await conn.execute(
            """INSERT INTO llm_calls(request_id,step,attempt,provider,model,prompt_version,params,status,error,finish_reason,
                 input_tokens,output_tokens,tokens_estimated,ttft_ms,duration_ms,cost_usd,cost_status)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (request_id, step, attempt, provider, model, prompt_version, Jsonb(params), status, error, finish_reason,
             input_tokens, output_tokens, estimated, None if ttft_ms is None else int(ttft_ms),
             int(duration_ms), cost, cost_status))


async def finalize_request(db, request_id: str, dialog_id: str, status: str, fields: dict,
                           final_text: str | None) -> None:
    sets = ", ".join(f"{k}=%({k})s" for k in fields)
    params = {k: (Jsonb(v) if isinstance(v, (dict, list)) else v) for k, v in fields.items()}
    params.update(rid=request_id, status=status)
    async with db.main.connection() as conn:
        async with conn.transaction():
            await conn.execute(f"UPDATE requests SET status=%(status)s, completed_at=now(), {sets} WHERE request_id=%(rid)s",
                               params)
            if status == "completed":
                await conn.execute("UPDATE messages SET status='final' WHERE request_id=%s", (request_id,))
                await conn.execute("INSERT INTO messages(dialog_id,request_id,role,content,status) VALUES"
                                   " (%s,%s,'assistant',%s,'final')", (dialog_id, request_id, final_text))
            else:
                await conn.execute("UPDATE messages SET status='orphaned' WHERE request_id=%s", (request_id,))


async def get_request(db, p: Principal | None, request_id: str) -> dict | None:
    try:
        uuid.UUID(request_id)
    except ValueError:
        return None
    async with db.main.connection() as conn:
        if p is None:
            return await (await conn.execute("SELECT * FROM requests WHERE request_id=%s", (request_id,))).fetchone()
        return await (await conn.execute(
            "SELECT * FROM requests WHERE request_id=%s AND namespace=%s AND user_id=%s",
            (request_id, p.namespace, p.user_id))).fetchone()


async def repair_stale_running(db, dialog_id: str, live_request_ids: set[str]) -> bool:
    """Close a `running` request of this dialog that has no live task (defence in depth)."""
    async with db.main.connection() as conn:
        async with conn.transaction():
            row = await (await conn.execute(
                "SELECT request_id FROM requests WHERE dialog_id=%s AND status='running' FOR UPDATE",
                (dialog_id,))).fetchone()
            if not row or str(row["request_id"]) in live_request_ids:
                return False
            await conn.execute("UPDATE requests SET status='failed', stop_reason='stale_running_repaired',"
                               " completed_at=now() WHERE request_id=%s", (row["request_id"],))
            await conn.execute("UPDATE messages SET status='orphaned' WHERE request_id=%s AND status='pending'",
                               (row["request_id"],))
            await conn.execute("UPDATE proposals SET status='expired', status_reason='stale_running_repaired'"
                               " WHERE request_id=%s AND status='pending'", (row["request_id"],))
    return True


async def mark_interrupted(db, boot_id: str) -> int:
    """On startup: requests left `running` by a previous process can never finish."""
    async with db.main.connection() as conn:
        async with conn.transaction():
            rows = await (await conn.execute(
                "UPDATE requests SET status='failed', stop_reason='process_restart', completed_at=now()"
                " WHERE status='running' AND (boot_id IS DISTINCT FROM %s) RETURNING request_id", (boot_id,))).fetchall()
            ids = [r["request_id"] for r in rows]
            if ids:
                await conn.execute("UPDATE messages SET status='orphaned' WHERE request_id = ANY(%s) AND status='pending'",
                                   (ids,))
                await conn.execute("UPDATE proposals SET status='expired', status_reason='process_restart' WHERE"
                                   " request_id = ANY(%s) AND status='pending'", (ids,))
    return len(ids)


def public_request(r: dict) -> dict:
    keys = ("request_id", "dialog_id", "status", "stop_reason", "error_code", "config_version", "prompt_version",
            "tool_schema_version", "index_version", "corpus_version", "model", "git_commit", "trace_id", "ttft_ms",
            "duration_ms", "llm_ms", "tool_ms", "retrieval_ms", "llm_calls", "tool_calls", "retries", "input_tokens",
            "output_tokens", "tokens_estimated", "cost_usd", "cost_status", "answer_text", "sources", "citation_check")
    out = {k: r.get(k) for k in keys}
    for k in ("request_id", "dialog_id"):
        out[k] = str(out[k]) if out[k] else None
    if out["cost_usd"] is not None:
        out["cost_usd"] = float(out["cost_usd"])
    for k in ("received_at", "completed_at"):
        out[k] = r[k].isoformat() if r.get(k) else None
    return out
