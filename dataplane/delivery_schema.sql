ALTER TABLE hookstride_data.delivery_outbox
    ADD COLUMN IF NOT EXISTS scope_project uuid,
    ADD COLUMN IF NOT EXISTS scope_destination uuid,
    ADD COLUMN IF NOT EXISTS lease_token uuid,
    ADD COLUMN IF NOT EXISTS payload_contract_snapshot jsonb,
    ADD COLUMN IF NOT EXISTS completed_attempts integer NOT NULL DEFAULT 0;

-- Upgrade queued work created before the worker existed.
UPDATE hookstride_data.delivery_outbox o
SET scope_project = e.project_id, scope_destination = e.destination_id
FROM hookstride_data.events e
WHERE o.event_id = e.id AND (o.scope_project IS NULL OR o.scope_destination IS NULL);

ALTER TABLE hookstride_data.delivery_outbox
    ALTER COLUMN scope_project SET NOT NULL,
    ALTER COLUMN scope_destination SET NOT NULL;

CREATE INDEX IF NOT EXISTS delivery_outbox_scope_due_idx
    ON hookstride_data.delivery_outbox(scope_project, scope_destination, available_at, event_id);

CREATE INDEX IF NOT EXISTS delivery_outbox_project_due_idx
    ON hookstride_data.delivery_outbox(scope_project, available_at, event_id);

CREATE TABLE IF NOT EXISTS hookstride_data.destination_delivery (
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    config bytea NOT NULL,
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (project_id, destination_id),
    FOREIGN KEY (project_id, destination_id) REFERENCES hookstride_data.destinations(project_id, id)
);

CREATE TABLE IF NOT EXISTS hookstride_data.delivery_attempts (
    event_id uuid NOT NULL REFERENCES hookstride_data.events(id),
    attempt_number integer NOT NULL CHECK (attempt_number > 0),
    finished_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    http_status smallint,
    outcome text NOT NULL CHECK (outcome IN ('delivered', 'retry', 'failed')),
    event_age_ms bigint NOT NULL CHECK (event_age_ms >= 0),
    internal_pre_dispatch_us bigint NOT NULL CHECK (internal_pre_dispatch_us >= 0),
    receiver_response_us bigint CHECK (receiver_response_us >= 0),
    PRIMARY KEY (event_id, attempt_number)
);

-- Receiver-controlled text and keys are never retained. The restricted
-- worker can insert only the fixed diagnostic vocabulary even if an older
-- reader or malformed writer tries to supply arbitrary JSON.
CREATE OR REPLACE FUNCTION hookstride_data.valid_response_body_excerpt(excerpt jsonb)
RETURNS boolean LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog AS $$
DECLARE field record;
BEGIN
    -- A malformed historical row must not force expansion of a large
    -- stored JSON value. Check storage and exact safe fields before rendering.
    IF excerpt IS NULL OR pg_column_size(excerpt) > 1024 THEN
        RETURN false;
    END IF;
    IF jsonb_typeof(excerpt) <> 'object' OR excerpt = '{}'::jsonb THEN
        RETURN false;
    END IF;
    FOR field IN SELECT key, value FROM jsonb_each(excerpt) LOOP
        IF field.key NOT IN ('ok','success','retryable','status','code','error','error_code','message')
           OR pg_column_size(field.value) > 96 THEN
            RETURN false;
        END IF;
        IF jsonb_typeof(field.value) = 'string' AND field.value #>> '{}' IN (
            '[REDACTED]','ok','success','accepted','error','failed','rejected','bad_request',
            'invalid_request','unauthorized','forbidden','not_found','conflict','duplicate',
            'rate_limited','rate_limit_exceeded','too_many_requests','timeout','unavailable',
            'service_unavailable','internal_server_error'
        ) THEN
            CONTINUE;
        END IF;
        IF field.key IN ('ok','success','retryable') AND jsonb_typeof(field.value) = 'boolean' THEN
            CONTINUE;
        END IF;
        IF field.key IN ('status','code','error_code') AND jsonb_typeof(field.value) = 'number' THEN
            IF field.value::numeric BETWEEN 100 AND 599 AND scale(field.value::numeric) = 0 THEN
                CONTINUE;
            END IF;
        END IF;
        RETURN false;
    END LOOP;
    RETURN octet_length(excerpt::text) <= 512;
