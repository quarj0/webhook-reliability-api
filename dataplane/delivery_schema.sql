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

ALTER TABLE hookstride_data.delivery_attempts
    ADD COLUMN IF NOT EXISTS due_wait_ms bigint CHECK (due_wait_ms >= 0),
    ADD COLUMN IF NOT EXISTS failure_type text,
    ADD COLUMN IF NOT EXISTS dispatch_duration_us bigint CHECK (dispatch_duration_us >= 0),
    ADD COLUMN IF NOT EXISTS observed_dns_us bigint CHECK (observed_dns_us >= 0),
    ADD COLUMN IF NOT EXISTS observed_connect_us bigint CHECK (observed_connect_us >= 0),
    ADD COLUMN IF NOT EXISTS observed_tls_us bigint CHECK (observed_tls_us >= 0),
    ADD COLUMN IF NOT EXISTS request_signing_protocol text CHECK (request_signing_protocol IN ('hookstride_hmac','standard_webhooks')),
    ADD COLUMN IF NOT EXISTS request_header_evidence jsonb,
    ADD COLUMN IF NOT EXISTS response_header_evidence jsonb;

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

-- Customer settings are published separately from the mutable operational row.
-- No backfill: destinations without a policy inherit the default protections.
CREATE TABLE IF NOT EXISTS hookstride_data.destination_delivery_policies (
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    handoff_epoch uuid NOT NULL,
    revision bigint NOT NULL CHECK (revision > 0),
    mode text,
    max_concurrency integer,
    requests integer,
    period_seconds integer,
    burst integer,
    applied_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(project_id,destination_id),
    FOREIGN KEY(project_id,destination_id)
        REFERENCES hookstride_data.destinations(project_id,id) ON DELETE CASCADE,
    CHECK ((mode IS NULL AND max_concurrency IS NULL) OR
           (mode IS NOT NULL AND mode IN ('fixed','adaptive') AND
            max_concurrency IS NOT NULL AND max_concurrency BETWEEN 1 AND 8)),
    CHECK ((requests IS NULL AND period_seconds IS NULL AND burst IS NULL) OR
           (requests IS NOT NULL AND period_seconds IS NOT NULL AND burst IS NOT NULL AND
            period_seconds IN (1,60) AND requests BETWEEN 1 AND period_seconds * 1000 AND
            burst BETWEEN 1 AND LEAST(8, requests)))
);
ALTER TABLE hookstride_data.destination_dispatch_limits
    ADD COLUMN IF NOT EXISTS next_send_at timestamptz,
    ADD COLUMN IF NOT EXISTS rate_interval_us bigint,
    ADD COLUMN IF NOT EXISTS policy_revision bigint NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS policy_handoff uuid;

-- Fail closed on an old binary after publishing a custom policy. Ordinary
-- inherited queues are compatible. This guards only new claims, not finishing
-- or releasing existing work or any ingestion/quota transaction.
CREATE OR REPLACE FUNCTION hookstride_data.check_dispatch_policy_claim_version()
RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog
AS $dispatch$
BEGIN
    IF NEW.lease_token IS NOT NULL
       AND NEW.lease_token IS DISTINCT FROM OLD.lease_token
       AND COALESCE(current_setting('hookstride.dispatch_policy_contract', true), '') <> '1'
       AND EXISTS (
          SELECT 1 FROM hookstride_data.destination_delivery_policies pol
          WHERE (pol.project_id,pol.destination_id)=(OLD.scope_project,OLD.scope_destination)
            AND (pol.mode IS NOT NULL OR pol.requests IS NOT NULL)
       ) THEN
        RAISE EXCEPTION 'Delivery policy requires a compatible worker' USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$dispatch$;
REVOKE ALL ON FUNCTION hookstride_data.check_dispatch_policy_claim_version() FROM PUBLIC;
CREATE OR REPLACE TRIGGER outbox_dispatch_policy_claim_version
BEFORE UPDATE OF lease_token ON hookstride_data.delivery_outbox
FOR EACH ROW EXECUTE FUNCTION hookstride_data.check_dispatch_policy_claim_version();

