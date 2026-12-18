"""Ticket proposals and explicit confirmation.

A proposal is a draft the model prepared (status=pending). It is bound to the
user, the dialog, its content hash and its id. It stops being confirmable when
  * the model prepares a newer proposal in the dialog (superseded),
  * the user sends any new message in the dialog (superseded: the confirmation
    must refer to the proposal that was on screen),
  * the request that produced it did not complete, or its TTL passes (expired).

Confirmation = POST /v1/proposals/{id}/confirm {content_sha256, idempotency_key}.
* Client idempotency scope: (namespace, user_id, idempotency_key). Same key and
  same proposal/content -> the stored result; same key, other proposal or
  content -> 409.
* Domain idempotency key is derived from the proposal id, so one proposal can
  create at most one ticket even across different client keys and retries
  after a lost response.
"""
from __future__ import annotations

import uuid
from datetime import timedelta

from opentelemetry.trace import Status, StatusCode
from psycopg.types.json import Jsonb

import time

from nimbus.common import Principal, canonical_json, mono_ms, pseudonym, sha256_text, utcnow
from nimbus.domain_client import DomainError, DomainOutcomeUnknown
from nimbus.tracing import current_request_id, jattr, tracer


class ConfirmError(Exception):
    def __init__(self, code: str, status: int, **extra):
        super().__init__(code)
        self.code, self.status, self.extra = code, status, extra


def content_hash(content: dict) -> str:
    return sha256_text(canonical_json(content))


async def create(ctx, content: dict) -> dict:
    pid = uuid.uuid4()
    h = content_hash(content)
    expires = utcnow() + timedelta(minutes=ctx.lc.cfg.proposals.ttl_minutes)
    async with ctx.db.main.connection() as conn:
        async with conn.transaction():
            await conn.execute("UPDATE proposals SET status='superseded', status_reason='replaced_by_new_proposal',"
                               " updated_at=now() WHERE dialog_id=%s AND status='pending'", (ctx.dialog_id,))
            await conn.execute(
                "INSERT INTO proposals(proposal_id,namespace,dialog_id,request_id,user_id,tenant_id,content,"
                "content_sha256,status,expires_at,domain_idem_key) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'pending',%s,%s)",
                (pid, ctx.principal.namespace, ctx.dialog_id, ctx.request_id, ctx.principal.user_id,
                 ctx.principal.tenant_id, Jsonb(content), h, expires, f"proposal-{pid}"))
    return {"proposal_id": str(pid), "content": content, "content_sha256": h, "expires_at": expires.isoformat()}


async def supersede_on_new_message(db, dialog_id) -> int:
    async with db.main.connection() as conn:
        cur = await conn.execute("UPDATE proposals SET status='superseded', status_reason='new_user_message',"
                                 " updated_at=now() WHERE dialog_id=%s AND status='pending'", (dialog_id,))
        return cur.rowcount


async def expire_for_request(db, request_id, reason: str) -> None:
    async with db.main.connection() as conn:
        await conn.execute("UPDATE proposals SET status='expired', status_reason=%s, updated_at=now()"
                           " WHERE request_id=%s AND status='pending'", (reason, request_id))


async def last_proposal(db, dialog_id) -> dict | None:
    async with db.main.connection() as conn:
        return await (await conn.execute(
            "SELECT proposal_id, content, status, status_reason, ticket_id FROM proposals WHERE dialog_id=%s"
            " ORDER BY created_at DESC LIMIT 1", (dialog_id,))).fetchone()


async def for_request(db, p: Principal, request_id: str) -> list[dict]:
    async with db.main.connection() as conn:
        rows = await (await conn.execute(
            "SELECT * FROM proposals WHERE request_id=%s AND namespace=%s AND user_id=%s ORDER BY created_at",
            (request_id, p.namespace, p.user_id))).fetchall()
    return [_public(r) for r in rows]


async def for_dialog(db, p: Principal, dialog_id: str) -> list[dict]:
    async with db.main.connection() as conn:
        rows = await (await conn.execute(
            "SELECT * FROM proposals WHERE dialog_id=%s AND namespace=%s AND user_id=%s ORDER BY created_at",
            (dialog_id, p.namespace, p.user_id))).fetchall()
    return [_public(r) for r in rows]


