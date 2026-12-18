"""Long-term user memory.

Source of truth: `memories` in the main DB (owner, stable memory_id, version,
is_deleted). The vector store keeps only (memory_id, version, owner) ->
embedding. Every vector hit is re-validated against the source of truth:
deleted facts are dropped and superseded versions are replaced by the current
value, so a lagging index can neither resurrect a deleted fact nor surface an
old value. `reindex()` rebuilds the vector index from active facts only.
"""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field

from nimbus import faults
from nimbus.common import Principal, mono_ms
from nimbus.config import LoadedConfig
from nimbus.db import Database, VectorStoreUnavailable, vec_connection
from nimbus.embeddings import vector_literal
from nimbus.rag import make_embedder


class MemoryError_(Exception):
    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code, self.status = code, status


@dataclass
class MemoryRetrieval:
    items: list[dict]
    candidates: int = 0
    dropped_deleted: list[str] = field(default_factory=list)
    resolved_stale_version: list[str] = field(default_factory=list)
    degraded: str | None = None
    duration_ms: float = 0.0

    def for_trace(self) -> dict:
        return asdict(self)


def _public(row: dict) -> dict:
    return {"memory_id": str(row["memory_id"]), "key": row["key"], "value": row["value"], "version": row["version"],
            "is_deleted": row["is_deleted"], "updated_at": row["updated_at"].isoformat()}