-- Restricted delivery workers already need the project authority lock for
-- normal claim mutation triggers. Take the same lock before a policy read
-- without granting write privileges on projects or delivery policy records.
CREATE OR REPLACE FUNCTION hookstride_data.lock_destination_dispatch_authority(scoped_project uuid)
RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog
AS $dispatch$
DECLARE
    election uuid;
BEGIN
    SELECT p.delivery_authority_handoff_epoch INTO election
    FROM hookstride_data.projects p
    WHERE p.id=scoped_project AND p.active AND p.environment='production'
      AND p.config_expires_at>clock_timestamp() AND p.delivery_authority_handoff_epoch IS NOT NULL
      AND ((p.delivery_authority_login=session_user::regrole::oid
            AND current_setting('hookstride.delivery_epoch', true)=p.delivery_authority_epoch::text)
           OR session_user::regrole::oid=(
               SELECT relowner FROM pg_class WHERE oid='hookstride_data.delivery_outbox'::regclass))
    FOR SHARE;
    RETURN election;
END;
$dispatch$;
REVOKE ALL ON FUNCTION hookstride_data.lock_destination_dispatch_authority(uuid) FROM PUBLIC;

-- The event is the durable acceptance record, including unfunded holds that
-- have no outbox row yet. Lease claims and same-ID recovery always read these
-- original arguments rather than resolving a new policy while requeueing.
ALTER TABLE hookstride_data.destinations ADD COLUMN IF NOT EXISTS retry_receiver_sha256 bytea
    CHECK (retry_receiver_sha256 IS NULL OR octet_length(retry_receiver_sha256)=32);
ALTER TABLE hookstride_data.destination_delivery_policies ADD COLUMN IF NOT EXISTS retry_policy jsonb;
ALTER TABLE hookstride_data.events
    ADD COLUMN IF NOT EXISTS retry_snapshot jsonb,
    ADD COLUMN IF NOT EXISTS retry_policy_revision bigint CHECK (retry_policy_revision>=0),
    ADD COLUMN IF NOT EXISTS retry_receiver_sha256 bytea
        CHECK (retry_receiver_sha256 IS NULL OR octet_length(retry_receiver_sha256)=32),
    ADD COLUMN IF NOT EXISTS terminal_reason text
        CHECK (terminal_reason IN ('permanent_receiver_response','retry_exhausted','retry_age_exhausted','egress_policy')),
    ADD COLUMN IF NOT EXISTS dispatch_block_reason text
        CHECK (dispatch_block_reason IN ('retry_policy_unavailable','receiver_identity_changed'));

CREATE OR REPLACE FUNCTION hookstride_data.valid_destination_retry_policy(value jsonb)
RETURNS boolean LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog
AS $retry$
DECLARE
    mode text;
    keys int;
    delay jsonb;
    seconds int;
    previous int := 0;
    total int := 0;
BEGIN
    IF value IS NULL THEN RETURN true; END IF;
    IF jsonb_typeof(value) IS DISTINCT FROM 'object' THEN RETURN false; END IF;
    mode := value->>'mode';
    SELECT count(*) INTO keys FROM jsonb_object_keys(value);
    IF mode IN ('standard','extended') THEN RETURN keys=1; END IF;
    IF mode IS DISTINCT FROM 'custom' OR keys<>4
        OR jsonb_typeof(value->'max_attempts') IS DISTINCT FROM 'number'
        OR jsonb_typeof(value->'max_age_seconds') IS DISTINCT FROM 'number'
        OR jsonb_typeof(value->'delays_seconds') IS DISTINCT FROM 'array'
        OR value->>'max_attempts' !~ '^[0-9]{1,2}$'
        OR value->>'max_age_seconds' !~ '^[0-9]{1,6}$'
    THEN RETURN false; END IF;
    IF jsonb_array_length(value->'delays_seconds') NOT BETWEEN 1 AND 31
       OR (value->>'max_attempts')::int <> 1+jsonb_array_length(value->'delays_seconds')
    THEN RETURN false; END IF;
    FOR delay IN SELECT jsonb_array_elements(value->'delays_seconds') LOOP
        IF jsonb_typeof(delay) <> 'number' OR delay::text !~ '^[0-9]{1,5}$'
        THEN RETURN false; END IF;
        seconds := delay::text::int;
        IF seconds NOT BETWEEN 1 AND 86400 OR seconds<previous THEN RETURN false; END IF;
        previous := seconds;
        total := total+seconds;
    END LOOP;
    RETURN (value->>'max_age_seconds')::int BETWEEN total AND 604800;
