-- Run with psql against an empty disposable owner-controlled database.
\set ON_ERROR_STOP on
\ir schema.sql
\ir workspace_budget.sql
\ir delivery_schema.sql
\ir delivery_claim_authority_draft.sql
\ir ops_delivery_hold_projection_draft.sql

BEGIN;
CREATE ROLE ops_hold_test_publisher LOGIN;
CREATE ROLE ops_hold_test_worker LOGIN;
CREATE ROLE ops_hold_test_other LOGIN;
GRANT USAGE ON SCHEMA hookstride_data TO ops_hold_test_publisher, ops_hold_test_worker, ops_hold_test_other;
GRANT EXECUTE ON FUNCTION hookstride_data.project_ops_hold_publish(uuid, uuid, bigint, bigint, boolean, uuid)
    TO ops_hold_test_publisher, ops_hold_test_other;
GRANT EXECUTE ON FUNCTION hookstride_data.project_ops_hold_observe(uuid, uuid, bigint)
    TO ops_hold_test_worker, ops_hold_test_other;

INSERT INTO hookstride_data.projects
    (id, config_expires_at, delivery_publisher_login, delivery_authority_login, delivery_authority_epoch)
VALUES ('00000000-0000-0000-0000-000000000001', now() + interval '1 hour',
    'ops_hold_test_publisher'::regrole, 'ops_hold_test_worker'::regrole, 4);
INSERT INTO hookstride_data.workspace_intake_projects (project_id, workspace_id)
VALUES ('00000000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-000000000002');
INSERT INTO hookstride_data.destinations (project_id, id)
VALUES ('00000000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-000000000003');
INSERT INTO hookstride_data.events (id, project_id, destination_id, event_type, payload)
VALUES ('00000000-0000-0000-0000-000000000004', '00000000-0000-0000-0000-000000000001',
    '00000000-0000-0000-0000-000000000003', 'order.paid', '{}');
INSERT INTO hookstride_data.delivery_outbox (event_id, scope_project, scope_destination)
VALUES ('00000000-0000-0000-0000-000000000004', '00000000-0000-0000-0000-000000000001',
    '00000000-0000-0000-0000-000000000003');
-- Simulate a lease obtained before the hold, with no final permit yet.
UPDATE hookstride_data.delivery_outbox
SET lease_token = '00000000-0000-0000-0000-000000000005';
CREATE TEMP TABLE before_queue AS SELECT * FROM hookstride_data.delivery_outbox;
GRANT SELECT ON hookstride_data.delivery_outbox TO ops_hold_test_worker;
GRANT UPDATE (lease_token) ON hookstride_data.delivery_outbox TO ops_hold_test_worker;
GRANT INSERT ON hookstride_data.destination_permits TO ops_hold_test_worker;

SET SESSION AUTHORIZATION ops_hold_test_publisher;
DO $$
DECLARE
    p constant uuid := '00000000-0000-0000-0000-000000000001';
    w constant uuid := '00000000-0000-0000-0000-000000000002';
    r uuid := gen_random_uuid();
BEGIN
    BEGIN
        PERFORM hookstride_data.project_ops_hold_publish(gen_random_uuid(), p, 4, 0, true, r);
        RAISE EXCEPTION 'Cross-workspace publication was accepted';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    IF hookstride_data.project_ops_hold_publish(w, p, 4, 0, true, r) <> 1
       OR hookstride_data.project_ops_hold_publish(w, p, 4, 0, true, r) <> 1 THEN
        RAISE EXCEPTION 'Unexpected publication version';
    END IF;
    BEGIN
        PERFORM hookstride_data.project_ops_hold_publish(w, p, 4, 0, false, r);
        RAISE EXCEPTION 'Changed duplicate was accepted';
    EXCEPTION WHEN invalid_parameter_value THEN NULL;
    END;
    BEGIN
        PERFORM hookstride_data.project_ops_hold_publish(w, p, 4, 0, false, gen_random_uuid());
        RAISE EXCEPTION 'Stale release was accepted';
    EXCEPTION WHEN serialization_failure THEN NULL;
    END;
END
$$;
RESET SESSION AUTHORIZATION;

