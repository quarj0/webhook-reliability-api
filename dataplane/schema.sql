CREATE SCHEMA IF NOT EXISTS hookstride_data;

CREATE TABLE IF NOT EXISTS hookstride_data.projects (
    id uuid PRIMARY KEY,
    active boolean NOT NULL DEFAULT true,
    monthly_limit bigint CHECK (monthly_limit >= 0)
);

-- A NULL expiry identifies a project managed directly by the Go fixture.
ALTER TABLE hookstride_data.projects ADD COLUMN IF NOT EXISTS config_expires_at timestamptz;
ALTER TABLE hookstride_data.projects ADD COLUMN IF NOT EXISTS config_generation bigint
    NOT NULL DEFAULT 0 CHECK (config_generation >= 0);
ALTER TABLE hookstride_data.projects ADD COLUMN IF NOT EXISTS log_retention_days integer NOT NULL DEFAULT 7
    CHECK (log_retention_days > 0);

CREATE TABLE IF NOT EXISTS hookstride_data.inbound_source_configs (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES hookstride_data.projects(id) ON DELETE CASCADE,
    config bytea NOT NULL,
    expires_at timestamptz NOT NULL
);

CREATE INDEX IF NOT EXISTS inbound_source_configs_project_idx
    ON hookstride_data.inbound_source_configs(project_id);

-- This table is empty until a trusted ownership controller commissions a project.
-- Routine config sync cannot grant ownership. After expiry or revocation a new
-- activation ID is required, so work from an older lease stays fenced.
CREATE TABLE IF NOT EXISTS hookstride_data.managed_inbound_authority (
    project_id uuid PRIMARY KEY REFERENCES hookstride_data.projects(id) ON DELETE CASCADE,
    activation_id uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
    expires_at timestamptz NOT NULL CHECK (isfinite(expires_at))
);

-- Non-null identifies a staged escrow reservation, not active ownership.
-- No reader or writer may treat one of these rows as commissioned inbound.
ALTER TABLE hookstride_data.managed_inbound_authority
    ADD COLUMN IF NOT EXISTS prepared_allocation_id uuid;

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

ALTER TABLE hookstride_data.acceptance_receipts
    ADD COLUMN IF NOT EXISTS expires_at timestamptz NOT NULL DEFAULT (statement_timestamp() + interval '365 days');
CREATE INDEX IF NOT EXISTS acceptance_receipts_expiry_idx
    ON hookstride_data.acceptance_receipts (project_id, expires_at);

-- Legacy Django receipts retain only hashed keys. Protect these keys without
-- attempting to reverse them or treating incompatible payload hashes as equal.
CREATE OR REPLACE FUNCTION hookstride_data.guard_legacy_acceptance_receipt()
RETURNS trigger LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
DECLARE
    legacy_scope text;
BEGIN
    IF NEW.scope = 'fanout' THEN
        legacy_scope := 'legacy:' || encode(sha256(convert_to(
            'fanout:' || encode(sha256(convert_to(NEW.idempotency_key, 'UTF8')), 'hex'),
            'UTF8')), 'hex');
    ELSIF NEW.scope ~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}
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

CREATE INDEX IF NOT EXISTS events_receipt_lookup_idx
    ON hookstride_data.events(project_id, idempotency_key) WHERE idempotency_key IS NOT NULL;

ALTER TABLE hookstride_data.events ADD COLUMN IF NOT EXISTS source_id uuid;
CREATE INDEX IF NOT EXISTS events_project_source_idx ON hookstride_data.events(project_id,source_id,created_at DESC,id DESC) WHERE source_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS hookstride_data.inbound_receipts (
    project_id uuid NOT NULL REFERENCES hookstride_data.projects(id),
    source_id uuid NOT NULL,
    external_id text NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    fingerprint bytea NOT NULL CHECK(octet_length(fingerprint)=32),
    routed int NOT NULL CHECK(routed >= 0),
    PRIMARY KEY(project_id,source_id,external_id)
);

CREATE TABLE IF NOT EXISTS hookstride_data.project_request_windows (
    project_id uuid PRIMARY KEY REFERENCES hookstride_data.projects(id) ON DELETE CASCADE,
    window_start timestamptz NOT NULL,
    requests integer NOT NULL CHECK (requests > 0)
);

-- Separate state allows an explicit, coordinated migration from fixed windows.
CREATE TABLE IF NOT EXISTS hookstride_data.project_request_buckets (
    project_id uuid PRIMARY KEY REFERENCES hookstride_data.projects(id) ON DELETE CASCADE,
    next_at timestamptz NOT NULL
);

-- Reserve a bounded batch using the same authoritative GCRA state as the
-- single-request limiter. Compute time after acquiring the row lock.
CREATE OR REPLACE FUNCTION hookstride_data.take_project_tokens(
    target uuid, spacing interval, burst integer, requested integer
) RETURNS integer LANGUAGE plpgsql AS $$
DECLARE
    next_value timestamptz;
    now_value timestamptz;
    base_value timestamptz;
    available integer;
    granted integer;