END;
$retry$;
DO $retry_constraints$
BEGIN
    IF NOT EXISTS (
       SELECT 1 FROM pg_constraint WHERE conrelid='hookstride_data.destination_delivery_policies'::regclass
         AND conname='destination_retry_policy_v1'
    ) THEN
        ALTER TABLE hookstride_data.destination_delivery_policies
            ADD CONSTRAINT destination_retry_policy_v1
            CHECK (hookstride_data.valid_destination_retry_policy(retry_policy));
    END IF;
END;
$retry_constraints$;

ALTER TABLE hookstride_data.destinations
    ADD COLUMN IF NOT EXISTS retry_receiver_generation bigint NOT NULL DEFAULT 0
        CHECK (retry_receiver_generation>=0);
ALTER TABLE hookstride_data.events
    ADD COLUMN IF NOT EXISTS retry_receiver_generation bigint CHECK (retry_receiver_generation>0),
    ADD COLUMN IF NOT EXISTS disposition_receiver_sha256 bytea
        CHECK (disposition_receiver_sha256 IS NULL OR octet_length(disposition_receiver_sha256)=32),
    ADD COLUMN IF NOT EXISTS disposition_receiver_generation bigint CHECK (disposition_receiver_generation>0);

CREATE OR REPLACE FUNCTION hookstride_data.capture_event_retry_snapshot()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog
AS $retry$
DECLARE
    outbound record;
BEGIN
    NEW.retry_snapshot := NULL;
    NEW.retry_policy_revision := NULL;
    NEW.retry_receiver_sha256 := NULL;
    NEW.retry_receiver_generation := NULL;
    NEW.disposition_receiver_sha256 := NULL;
    NEW.disposition_receiver_generation := NULL;
    NEW.terminal_reason := NULL;
    NEW.dispatch_block_reason := NULL;
    SELECT d.retry_receiver_sha256 AS receiver, d.retry_receiver_generation,
           q.retry_policy AS retry, q.revision,
           q.handoff_epoch::text AS policy_handoff, to_jsonb(p)->>'delivery_authority_handoff_epoch' AS handoff
      INTO outbound
    FROM hookstride_data.destinations d
    JOIN hookstride_data.projects p ON p.id=d.project_id
    LEFT JOIN hookstride_data.destination_delivery_policies q
           ON (q.project_id,q.destination_id)=(d.project_id,d.id)
    WHERE (d.project_id,d.id)=(NEW.project_id,NEW.destination_id) AND d.transport='http';
    IF NOT FOUND THEN RETURN NEW; END IF;
    IF outbound.retry IS NOT NULL AND (
        outbound.receiver IS NULL OR outbound.handoff IS NULL
        OR outbound.policy_handoff IS DISTINCT FROM outbound.handoff
    ) THEN
        RAISE EXCEPTION 'Destination retry policy authority unavailable' USING ERRCODE='55000';
    END IF;
    -- A rolled-forward scoped receiver is required before sealing new policy.
    -- Unprovisioned legacy fixtures/queues retain their R2 deployment profile.
    IF outbound.receiver IS NOT NULL THEN
        NEW.retry_snapshot := jsonb_build_object('version',1,'mode','standard')
            || COALESCE(outbound.retry,'{}'::jsonb);
        NEW.retry_policy_revision := CASE WHEN outbound.policy_handoff=outbound.handoff
            THEN COALESCE(outbound.revision,0) ELSE 0 END;
        NEW.retry_receiver_sha256 := outbound.receiver;
        NEW.retry_receiver_generation := NULLIF(outbound.retry_receiver_generation,0);
    END IF;
    RETURN NEW;