SET SESSION AUTHORIZATION ops_hold_test_other;
SET hookstride.delivery_epoch = '4';
DO $$
BEGIN
    BEGIN
        PERFORM hookstride_data.project_ops_hold_observe(
            '00000000-0000-0000-0000-000000000002', '00000000-0000-0000-0000-000000000001', 4);
        RAISE EXCEPTION 'An unrelated login acknowledged the hold';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END
$$;
RESET SESSION AUTHORIZATION;

SET SESSION AUTHORIZATION ops_hold_test_worker;
SET hookstride.delivery_epoch = '3';
DO $$
BEGIN
    BEGIN
        PERFORM hookstride_data.project_ops_hold_observe(
            '00000000-0000-0000-0000-000000000002', '00000000-0000-0000-0000-000000000001', 4);
        RAISE EXCEPTION 'A stale worker acknowledged the hold';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END
$$;
SET hookstride.delivery_epoch = '4';
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM hookstride_data.project_ops_hold_observe(
        '00000000-0000-0000-0000-000000000002', '00000000-0000-0000-0000-000000000001', 4)
        WHERE version = 1 AND held) THEN
        RAISE EXCEPTION 'Pinned worker did not see the hold';
    END IF;
END
$$;
DO $$
BEGIN
    BEGIN
        UPDATE hookstride_data.delivery_outbox SET lease_token = gen_random_uuid();
        RAISE EXCEPTION 'Claim issued after the hold';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;
    BEGIN
        INSERT INTO hookstride_data.destination_permits (project_id,destination_id,lease_token,expires_at)
        VALUES ('00000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000003',
            '00000000-0000-0000-0000-000000000005', now() + interval '10 seconds');
        RAISE EXCEPTION 'A pre-hold lease received a post-hold permit';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;
END
$$;
RESET SESSION AUTHORIZATION;

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM hookstride_data.ops_delivery_hold_projection WHERE worker_observed_version = 1) THEN
        RAISE EXCEPTION 'Worker observation was not persisted';
    END IF;
END
$$;
UPDATE hookstride_data.projects SET delivery_authority_epoch = 5;

SET SESSION AUTHORIZATION ops_hold_test_publisher;
DO $$
DECLARE
    p constant uuid := '00000000-0000-0000-0000-000000000001';
    w constant uuid := '00000000-0000-0000-0000-000000000002';
BEGIN
    BEGIN
        PERFORM hookstride_data.project_ops_hold_publish(w, p, 5, 1, false, gen_random_uuid());
        RAISE EXCEPTION 'Authority change skipped hold reaffirmation';
    EXCEPTION WHEN invalid_parameter_value THEN NULL;
    END;
    IF hookstride_data.project_ops_hold_publish(w, p, 5, 1, true, gen_random_uuid()) <> 2
       OR hookstride_data.project_ops_hold_publish(w, p, 5, 2, false, gen_random_uuid()) <> 3 THEN
        RAISE EXCEPTION 'Unexpected release version';
    END IF;
END
$$;
RESET SESSION AUTHORIZATION;

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM hookstride_data.ops_delivery_hold_projection
        WHERE version = 3 AND NOT held AND worker_observed_version IS NULL) THEN
        RAISE EXCEPTION 'Old worker observation survived a new publication';
    END IF;
    IF EXISTS (TABLE before_queue EXCEPT TABLE hookstride_data.delivery_outbox)
       OR EXISTS (TABLE hookstride_data.delivery_outbox EXCEPT TABLE before_queue) THEN
        RAISE EXCEPTION 'Hold projection changed queued events';
    END IF;
END
$$;

SET SESSION AUTHORIZATION ops_hold_test_worker;
SET hookstride.delivery_epoch = '5';
UPDATE hookstride_data.delivery_outbox SET lease_token = gen_random_uuid();
INSERT INTO hookstride_data.destination_permits (project_id,destination_id,lease_token,expires_at)
SELECT scope_project,scope_destination,lease_token,now() + interval '10 seconds'
FROM hookstride_data.delivery_outbox;
RESET SESSION AUTHORIZATION;

DO $$
BEGIN
    IF (SELECT count(*) FROM hookstride_data.destination_permits) <> 1 THEN
        RAISE EXCEPTION 'New permit did not succeed after release';
    END IF;
END
$$;
ROLLBACK;