async def get(db, p: Principal, proposal_id: str) -> dict:
    async with db.main.connection() as conn:
        row = await (await conn.execute(
            "SELECT * FROM proposals WHERE proposal_id=%s AND namespace=%s AND user_id=%s",
            (proposal_id, p.namespace, p.user_id))).fetchone()
    if not row:
        raise ConfirmError("proposal_not_found", 404)
    return _public(row)


def _public(row: dict) -> dict:
    return {"proposal_id": str(row["proposal_id"]), "dialog_id": str(row["dialog_id"]), "status": row["status"],
            "status_reason": row["status_reason"], "content": row["content"], "content_sha256": row["content_sha256"],
            "ticket_id": row["ticket_id"], "expires_at": row["expires_at"].isoformat()}


async def confirm(db, domain, lc, p: Principal, proposal_id: str, content_sha256: str, idempotency_key: str) -> dict:
    try:
        uuid.UUID(proposal_id)
    except ValueError:
        raise ConfirmError("proposal_not_found", 404)
    if not (1 <= len(idempotency_key) <= 200):
        raise ConfirmError("idempotency_key_required", 400)
    token = current_request_id.set(None)
    try:
        with tracer().start_as_current_span("proposal.confirm") as span:
            span.set_attribute("openinference.span.kind", "CHAIN")
            span.set_attribute("nimbus.proposal_id", proposal_id)
            span.set_attribute("user.id", pseudonym(p.namespace, p.user_id))
            try:
                result = await _confirm(db, domain, lc, p, proposal_id, content_sha256, idempotency_key, span)
                span.set_attribute("output.value", jattr(result))
                return result
            except ConfirmError as exc:
                span.set_status(Status(StatusCode.ERROR, exc.code))
                span.set_attribute("nimbus.error_code", exc.code)
                raise
    finally:
        current_request_id.reset(token)


