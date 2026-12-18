-- Vector store (separate PostgreSQL+pgvector instance). Holds only embeddings
-- plus the metadata needed to filter BEFORE ranking. No memory text is stored
-- here, and chunk text is always re-read from the main DB, so a lagging index
-- can never surface deleted or superseded content. Fully rebuildable.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS doc_chunk_vectors (
    index_version  text NOT NULL,
    chunk_id       text NOT NULL,
    document_id    text NOT NULL,
    version        integer NOT NULL,
    scope          text NOT NULL,
    tenant_id      text,
    status         text NOT NULL,
    is_active      boolean NOT NULL,
    content_sha256 text NOT NULL,
    embedding      vector NOT NULL,
    updated_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (index_version, chunk_id)
);
CREATE INDEX IF NOT EXISTS doc_chunk_vectors_filter ON doc_chunk_vectors (index_version, is_active, scope, tenant_id);

CREATE TABLE IF NOT EXISTS memory_vectors (
    memory_id     uuid NOT NULL,
    index_version text NOT NULL,
    namespace     text NOT NULL,
    owner_user_id text NOT NULL,
    version       integer NOT NULL,
    embedding     vector NOT NULL,
    updated_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (memory_id, index_version)
);
CREATE INDEX IF NOT EXISTS memory_vectors_owner ON memory_vectors (index_version, namespace, owner_user_id);