END;
$$;

-- The same fixed vocabulary protects Go's direct reads and both export
-- audiences even if a malformed row predates a NOT VALID constraint. Null
-- means absent or untrusted evidence, never an observed empty body.
CREATE OR REPLACE FUNCTION hookstride_data.safe_response_body_state(
    status_code smallint, body_state text, excerpt jsonb
) RETURNS text LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog AS $$
BEGIN
    IF body_state IS NULL OR status_code IS NULL OR status_code NOT BETWEEN 100 AND 599 THEN
        RETURN NULL;
    END IF;
    IF body_state IN ('empty','over_budget','unreadable','unsupported_content','invalid_json','redacted') THEN
        IF excerpt IS NULL THEN
            RETURN body_state;
        END IF;
        RETURN NULL;
    END IF;
    IF body_state NOT IN ('redacted_json','safe_text') OR NOT hookstride_data.valid_response_body_excerpt(excerpt) THEN
        RETURN NULL;
    END IF;
    IF body_state = 'safe_text' THEN
        IF excerpt = jsonb_build_object('message',excerpt->>'message')
           AND excerpt->>'message' <> '[REDACTED]' THEN
            RETURN body_state;
        END IF;
        RETURN NULL;
    END IF;
    RETURN body_state;
END;
$$;

ALTER TABLE hookstride_data.delivery_attempts
    ADD COLUMN IF NOT EXISTS due_wait_ms bigint CHECK (due_wait_ms >= 0),
    ADD COLUMN IF NOT EXISTS failure_type text,
    ADD COLUMN IF NOT EXISTS dispatch_duration_us bigint CHECK (dispatch_duration_us >= 0),
    ADD COLUMN IF NOT EXISTS observed_dns_us bigint CHECK (observed_dns_us >= 0),
    ADD COLUMN IF NOT EXISTS observed_connect_us bigint CHECK (observed_connect_us >= 0),
    ADD COLUMN IF NOT EXISTS observed_tls_us bigint CHECK (observed_tls_us >= 0),
    ADD COLUMN IF NOT EXISTS request_signing_protocol text CHECK (request_signing_protocol IN ('hookstride_hmac','standard_webhooks')),
    ADD COLUMN IF NOT EXISTS request_header_evidence jsonb,
    ADD COLUMN IF NOT EXISTS response_header_evidence jsonb,
    ADD COLUMN IF NOT EXISTS response_body_excerpt jsonb,
    ADD COLUMN IF NOT EXISTS response_body_state text;

-- Existing historical rows get two NULLs. Do not scan a live attempt table
-- under the schema install lock; NOT VALID constraints still reject every
-- subsequent invalid insert/update.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_constraint
        WHERE conrelid='hookstride_data.delivery_attempts'::regclass
          AND conname='delivery_attempt_response_excerpt_safe') THEN
        ALTER TABLE hookstride_data.delivery_attempts ADD CONSTRAINT delivery_attempt_response_excerpt_safe
            CHECK (response_body_excerpt IS NULL OR hookstride_data.valid_response_body_excerpt(response_body_excerpt))
            NOT VALID;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_constraint
        WHERE conrelid='hookstride_data.delivery_attempts'::regclass
          AND conname='delivery_attempt_response_state_safe') THEN
        ALTER TABLE hookstride_data.delivery_attempts ADD CONSTRAINT delivery_attempt_response_state_safe
            CHECK (
                (response_body_state IS NULL AND response_body_excerpt IS NULL)
                OR hookstride_data.safe_response_body_state(http_status,response_body_state,response_body_excerpt) IS NOT NULL
            ) NOT VALID;
    END IF;