END;
$retry$;
REVOKE ALL ON FUNCTION hookstride_data.capture_event_retry_snapshot() FROM PUBLIC;
CREATE OR REPLACE TRIGGER event_capture_retry_snapshot
BEFORE INSERT ON hookstride_data.events FOR EACH ROW
EXECUTE FUNCTION hookstride_data.capture_event_retry_snapshot();

CREATE OR REPLACE FUNCTION hookstride_data.retain_event_retry_snapshot()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog
AS $retry$
BEGIN
    IF (NEW.retry_snapshot, NEW.retry_policy_revision, NEW.retry_receiver_sha256, NEW.retry_receiver_generation)
       IS DISTINCT FROM
           (OLD.retry_snapshot, OLD.retry_policy_revision, OLD.retry_receiver_sha256, OLD.retry_receiver_generation) THEN
        RAISE EXCEPTION 'Accepted retry snapshot is immutable' USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$retry$;
CREATE OR REPLACE TRIGGER event_retain_retry_snapshot
BEFORE UPDATE OF retry_snapshot,retry_policy_revision,retry_receiver_sha256,retry_receiver_generation ON hookstride_data.events
FOR EACH ROW EXECUTE FUNCTION hookstride_data.retain_event_retry_snapshot();

-- A previous binary must not send a row whose exact retry contract and
-- receiver it cannot honor, even after the customer clears an override.
CREATE OR REPLACE FUNCTION hookstride_data.require_retry_snapshot_worker()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog
AS $retry$
BEGIN
    IF NEW.lease_token IS NOT NULL AND NEW.lease_token IS DISTINCT FROM OLD.lease_token
       AND COALESCE(current_setting('hookstride.retry_snapshot_contract', true),'')<>'1'
       AND EXISTS (SELECT 1 FROM hookstride_data.events
         WHERE id=OLD.event_id AND project_id=OLD.scope_project
           AND destination_id=OLD.scope_destination AND retry_snapshot IS NOT NULL) THEN
        RAISE EXCEPTION 'Delivery retry snapshot requires a compatible worker' USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$retry$;
REVOKE ALL ON FUNCTION hookstride_data.require_retry_snapshot_worker() FROM PUBLIC;
CREATE OR REPLACE TRIGGER outbox_retry_snapshot_compatibility
BEFORE UPDATE OF lease_token ON hookstride_data.delivery_outbox
FOR EACH ROW EXECUTE FUNCTION hookstride_data.require_retry_snapshot_worker();

-- The receiver generation changes only with its actual URL fingerprint, not
-- with a credential refresh, policy-only edit or a pause. Keep the accepted
-- identity immutable and any explicit disposition separately auditable.


CREATE OR REPLACE FUNCTION hookstride_data.advance_delivery_receiver_identity()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog
AS $receiver$
BEGIN
    IF NEW.retry_receiver_sha256 IS DISTINCT FROM OLD.retry_receiver_sha256
       OR (NEW.retry_receiver_sha256 IS NOT NULL AND OLD.retry_receiver_generation=0) THEN
        NEW.retry_receiver_generation := OLD.retry_receiver_generation+1;
    ELSE
        NEW.retry_receiver_generation := OLD.retry_receiver_generation;
    END IF;
    RETURN NEW;
END;
$receiver$;
CREATE OR REPLACE TRIGGER delivery_receiver_identity_revision
BEFORE UPDATE OF retry_receiver_sha256,retry_receiver_generation ON hookstride_data.destinations
FOR EACH ROW EXECUTE FUNCTION hookstride_data.advance_delivery_receiver_identity();

