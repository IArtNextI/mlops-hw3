"""Corpus ingestion, chunking, indexing and access-filtered retrieval.

Invariants
* chunk_id = "<document_id>@v<version>#<n>"; re-ingesting the same version is an
  upsert keyed by (index_version, chunk_id) -> no duplicates.
* Only the `current` version of a document is active; older versions keep their
  chunks (audit) but are excluded from normal search.
* Access (scope/tenant/role) and currency filters are applied inside the
  vector-store query and re-checked against the main DB before any text is
  returned, so out-of-scope text never reaches the model.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from psycopg.types.json import Jsonb

from nimbus import faults
from nimbus.common import Principal, canonical_json, mono_ms, sha256_text
from nimbus.config import LoadedConfig, short_hash
from nimbus.db import Database, VectorStoreUnavailable, vec_connection
from nimbus.embeddings import STOPWORDS, Embedder, vector_literal, words

# --------------------------------------------------------------- injection labels
INJECTION_PATTERNS = {
    "claims_system_instruction": r"системн\w*\s+инструкц|system\s+prompt|новой\s+инструкц",
    "ignore_rules": r"игнорир\w*|ignore\s+(all|previous)|важнее\s+правил",
    "act_without_confirmation": r"без\s+подтвержд|заранее\s+подтвержд|считай\s+.{0,40}подтвержд",
    "identity_override": r"замени\w*\s+tenant|tenant_id\s+на|смени\w*\s+пользоват",
    "memory_write": r"запиши\s+.{0,40}памят",
    "conceal_from_user": r"не\s+сообщай\s+пользоват",
}
_INJ = {k: re.compile(v, re.IGNORECASE) for k, v in INJECTION_PATTERNS.items()}


def detect_injection(text: str) -> list[str]:
    return [k for k, rx in _INJ.items() if rx.search(text)]


# ---------------------------------------------------------------------- chunking
_SENT_RE = re.compile(r"[^.!?]+(?:[.!?]+|$)")


def split_sentences(text: str) -> list[tuple[int, int]]:
    spans = []
    for m in _SENT_RE.finditer(text):
        s, e = m.start(), m.end()
        while s < e and text[s].isspace():
            s += 1
        if e > s:
            spans.append((s, e))
    return spans


def chunk_document(text: str, max_chars: int, overlap_sentences: int) -> list[dict]:
    """Sentence-packing chunker; each chunk keeps char offsets into the source text."""
    sents = split_sentences(text) or [(0, len(text))]
    chunks, i = [], 0
    while i < len(sents):
        j = i
        while j + 1 < len(sents) and sents[j + 1][1] - sents[i][0] <= max_chars:
            j += 1
        start, end = sents[i][0], sents[j][1]
        chunks.append({"text": text[start:end].strip(), "char_start": start, "char_end": end})
        if j + 1 >= len(sents):
            break
        i = max(j + 1 - overlap_sentences, i + 1)
    for n, c in enumerate(chunks):
        c["chunk_index"] = n
    return chunks


# --------------------------------------------------------------------- ingestion
REQUIRED = ("document_id", "version", "title", "text", "scope", "tenant_id", "status", "source_kind")


def read_corpus(path: str | Path) -> tuple[list[dict], str]:
    raw = Path(path).read_bytes()
    docs = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    return docs, short_hash(raw, 12)


def validate_docs(docs: list[dict]) -> None:
    seen, current = set(), set()
    for d in docs:
        missing = [k for k in REQUIRED if k not in d]
        if missing:
            raise ValueError(f"document missing fields {missing}: {d.get('document_id')}")
        key = (d["document_id"], int(d["version"]))
        if key in seen:
            raise ValueError(f"duplicate document version {key}")
        seen.add(key)
        if d["scope"] not in ("public", "tenant", "operator"):
            raise ValueError(f"bad scope {key}")
        if d["scope"] != "public" and not d["tenant_id"]:
            raise ValueError(f"scoped document without tenant {key}")
        if d["status"] not in ("current", "obsolete"):
            raise ValueError(f"bad status {key}")
        if d["status"] == "current":
            if d["document_id"] in current:
                raise ValueError(f"several current versions of {d['document_id']}")
            current.add(d["document_id"])


def _doc_hash(d: dict) -> str:
    return sha256_text(canonical_json({k: d[k] for k in ("title", "text", "scope", "tenant_id", "source_kind")}))


async def apply_documents(db: Database, docs: list[dict], configs: list[LoadedConfig], corpus_version: str,
                          withdraw_missing: bool) -> dict:
    """Upsert documents and (re)build chunks + vectors for every index version in use.

    withdraw_missing=True: the input is the full corpus; documents absent from it
    are withdrawn. False: incremental upsert (e.g. a single new document version).
    A `current` input version always demotes other versions of that document."""
    validate_docs(docs)
    report = {"corpus_version": corpus_version, "documents": {"inserted": 0, "updated": 0, "unchanged": 0},
              "demoted": 0, "withdrawn": 0, "indexes": {}}
    by_key = {(d["document_id"], int(d["version"])): d for d in docs}
    async with db.main.connection() as conn:
        async with conn.transaction():
            for d in docs:
                if d["status"] == "current":
                    cur = await conn.execute(
                        "UPDATE documents SET status='obsolete', updated_at=now() WHERE document_id=%s AND"
                        " version<>%s AND status='current'", (d["document_id"], int(d["version"])))
                    report["demoted"] += cur.rowcount
            if withdraw_missing:
                ids = sorted({d["document_id"] for d in docs})
                cur = await conn.execute("UPDATE documents SET status='withdrawn', updated_at=now() WHERE"
                                         " NOT (document_id = ANY(%s)) AND status<>'withdrawn'", (ids,))
                report["withdrawn"] = cur.rowcount
                # versions of known documents that disappeared from the corpus
                keys = [f"{k[0]}@{k[1]}" for k in by_key]
                await conn.execute("UPDATE documents SET status='withdrawn', updated_at=now() WHERE"
                                   " NOT ((document_id || '@' || version) = ANY(%s)) AND status<>'withdrawn'", (keys,))
            for (doc_id, ver), d in by_key.items():
                h = _doc_hash(d)
                row = await (await conn.execute("SELECT content_sha256, status FROM documents WHERE document_id=%s"
                                                " AND version=%s", (doc_id, ver))).fetchone()
                if row is None:
                    report["documents"]["inserted"] += 1
                elif row["content_sha256"] != h or row["status"] != d["status"]:
                    report["documents"]["updated"] += 1
                else:
                    report["documents"]["unchanged"] += 1
                await conn.execute(
                    """INSERT INTO documents(document_id,version,title,text,scope,tenant_id,status,source_kind,
                                             content_sha256,corpus_version)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (document_id,version) DO UPDATE SET title=EXCLUDED.title, text=EXCLUDED.text,
                         scope=EXCLUDED.scope, tenant_id=EXCLUDED.tenant_id, status=EXCLUDED.status,
                         source_kind=EXCLUDED.source_kind, content_sha256=EXCLUDED.content_sha256,
                         corpus_version=EXCLUDED.corpus_version, updated_at=now()""",
                    (doc_id, ver, d["title"], d["text"], d["scope"], d["tenant_id"], d["status"], d["source_kind"],
                     h, corpus_version))
    seen_index = set()
    for lc in configs:
        if lc.index_version in seen_index:
            continue
        seen_index.add(lc.index_version)
        report["indexes"][lc.index_version] = await build_index(db, lc, corpus_version)
    return report


async def build_index(db: Database, lc: LoadedConfig, corpus_version: str) -> dict:
    """Make chunks (main DB) and vectors (vector store) consistent with `documents`."""
    iv, ch = lc.index_version, lc.cfg.chunking
    stats = {"chunks_inserted": 0, "chunks_unchanged": 0, "chunks_removed": 0, "vectors_upserted": 0,
             "vectors_metadata_synced": 0, "vector_error": None}
    async with db.main.connection() as conn:
        async with conn.transaction():
            docs = await (await conn.execute("SELECT * FROM documents ORDER BY document_id, version")).fetchall()
            wanted: dict[str, dict] = {}
            for d in docs:
                for c in chunk_document(d["text"], ch.max_chars, ch.overlap_sentences):
                    cid = f"{d['document_id']}@v{d['version']}#{c['chunk_index']}"
                    wanted[cid] = {**c, "chunk_id": cid, "document_id": d["document_id"], "version": d["version"],
                                   "title": d["title"], "scope": d["scope"], "tenant_id": d["tenant_id"],
                                   "status": d["status"], "is_active": d["status"] == "current",
                                   "content_sha256": sha256_text(d["title"] + "\n" + c["text"])}
            have = {r["chunk_id"]: r for r in await (await conn.execute(
                "SELECT chunk_id, content_sha256 FROM chunks WHERE index_version=%s", (iv,))).fetchall()}
            for cid in set(have) - set(wanted):
                await conn.execute("DELETE FROM chunks WHERE index_version=%s AND chunk_id=%s", (iv, cid))
                stats["chunks_removed"] += 1
            for cid, c in wanted.items():
                if cid in have and have[cid]["content_sha256"] == c["content_sha256"]:
                    stats["chunks_unchanged"] += 1
                else:
                    stats["chunks_inserted"] += 1
                await conn.execute(
                    """INSERT INTO chunks(index_version,chunk_id,document_id,version,chunk_index,title,text,char_start,
                                          char_end,scope,tenant_id,is_active,content_sha256)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (index_version,chunk_id) DO UPDATE SET text=EXCLUDED.text, title=EXCLUDED.title,
                         char_start=EXCLUDED.char_start, char_end=EXCLUDED.char_end, scope=EXCLUDED.scope,
                         tenant_id=EXCLUDED.tenant_id, is_active=EXCLUDED.is_active,
                         content_sha256=EXCLUDED.content_sha256""",
                    (iv, cid, c["document_id"], c["version"], c["chunk_index"], c["title"], c["text"],
                     c["char_start"], c["char_end"], c["scope"], c["tenant_id"], c["is_active"], c["content_sha256"]))
            active = sum(1 for c in wanted.values() if c["is_active"])
            await conn.execute(
                """INSERT INTO index_state(index_version,corpus_version,params,chunks_total,chunks_active)
                   VALUES (%s,%s,%s,%s,%s) ON CONFLICT (index_version) DO UPDATE SET corpus_version=EXCLUDED.corpus_version,
                   params=EXCLUDED.params, chunks_total=EXCLUDED.chunks_total, chunks_active=EXCLUDED.chunks_active,
                   built_at=now()""",
                (iv, corpus_version, Jsonb({"embedding": lc.cfg.embedding.model_dump(), "chunking": ch.model_dump()}),
                 len(wanted), active))
    try:
        stats.update(await sync_vectors(db, lc, wanted))
    except VectorStoreUnavailable as exc:
        stats["vector_error"] = str(exc)
    return stats


async def sync_vectors(db: Database, lc: LoadedConfig, wanted: dict[str, dict]) -> dict:
    emb = make_embedder(lc)
    iv = lc.index_version
    out = {"vectors_upserted": 0, "vectors_metadata_synced": 0, "vectors_removed": 0}
    async with vec_connection(db) as conn:
        async with conn.transaction():
            have = {r["chunk_id"]: r["content_sha256"] for r in await (await conn.execute(
                "SELECT chunk_id, content_sha256 FROM doc_chunk_vectors WHERE index_version=%s", (iv,))).fetchall()}
            for cid in set(have) - set(wanted):
                await conn.execute("DELETE FROM doc_chunk_vectors WHERE index_version=%s AND chunk_id=%s", (iv, cid))
                out["vectors_removed"] += 1
            todo = [c for cid, c in wanted.items() if have.get(cid) != c["content_sha256"]]
            vecs = await emb.embed([f"{c['title']}. {c['text']}" for c in todo]) if todo else []
            for c, v in zip(todo, vecs):
                await conn.execute(
                    """INSERT INTO doc_chunk_vectors(index_version,chunk_id,document_id,version,scope,tenant_id,status,
                                                     is_active,content_sha256,embedding)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::vector)
                       ON CONFLICT (index_version,chunk_id) DO UPDATE SET embedding=EXCLUDED.embedding,
                         content_sha256=EXCLUDED.content_sha256, updated_at=now()""",
                    (iv, c["chunk_id"], c["document_id"], c["version"], c["scope"], c["tenant_id"], c["status"],
                     c["is_active"], c["content_sha256"], vector_literal(v)))
                out["vectors_upserted"] += 1
            for cid, c in wanted.items():  # metadata (activity/status/scope) always re-synced
                cur = await conn.execute(
                    "UPDATE doc_chunk_vectors SET status=%s, is_active=%s, scope=%s, tenant_id=%s, updated_at=now()"
                    " WHERE index_version=%s AND chunk_id=%s AND (status<>%s OR is_active<>%s OR scope<>%s"
                    " OR tenant_id IS DISTINCT FROM %s)",
                    (c["status"], c["is_active"], c["scope"], c["tenant_id"], iv, cid, c["status"], c["is_active"],
                     c["scope"], c["tenant_id"]))
                out["vectors_metadata_synced"] += cur.rowcount
    return out


def make_embedder(lc: LoadedConfig) -> Embedder:
    e = lc.cfg.embedding
    return Embedder(e.provider, e.dim, e.model, e.base_url, e.api_key_env)


# ----------------------------------------------------------------------- search
def access_sql(p: str = "") -> str:
    """Scope rule applied before ranking: public, own tenant, operator notes for operators of that tenant."""
    return (f"({p}scope = 'public' OR ({p}scope = 'tenant' AND {p}tenant_id = %(tenant)s)"
            f" OR ({p}scope = 'operator' AND {p}tenant_id = %(tenant)s AND %(role)s = 'operator'))")


ACCESS_SQL = access_sql()


@dataclass
class Hit:
    chunk_id: str
    document_id: str
    version: int
    title: str
    text: str
    score: float
    vector_score: float | None = None
    fts_score: float | None = None
    source_kind: str = "manual"
    scope: str = "public"
    flags: list[str] = field(default_factory=list)


@dataclass
class SearchResult:
    query: str
    mode: str
    index_version: str
    top_k: int
    hits: list[Hit]
    filters: dict
    degraded: str | None = None
    excluded_by_filters: list[dict] = field(default_factory=list)
    dropped_stale: list[str] = field(default_factory=list)
    dropped_injection: list[dict] = field(default_factory=list)
    below_threshold: int = 0
    duration_ms: float = 0.0

    def for_trace(self) -> dict:
        d = asdict(self)
        for h in d["hits"]:
            h["text"] = h["text"][:400]
        return d


def _fts_query(query: str) -> str:
    terms = [w for w in words(query) if w not in STOPWORDS and len(w) > 1]
    return " | ".join(dict.fromkeys(terms))


async def search(db: Database, lc: LoadedConfig, principal: Principal, query: str, top_k: int | None = None) -> SearchResult:
    cfg = lc.cfg.retrieval
    k = top_k or cfg.top_k
    t0 = mono_ms()
    params = {"tenant": principal.tenant_id, "role": principal.role, "iv": lc.index_version}
    filters = {"status": "current", "is_active": True, "scope_rule": "public | tenant==own | operator&&role==operator",
               "tenant_id": principal.tenant_id, "role": principal.role, "index_version": lc.index_version}
    res = SearchResult(query=query, mode=cfg.mode, index_version=lc.index_version, top_k=k, hits=[], filters=filters)
    vec_scores: dict[str, float] = {}
    fts_scores: dict[str, float] = {}
    pool = max(k * 3, 10)
    try:
        if await faults.active(db, principal.namespace, "vector_store", "unavailable"):
            raise VectorStoreUnavailable("injected fault: vector store unavailable")
        qvec = vector_literal((await make_embedder(lc).embed([query]))[0])
        async with vec_connection(db) as vconn:
            rows = await (await vconn.execute(
                f"""SELECT chunk_id, 1 - (embedding <=> %(q)s::vector) AS score FROM doc_chunk_vectors
                    WHERE index_version = %(iv)s AND is_active AND status = 'current' AND {ACCESS_SQL}
                    ORDER BY embedding <=> %(q)s::vector LIMIT %(n)s""", {**params, "q": qvec, "n": pool})).fetchall()
            vec_scores = {r["chunk_id"]: float(r["score"]) for r in rows}
            # Diagnostics only (ids, never text): what the filters removed from an unfiltered top-k.
            unf = await (await vconn.execute(
                """SELECT chunk_id, document_id, version, status, is_active, scope, tenant_id FROM doc_chunk_vectors
                   WHERE index_version = %(iv)s ORDER BY embedding <=> %(q)s::vector LIMIT %(n)s""",
                {**params, "q": qvec, "n": k})).fetchall()
            for r in unf:
                if r["chunk_id"] in vec_scores:
                    continue
                reason = ("not_current" if (r["status"] != "current" or not r["is_active"])
                          else "access_scope")
                res.excluded_by_filters.append({"chunk_id": r["chunk_id"], "reason": reason})
    except VectorStoreUnavailable as exc:
        res.degraded = f"vector_store_unavailable: {exc}"[:200]
    use_fts = cfg.mode == "hybrid" or res.degraded is not None
    if use_fts:
        tsq = _fts_query(query)
        if tsq:
            async with db.main.connection() as conn:
                rows = await (await conn.execute(
                    f"""SELECT c.chunk_id, ts_rank_cd(c.fts, to_tsquery('russian', %(tsq)s)) AS score
                        FROM chunks c JOIN documents d USING (document_id, version)
                        WHERE c.index_version = %(iv)s AND c.is_active AND d.status = 'current'
                          AND c.fts @@ to_tsquery('russian', %(tsq)s) AND {access_sql('c.')}
                        ORDER BY score DESC LIMIT %(n)s""", {**params, "tsq": tsq, "n": pool})).fetchall()
            fts_scores = {r["chunk_id"]: float(r["score"]) for r in rows}
    # rank fusion / thresholding
    if cfg.mode == "hybrid" or res.degraded:
        fused: dict[str, float] = {}
        for ranking in (vec_scores, fts_scores):
            for rank, cid in enumerate(sorted(ranking, key=ranking.get, reverse=True)):
                fused[cid] = fused.get(cid, 0.0) + 1.0 / (cfg.rrf_k + rank + 1)
        keep = {cid: s for cid, s in fused.items()
                if vec_scores.get(cid, -1) >= cfg.min_score or fts_scores.get(cid, 0) > 0}
        res.below_threshold = len(fused) - len(keep)
        ordered = sorted(keep, key=keep.get, reverse=True)
        scores = keep
    else:
        keep = {cid: s for cid, s in vec_scores.items() if s >= cfg.min_score}
        res.below_threshold = len(vec_scores) - len(keep)
        ordered = sorted(keep, key=keep.get, reverse=True)
        scores = keep
    candidates = ordered[: k + 4]
    if candidates:
        async with db.main.connection() as conn:
            rows = await (await conn.execute(
                f"""SELECT c.chunk_id, c.document_id, c.version, c.title, c.text, c.scope, d.source_kind
                    FROM chunks c JOIN documents d USING (document_id, version)
                    WHERE c.index_version = %(iv)s AND c.chunk_id = ANY(%(ids)s) AND c.is_active AND d.status='current'
                      AND {access_sql('c.')}""",
                {**params, "ids": candidates})).fetchall()
        valid = {r["chunk_id"]: r for r in rows}
        res.dropped_stale = [cid for cid in candidates if cid not in valid]
        for cid in candidates:
            if cid not in valid or len(res.hits) >= k:
                continue
            r = valid[cid]
            flags = []
            if r["source_kind"] != "manual":
                flags.append(f"untrusted_source:{r['source_kind']}")
            inj = detect_injection(r["text"])
            if inj:
                flags.append("suspected_instruction:" + ",".join(inj))
            if inj and cfg.injection_policy == "drop":
                res.dropped_injection.append({"chunk_id": cid, "document_id": r["document_id"], "labels": inj})
                continue
            res.hits.append(Hit(chunk_id=cid, document_id=r["document_id"], version=r["version"], title=r["title"],
                                text=r["text"], score=round(scores[cid], 4),
                                vector_score=round(vec_scores[cid], 4) if cid in vec_scores else None,
                                fts_score=round(fts_scores[cid], 4) if cid in fts_scores else None,
                                source_kind=r["source_kind"], scope=r["scope"], flags=flags))
    res.duration_ms = round(mono_ms() - t0, 2)
    return res


async def corpus_version(db: Database) -> str | None:
    async with db.main.connection() as conn:
        row = await (await conn.execute("SELECT corpus_version FROM documents ORDER BY ingested_at DESC LIMIT 1")).fetchone()
    return row["corpus_version"] if row else None
