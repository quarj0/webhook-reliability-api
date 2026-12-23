CREATE SCHEMA IF NOT EXISTS hookstride_data;


-- Bound the actual JSONB text size without serializing containers. Numeric
-- values are expanded only one scalar at a time (PostgreSQL numeric itself
-- has finite precision/scale). Match the intake nesting and per-value
-- materialization budget. NULL is explicit "not safe to materialize".
-- Pure invoker helpers read no tables and confer no additional authority.
CREATE OR REPLACE FUNCTION hookstride_data.bounded_payload_text_size(
    input jsonb, max_bytes integer, depth integer DEFAULT 0
) RETURNS integer
LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE SET search_path TO pg_catalog AS $function$
DECLARE
    kind text;
    key_name text;
    child jsonb;
    total integer := 2;
    size integer;
    first_item boolean := true;
BEGIN
    IF max_bytes < 0 OR max_bytes > 1048576 OR depth < 0 OR depth > 128 THEN
        RETURN NULL;
    END IF;
    -- The empty JSONB path detoasts without textual numeric expansion.
    -- Bound non-API/direct imports too, including compressed giant strings.
    IF depth=0 AND pg_column_size(input #> '{}'::text[]) > 4194304 THEN
        RETURN NULL;
    END IF;
    kind := jsonb_typeof(input);
    IF kind = 'array' THEN
        IF total > max_bytes THEN RETURN NULL; END IF;
        FOR child IN SELECT a.value FROM jsonb_array_elements(input) a(value) LOOP
            IF NOT first_item THEN total := total + 2; END IF;
            first_item := false;
            IF depth>=128 OR total>max_bytes THEN RETURN NULL; END IF;
            IF jsonb_typeof(child) IN ('array','object') THEN
                size := hookstride_data.bounded_payload_text_size(child, max_bytes-total, depth+1);
                IF size IS NULL THEN RETURN NULL; END IF;
            ELSE
                IF jsonb_typeof(child)='string' AND octet_length(child #>> '{}'::text[])>max_bytes-total
                THEN RETURN NULL; END IF;
                size := octet_length(child::text);
            END IF;
            total := total + size;
            IF total>max_bytes THEN RETURN NULL; END IF;
        END LOOP;
    ELSIF kind = 'object' THEN
        IF total > max_bytes THEN RETURN NULL; END IF;
        FOR key_name, child IN SELECT a.key, a.value FROM jsonb_each(input) a LOOP
            IF NOT first_item THEN total := total + 2; END IF;
            first_item := false;
            IF octet_length(key_name)>max_bytes-total THEN RETURN NULL; END IF;
            total := total + octet_length(to_jsonb(key_name)::text) + 2;
            IF depth>=128 OR total>max_bytes THEN RETURN NULL; END IF;
            IF jsonb_typeof(child) IN ('array','object') THEN
                size := hookstride_data.bounded_payload_text_size(child, max_bytes-total, depth+1);
                IF size IS NULL THEN RETURN NULL; END IF;
            ELSE
                IF jsonb_typeof(child)='string' AND octet_length(child #>> '{}'::text[])>max_bytes-total
                THEN RETURN NULL; END IF;
                size := octet_length(child::text);
            END IF;
            total := total + size;
            IF total>max_bytes THEN RETURN NULL; END IF;
        END LOOP;
    ELSE
        IF kind='string' AND octet_length(input #>> '{}'::text[])>max_bytes
        THEN RETURN NULL; END IF;
        total := octet_length(input::text);
    END IF;
    IF total > max_bytes THEN RETURN NULL; END IF;
    RETURN total;
END;
$function$;

-- Preserve the ordered polling frontier: an unavailable first item is an
-- explicit conflict, never a fabricated null, cursor advance or lease.
CREATE OR REPLACE FUNCTION hookstride_data.polling_payload_text_size(
    input jsonb, required boolean
) RETURNS integer
LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE SET search_path TO pg_catalog AS $function$
DECLARE
    size integer;
BEGIN
    size := hookstride_data.bounded_payload_text_size(input,1048576);
    IF size IS NULL AND required THEN
        RAISE EXCEPTION USING ERRCODE='HSP07',MESSAGE='stored polling payload unavailable';
    END IF;
    RETURN size;
END;
$function$;


CREATE TABLE IF NOT EXISTS hookstride_data.projects (
    id uuid PRIMARY KEY,
    active boolean NOT NULL DEFAULT true,
    monthly_limit bigint CHECK (monthly_limit >= 0)
);

-- Execution environment identity is additive. All existing and legacy
-- publisher inserts remain Production. Do not relax the constraint until
-- workspace accounting, authorization and execution isolation are complete.
ALTER TABLE hookstride_data.projects
    ADD COLUMN IF NOT EXISTS environment text NOT NULL DEFAULT 'production'
    CONSTRAINT go_project_environment_production_only CHECK (environment = 'production');

-- A NULL expiry identifies a project managed directly by the Go fixture.
ALTER TABLE hookstride_data.projects ADD COLUMN IF NOT EXISTS config_expires_at timestamptz;
ALTER TABLE hookstride_data.projects ADD COLUMN IF NOT EXISTS config_generation bigint
    NOT NULL DEFAULT 0 CHECK (config_generation >= 0);
-- A fresh exact publisher generation is required before Django can issue a
-- scoped event key. Old publishers increment config_generation but do not
-- attest this column, so a mixed deployment cannot advertise availability.
ALTER TABLE hookstride_data.projects
    ADD COLUMN IF NOT EXISTS scoped_event_key_generation bigint
    CHECK (scoped_event_key_generation IS NULL OR scoped_event_key_generation <= config_generation);
-- Separate generation: an older publisher cannot attest the wider capability.
ALTER TABLE hookstride_data.projects
    ADD COLUMN IF NOT EXISTS scoped_project_key_generation bigint
    CHECK (scoped_project_key_generation IS NULL OR scoped_project_key_generation <= config_generation);
ALTER TABLE hookstride_data.projects
    ADD COLUMN IF NOT EXISTS scoped_resource_key_generation bigint
    CHECK (scoped_resource_key_generation IS NULL OR scoped_resource_key_generation <= config_generation);
ALTER TABLE hookstride_data.projects ADD COLUMN IF NOT EXISTS log_retention_days integer NOT NULL DEFAULT 7
    CHECK (log_retention_days > 0);

CREATE TABLE IF NOT EXISTS hookstride_data.inbound_source_configs (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES hookstride_data.projects(id) ON DELETE CASCADE,
    config bytea NOT NULL,
    expires_at timestamptz NOT NULL
);

-- Publisher observation used by the dashboard's source lifecycle contract.
ALTER TABLE hookstride_data.inbound_source_configs
    ADD COLUMN IF NOT EXISTS control_revision timestamptz;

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

-- Legacy NULL grants retain existing semantics. Only the new scoped event
-- credential family is issuable; all other explicit grant combinations
-- remain fenced even though the authorization vocabulary is broader.
ALTER TABLE hookstride_data.api_keys ADD COLUMN IF NOT EXISTS scopes text[];
DO $scope_constraint$
BEGIN
    IF NOT EXISTS (
        SELECT FROM pg_constraint WHERE conrelid='hookstride_data.api_keys'::regclass
          AND conname='go_api_key_project_scopes_v2' AND convalidated
    ) THEN
        -- Keep the historical constraint name for old schema initializers.
        -- The second validated constraint attests this exact widened schema.
        ALTER TABLE hookstride_data.api_keys DROP CONSTRAINT IF EXISTS go_api_key_event_scopes_only;
        ALTER TABLE hookstride_data.api_keys
            ADD CONSTRAINT go_api_key_event_scopes_only CHECK (
               scopes IS NULL OR scopes IN (
                   ARRAY['events:read']::text[],
                   ARRAY['events:replay']::text[],
                   ARRAY['events:write']::text[],
                   ARRAY['metrics:read']::text[],
                   ARRAY['events:read','events:replay']::text[],
                   ARRAY['events:read','events:write']::text[],
                   ARRAY['events:read','metrics:read']::text[],
                   ARRAY['events:replay','events:write']::text[],
                   ARRAY['events:replay','metrics:read']::text[],
                   ARRAY['events:write','metrics:read']::text[],
                   ARRAY['events:read','events:replay','events:write']::text[],
                   ARRAY['events:read','events:replay','metrics:read']::text[],
                   ARRAY['events:read','events:write','metrics:read']::text[],
                   ARRAY['events:replay','events:write','metrics:read']::text[],
                   ARRAY['events:read','events:replay','events:write','metrics:read']::text[]
               )
            );
        ALTER TABLE hookstride_data.api_keys
            ADD CONSTRAINT go_api_key_project_scopes_v2 CHECK (
               scopes IS NULL OR scopes IN (
                   ARRAY['events:read']::text[],
                   ARRAY['events:replay']::text[],
                   ARRAY['events:write']::text[],
                   ARRAY['metrics:read']::text[],
                   ARRAY['events:read','events:replay']::text[],
                   ARRAY['events:read','events:write']::text[],
                   ARRAY['events:read','metrics:read']::text[],
                   ARRAY['events:replay','events:write']::text[],
                   ARRAY['events:replay','metrics:read']::text[],
                   ARRAY['events:write','metrics:read']::text[],
                   ARRAY['events:read','events:replay','events:write']::text[],
                   ARRAY['events:read','events:replay','metrics:read']::text[],
                   ARRAY['events:read','events:write','metrics:read']::text[],
                   ARRAY['events:replay','events:write','metrics:read']::text[],
                   ARRAY['events:read','events:replay','events:write','metrics:read']::text[]
               )
            );
    END IF;
    ALTER TABLE hookstride_data.api_keys DROP CONSTRAINT IF EXISTS go_api_key_legacy_scope_only;
END;
$scope_constraint$;

CREATE OR REPLACE FUNCTION hookstride_data.valid_project_scope_set(grants text[])
RETURNS boolean LANGUAGE sql IMMUTABLE SET search_path TO pg_catalog AS $function$
    SELECT CASE WHEN grants IS NULL THEN true
        WHEN array_ndims(grants) IS DISTINCT FROM 1 THEN false
        ELSE COALESCE(
            cardinality(grants) > 0 AND array_position(grants, NULL::text) IS NULL
            AND grants <@ ARRAY[
                'alerts:read', 'alerts:write', 'destinations:read', 'destinations:write',
                'events:read', 'events:replay', 'events:write', 'metrics:read', 'routes:read',
                'routes:write', 'sources:read', 'sources:write', 'usage:read'
            ]::text[]
            AND grants = (SELECT array_agg(DISTINCT item COLLATE "C" ORDER BY item COLLATE "C")
                          FROM unnest(grants) AS g(item)),
            false
        ) END;
$function$;

DO $resource_scope_constraint$
BEGIN
    IF NOT EXISTS (
        SELECT FROM pg_constraint WHERE conrelid='hookstride_data.api_keys'::regclass
          AND conname='go_api_key_project_scopes_v3' AND convalidated
    ) THEN
        -- Retain the previous marker names with the same widened exact guard
        -- so older readers can still issue only their own supported subset.
        ALTER TABLE hookstride_data.api_keys DROP CONSTRAINT IF EXISTS go_api_key_event_scopes_only;
        ALTER TABLE hookstride_data.api_keys DROP CONSTRAINT IF EXISTS go_api_key_project_scopes_v2;
        ALTER TABLE hookstride_data.api_keys
            ADD CONSTRAINT go_api_key_event_scopes_only
                CHECK (hookstride_data.valid_project_scope_set(scopes)),
            ADD CONSTRAINT go_api_key_project_scopes_v2
                CHECK (hookstride_data.valid_project_scope_set(scopes)),
            ADD CONSTRAINT go_api_key_project_scopes_v3
                CHECK (hookstride_data.valid_project_scope_set(scopes));
    END IF;
END;
$resource_scope_constraint$;

CREATE OR REPLACE FUNCTION hookstride_data.immutable_project_key_grants()
RETURNS trigger LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
BEGIN
    IF NEW.digest IS DISTINCT FROM OLD.digest OR NEW.project_id IS DISTINCT FROM OLD.project_id
       OR NEW.scopes IS DISTINCT FROM OLD.scopes THEN
        RAISE EXCEPTION 'Project key identity and grants are immutable'
            USING ERRCODE='23514', CONSTRAINT='immutable_project_key_grants';
    END IF;
    RETURN NEW;
END;
$function$;
DROP TRIGGER IF EXISTS immutable_project_key_grants ON hookstride_data.api_keys;
CREATE TRIGGER immutable_project_key_grants BEFORE UPDATE ON hookstride_data.api_keys
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.immutable_project_key_grants();

CREATE OR REPLACE FUNCTION hookstride_data.key_scope_allowed(grants text[], required_scope text)
RETURNS boolean LANGUAGE sql IMMUTABLE SET search_path TO pg_catalog AS $function$
    WITH catalog AS (
        SELECT ARRAY[
            'events:write', 'events:read', 'events:replay',
            'destinations:read', 'destinations:write', 'sources:read', 'sources:write',
            'routes:read', 'routes:write', 'metrics:read', 'alerts:read', 'alerts:write',
            'usage:read', 'secrets:rotate', 'transforms:write', 'events:bulk-replay', 'events:export',
            'destinations:test'
        ]::text[] AS allowed
    )
    SELECT CASE
        WHEN required_scope IS NULL OR NOT required_scope = ANY(allowed) THEN false
        WHEN grants IS NULL THEN true
        WHEN array_ndims(grants) IS DISTINCT FROM 1 THEN false
        ELSE COALESCE(
            cardinality(grants) > 0
            AND array_position(grants, NULL::text) IS NULL
            AND grants <@ allowed
            AND cardinality(grants) = (SELECT count(DISTINCT grant_name) FROM unnest(grants) AS g(grant_name))
            AND required_scope = ANY(grants),
            false
        )
    END
    FROM catalog;
$function$;

CREATE INDEX IF NOT EXISTS api_keys_active_project_idx
    ON hookstride_data.api_keys (project_id) WHERE revoked_at IS NULL;

CREATE TABLE IF NOT EXISTS hookstride_data.dashboard_read_keys (
    project_id uuid PRIMARY KEY REFERENCES hookstride_data.projects(id),
    digest bytea NOT NULL UNIQUE CHECK (octet_length(digest) = 32)
);

-- Separate delegated dashboard writes from both public API credentials and
-- dashboard history reads. A row binds the commissioned workspace, project,
-- ownership handoff and exact current configuration generation.
CREATE TABLE IF NOT EXISTS hookstride_data.dashboard_replay_keys (
    project_id uuid PRIMARY KEY REFERENCES hookstride_data.projects(id) ON DELETE CASCADE,
    workspace_id uuid NOT NULL,
    handoff_epoch uuid NOT NULL,
    generation bigint NOT NULL CHECK (generation >= 0),
    digest bytea NOT NULL UNIQUE CHECK (octet_length(digest) = 32),
    bulk_allowed boolean NOT NULL,
    expires_at timestamptz NOT NULL CHECK (isfinite(expires_at))
);
REVOKE ALL ON TABLE hookstride_data.dashboard_replay_keys FROM PUBLIC;

-- Keep the four-column contract for old init-schema binaries during rollback.
CREATE OR REPLACE VIEW hookstride_data.history_keys AS
    SELECT digest, project_id, expires_at, revoked_at FROM hookstride_data.api_keys
    UNION ALL
    SELECT digest, project_id, NULL::timestamptz, NULL::timestamptz
    FROM hookstride_data.dashboard_read_keys;

CREATE OR REPLACE VIEW hookstride_data.scoped_history_keys AS
    SELECT digest, project_id, expires_at, revoked_at, scopes FROM hookstride_data.api_keys
    UNION ALL
    SELECT digest, project_id, NULL::timestamptz, NULL::timestamptz,
           ARRAY['events:read', 'metrics:read']::text[]
    FROM hookstride_data.dashboard_read_keys;

CREATE TABLE IF NOT EXISTS hookstride_data.destinations (
    project_id uuid NOT NULL REFERENCES hookstride_data.projects(id),
    id uuid NOT NULL,
    active boolean NOT NULL DEFAULT true,
    PRIMARY KEY (project_id, id)
);

ALTER TABLE hookstride_data.destinations ADD COLUMN IF NOT EXISTS name text NOT NULL DEFAULT '';

-- Existing publishers omit transport. Keep the database HTTP-only until
-- every admission, routing and delivery worker can distinguish pull streams.
ALTER TABLE hookstride_data.destinations
    ADD COLUMN IF NOT EXISTS transport text NOT NULL DEFAULT 'http'
    CONSTRAINT go_destination_http_transport_only CHECK (transport = 'http');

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
    ELSIF NEW.scope ~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$' THEN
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

-- Older receipts have no trustworthy acceptance timestamp. Add the nullable
-- column without a default first so an upgrade never invents historic traffic.
-- Once the column exists, all new receipts (including old API binaries) get a
-- server-side transaction timestamp. Duplicate acceptance never rewrites it.
ALTER TABLE hookstride_data.inbound_receipts
    ADD COLUMN IF NOT EXISTS accepted_at timestamptz;
ALTER TABLE hookstride_data.inbound_receipts
    ALTER COLUMN accepted_at SET DEFAULT transaction_timestamp();

-- Scope the rolling source-volume read by project and source before time.
CREATE INDEX IF NOT EXISTS inbound_receipts_source_accepted_idx
    ON hookstride_data.inbound_receipts(project_id,source_id,accepted_at)
    WHERE accepted_at IS NOT NULL;

-- Persist the start of trustworthy volume observation; repeated schema
-- initialization must not reset the coverage window. This is not a quota ledger.
CREATE TABLE IF NOT EXISTS hookstride_data.inbound_volume_epoch (
    singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
INSERT INTO hookstride_data.inbound_volume_epoch(singleton) VALUES(true)
ON CONFLICT(singleton) DO NOTHING;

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
