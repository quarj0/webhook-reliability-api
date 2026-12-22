-- Dormant lease-origin recovery; only install in an isolated fixture.
BEGIN;
CREATE TABLE hookstride_data.recovery_replay_projection (
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    generation bigint NOT NULL CHECK (generation >= 0),
    epoch bigint NOT NULL CHECK (epoch > 0),
    policy bytea NOT NULL CHECK (octet_length(policy) = 32),
    plan text NOT NULL,
    cap smallint NOT NULL,
    expires_at timestamptz NOT NULL CHECK (isfinite(expires_at)),
    PRIMARY KEY (project_id, destination_id),
    FOREIGN KEY (project_id, destination_id)
        REFERENCES hookstride_data.destinations(project_id, id) ON DELETE CASCADE,
    CHECK ((plan = 'flex' AND cap BETWEEN 1 AND 3) OR (plan = 'team' AND cap BETWEEN 1 AND 10))
);
REVOKE ALL ON TABLE hookstride_data.recovery_replay_projection FROM PUBLIC;

CREATE FUNCTION hookstride_data.advance_lease_replay(finishing_event uuid, finishing_lease uuid, retry_after_seconds integer)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $recovery$
DECLARE
    job hookstride_data.delivery_outbox%ROWTYPE;
    a hookstride_data.projects%ROWTYPE;
    m hookstride_data.destination_delivery%ROWTYPE;
    policy hookstride_data.recovery_replay_projection%ROWTYPE;
    attempt hookstride_data.delivery_attempts%ROWTYPE;
    source uuid;
    at_time timestamptz;