END;
$$;

-- Optional transactional wake-up hint. The outbox remains the durable source
-- of truth. One statement-level notification (not one per event) also covers
-- bulk intake, replay and inbound acceptance. No event data leaves the table.
CREATE OR REPLACE FUNCTION hookstride_data.notify_delivery_ready()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF current_setting('hookstride.delivery_wakeup', true) = 'on' THEN
        PERFORM pg_notify('hookstride_delivery_ready', '');
    END IF;
    RETURN NULL;
END;
$$;
CREATE OR REPLACE TRIGGER delivery_outbox_wakeup
AFTER INSERT ON hookstride_data.delivery_outbox
FOR EACH STATEMENT EXECUTE FUNCTION hookstride_data.notify_delivery_ready();

-- Shared destination health state; no payloads or credentials are stored.
CREATE TABLE IF NOT EXISTS hookstride_data.destination_circuits (
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    generation bigint NOT NULL DEFAULT 0,
    failures integer NOT NULL DEFAULT 0,
    open_until timestamptz,
    probe_token uuid,
    probe_until timestamptz,
    PRIMARY KEY (project_id, destination_id),
    FOREIGN KEY (project_id, destination_id)
        REFERENCES hookstride_data.destinations(project_id, id) ON DELETE CASCADE,
    CHECK (failures >= 0),
    CHECK ((probe_token IS NULL) = (probe_until IS NULL))
);