CREATE TABLE IF NOT EXISTS hookstride_data.receiver_disposition_receipts (
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    handoff_epoch uuid NOT NULL,
    event_id uuid NOT NULL REFERENCES hookstride_data.events(id) ON DELETE CASCADE,
    request_id uuid NOT NULL,
    receiver_generation bigint NOT NULL CHECK(receiver_generation>0),
    action text NOT NULL CHECK(action IN ('retarget','discard')),
    completed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(project_id,destination_id,event_id,request_id),
    FOREIGN KEY(project_id,destination_id)
        REFERENCES hookstride_data.destinations(project_id,id) ON DELETE CASCADE
);
REVOKE ALL ON hookstride_data.receiver_disposition_receipts FROM PUBLIC;

DO $receiver_check$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_constraint WHERE conrelid='hookstride_data.events'::regclass
          AND conname='events_terminal_reason_check'
          AND pg_get_constraintdef(oid) NOT LIKE '%receiver_change_discarded%'
    ) THEN
        ALTER TABLE hookstride_data.events DROP CONSTRAINT events_terminal_reason_check;
        ALTER TABLE hookstride_data.events ADD CONSTRAINT events_terminal_reason_check
            CHECK (terminal_reason IN ('permanent_receiver_response','retry_exhausted',
                'retry_age_exhausted','egress_policy','receiver_change_discarded')) NOT VALID;
    END IF;
END;
$receiver_check$;

-- This is not a project credential or public Go write route. Only the same
-- existing fleet publisher (database owner), after a locked source role and
-- session check, may call this exact operation. Never re-create an outbox row.
CREATE OR REPLACE FUNCTION hookstride_data.apply_receiver_disposition(
    wanted_project uuid, wanted_workspace uuid, wanted_handoff uuid, wanted_destination uuid,
    wanted_event uuid, wanted_request uuid, wanted_action text, wanted_generation bigint,
    wanted_digest bytea, wanted_auth text, wanted_deadline timestamptz
) RETURNS text LANGUAGE plpgsql SET search_path=pg_catalog
AS $receiver$
DECLARE
    existing record;
    destination_row record;
    job record;
    accepted record;
    expected_auth text;
    frozen jsonb;
    tries int;
    age_seconds int;
