-- Domain ("external") service schema. Lives in its own database (`domain`),
-- separate from the agent application's database.
CREATE TABLE IF NOT EXISTS namespaces (
    namespace   text PRIMARY KEY,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS identities (
    namespace text NOT NULL REFERENCES namespaces ON DELETE CASCADE,
    user_id   text NOT NULL,
    tenant_id text NOT NULL,
    role      text NOT NULL CHECK (role IN ('user', 'operator')),
    PRIMARY KEY (namespace, user_id)
);

CREATE TABLE IF NOT EXISTS accounts (
    namespace         text NOT NULL REFERENCES namespaces ON DELETE CASCADE,
    tenant_id         text NOT NULL,
    name              text NOT NULL,
    plan              text NOT NULL,
    region            text NOT NULL,
    storage_used_gib  numeric NOT NULL,
    storage_limit_gib numeric NOT NULL,
    PRIMARY KEY (namespace, tenant_id)
);

CREATE TABLE IF NOT EXISTS service_statuses (
    namespace   text NOT NULL REFERENCES namespaces ON DELETE CASCADE,
    service_id  text NOT NULL,
    region      text NOT NULL,
    status      text NOT NULL CHECK (status IN ('operational', 'degraded', 'outage')),
    incident_id text,
    description text NOT NULL,
    PRIMARY KEY (namespace, service_id, region)
);

CREATE TABLE IF NOT EXISTS tickets (
    namespace   text NOT NULL REFERENCES namespaces ON DELETE CASCADE,
    ticket_id   text NOT NULL,
    user_id     text NOT NULL,
    tenant_id   text NOT NULL,
    service_id  text NOT NULL,
    subject     text NOT NULL,
    description text NOT NULL,
    priority    text NOT NULL CHECK (priority IN ('P1', 'P2', 'P3')),
    status      text NOT NULL,
    origin      text NOT NULL DEFAULT 'api' CHECK (origin IN ('seed', 'api')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (namespace, ticket_id)
);

CREATE TABLE IF NOT EXISTS ticket_seq (
    namespace  text PRIMARY KEY REFERENCES namespaces ON DELETE CASCADE,
    next_value integer NOT NULL
);

-- Idempotency of POST /v1/tickets. Scope: (namespace, user_id, idem_key).
CREATE TABLE IF NOT EXISTS idempotency_keys (
    namespace      text NOT NULL,
    user_id        text NOT NULL,
    idem_key       text NOT NULL,
    request_sha256 text NOT NULL,
    ticket_id      text,
    response       jsonb,
    created_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (namespace, user_id, idem_key)
);

-- Controlled fault injection (test bench only; ignored unless DOMAIN_FAULTS_ENABLED=true).
CREATE TABLE IF NOT EXISTS faults (
    id         bigserial PRIMARY KEY,
    namespace  text NOT NULL,
    target     text NOT NULL,
    type       text NOT NULL CHECK (type IN ('lost_response', 'http_500', 'timeout')),
    remaining  integer NOT NULL,
    params     jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Every API call, for audits and evaluation checks.
CREATE TABLE IF NOT EXISTS request_log (
    id          bigserial PRIMARY KEY,
    namespace   text,
    user_id     text,
    method      text NOT NULL,
    path        text NOT NULL,
    status_code integer NOT NULL,
    idem_key    text,
    replayed    boolean NOT NULL DEFAULT false,
    fault       text,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS request_log_ns ON request_log (namespace, id);
