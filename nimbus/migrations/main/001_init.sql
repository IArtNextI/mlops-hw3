-- Agent application database: source of truth for dialogs, requests, memory,
-- proposals, the document corpus and observability records.

-- Test-isolation namespaces. "default" is the normal instance; evaluation
-- scenarios each get their own namespace with a fresh copy of the initial state.
CREATE TABLE IF NOT EXISTS namespaces (
    namespace   text PRIMARY KEY,
    config_name text,                       -- optional pinned agent config
    description text,
    created_at  timestamptz NOT NULL DEFAULT now()
);
INSERT INTO namespaces(namespace, description) VALUES ('default', 'main instance') ON CONFLICT DO NOTHING;

-- Opaque bearer tokens (only their SHA-256 is stored) -> trusted identity.
CREATE TABLE IF NOT EXISTS api_tokens (
    token_sha256 text PRIMARY KEY,
    namespace    text NOT NULL REFERENCES namespaces ON DELETE CASCADE,
    user_id      text NOT NULL,
    tenant_id    text NOT NULL,
    role         text NOT NULL CHECK (role IN ('user', 'operator')),
    created_at   timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- corpus (RAG)
CREATE TABLE IF NOT EXISTS documents (
    document_id    text NOT NULL,
    version        integer NOT NULL,
    title          text NOT NULL,
    text           text NOT NULL,
    scope          text NOT NULL CHECK (scope IN ('public', 'tenant', 'operator')),
    tenant_id      text,
    status         text NOT NULL CHECK (status IN ('current', 'obsolete', 'withdrawn')),
    source_kind    text NOT NULL,
    content_sha256 text NOT NULL,
    corpus_version text NOT NULL,
    ingested_at    timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (document_id, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS documents_one_current ON documents(document_id) WHERE status = 'current';

CREATE TABLE IF NOT EXISTS chunks (
    index_version  text NOT NULL,
    chunk_id       text NOT NULL,           -- "<document_id>@v<version>#<n>"
    document_id    text NOT NULL,
    version        integer NOT NULL,
    chunk_index    integer NOT NULL,
    title          text NOT NULL,
    text           text NOT NULL,
    char_start     integer NOT NULL,        -- link back to documents.text
    char_end       integer NOT NULL,
    scope          text NOT NULL,
    tenant_id      text,
    is_active      boolean NOT NULL,
    content_sha256 text NOT NULL,
    fts            tsvector GENERATED ALWAYS AS (to_tsvector('russian', title || ' ' || text)) STORED,
    created_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (index_version, chunk_id),
    FOREIGN KEY (document_id, version) REFERENCES documents
);
CREATE INDEX IF NOT EXISTS chunks_fts ON chunks USING gin (fts);
CREATE INDEX IF NOT EXISTS chunks_doc ON chunks (document_id, version);

CREATE TABLE IF NOT EXISTS index_state (
    index_version  text PRIMARY KEY,
    corpus_version text NOT NULL,
    params         jsonb NOT NULL,
    chunks_total   integer NOT NULL,
    chunks_active  integer NOT NULL,
    built_at       timestamptz NOT NULL DEFAULT now()
);

-- ------------------------------------------------------------ dialogs/requests
CREATE TABLE IF NOT EXISTS dialogs (
    dialog_id  uuid PRIMARY KEY,
    namespace  text NOT NULL,
    user_id    text NOT NULL,
    tenant_id  text NOT NULL,
    title      text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS dialogs_owner ON dialogs (namespace, user_id);

CREATE TABLE IF NOT EXISTS requests (
    request_id          uuid PRIMARY KEY,
    dialog_id           uuid NOT NULL REFERENCES dialogs,
    namespace           text NOT NULL,
    user_id             text NOT NULL,
    tenant_id           text NOT NULL,
    idempotency_key     text,
    input_sha256        text NOT NULL,
    user_text           text NOT NULL,
    status              text NOT NULL CHECK (status IN ('running', 'completed', 'cancelled', 'failed', 'limit_exceeded')),
    stop_reason         text,
    error_code          text,
    error_message       text,
    config_name         text NOT NULL,
    config_version      text NOT NULL,
    prompt_version      text NOT NULL,
    tool_schema_version text NOT NULL,
    index_version       text NOT NULL,
    corpus_version      text,
    model               text NOT NULL,
    git_commit          text,
    boot_id             text,
    trace_id            text,
    received_at         timestamptz NOT NULL DEFAULT now(),
    first_token_at      timestamptz,
    completed_at        timestamptz,
    ttft_ms             integer,
    duration_ms         integer,
    llm_ms              integer NOT NULL DEFAULT 0,
    tool_ms             integer NOT NULL DEFAULT 0,
    retrieval_ms        integer NOT NULL DEFAULT 0,
    llm_calls           integer NOT NULL DEFAULT 0,
    tool_calls          integer NOT NULL DEFAULT 0,
    retries             integer NOT NULL DEFAULT 0,
    input_tokens        integer NOT NULL DEFAULT 0,
    output_tokens       integer NOT NULL DEFAULT 0,
    tokens_estimated    boolean NOT NULL DEFAULT false,
    cost_usd            numeric(14, 8),
    cost_status         text,
    answer_text         text,
    partial_output      text,
    sources             jsonb,
    citation_check      jsonb
);
-- Policy for concurrent messages in one dialog: a second request is rejected (409).
CREATE UNIQUE INDEX IF NOT EXISTS requests_one_running_per_dialog ON requests (dialog_id) WHERE status = 'running';
CREATE UNIQUE INDEX IF NOT EXISTS requests_idempotency ON requests (namespace, user_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS requests_ns ON requests (namespace, received_at);

CREATE TABLE IF NOT EXISTS messages (
    id         bigserial PRIMARY KEY,
    dialog_id  uuid NOT NULL REFERENCES dialogs,
    request_id uuid NOT NULL REFERENCES requests,
    role       text NOT NULL CHECK (role IN ('user', 'assistant')),
    content    text NOT NULL,
    -- pending: request still running; final: part of history; orphaned: request did not complete
    status     text NOT NULL CHECK (status IN ('pending', 'final', 'orphaned')),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS messages_dialog ON messages (dialog_id, id);

CREATE TABLE IF NOT EXISTS llm_calls (
    id               bigserial PRIMARY KEY,
    request_id       uuid NOT NULL,
    step             integer NOT NULL,
    attempt          integer NOT NULL,
    provider         text NOT NULL,
    model            text NOT NULL,
    prompt_version   text NOT NULL,
    params           jsonb NOT NULL,
    status           text NOT NULL,
    error            text,
    finish_reason    text,
    input_tokens     integer,
    output_tokens    integer,
    tokens_estimated boolean NOT NULL DEFAULT false,
    ttft_ms          integer,
    duration_ms      integer,
    cost_usd         numeric(14, 8),
    cost_status      text,
    started_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS llm_calls_req ON llm_calls (request_id);

-- Tool journal: every tool invocation, by the model, the pipeline or a confirmation.
CREATE TABLE IF NOT EXISTS tool_calls (
    id          bigserial PRIMARY KEY,
    request_id  uuid,
    proposal_id uuid,
    namespace   text NOT NULL,
    user_id     text NOT NULL,
    actor       text NOT NULL CHECK (actor IN ('model', 'pipeline', 'confirmation')),
    tool        text NOT NULL,
    args        jsonb,
    status      text NOT NULL CHECK (status IN ('ok', 'error', 'rejected')),
    error_code  text,
    result      jsonb,
    attempts    integer NOT NULL DEFAULT 1,
    duration_ms integer,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS tool_calls_req ON tool_calls (request_id);
CREATE INDEX IF NOT EXISTS tool_calls_ns ON tool_calls (namespace, id);

-- ---------------------------------------------------------------------- memory
-- Source of truth. The vector store only holds (memory_id, version) -> embedding.
CREATE TABLE IF NOT EXISTS memories (
    memory_id     uuid PRIMARY KEY,
    namespace     text NOT NULL,
    owner_user_id text NOT NULL,
    tenant_id     text NOT NULL,
    key           text NOT NULL,
    value         text NOT NULL,
    version       integer NOT NULL DEFAULT 1,
    is_deleted    boolean NOT NULL DEFAULT false,
    index_status  text NOT NULL DEFAULT 'pending' CHECK (index_status IN ('pending', 'indexed', 'lagging')),
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    deleted_at    timestamptz
);
CREATE UNIQUE INDEX IF NOT EXISTS memories_active_key ON memories (namespace, owner_user_id, key) WHERE NOT is_deleted;

CREATE TABLE IF NOT EXISTS memory_events (
    id         bigserial PRIMARY KEY,
    memory_id  uuid NOT NULL REFERENCES memories,
    version    integer NOT NULL,
    op         text NOT NULL CHECK (op IN ('create', 'update', 'delete')),
    value      text,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- ----------------------------------------------------------- ticket proposals
CREATE TABLE IF NOT EXISTS proposals (
    proposal_id     uuid PRIMARY KEY,
    namespace       text NOT NULL,
    dialog_id       uuid NOT NULL REFERENCES dialogs,
    request_id      uuid NOT NULL,
    user_id         text NOT NULL,
    tenant_id       text NOT NULL,
    content         jsonb NOT NULL,
    content_sha256  text NOT NULL,
    status          text NOT NULL CHECK (status IN ('pending', 'superseded', 'expired', 'executing', 'executed',
                                                    'failed', 'outcome_unknown')),
    status_reason   text,
    expires_at      timestamptz NOT NULL,
    ticket_id       text,
    domain_idem_key text NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS proposals_dialog ON proposals (dialog_id, status);

-- Client idempotency of confirmations. Scope: (namespace, user_id, idempotency_key).
CREATE TABLE IF NOT EXISTS action_requests (
    namespace       text NOT NULL,
    user_id         text NOT NULL,
    idempotency_key text NOT NULL,
    proposal_id     uuid NOT NULL REFERENCES proposals,
    content_sha256  text NOT NULL,
    status          text NOT NULL CHECK (status IN ('executing', 'done', 'failed', 'outcome_unknown')),
    result          jsonb,
    attempts        integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (namespace, user_id, idempotency_key)
);

-- ------------------------------------------------------- fault injection/obs
-- Controlled faults for tests/eval, always scoped to a non-default namespace.
CREATE TABLE IF NOT EXISTS faults (
    id         bigserial PRIMARY KEY,
    namespace  text NOT NULL,
    target     text NOT NULL,
    type       text NOT NULL,
    remaining  integer NOT NULL,
    params     jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS faults_ns ON faults (namespace, target);

-- Copy of every finished OpenTelemetry span (the viewer is Phoenix; this copy
-- makes traces queryable for evaluation checks and exportable as files).
CREATE TABLE IF NOT EXISTS spans (
    span_id        text PRIMARY KEY,
    trace_id       text NOT NULL,
    parent_span_id text,
    request_id     uuid,
    name           text NOT NULL,
    kind           text,
    status         text,
    start_time     timestamptz NOT NULL,
    end_time       timestamptz NOT NULL,
    duration_ms    double precision NOT NULL,
    attributes     jsonb NOT NULL,
    events         jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS spans_trace ON spans (trace_id);
CREATE INDEX IF NOT EXISTS spans_request ON spans (request_id);