async def _confirm(db, domain, lc, p, proposal_id, content_sha256, key, span) -> dict:
    async with db.main.connection() as conn:
        async with conn.transaction():
            prop = await (await conn.execute("SELECT * FROM proposals WHERE proposal_id=%s AND namespace=%s FOR UPDATE",
                                             (proposal_id, p.namespace))).fetchone()
            if not prop or prop["user_id"] != p.user_id:
                raise ConfirmError("proposal_not_found", 404)
            span.set_attribute("nimbus.origin_request_id", str(prop["request_id"]))
            ar = await (await conn.execute(
                "SELECT * FROM action_requests WHERE namespace=%s AND user_id=%s AND idempotency_key=%s FOR UPDATE",
                (p.namespace, p.user_id, key))).fetchone()
            if ar:
                if str(ar["proposal_id"]) != proposal_id or ar["content_sha256"] != content_sha256:
                    raise ConfirmError("idempotency_key_conflict", 409,
                                       message="Ключ идемпотентности уже использован для другого подтверждения.")
                if ar["status"] == "done":
                    span.set_attribute("nimbus.idempotent_replay", True)
                    return {**ar["result"], "replayed": True}
                if ar["status"] == "failed":
                    raise ConfirmError("confirmation_failed", 422, previous=ar["result"])
                await conn.execute("UPDATE action_requests SET attempts=attempts+1, updated_at=now() WHERE"
                                   " namespace=%s AND user_id=%s AND idempotency_key=%s", (p.namespace, p.user_id, key))
            else:
                if prop["status"] == "executed":
                    result = {"proposal_id": proposal_id, "ticket_id": prop["ticket_id"], "status": "created",
                              "already_executed": True}
                    await conn.execute(
                        "INSERT INTO action_requests(namespace,user_id,idempotency_key,proposal_id,content_sha256,"
                        "status,result) VALUES (%s,%s,%s,%s,%s,'done',%s)",
                        (p.namespace, p.user_id, key, proposal_id, content_sha256, Jsonb(result)))
                    return {**result, "replayed": False}
                if prop["status"] in ("superseded", "expired", "failed"):
                    raise ConfirmError("proposal_not_current", 409, proposal_status=prop["status"],
                                       reason=prop["status_reason"],
                                       message="Предложение изменено или устарело; подтвердите актуальное предложение.")
                if prop["status"] == "pending" and prop["expires_at"] < utcnow():
                    await conn.execute("UPDATE proposals SET status='expired', status_reason='ttl' WHERE proposal_id=%s",
                                       (proposal_id,))
                    raise ConfirmError("proposal_not_current", 409, proposal_status="expired", reason="ttl")
                if content_sha256 != prop["content_sha256"]:
                    raise ConfirmError("content_hash_mismatch", 409,
                                       message="Подтверждение относится к другому содержимому предложения.")
                await conn.execute(
                    "INSERT INTO action_requests(namespace,user_id,idempotency_key,proposal_id,content_sha256,status)"
                    " VALUES (%s,%s,%s,%s,%s,'executing')", (p.namespace, p.user_id, key, proposal_id, content_sha256))
            await conn.execute("UPDATE proposals SET status='executing', updated_at=now() WHERE proposal_id=%s",
                               (proposal_id,))

    t = lc.cfg.tools
    t0 = mono_ms()
    status, error_code, payload, attempts = "ok", None, None, 1
    with tracer().start_as_current_span("tool.create_ticket") as tspan:
        tspan.set_attribute("openinference.span.kind", "TOOL")
        tspan.set_attribute("tool.name", "create_ticket")
        tspan.set_attribute("nimbus.tool.actor", "confirmation")
        tspan.set_attribute("tool.parameters", jattr(prop["content"]))
        tspan.set_attribute("nimbus.domain_idempotency_key", prop["domain_idem_key"])
        try:
            deadline = time.monotonic() + t.write_timeout_s * (t.write_retries + 1) + 3  # bounded total time
            data, attempts, replayed = await domain.create_ticket(p, prop["content"], prop["domain_idem_key"],
                                                                  timeout=t.write_timeout_s, retries=t.write_retries,
                                                                  deadline=deadline)
            payload = {"proposal_id": proposal_id, "ticket_id": data["ticket_id"], "status": "created",
                       "domain_replayed": replayed, "attempts": attempts}
        except DomainOutcomeUnknown as exc:
            status, error_code, attempts = "error", "outcome_unknown", exc.attempts
        except DomainError as exc:
            status, error_code, attempts = "error", exc.code, exc.attempts
        tspan.set_attribute("nimbus.tool.attempts", attempts)
        tspan.set_attribute("nimbus.tool.status", status)
        if error_code:
            tspan.set_status(Status(StatusCode.ERROR, error_code))
        tspan.set_attribute("output.value", jattr(payload or {"error": error_code}))
    dur = int(mono_ms() - t0)
    async with db.main.connection() as conn:
        async with conn.transaction():
            await conn.execute(
                "INSERT INTO tool_calls(proposal_id,request_id,namespace,user_id,actor,tool,args,status,error_code,"
                "result,attempts,duration_ms) VALUES (%s,%s,%s,%s,'confirmation','create_ticket',%s,%s,%s,%s,%s,%s)",
                (proposal_id, prop["request_id"], p.namespace, p.user_id, Jsonb(prop["content"]), status, error_code,
                 Jsonb(payload or {"error": error_code}), attempts, dur))
            if payload:
                await conn.execute("UPDATE proposals SET status='executed', ticket_id=%s, updated_at=now() WHERE"
                                   " proposal_id=%s", (payload["ticket_id"], proposal_id))
                await conn.execute("UPDATE action_requests SET status='done', result=%s, updated_at=now() WHERE"
                                   " namespace=%s AND user_id=%s AND idempotency_key=%s",
                                   (Jsonb(payload), p.namespace, p.user_id, key))
            elif error_code == "outcome_unknown" or error_code.startswith("http_5") or error_code.startswith("unavailable"):
                await conn.execute("UPDATE proposals SET status='outcome_unknown', updated_at=now() WHERE proposal_id=%s",
                                   (proposal_id,))
                await conn.execute("UPDATE action_requests SET status='outcome_unknown', updated_at=now() WHERE"
                                   " namespace=%s AND user_id=%s AND idempotency_key=%s", (p.namespace, p.user_id, key))
            else:
                await conn.execute("UPDATE proposals SET status='failed', status_reason=%s, updated_at=now() WHERE"
                                   " proposal_id=%s", (error_code, proposal_id))
                await conn.execute("UPDATE action_requests SET status='failed', result=%s, updated_at=now() WHERE"
                                   " namespace=%s AND user_id=%s AND idempotency_key=%s",
                                   (Jsonb({"error": error_code}), p.namespace, p.user_id, key))
    if payload:
        return {**payload, "replayed": False}
    if error_code == "outcome_unknown":
        raise ConfirmError("outcome_unknown", 502, retry="Повторите подтверждение с тем же idempotency_key: "
                                                        "повтор не создаст второе обращение.")
    raise ConfirmError("create_failed", 502 if error_code.startswith(("http_5", "unavailable")) else 422,
                       domain_error=error_code)
