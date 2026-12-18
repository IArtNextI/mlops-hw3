"""Controlled fault injection for tests and evaluation.

Faults are rows in the app DB scoped to one namespace, so they never affect
other runs; they are ignored unless NIMBUS_FAULTS_ENABLED=true and never apply
to the "default" namespace.

Targets/types used by the app:
  llm:          http_429 | http_500 | timeout | malformed_tool_call | stream_cut
  vector_store: unavailable
  memory_index: stale_vector_memory   (deletes/updates do not reach the vector index)
"""
from __future__ import annotations

import os

from psycopg.types.json import Jsonb

ENABLED = os.environ.get("NIMBUS_FAULTS_ENABLED", "false").lower() in ("1", "true", "yes")


def enabled_for(namespace: str) -> bool:
    return ENABLED and namespace != "default"


async def add(db, namespace: str, target: str, type_: str, count: int = 1, params: dict | None = None) -> None:
    async with db.main.connection() as conn:
        await conn.execute("INSERT INTO faults(namespace,target,type,remaining,params) VALUES (%s,%s,%s,%s,%s)",
                           (namespace, target, type_, count, Jsonb(params or {})))


async def take(db, namespace: str, target: str) -> dict | None:
    if not enabled_for(namespace):
        return None
    async with db.main.connection() as conn:
        cur = await conn.execute(
            """UPDATE faults SET remaining = remaining - 1
               WHERE id = (SELECT id FROM faults WHERE namespace=%s AND target=%s AND remaining > 0
                           ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED)
               RETURNING type, params""", (namespace, target))
        return await cur.fetchone()


async def active(db, namespace: str, target: str, type_: str) -> bool:
    if not enabled_for(namespace):
        return False
    async with db.main.connection() as conn:
        cur = await conn.execute("SELECT 1 FROM faults WHERE namespace=%s AND target=%s AND type=%s AND remaining>0"
                                 " LIMIT 1", (namespace, target, type_))
        return (await cur.fetchone()) is not None
