CREATE SCHEMA IF NOT EXISTS hookstride_data;

CREATE TABLE IF NOT EXISTS hookstride_data.projects (
    id uuid PRIMARY KEY,
    active boolean NOT NULL DEFAULT true,
    monthly_limit bigint CHECK (monthly_limit >= 0)
);

-- A NULL expiry identifies a project managed directly by the Go fixture.
ALTER TABLE hookstride_data.projects ADD COLUMN IF NOT EXISTS config_expires_at timestamptz;

CREATE TABLE IF NOT EXISTS hookstride_data.api_keys (
    digest bytea PRIMARY KEY CHECK (octet_length(digest) = 32),
    project_id uuid NOT NULL REFERENCES hookstride_data.projects(id),
    expires_at timestamptz,
    revoked_at timestamptz
);

CREATE INDEX IF NOT EXISTS api_keys_active_project_idx
    ON hookstride_data.api_keys (project_id) WHERE revoked_at IS NULL;

CREATE TABLE IF NOT EXISTS hookstride_data.dashboard_read_keys (
    project_id uuid PRIMARY KEY REFERENCES hookstride_data.projects(id),
    digest bytea NOT NULL UNIQUE CHECK (octet_length(digest) = 32)
);

CREATE OR REPLACE VIEW hookstride_data.history_keys AS
    SELECT digest, project_id, expires_at, revoked_at FROM hookstride_data.api_keys
    UNION ALL
    SELECT digest, project_id, NULL::timestamptz, NULL::timestamptz
    FROM hookstride_data.dashboard_read_keys;

CREATE TABLE IF NOT EXISTS hookstride_data.destinations (
    project_id uuid NOT NULL REFERENCES hookstride_data.projects(id),
    id uuid NOT NULL,
    active boolean NOT NULL DEFAULT true,
    PRIMARY KEY (project_id, id)
);

ALTER TABLE hookstride_data.destinations ADD COLUMN IF NOT EXISTS name text NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS hookstride_data.monthly_usage (
    project_id uuid NOT NULL REFERENCES hookstride_data.projects(id),
    month date NOT NULL,
    accepted bigint NOT NULL CHECK (accepted >= 0),
    PRIMARY KEY (project_id, month)
);

-- Receipts are independent of retained event payloads and outbox jobs.
CREATE TABLE IF NOT EXISTS hookstride_data.acceptance_receipts (
    project_id uuid NOT NULL REFERENCES hookstride_data.projects(id),
    scope text NOT NULL,
    idempotency_key text NOT NULL,
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
    result jsonb NOT NULL DEFAULT '[]'::jsonb,
    PRIMARY KEY (project_id, scope, idempotency_key)
);

CREATE TABLE IF NOT EXISTS hookstride_data.events (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    event_type text NOT NULL,
    payload jsonb NOT NULL,
    status text NOT NULL DEFAULT 'pending',
    created_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
    FOREIGN KEY (project_id, destination_id) REFERENCES hookstride_data.destinations(project_id, id)
);

CREATE INDEX IF NOT EXISTS events_project_created_idx
    ON hookstride_data.events(project_id, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS events_project_status_created_idx
    ON hookstride_data.events(project_id, status, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS events_project_destination_created_idx
    ON hookstride_data.events(project_id, destination_id, created_at DESC, id DESC);

-- Keep lineage after the source event's payload is retired.
ALTER TABLE hookstride_data.events
    ADD COLUMN IF NOT EXISTS replayed_from uuid,
    ADD COLUMN IF NOT EXISTS idempotency_key text;

CREATE TABLE IF NOT EXISTS hookstride_data.delivery_outbox (
    event_id uuid PRIMARY KEY REFERENCES hookstride_data.events(id),
    available_at timestamptz NOT NULL DEFAULT transaction_timestamp()
);
