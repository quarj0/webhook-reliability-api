-- Deliberately NOT embedded or installed by staging or production bootstrap.
-- Exercise only in disposable DB until the trusted projector and caller are ready.
BEGIN;

-- The repeated-recovery scans cannot use the legacy one-shot recovery index,
-- which excludes rows with recovery_replayed_at set. Keep this partial index
-- limited to failed original events with scheduled state. The due-time bound
-- and stable event-ID tie break support ordered LIMIT without sorting history.
-- Installed only by the explicitly authorized staging installer.
CREATE INDEX IF NOT EXISTS events_repeated_replay_due_idx
    ON hookstride_data.events(project_id,destination_id,recovery_policy,recovery_due_at,id)
    WHERE status='failed' AND replayed_from IS NULL
      AND recovery_due_at IS NOT NULL AND recovery_failed_at IS NOT NULL;

CREATE TABLE hookstride_data.scheduled_replay_projection (
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    generation bigint NOT NULL CHECK (generation >= 0),
    epoch bigint NOT NULL CHECK (epoch > 0),
    policy bytea NOT NULL CHECK (octet_length(policy) = 32),
    cap smallint NOT NULL CHECK (cap BETWEEN 1 AND 10),
    expires_at timestamptz NOT NULL CHECK (isfinite(expires_at)),
    PRIMARY KEY (project_id, destination_id),
    FOREIGN KEY (project_id, destination_id)
        REFERENCES hookstride_data.destinations(project_id, id) ON DELETE CASCADE
);
REVOKE ALL ON TABLE hookstride_data.scheduled_replay_projection FROM PUBLIC;

-- Every automatic replay remains tied to the exact finite commissioned grant.
CREATE FUNCTION hookstride_data.replay_grant_valid(p uuid)
RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog
AS $grant$
    SELECT EXISTS (
      SELECT FROM hookstride_data.projects scope
      WHERE scope.id=p AND scope.active AND scope.environment='production'
      AND EXISTS (
          SELECT FROM hookstride_data.workspace_intake_projects w
          JOIN hookstride_data.workspace_intake_grants g
            ON (g.workspace_id,g.allocation_id,g.allocation_epoch)=
               (w.workspace_id,scope.delivery_authority_allocation_id,scope.delivery_authority_grant_epoch)
          JOIN hookstride_data.workspace_intake_grant_projects gp
            ON (gp.allocation_id,gp.project_id)=(g.allocation_id,scope.id)
          WHERE w.project_id=scope.id AND scope.delivery_authority_handoff_epoch IS NOT NULL
            AND g.sealed_at IS NULL AND g.expires_at>clock_timestamp()
      ))