BEGIN
    SELECT * INTO job FROM hookstride_data.delivery_outbox
    WHERE event_id = finishing_event AND lease_token = finishing_lease FOR UPDATE;
    IF NOT FOUND OR job.available_at <= clock_timestamp() THEN RETURN false; END IF;
    SELECT * INTO a FROM hookstride_data.projects WHERE id = job.scope_project FOR SHARE;
    IF NOT FOUND OR NOT a.active OR a.environment IS DISTINCT FROM 'production'
       OR a.config_expires_at IS NULL OR a.config_expires_at <= clock_timestamp()
       OR a.delivery_authority_epoch <= 0
       OR a.delivery_authority_login IS DISTINCT FROM session_user::regrole::oid
       OR current_setting('hookstride.delivery_epoch', true) IS DISTINCT FROM a.delivery_authority_epoch::text
       OR NOT hookstride_data.replay_grant_valid(a.id) THEN
        RETURN false;
    END IF;
    SELECT * INTO attempt FROM hookstride_data.delivery_attempts
    WHERE event_id = finishing_event AND attempt_number = job.completed_attempts + 1
       AND finished_at > job.available_at - interval '30 seconds';
    IF NOT FOUND OR attempt.http_status IS NULL OR NOT (
        (attempt.outcome = 'delivered' AND attempt.http_status BETWEEN 200 AND 299)
        OR (attempt.outcome = 'failed' AND attempt.failure_type = 'receiver_http' AND attempt.http_status BETWEEN 500 AND 599)
    ) THEN RETURN false; END IF;

    SELECT live.* INTO m FROM hookstride_data.destination_delivery live
    JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(live.project_id,live.destination_id)
    WHERE live.project_id=job.scope_project AND live.destination_id=job.scope_destination
        AND d.active AND d.transport = 'http' FOR UPDATE OF live;
    IF NOT FOUND THEN RETURN false; END IF;
    SELECT * INTO policy FROM hookstride_data.recovery_replay_projection
    WHERE project_id=job.scope_project AND destination_id=job.scope_destination FOR SHARE;
    IF NOT FOUND AND attempt.outcome = 'failed' THEN
        SELECT q.project_id,q.destination_id,q.generation,q.epoch,q.policy,'team',q.cap,q.expires_at
        INTO policy FROM hookstride_data.scheduled_replay_projection q
        WHERE q.project_id=job.scope_project AND q.destination_id=job.scope_destination FOR SHARE;
    END IF;
    IF NOT FOUND THEN RETURN false; END IF;
    at_time := clock_timestamp();
    IF policy.generation IS DISTINCT FROM a.config_generation
       OR policy.epoch IS DISTINCT FROM a.delivery_authority_epoch
       OR policy.policy IS DISTINCT FROM m.auto_replay_policy
       OR m.auto_replay_config_digest IS DISTINCT FROM sha256(m.config)
       OR m.auto_replay_activated_at IS NULL
       OR least(job.available_at,a.config_expires_at,m.expires_at,policy.expires_at) <= at_time THEN
        RETURN false;
    END IF;

    IF attempt.outcome = 'failed' THEN
        -- The first failure anchors the window. Later automatic 5xx results
        -- update eligibility without reopening a longer window.
        UPDATE hookstride_data.events e
        SET recovery_policy=policy.policy,
            recovery_snapshot=CASE WHEN e.recovery_failed_at IS NULL
                THEN job.payload_contract_snapshot ELSE e.recovery_snapshot END,
            recovery_failed_at=coalesce(e.recovery_failed_at, at_time),
            recovery_due_at=at_time + make_interval(secs => greatest(10,
                least(coalesce(retry_after_seconds, 0), 3600),
                10 * (1 << least(e.recovery_replay_count, 6))))
        WHERE e.id=finishing_event AND e.project_id=job.scope_project AND e.destination_id=job.scope_destination
          AND hookstride_data.replay_grant_valid(a.id)
          AND e.replayed_from IS NULL AND e.created_at >= m.auto_replay_activated_at
          AND greatest(e.recovery_replay_count, (e.recovery_replayed_at IS NOT NULL)::integer) < policy.cap
          AND ((e.recovery_failed_at IS NULL AND job.auto_replay_policy IS NULL)
              OR (e.recovery_policy=policy.policy AND job.auto_replay_policy=policy.policy
                  AND e.recovery_failed_at > at_time - interval '48 hours'));
        RETURN FOUND;
    END IF;

    IF EXISTS (SELECT FROM hookstride_data.delivery_outbox o
        WHERE o.scope_project=job.scope_project AND o.scope_destination=job.scope_destination
          AND o.auto_replay_policy IS NOT NULL AND o.event_id<>finishing_event) THEN RETURN false; END IF;

    SELECT e.id INTO source FROM hookstride_data.events e
    JOIN LATERAL (
        SELECT h.outcome, h.failure_type, h.http_status, h.finished_at
        FROM hookstride_data.delivery_attempts h WHERE h.event_id=e.id
        ORDER BY h.attempt_number DESC LIMIT 1
    ) last_result ON last_result.outcome='failed' AND last_result.failure_type='receiver_http'
        AND last_result.http_status BETWEEN 500 AND 599
        AND last_result.finished_at < job.available_at - interval '30 seconds'
    WHERE e.project_id=job.scope_project AND e.destination_id=job.scope_destination
      AND e.id<>finishing_event AND e.status='failed' AND e.terminal_reason IS NULL AND e.replayed_from IS NULL
      AND e.created_at >= m.auto_replay_activated_at AND e.recovery_policy=policy.policy
      AND e.recovery_due_at <= at_time AND e.recovery_failed_at > at_time - interval '48 hours'
      AND e.recovery_failed_at < job.available_at - interval '30 seconds'
      AND greatest(e.recovery_replay_count, (e.recovery_replayed_at IS NOT NULL)::integer) < policy.cap
      AND NOT EXISTS (SELECT FROM hookstride_data.events manual
          WHERE manual.project_id=e.project_id AND manual.replayed_from=e.id)
    ORDER BY e.recovery_due_at,e.id LIMIT 1 FOR UPDATE OF e SKIP LOCKED;
    IF NOT FOUND THEN RETURN false; END IF;
    WITH reserved AS (
        UPDATE hookstride_data.events e
        SET status='pending', recovery_replayed_at=clock_timestamp(),
            recovery_replay_count=greatest(e.recovery_replay_count,(e.recovery_replayed_at IS NOT NULL)::integer)+1
        WHERE e.id=source AND e.project_id=job.scope_project AND e.destination_id=job.scope_destination
          AND e.status='failed' AND e.terminal_reason IS NULL
          AND e.recovery_failed_at > clock_timestamp() - interval '48 hours'
          AND least(job.available_at,a.config_expires_at,m.expires_at,policy.expires_at) > clock_timestamp()
          AND hookstride_data.replay_grant_valid(a.id)
          AND NOT EXISTS (SELECT FROM hookstride_data.events manual
              WHERE manual.project_id=e.project_id AND manual.replayed_from=e.id)
        RETURNING e.id,e.project_id,e.destination_id,e.recovery_snapshot,e.recovery_policy
    )
    INSERT INTO hookstride_data.delivery_outbox
      (event_id,scope_project,scope_destination,completed_attempts,available_at,payload_contract_snapshot,auto_replay_policy)
    SELECT id,project_id,destination_id,
           (SELECT max(attempt_number) FROM hookstride_data.delivery_attempts WHERE event_id=reserved.id),
           clock_timestamp()+interval '10 seconds',recovery_snapshot,recovery_policy
    FROM reserved;
    RETURN FOUND;
END;
$recovery$;
REVOKE ALL ON FUNCTION hookstride_data.advance_lease_replay(uuid,uuid,integer) FROM PUBLIC;
COMMIT;
