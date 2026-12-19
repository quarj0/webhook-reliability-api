-- Run only in an empty disposable database. No tenant credentials or data.
\set ON_ERROR_STOP on
\ir schema.sql
\ir workspace_budget.sql
\ir delivery_schema.sql
\ir delivery_claim_authority_draft.sql
\ir ops_delivery_hold_projection_draft.sql
\ir ops_destination_hold_draft.sql

BEGIN;
CREATE ROLE ops_dest_fixture_publisher LOGIN;
CREATE ROLE ops_dest_fixture_worker LOGIN;
CREATE ROLE ops_dest_fixture_other LOGIN;
GRANT USAGE ON SCHEMA hookstride_data
  TO ops_dest_fixture_publisher, ops_dest_fixture_worker, ops_dest_fixture_other;
GRANT EXECUTE ON FUNCTION hookstride_data.destination_ops_pause_publish(
  uuid, uuid, uuid, uuid, bigint, uuid, bigint, uuid, bigint, uuid, timestamptz
) TO ops_dest_fixture_publisher, ops_dest_fixture_other;
GRANT EXECUTE ON FUNCTION hookstride_data.destination_ops_resume_publish(
  uuid, uuid, uuid, uuid, bigint, uuid, bigint, uuid, bigint, uuid, timestamptz
) TO ops_dest_fixture_publisher;
GRANT EXECUTE ON FUNCTION hookstride_data.destination_ops_pause_allows_candidate(uuid,uuid)
  TO ops_dest_fixture_worker;
GRANT SELECT ON hookstride_data.delivery_outbox TO ops_dest_fixture_worker;
GRANT UPDATE (lease_token) ON hookstride_data.delivery_outbox TO ops_dest_fixture_worker;
GRANT INSERT ON hookstride_data.destination_permits TO ops_dest_fixture_worker;

UPDATE hookstride_data.workspace_escrow_authority SET id = '00000000-0000-0000-0000-000000000001';
INSERT INTO hookstride_data.projects (
    id, config_expires_at, delivery_publisher_login, delivery_authority_login, delivery_authority_epoch,
    delivery_authority_allocation_id, delivery_authority_grant_epoch, delivery_authority_handoff_epoch
) VALUES ('00000000-0000-0000-0000-000000000003', now() + interval '1 hour',
    'ops_dest_fixture_publisher'::regrole, 'ops_dest_fixture_worker'::regrole, 4,
    '00000000-0000-0000-0000-000000000004', 7, '00000000-0000-0000-0000-000000000005');
INSERT INTO hookstride_data.workspace_intake_projects (project_id, workspace_id)
VALUES ('00000000-0000-0000-0000-000000000003', '00000000-0000-0000-0000-000000000002');
INSERT INTO hookstride_data.workspace_intake_grants
    (workspace_id, month, allocated, expires_at, allocation_id, allocation_epoch)
VALUES ('00000000-0000-0000-0000-000000000002', date_trunc('month', now() AT TIME ZONE 'UTC')::date,
    25, now() + interval '1 hour', '00000000-0000-0000-0000-000000000004', 7);
INSERT INTO hookstride_data.workspace_intake_grant_projects (allocation_id, project_id)
VALUES ('00000000-0000-0000-0000-000000000004', '00000000-0000-0000-0000-000000000003');

INSERT INTO hookstride_data.destinations (project_id, id)
VALUES ('00000000-0000-0000-0000-000000000003', '00000000-0000-0000-0000-000000000006'),
       ('00000000-0000-0000-0000-000000000003', '00000000-0000-0000-0000-000000000007');
INSERT INTO hookstride_data.events (id, project_id, destination_id, event_type, payload)
SELECT id, project_id, id, 'fixture', '{}' FROM hookstride_data.destinations;
INSERT INTO hookstride_data.delivery_outbox (event_id, scope_project, scope_destination)
SELECT id, project_id, destination_id FROM hookstride_data.events;
UPDATE hookstride_data.delivery_outbox SET lease_token = gen_random_uuid();
CREATE TEMP TABLE ops_dest_before AS TABLE hookstride_data.delivery_outbox;