$grant$;
REVOKE ALL ON FUNCTION hookstride_data.replay_grant_valid(uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.reserve_scheduled_replay(p uuid, d uuid)
RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $reservation$
DECLARE
    auth hookstride_data.projects%ROWTYPE;
    config hookstride_data.destination_delivery%ROWTYPE;
    policy hookstride_data.scheduled_replay_projection%ROWTYPE;
    candidate uuid;
    checked_at timestamptz;
BEGIN
    SELECT * INTO auth FROM hookstride_data.projects
    WHERE id = p FOR SHARE;
    IF NOT FOUND OR auth.delivery_authority_login IS NULL OR NOT auth.active
       OR auth.environment IS DISTINCT FROM 'production'
       OR auth.config_expires_at IS NULL OR auth.config_expires_at <= clock_timestamp()
       OR auth.delivery_authority_login IS DISTINCT FROM
            (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = session_user)
       OR current_setting('hookstride.delivery_epoch', true) IS DISTINCT FROM auth.delivery_authority_epoch::text
       OR auth.delivery_authority_epoch IS NULL
       OR NOT hookstride_data.replay_grant_valid(p) THEN
        RETURN false;
    END IF;

    -- Serialize contenders per destination, while policy revocation waits on
    -- the same projection row rather than racing a write after the cap check.
    SELECT m.* INTO config
    FROM hookstride_data.destination_delivery m
    JOIN hookstride_data.destinations target ON (target.project_id, target.id) = (m.project_id, m.destination_id)
    WHERE m.project_id = p AND m.destination_id = d AND target.active AND target.transport='http'
    FOR UPDATE OF m, target;
    IF NOT FOUND THEN RETURN false; END IF;
    SELECT * INTO policy FROM hookstride_data.scheduled_replay_projection
    WHERE project_id = p AND destination_id = d FOR SHARE;
    IF NOT FOUND THEN RETURN false; END IF;

    checked_at := clock_timestamp();
    IF policy.epoch IS DISTINCT FROM auth.delivery_authority_epoch
       OR policy.generation IS DISTINCT FROM auth.config_generation
       OR least(policy.expires_at, config.expires_at, auth.config_expires_at) <= checked_at
       OR policy.policy IS DISTINCT FROM config.auto_replay_policy
       OR config.auto_replay_config_digest IS DISTINCT FROM sha256(config.config)
       OR config.auto_replay_activated_at IS NULL
       OR EXISTS (
          SELECT FROM hookstride_data.delivery_outbox o
          WHERE o.scope_project = p AND o.scope_destination = d AND o.auto_replay_policy IS NOT NULL
       ) THEN RETURN false; END IF;

    SELECT e.id INTO candidate FROM hookstride_data.events e
    JOIN LATERAL (
        SELECT a.outcome, a.failure_type, a.http_status
        FROM hookstride_data.delivery_attempts a WHERE a.event_id = e.id
        ORDER BY a.attempt_number DESC LIMIT 1
    ) latest ON latest.outcome='failed' AND latest.failure_type='receiver_http'
        AND latest.http_status BETWEEN 500 AND 599
    WHERE e.project_id = p AND e.destination_id = d AND e.status = 'failed'
       AND e.replayed_from IS NULL
       AND e.recovery_policy = policy.policy
       AND e.created_at >= config.auto_replay_activated_at
       AND e.recovery_due_at <= checked_at
       AND e.recovery_due_at > checked_at - interval '48 hours'
       AND e.terminal_reason IS NULL
       AND e.recovery_failed_at > checked_at - interval '48 hours'
       AND e.recovery_failed_at <= e.recovery_due_at
       AND greatest(e.recovery_replay_count, (e.recovery_replayed_at IS NOT NULL)::integer) < policy.cap
       AND NOT EXISTS (SELECT FROM hookstride_data.events manual
           WHERE manual.project_id = p AND manual.replayed_from = e.id)
    ORDER BY e.recovery_due_at, e.id LIMIT 1 FOR UPDATE OF e SKIP LOCKED;
    IF NOT FOUND THEN RETURN false; END IF;

    -- Recheck wall-clock eligibility and the manual path after the event lock.
    -- UPDATE and the same-original-ID outbox INSERT are one atomic statement.
    WITH last_attempt AS MATERIALIZED (
        SELECT attempt_number, outcome, failure_type, http_status
        FROM hookstride_data.delivery_attempts WHERE event_id = candidate
        ORDER BY attempt_number DESC LIMIT 1
    ), reserved AS (
        UPDATE hookstride_data.events e
        SET status = 'pending',
            recovery_replay_count = greatest(e.recovery_replay_count, (e.recovery_replayed_at IS NOT NULL)::integer) + 1,
            recovery_replayed_at = clock_timestamp()
        FROM last_attempt a
        WHERE e.id = candidate AND e.project_id = p AND e.destination_id = d AND e.status = 'failed'
          AND a.outcome = 'failed' AND a.failure_type = 'receiver_http' AND a.http_status BETWEEN 500 AND 599
          AND e.terminal_reason IS NULL
          AND e.recovery_failed_at > clock_timestamp() - interval '48 hours'
          AND least(policy.expires_at, config.expires_at, auth.config_expires_at) > clock_timestamp()
          AND hookstride_data.replay_grant_valid(p)
          AND NOT EXISTS (SELECT FROM hookstride_data.events manual
              WHERE manual.project_id = p AND manual.replayed_from = e.id)
        RETURNING e.id, e.project_id, e.destination_id, e.recovery_snapshot, e.recovery_policy, a.attempt_number
    )
    INSERT INTO hookstride_data.delivery_outbox
      (event_id, scope_project, scope_destination, completed_attempts, available_at, payload_contract_snapshot, auto_replay_policy)
    SELECT id, project_id, destination_id, attempt_number, clock_timestamp(),
           recovery_snapshot, recovery_policy FROM reserved;
    RETURN FOUND;
END;
$reservation$;

-- The trusted projector must issue entries only for a currently entitled Team
-- scheduled_sweeps destination and withdraw them transactionally on downgrade.
-- No current caller or worker gets privileges from this experimental DDL.
REVOKE ALL ON FUNCTION hookstride_data.reserve_scheduled_replay(uuid, uuid) FROM PUBLIC;
COMMIT;