BEGIN
    IF session_user::regrole::oid <> (
        SELECT relowner FROM pg_class WHERE oid='hookstride_data.projects'::regclass
    ) THEN
        RAISE insufficient_privilege USING MESSAGE='Receiver disposition is publisher-only';
    END IF;
    IF wanted_action IS NULL OR wanted_action NOT IN ('retarget','discard')
       OR wanted_generation IS NULL OR wanted_generation<1 OR wanted_digest IS NULL
       OR octet_length(wanted_digest)<>32 OR wanted_auth IS NULL
       OR wanted_auth NOT IN ('signed','bearer','api_key') THEN
        RETURN 'conflict';
    END IF;
    IF NOT pg_try_advisory_xact_lock(hashtextextended(
        'hookstride:receiver-disposition:v1:'||wanted_project::text||':'||wanted_event::text, 0
    )) THEN
        RETURN 'busy';
    END IF;
    SELECT action,receiver_generation,workspace_id,handoff_epoch INTO existing
    FROM hookstride_data.receiver_disposition_receipts
    WHERE (project_id,destination_id,event_id,request_id)=
          (wanted_project,wanted_destination,wanted_event,wanted_request);
    IF FOUND THEN
        IF (existing.workspace_id,existing.handoff_epoch) IS DISTINCT FROM (wanted_workspace,wanted_handoff) THEN
            RETURN 'scope_changed';
        END IF;
        IF existing.action=wanted_action AND existing.receiver_generation=wanted_generation THEN
            RETURN 'applied';
        END IF;
        RETURN 'conflict';
    END IF;
    PERFORM 1 FROM hookstride_data.projects p
    JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
    WHERE p.id=wanted_project AND w.workspace_id=wanted_workspace
      AND p.delivery_authority_handoff_epoch=wanted_handoff
      AND p.active AND p.environment='production' AND p.config_expires_at>clock_timestamp()
    FOR SHARE OF p;
    IF NOT FOUND THEN RETURN 'scope_changed'; END IF;
    SELECT active,retry_receiver_generation,retry_receiver_sha256 INTO destination_row
    FROM hookstride_data.destinations
    WHERE project_id=wanted_project AND id=wanted_destination AND transport='http';
    IF NOT FOUND OR destination_row.retry_receiver_generation<>wanted_generation
       OR destination_row.retry_receiver_sha256 IS DISTINCT FROM wanted_digest THEN
        RETURN 'receiver_changed';
    END IF;
    SELECT lease_token,available_at,completed_attempts,payload_contract_snapshot INTO job
    FROM hookstride_data.delivery_outbox
    WHERE (event_id,scope_project,scope_destination)=(wanted_event,wanted_project,wanted_destination)
    FOR UPDATE NOWAIT;
    IF NOT FOUND THEN RETURN 'not_held'; END IF;
    IF job.lease_token IS NOT NULL AND job.available_at>clock_timestamp() THEN RETURN 'busy'; END IF;
    SELECT status,dispatch_block_reason,retry_snapshot,retry_receiver_sha256,created_at,
           coalesce(disposition_receiver_sha256,retry_receiver_sha256) AS bound_receiver,
           coalesce(disposition_receiver_generation,retry_receiver_generation,0) AS bound_generation
      INTO accepted
    FROM hookstride_data.events
    WHERE (id,project_id,destination_id)=(wanted_event,wanted_project,wanted_destination)
    FOR UPDATE NOWAIT;
    IF NOT FOUND OR accepted.status NOT IN ('pending','delivering')
       OR accepted.dispatch_block_reason IS DISTINCT FROM 'receiver_identity_changed'
       OR accepted.retry_snapshot IS NULL OR accepted.retry_receiver_sha256 IS NULL
       OR (accepted.bound_receiver=wanted_digest
           AND accepted.bound_generation IN (0,wanted_generation)) THEN
        RETURN 'not_held';
    END IF;
    IF wanted_deadline IS NULL OR wanted_deadline<=clock_timestamp() THEN
        RETURN 'confirmation_expired';
    END IF;
    IF wanted_action='retarget' THEN
        IF NOT destination_row.active THEN RETURN 'receiver_paused'; END IF;
        frozen := job.payload_contract_snapshot;
        -- Legacy jobs with no explicit frozen wire contract cannot be sent
        -- to a different receiver. A past signature or status is not body proof.
        IF frozen IS NULL THEN RETURN 'wire_contract_unproven'; END IF;
        IF jsonb_typeof(frozen) IS DISTINCT FROM 'object'
           OR NOT (frozen ? 'contract' AND frozen ? 'auth_mode') THEN
            RETURN 'wire_contract_unproven';
        END IF;
        expected_auth := coalesce(nullif(frozen->>'auth_mode',''),'signed');
        IF expected_auth<>wanted_auth THEN RETURN 'auth_contract_changed'; END IF;
        CASE accepted.retry_snapshot->>'mode'
            WHEN 'standard' THEN tries := 6; age_seconds := 0;
            WHEN 'extended' THEN tries := 32; age_seconds := 604800;
            WHEN 'custom' THEN
                tries := (accepted.retry_snapshot->>'max_attempts')::int;
                age_seconds := (accepted.retry_snapshot->>'max_age_seconds')::int;
            ELSE RETURN 'wire_contract_unproven';
        END CASE;
        IF job.completed_attempts>=tries OR
           (job.completed_attempts>0 AND age_seconds>0
            AND clock_timestamp()>=accepted.created_at+make_interval(secs=>age_seconds)) THEN
            RETURN 'retry_budget_exhausted';
        END IF;
        UPDATE hookstride_data.events SET
            disposition_receiver_sha256=wanted_digest,
            disposition_receiver_generation=wanted_generation,dispatch_block_reason=NULL,status='pending'
        WHERE (id,project_id,destination_id)=(wanted_event,wanted_project,wanted_destination);
        UPDATE hookstride_data.delivery_outbox SET payload_contract_snapshot=frozen,
            lease_token=NULL,available_at=clock_timestamp()
        WHERE (event_id,scope_project,scope_destination)=(wanted_event,wanted_project,wanted_destination);
    ELSE
        DELETE FROM hookstride_data.delivery_outbox
        WHERE (event_id,scope_project,scope_destination)=(wanted_event,wanted_project,wanted_destination);
        UPDATE hookstride_data.events SET status='failed',
            terminal_reason='receiver_change_discarded',dispatch_block_reason=NULL
        WHERE (id,project_id,destination_id)=(wanted_event,wanted_project,wanted_destination);
    END IF;
    INSERT INTO hookstride_data.receiver_disposition_receipts
        (project_id,destination_id,workspace_id,handoff_epoch,event_id,request_id,receiver_generation,action)
    VALUES(wanted_project,wanted_destination,wanted_workspace,wanted_handoff,
           wanted_event,wanted_request,wanted_generation,wanted_action);
    RETURN 'applied';