SET SESSION AUTHORIZATION ops_dest_fixture_other;
DO $$
BEGIN
    BEGIN
        PERFORM hookstride_data.destination_ops_pause_publish(
            '00000000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-000000000002',
            '00000000-0000-0000-0000-000000000003', '00000000-0000-0000-0000-000000000006',
            4, '00000000-0000-0000-0000-000000000004', 7, '00000000-0000-0000-0000-000000000005',
            0, gen_random_uuid(), now() + interval '10 minutes');
        RAISE EXCEPTION 'An unrelated login published a destination pause';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END $$;
RESET SESSION AUTHORIZATION;

SET SESSION AUTHORIZATION ops_dest_fixture_publisher;
DO $$
DECLARE
    t constant uuid := '00000000-0000-0000-0000-000000000001';
    w constant uuid := '00000000-0000-0000-0000-000000000002';
    p constant uuid := '00000000-0000-0000-0000-000000000003';
    a constant uuid := '00000000-0000-0000-0000-000000000004';
    h constant uuid := '00000000-0000-0000-0000-000000000005';
    d constant uuid := '00000000-0000-0000-0000-000000000006';
    r constant uuid := '00000000-0000-0000-0000-000000000008';
    expires constant timestamptz := now() + interval '10 minutes';
    recorded record;
    repeated record;
BEGIN
    BEGIN
        PERFORM hookstride_data.destination_ops_pause_publish(t, w, p, gen_random_uuid(), 4, a, 7, h, 0, r, expires);
        RAISE EXCEPTION 'Foreign destination accepted';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM hookstride_data.destination_ops_pause_publish(t, w, p, d, 4, a, 8, h, 0, r, expires);
        RAISE EXCEPTION 'Stale grant accepted';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM hookstride_data.destination_ops_pause_publish(t, w, p, d, 4, a, 7, h, 0, r, now() - interval '1 second');
        RAISE EXCEPTION 'Expired request accepted';
    EXCEPTION WHEN invalid_parameter_value THEN NULL;
    END;
    SELECT * INTO STRICT recorded FROM hookstride_data.destination_ops_pause_publish(t, w, p, d, 4, a, 7, h, 0, r, expires);
    SELECT * INTO STRICT repeated FROM hookstride_data.destination_ops_pause_publish(t, w, p, d, 4, a, 7, h, 0, r, expires);
    IF recorded.hold_version <> 1 OR recorded IS DISTINCT FROM repeated THEN
        RAISE EXCEPTION 'Lost acknowledgement retry changed the receipt';
    END IF;
    BEGIN
        PERFORM hookstride_data.destination_ops_pause_publish(t, w, p, d, 4, a, 7, h, 0, r, expires + interval '1 minute');
        RAISE EXCEPTION 'Changed duplicate accepted';
    EXCEPTION WHEN invalid_parameter_value THEN NULL;
    END;
END $$;
RESET SESSION AUTHORIZATION;

SET SESSION AUTHORIZATION ops_dest_fixture_worker;
SET hookstride.delivery_epoch = '4';
DO $$
DECLARE
    affected integer;
BEGIN
    IF (SELECT count(*) FROM hookstride_data.delivery_outbox
        WHERE hookstride_data.destination_ops_pause_allows_candidate(scope_project, scope_destination)) <> 1 THEN
        RAISE EXCEPTION 'Candidate filter did not isolate the pause';
    END IF;
    INSERT INTO hookstride_data.destination_permits (project_id, destination_id, lease_token, expires_at)
    SELECT scope_project, scope_destination, lease_token, now() + interval '1 minute'
    FROM hookstride_data.delivery_outbox;
    GET DIAGNOSTICS affected = ROW_COUNT;
    IF affected <> 1 THEN RAISE EXCEPTION 'Final permit did not isolate the pause'; END IF;
    UPDATE hookstride_data.delivery_outbox SET lease_token = gen_random_uuid();
    GET DIAGNOSTICS affected = ROW_COUNT;
    IF affected <> 1 THEN RAISE EXCEPTION 'Claim did not isolate the pause'; END IF;
END $$;
RESET SESSION AUTHORIZATION;

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM ops_dest_before b
        JOIN hookstride_data.delivery_outbox o USING (event_id)
        WHERE b.scope_destination = '00000000-0000-0000-0000-000000000006' AND b = o
    ) OR EXISTS (SELECT FROM hookstride_data.destination_permits
        WHERE destination_id = '00000000-0000-0000-0000-000000000006') THEN
        RAISE EXCEPTION 'Held backlog changed or gained a permit';
    END IF;