CREATE TABLE IF NOT EXISTS hookstride_data.destination_permits (
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    lease_token uuid PRIMARY KEY,
    expires_at timestamptz NOT NULL,
    FOREIGN KEY (project_id, destination_id)
        REFERENCES hookstride_data.destinations(project_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS destination_permits_scope_idx
    ON hookstride_data.destination_permits(project_id,destination_id,expires_at);

ALTER TABLE hookstride_data.destination_circuits
    ADD COLUMN IF NOT EXISTS recovery_failures integer NOT NULL DEFAULT 0 CHECK (recovery_failures BETWEEN 0 AND 5);

-- Separate coordination rows from intake's destination configuration locks.
CREATE TABLE IF NOT EXISTS hookstride_data.destination_dispatch_limits (
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    concurrency integer NOT NULL DEFAULT 2 CHECK (concurrency BETWEEN 1 AND 8),
    successes integer NOT NULL DEFAULT 0 CHECK (successes BETWEEN 0 AND 15),
    generation bigint NOT NULL DEFAULT 0,
    blocked_until timestamptz,
    PRIMARY KEY (project_id,destination_id),
    FOREIGN KEY (project_id,destination_id)
        REFERENCES hookstride_data.destinations(project_id,id) ON DELETE CASCADE
);
ALTER TABLE hookstride_data.destination_permits
    ADD COLUMN IF NOT EXISTS generation bigint NOT NULL DEFAULT 0;

-- Durable observations for a private, project-scoped notification consumer.
-- Per-project sequence allocation is transactional, so a later committed
-- observation cannot hide an earlier uncommitted sequence from polling.
CREATE TABLE IF NOT EXISTS hookstride_data.recovery_notice_sequences (
    project_id uuid PRIMARY KEY REFERENCES hookstride_data.projects(id) ON DELETE CASCADE,
    last_sequence bigint NOT NULL CHECK (last_sequence > 0)
);
CREATE TABLE IF NOT EXISTS hookstride_data.recovery_notices (
    project_id uuid NOT NULL,
    sequence bigint NOT NULL CHECK (sequence > 0),
    destination_id uuid NOT NULL,
    generation bigint NOT NULL CHECK (generation > 0),
    kind text NOT NULL CHECK (kind IN ('circuit_opened','circuit_closed','delivery_recovered')),
    observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (project_id,sequence),
    UNIQUE (project_id,destination_id,generation),
    FOREIGN KEY (project_id,destination_id)
        REFERENCES hookstride_data.destinations(project_id,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS recovery_notices_expiry_idx
    ON hookstride_data.recovery_notices(project_id,observed_at,sequence);

-- Permit terminal failures in the same project sequence while retaining the
-- existing uniqueness fence for circuit transitions.
ALTER TABLE hookstride_data.recovery_notices ADD COLUMN IF NOT EXISTS event_id uuid;
ALTER TABLE hookstride_data.recovery_notices ALTER COLUMN generation DROP NOT NULL;
DO $migration$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'hookstride_data.recovery_notices'::regclass
          AND conname = 'recovery_notice_scope'
    ) THEN
        ALTER TABLE hookstride_data.recovery_notices
            DROP CONSTRAINT IF EXISTS recovery_notices_kind_check;
        ALTER TABLE hookstride_data.recovery_notices
            ADD CONSTRAINT recovery_notice_scope CHECK (
                (kind IN ('circuit_opened','circuit_closed','delivery_recovered')
                    AND generation IS NOT NULL AND event_id IS NULL)
                OR (kind = 'terminal_failure' AND generation IS NULL AND event_id IS NOT NULL)
            );
    END IF;
END;
$migration$;
CREATE UNIQUE INDEX IF NOT EXISTS recovery_notice_terminal_event_idx
    ON hookstride_data.recovery_notices(project_id,event_id) WHERE event_id IS NOT NULL;

-- Keep replay state on the original metered event and retain it only as long
-- as that event. No new billable event is created.
ALTER TABLE hookstride_data.events
    ADD COLUMN IF NOT EXISTS recovery_policy bytea,
    ADD COLUMN IF NOT EXISTS recovery_snapshot jsonb,
    ADD COLUMN IF NOT EXISTS recovery_failed_at timestamptz,
    ADD COLUMN IF NOT EXISTS recovery_due_at timestamptz,
    ADD COLUMN IF NOT EXISTS recovery_replayed_at timestamptz,
    ADD COLUMN IF NOT EXISTS recovery_replay_count smallint NOT NULL DEFAULT 0;
-- Existing rows receive the known-safe default. Enforce bounds on all writes
-- without forcing a full retained-events scan under the schema migration lock.
DO $migration$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'hookstride_data.events'::regclass
          AND conname = 'events_recovery_replay_count_bounds'
    ) THEN
        ALTER TABLE hookstride_data.events
            ADD CONSTRAINT events_recovery_replay_count_bounds
            CHECK (recovery_replay_count BETWEEN 0 AND 10) NOT VALID;
    END IF;
END;
$migration$;
-- Older workers recorded only recovery_replayed_at. Keep that marker as an
-- independent exclusion for the current one-replay policy, and treat it as
-- at least one consumed replay for any later configurable-cap calculation.
-- Do not scan and rewrite retained event payload rows for this migration.
ALTER TABLE hookstride_data.delivery_outbox
    ADD COLUMN IF NOT EXISTS auto_replay_policy bytea;
-- Configuration sync atomically projects the same opaque policy identity it
-- authenticates inside the encrypted delivery configuration.
ALTER TABLE hookstride_data.destination_delivery
    ADD COLUMN IF NOT EXISTS auto_replay_policy bytea,
    ADD COLUMN IF NOT EXISTS auto_replay_config_digest bytea,
    ADD COLUMN IF NOT EXISTS auto_replay_activated_at timestamptz;
CREATE INDEX IF NOT EXISTS events_auto_replay_candidate_idx
    ON hookstride_data.events(project_id,destination_id,recovery_policy,recovery_failed_at,id)
    WHERE recovery_replayed_at IS NULL AND recovery_failed_at IS NOT NULL AND status='failed';
CREATE INDEX IF NOT EXISTS events_project_replayed_from_idx
    ON hookstride_data.events(project_id,replayed_from) WHERE replayed_from IS NOT NULL;