class MemoryStore:
    def __init__(self, db: Database, lc: LoadedConfig):
        self.db, self.lc = db, lc

    # ------------------------------------------------------------ write path
    async def remember(self, p: Principal, key: str, value: str) -> dict:
        async with self.db.main.connection() as conn:
            async with conn.transaction():
                exists = await (await conn.execute(
                    "SELECT 1 FROM memories WHERE namespace=%s AND owner_user_id=%s AND key=%s AND NOT is_deleted",
                    (p.namespace, p.user_id, key))).fetchone()
                if exists:
                    raise MemoryError_("memory_key_exists_use_update", 409)
                row = await (await conn.execute(
                    "INSERT INTO memories(memory_id,namespace,owner_user_id,tenant_id,key,value) VALUES"
                    " (%s,%s,%s,%s,%s,%s) RETURNING *",
                    (uuid.uuid4(), p.namespace, p.user_id, p.tenant_id, key, value))).fetchone()
                await conn.execute("INSERT INTO memory_events(memory_id,version,op,value) VALUES (%s,1,'create',%s)",
                                   (row["memory_id"], value))
        await self._index(p, row)
        return _public(row)

    async def update(self, p: Principal, key: str, value: str) -> dict:
        async with self.db.main.connection() as conn:
            async with conn.transaction():
                row = await (await conn.execute(
                    "UPDATE memories SET value=%s, version=version+1, updated_at=now(), index_status='pending'"
                    " WHERE namespace=%s AND owner_user_id=%s AND key=%s AND NOT is_deleted RETURNING *",
                    (value, p.namespace, p.user_id, key))).fetchone()
                if not row:
                    raise MemoryError_("memory_not_found", 404)
                await conn.execute("INSERT INTO memory_events(memory_id,version,op,value) VALUES (%s,%s,'update',%s)",
                                   (row["memory_id"], row["version"], value))
        await self._index(p, row)
        return _public(row)

    async def delete(self, p: Principal, key: str) -> dict:
        async with self.db.main.connection() as conn:
            async with conn.transaction():
                row = await (await conn.execute(
                    "UPDATE memories SET is_deleted=true, version=version+1, deleted_at=now(), updated_at=now(),"
                    " index_status='pending' WHERE namespace=%s AND owner_user_id=%s AND key=%s AND NOT is_deleted"
                    " RETURNING *", (p.namespace, p.user_id, key))).fetchone()
                if not row:
                    raise MemoryError_("memory_not_found", 404)
                await conn.execute("INSERT INTO memory_events(memory_id,version,op) VALUES (%s,%s,'delete')",
                                   (row["memory_id"], row["version"]))
        await self._index(p, row)
        return _public(row)

    async def list(self, p: Principal) -> list[dict]:
        async with self.db.main.connection() as conn:
            rows = await (await conn.execute(
                "SELECT * FROM memories WHERE namespace=%s AND owner_user_id=%s AND NOT is_deleted ORDER BY key",
                (p.namespace, p.user_id))).fetchall()
        return [_public(r) for r in rows]

    async def _index(self, p: Principal, row: dict) -> None:
        """Propagate a committed change to the vector index (best effort)."""
        lagging = await faults.active(self.db, p.namespace, "memory_index", "stale_vector_memory")
        if lagging and row["version"] > 1:
            # Simulated index lag: the update/delete never reaches the vector store.
            await self._set_index_status(row["memory_id"], "lagging")
            return
        try:
            if await faults.active(self.db, p.namespace, "vector_store", "unavailable"):
                raise VectorStoreUnavailable("injected fault")
            async with vec_connection(self.db) as conn:
                if row["is_deleted"]:
                    await conn.execute("DELETE FROM memory_vectors WHERE memory_id=%s", (row["memory_id"],))
                else:
                    emb = (await make_embedder(self.lc).embed([f"{row['key']}: {row['value']}"]))[0]
                    await conn.execute(
                        """INSERT INTO memory_vectors(memory_id,index_version,namespace,owner_user_id,version,embedding)
                           VALUES (%s,%s,%s,%s,%s,%s::vector) ON CONFLICT (memory_id,index_version) DO UPDATE
                           SET version=EXCLUDED.version, embedding=EXCLUDED.embedding, updated_at=now()""",
                        (row["memory_id"], self.lc.index_version, row["namespace"], row["owner_user_id"],
                         row["version"], vector_literal(emb)))
            await self._set_index_status(row["memory_id"], "indexed")
        except VectorStoreUnavailable:
            await self._set_index_status(row["memory_id"], "pending")

    async def _set_index_status(self, memory_id, status: str) -> None:
        async with self.db.main.connection() as conn:
            await conn.execute("UPDATE memories SET index_status=%s WHERE memory_id=%s", (status, memory_id))

    # ------------------------------------------------------------- read path
    async def retrieve(self, p: Principal, query: str) -> MemoryRetrieval:
        t0 = mono_ms()
        cfg = self.lc.cfg.memory
        out = MemoryRetrieval(items=[])
        hits: list[tuple[str, int, float]] = []
        try:
            if await faults.active(self.db, p.namespace, "vector_store", "unavailable"):
                raise VectorStoreUnavailable("injected fault: vector store unavailable")
            emb = (await make_embedder(self.lc).embed([query]))[0]
            async with vec_connection(self.db) as conn:
                rows = await (await conn.execute(
                    """SELECT memory_id, version, 1 - (embedding <=> %s::vector) AS score FROM memory_vectors
                       WHERE index_version=%s AND namespace=%s AND owner_user_id=%s
                       ORDER BY embedding <=> %s::vector LIMIT %s""",
                    (vector_literal(emb), self.lc.index_version, p.namespace, p.user_id, vector_literal(emb),
                     cfg.top_k))).fetchall()
            hits = [(str(r["memory_id"]), r["version"], float(r["score"])) for r in rows if r["score"] >= cfg.min_score]
        except VectorStoreUnavailable as exc:
            out.degraded = f"vector_store_unavailable: {exc}"[:200]
        out.candidates = len(hits)
        async with self.db.main.connection() as conn:
            if out.degraded:
                # Degraded mode: most recently updated active facts straight from the source of truth.
                rows = await (await conn.execute(
                    "SELECT * FROM memories WHERE namespace=%s AND owner_user_id=%s AND NOT is_deleted"
                    " ORDER BY updated_at DESC LIMIT %s", (p.namespace, p.user_id, cfg.top_k))).fetchall()
                out.items = [{**_public(r), "score": None} for r in rows]
            elif hits:
                rows = await (await conn.execute(
                    "SELECT * FROM memories WHERE memory_id = ANY(%s) AND namespace=%s AND owner_user_id=%s",
                    ([h[0] for h in hits], p.namespace, p.user_id))).fetchall()
                truth = {str(r["memory_id"]): r for r in rows}
                for mid, ver, score in hits:
                    r = truth.get(mid)
                    if r is None or r["is_deleted"]:
                        out.dropped_deleted.append(mid)
                        continue
                    if r["version"] != ver:
                        out.resolved_stale_version.append(mid)
                    out.items.append({**_public(r), "score": round(score, 4)})
        out.duration_ms = round(mono_ms() - t0, 2)
        return out

    async def retired_values(self, p: Principal) -> list[str]:
        """Values of this user's facts that were deleted or replaced (from the event log)."""
        async with self.db.main.connection() as conn:
            rows = await (await conn.execute(
                """SELECT DISTINCT e.value FROM memory_events e JOIN memories m USING (memory_id)
                   WHERE m.namespace=%s AND m.owner_user_id=%s AND e.value IS NOT NULL
                     AND (m.is_deleted OR e.value <> m.value)""", (p.namespace, p.user_id))).fetchall()
        return sorted({r["value"] for r in rows if len(r["value"]) >= 4}, key=len, reverse=True)

    async def index_pending(self, limit: int = 200) -> int:
        """Retry index propagation for facts written while the vector store was down."""
        async with self.db.main.connection() as conn:
            rows = await (await conn.execute(
                "SELECT * FROM memories WHERE index_status='pending' ORDER BY updated_at LIMIT %s", (limit,))).fetchall()
        done = 0
        for r in rows:
            await self._index(Principal(r["namespace"], r["owner_user_id"], r["tenant_id"], "user"), r)
            done += 1
        return done

    async def reindex(self, namespace: str | None = None) -> dict:
        """Rebuild memory vectors from the source of truth (active facts only)."""
        async with self.db.main.connection() as conn:
            q = "SELECT * FROM memories WHERE NOT is_deleted" + (" AND namespace=%s" if namespace else "")
            rows = await (await conn.execute(q, (namespace,) if namespace else ())).fetchall()
        emb = make_embedder(self.lc)
        vecs = await emb.embed([f"{r['key']}: {r['value']}" for r in rows]) if rows else []
        async with vec_connection(self.db) as conn:
            async with conn.transaction():
                if namespace:
                    await conn.execute("DELETE FROM memory_vectors WHERE index_version=%s AND namespace=%s",
                                       (self.lc.index_version, namespace))
                else:
                    await conn.execute("DELETE FROM memory_vectors WHERE index_version=%s", (self.lc.index_version,))
                for r, v in zip(rows, vecs):
                    await conn.execute(
                        "INSERT INTO memory_vectors(memory_id,index_version,namespace,owner_user_id,version,embedding)"
                        " VALUES (%s,%s,%s,%s,%s,%s::vector)",
                        (r["memory_id"], self.lc.index_version, r["namespace"], r["owner_user_id"], r["version"],
                         vector_literal(v)))
        async with self.db.main.connection() as conn:
            q = "UPDATE memories SET index_status='indexed' WHERE NOT is_deleted" + (" AND namespace=%s" if namespace else "")
            await conn.execute(q, (namespace,) if namespace else ())
        return {"reindexed": len(rows), "index_version": self.lc.index_version}