END $$;

-- A currently pinned successor cannot release a predecessor's hold.
SAVEPOINT before_authority_rotation;
UPDATE hookstride_data.projects SET delivery_authority_epoch = 5;
SET SESSION AUTHORIZATION ops_dest_fixture_publisher;
DO $$
BEGIN
    BEGIN
        PERFORM hookstride_data.destination_ops_resume_publish(
            '00000000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-000000000002',
            '00000000-0000-0000-0000-000000000003', '00000000-0000-0000-0000-000000000006',
            5, '00000000-0000-0000-0000-000000000004', 7, '00000000-0000-0000-0000-000000000005',
            1, gen_random_uuid(), now() + interval '10 minutes');
        RAISE EXCEPTION 'Successor authority released unreviewed older hold';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;
END $$;
RESET SESSION AUTHORIZATION;
ROLLBACK TO SAVEPOINT before_authority_rotation;

-- The ordinary destination config is separate from the Ops fence.
UPDATE hookstride_data.destinations SET active = false
WHERE id = '00000000-0000-0000-0000-000000000006';
SET SESSION AUTHORIZATION ops_dest_fixture_publisher;
DO $$
DECLARE
    t constant uuid := '00000000-0000-0000-0000-000000000001';
    w constant uuid := '00000000-0000-0000-0000-000000000002';
    p constant uuid := '00000000-0000-0000-0000-000000000003';
    a constant uuid := '00000000-0000-0000-0000-000000000004';
    h constant uuid := '00000000-0000-0000-0000-000000000005';
    d constant uuid := '00000000-0000-0000-0000-000000000006';
    r constant uuid := '00000000-0000-0000-0000-000000000008';
    expires constant timestamptz := now() + interval '10 minutes';
    released record;
    retried record;
BEGIN
    BEGIN
        PERFORM hookstride_data.destination_ops_resume_publish(t,w,p,d,4,a,7,h,0,gen_random_uuid(),expires);
        RAISE EXCEPTION 'Stale hold version released the destination';
    EXCEPTION WHEN serialization_failure THEN NULL;
    END;
    BEGIN
        PERFORM hookstride_data.destination_ops_resume_publish(t,w,p,d,4,a,7,h,1,r,expires);
        RAISE EXCEPTION 'The pause request ID was reused for a resume';
    EXCEPTION WHEN invalid_parameter_value THEN NULL;
    END;
    SELECT * INTO STRICT released FROM hookstride_data.destination_ops_resume_publish(
        t,w,p,d,4,a,7,h,1,'00000000-0000-0000-0000-000000000009',expires);
    SELECT * INTO STRICT retried FROM hookstride_data.destination_ops_resume_publish(
        t,w,p,d,4,a,7,h,1,'00000000-0000-0000-0000-000000000009',expires);
    IF released.hold_version <> 2 OR released IS DISTINCT FROM retried THEN
        RAISE EXCEPTION 'Lost release response changed the receipt';
    END IF;
    IF (SELECT hold_version FROM hookstride_data.destination_ops_pause_publish(
            t,w,p,d,4,a,7,h,0,r,expires)) <> 1 THEN
        RAISE EXCEPTION 'A delayed retry lost the historical pause receipt';
    END IF;
END $$;
RESET SESSION AUTHORIZATION;

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM hookstride_data.ops_destination_hold_projection
        WHERE version = 2 AND NOT held)
    OR EXISTS (SELECT FROM hookstride_data.destinations
        WHERE id = '00000000-0000-0000-0000-000000000006' AND active)
    OR NOT EXISTS (SELECT FROM ops_dest_before b JOIN hookstride_data.delivery_outbox o USING (event_id)
        WHERE b.scope_destination = '00000000-0000-0000-0000-000000000006' AND b = o)
    OR (SELECT count(*) FROM hookstride_data.ops_destination_hold_receipts) <> 2 THEN
        RAISE EXCEPTION 'Release or late retry rewrote state outside the hold';
    END IF;
END $$;
ROLLBACK;