EXCEPTION WHEN lock_not_available THEN
    RETURN 'busy';
END;
$receiver$;
REVOKE ALL ON FUNCTION hookstride_data.apply_receiver_disposition(uuid,uuid,uuid,uuid,uuid,uuid,text,bigint,bytea,text,timestamptz) FROM PUBLIC;

-- The previous R3 retry binary already emitted the retry-snapshot marker,
-- but did not understand a receiver disposition or an ABA generation change.
CREATE OR REPLACE FUNCTION hookstride_data.require_receiver_revision_worker()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog
AS $receiver$
BEGIN
    IF NEW.lease_token IS NOT NULL AND NEW.lease_token IS DISTINCT FROM OLD.lease_token
       AND COALESCE(current_setting('hookstride.receiver_revision_contract',true),'')<>'1'
       AND EXISTS (SELECT 1 FROM hookstride_data.events
         WHERE (id,project_id,destination_id)=(OLD.event_id,OLD.scope_project,OLD.scope_destination)
           AND (retry_receiver_generation IS NOT NULL OR disposition_receiver_generation IS NOT NULL)) THEN
        RAISE EXCEPTION 'Delivery receiver revision requires a compatible worker' USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END;
$receiver$;
REVOKE ALL ON FUNCTION hookstride_data.require_receiver_revision_worker() FROM PUBLIC;
CREATE OR REPLACE TRIGGER outbox_receiver_revision_compatibility
BEFORE UPDATE OF lease_token ON hookstride_data.delivery_outbox FOR EACH ROW
EXECUTE FUNCTION hookstride_data.require_receiver_revision_worker();

CREATE OR REPLACE FUNCTION hookstride_data.guard_receiver_disposition_override()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog
AS $receiver$
BEGIN
    IF (NEW.disposition_receiver_sha256,NEW.disposition_receiver_generation)
       IS DISTINCT FROM (OLD.disposition_receiver_sha256,OLD.disposition_receiver_generation)
       AND session_user::regrole::oid <> (
           SELECT relowner FROM pg_class WHERE oid='hookstride_data.projects'::regclass
       ) THEN
        RAISE insufficient_privilege USING MESSAGE='Receiver disposition is publisher-only';
    END IF;
    RETURN NEW;
END;
$receiver$;
CREATE OR REPLACE TRIGGER event_receiver_disposition_publisher_guard
BEFORE UPDATE OF disposition_receiver_sha256,disposition_receiver_generation ON hookstride_data.events
FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_receiver_disposition_override();