BEGIN
    IF spacing < interval '1 microsecond' OR spacing > interval '1 minute'
       OR burst < 1 OR burst > 10000 OR requested < 1 OR requested > 32 THEN
        RAISE EXCEPTION 'invalid rate configuration';
    END IF;
    INSERT INTO hookstride_data.project_request_buckets(project_id,next_at)
    VALUES(target,clock_timestamp()) ON CONFLICT DO NOTHING;
    SELECT next_at INTO STRICT next_value
    FROM hookstride_data.project_request_buckets WHERE project_id=target FOR UPDATE;
    now_value := clock_timestamp();
    base_value := GREATEST(next_value,now_value);
    available := GREATEST(0,LEAST(burst,
        floor(extract(epoch FROM (now_value+spacing*burst-base_value)) /
              extract(epoch FROM spacing))::integer));
    granted := LEAST(requested,available);
    IF granted > 0 THEN
        UPDATE hookstride_data.project_request_buckets
        SET next_at=base_value+spacing*granted WHERE project_id=target;
    END IF;
    RETURN granted;
END;
$$;
 THEN
        legacy_scope := 'legacy:' || encode(sha256(convert_to(NEW.idempotency_key, 'UTF8')), 'hex');
    ELSE
        RETURN NEW;
    END IF;
    IF EXISTS (
        SELECT 1 FROM hookstride_data.acceptance_receipts
        WHERE project_id = NEW.project_id AND scope = legacy_scope
          AND (NEW.scope = 'fanout' OR idempotency_key = NEW.scope)
          AND expires_at > clock_timestamp()
    ) THEN
        RAISE EXCEPTION USING ERRCODE = 'HSL09',
            MESSAGE = 'idempotency key belongs to a retained legacy receipt';
    END IF;
    RETURN NEW;
END;
$function$;
DROP TRIGGER IF EXISTS legacy_acceptance_receipt_guard ON hookstride_data.acceptance_receipts;
CREATE TRIGGER legacy_acceptance_receipt_guard
BEFORE INSERT ON hookstride_data.acceptance_receipts
FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_legacy_acceptance_receipt();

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

CREATE INDEX IF NOT EXISTS events_receipt_lookup_idx
    ON hookstride_data.events(project_id, idempotency_key) WHERE idempotency_key IS NOT NULL;

ALTER TABLE hookstride_data.events ADD COLUMN IF NOT EXISTS source_id uuid;
CREATE INDEX IF NOT EXISTS events_project_source_idx ON hookstride_data.events(project_id,source_id,created_at DESC,id DESC) WHERE source_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS hookstride_data.inbound_receipts (
    project_id uuid NOT NULL REFERENCES hookstride_data.projects(id),
    source_id uuid NOT NULL,
    external_id text NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    fingerprint bytea NOT NULL CHECK(octet_length(fingerprint)=32),
    routed int NOT NULL CHECK(routed >= 0),
    PRIMARY KEY(project_id,source_id,external_id)
);

CREATE TABLE IF NOT EXISTS hookstride_data.project_request_windows (
    project_id uuid PRIMARY KEY REFERENCES hookstride_data.projects(id) ON DELETE CASCADE,
    window_start timestamptz NOT NULL,
    requests integer NOT NULL CHECK (requests > 0)
);

-- Separate state allows an explicit, coordinated migration from fixed windows.
CREATE TABLE IF NOT EXISTS hookstride_data.project_request_buckets (
    project_id uuid PRIMARY KEY REFERENCES hookstride_data.projects(id) ON DELETE CASCADE,
    next_at timestamptz NOT NULL
);

-- Reserve a bounded batch using the same authoritative GCRA state as the
-- single-request limiter. Compute time after acquiring the row lock.
CREATE OR REPLACE FUNCTION hookstride_data.take_project_tokens(
    target uuid, spacing interval, burst integer, requested integer
) RETURNS integer LANGUAGE plpgsql AS $$
DECLARE
    next_value timestamptz;
    now_value timestamptz;
    base_value timestamptz;
    available integer;
    granted integer;
BEGIN
    IF spacing < interval '1 microsecond' OR spacing > interval '1 minute'
       OR burst < 1 OR burst > 10000 OR requested < 1 OR requested > 32 THEN
        RAISE EXCEPTION 'invalid rate configuration';
    END IF;
    INSERT INTO hookstride_data.project_request_buckets(project_id,next_at)
    VALUES(target,clock_timestamp()) ON CONFLICT DO NOTHING;
    SELECT next_at INTO STRICT next_value
    FROM hookstride_data.project_request_buckets WHERE project_id=target FOR UPDATE;
    now_value := clock_timestamp();
    base_value := GREATEST(next_value,now_value);
    available := GREATEST(0,LEAST(burst,
        floor(extract(epoch FROM (now_value+spacing*burst-base_value)) /
              extract(epoch FROM spacing))::integer));
    granted := LEAST(requested,available);
    IF granted > 0 THEN
        UPDATE hookstride_data.project_request_buckets
        SET next_at=base_value+spacing*granted WHERE project_id=target;
    END IF;
    RETURN granted;
END;
$$;
