-- Run against an empty disposable database.
\set ON_ERROR_STOP on
\ir schema.sql
\ir workspace_budget.sql
\ir delivery_schema.sql
\ir delivery_claim_authority_draft.sql
\ir ops_delivery_hold_projection_draft.sql
\ir ops_destination_hold_draft.sql
\ir ops_workspace_hold_draft.sql

BEGIN;
CREATE ROLE ops_ws_publisher_fixture LOGIN;
CREATE ROLE ops_ws_worker_fixture LOGIN;
CREATE ROLE ops_ws_other_fixture LOGIN;
GRANT USAGE ON SCHEMA hookstride_data TO ops_ws_publisher_fixture,ops_ws_worker_fixture,ops_ws_other_fixture;
GRANT EXECUTE ON FUNCTION hookstride_data.workspace_ops_hold_publish(
    uuid,uuid,uuid[],uuid,bigint,bigint,uuid,bigint,boolean,uuid,timestamptz
) TO ops_ws_publisher_fixture,ops_ws_other_fixture;
GRANT EXECUTE ON FUNCTION hookstride_data.destination_ops_pause_allows_candidate(uuid,uuid)
TO ops_ws_worker_fixture;
GRANT SELECT ON hookstride_data.delivery_outbox TO ops_ws_worker_fixture;
GRANT UPDATE (lease_token) ON hookstride_data.delivery_outbox TO ops_ws_worker_fixture;
GRANT INSERT ON hookstride_data.destination_permits TO ops_ws_worker_fixture;

UPDATE hookstride_data.workspace_escrow_authority SET id='71000000-0000-0000-0000-000000000001';
INSERT INTO hookstride_data.projects (
    id, config_expires_at, delivery_publisher_login, delivery_authority_login, delivery_authority_epoch,
    delivery_authority_allocation_id, delivery_authority_grant_epoch, delivery_authority_handoff_epoch
)
SELECT project, now()+interval '1 hour', 'ops_ws_publisher_fixture'::regrole, 'ops_ws_worker_fixture'::regrole,
       4, CASE WHEN project::text LIKE '%3' THEN NULL ELSE '71000000-0000-0000-0000-000000000004'::uuid END,
       CASE WHEN project::text LIKE '%3' THEN NULL ELSE 7 END,
       CASE WHEN project::text LIKE '%3' THEN NULL ELSE '71000000-0000-0000-0000-000000000005'::uuid END
FROM unnest(ARRAY['71000000-0000-0000-0000-000000000011','71000000-0000-0000-0000-000000000012',
                  '71000000-0000-0000-0000-000000000013']::uuid[]) project;
INSERT INTO hookstride_data.workspace_intake_projects (project_id,workspace_id)
SELECT id, CASE WHEN id::text LIKE '%3' THEN '71000000-0000-0000-0000-000000000099'::uuid
                ELSE '71000000-0000-0000-0000-000000000002'::uuid END
FROM hookstride_data.projects;
INSERT INTO hookstride_data.workspace_intake_grants
(workspace_id,month,allocated,expires_at,allocation_id,allocation_epoch)
VALUES ('71000000-0000-0000-0000-000000000002',date_trunc('month',now() AT TIME ZONE 'UTC')::date,
        25,now()+interval '1 hour','71000000-0000-0000-0000-000000000004',7);
INSERT INTO hookstride_data.workspace_intake_grant_projects (allocation_id,project_id)
SELECT delivery_authority_allocation_id,id FROM hookstride_data.projects
WHERE delivery_authority_allocation_id IS NOT NULL;
INSERT INTO hookstride_data.destinations(project_id,id) SELECT id,id FROM hookstride_data.projects;
INSERT INTO hookstride_data.events(id,project_id,destination_id,event_type,payload)
SELECT id,project_id,id,'fixture','{}' FROM hookstride_data.destinations;
INSERT INTO hookstride_data.delivery_outbox(event_id,scope_project,scope_destination)
SELECT id,project_id,destination_id FROM hookstride_data.events;
UPDATE hookstride_data.delivery_outbox SET lease_token=gen_random_uuid();
CREATE TEMP TABLE ops_ws_queue_before AS TABLE hookstride_data.delivery_outbox;

CREATE FUNCTION pg_temp.fixture_workspace_hold(held boolean, version bigint, req uuid, full_scope boolean)
RETURNS bigint LANGUAGE sql AS $$
    SELECT hold_version FROM hookstride_data.workspace_ops_hold_publish(
        '71000000-0000-0000-0000-000000000001','71000000-0000-0000-0000-000000000002',
        CASE WHEN full_scope THEN ARRAY['71000000-0000-0000-0000-000000000012',
                                       '71000000-0000-0000-0000-000000000011']::uuid[]
             ELSE ARRAY['71000000-0000-0000-0000-000000000011']::uuid[] END,
        '71000000-0000-0000-0000-000000000004',7,4,'71000000-0000-0000-0000-000000000005',
        version,held,req,transaction_timestamp()+interval '10 minutes')
$$;
-- Malformed disposable guards must not produce a workspace fence receipt.
SAVEPOINT disabled_guard;
ALTER TABLE hookstride_data.delivery_outbox DISABLE TRIGGER ops_workspace_outbox_acquisition;
SET SESSION AUTHORIZATION ops_ws_publisher_fixture;
DO $$ BEGIN
    BEGIN
        PERFORM pg_temp.fixture_workspace_hold(true,0,gen_random_uuid(),true);
        RAISE EXCEPTION 'Invalid workspace guard accepted: disabled_guard';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;
END $$;
RESET SESSION AUTHORIZATION;
ROLLBACK TO SAVEPOINT disabled_guard;
RELEASE SAVEPOINT disabled_guard;

SAVEPOINT wrong_update_column;
DROP TRIGGER ops_workspace_outbox_acquisition ON hookstride_data.delivery_outbox;
CREATE TRIGGER ops_workspace_outbox_acquisition BEFORE UPDATE OF scope_project ON hookstride_data.delivery_outbox
FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_ops_workspace_hold();
SET SESSION AUTHORIZATION ops_ws_publisher_fixture;
DO $$ BEGIN
    BEGIN
        PERFORM pg_temp.fixture_workspace_hold(true,0,gen_random_uuid(),true);
        RAISE EXCEPTION 'Invalid workspace guard accepted: wrong_update_column';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;
END $$;
RESET SESSION AUTHORIZATION;
ROLLBACK TO SAVEPOINT wrong_update_column;
RELEASE SAVEPOINT wrong_update_column;

SAVEPOINT conditional_guard;
DROP TRIGGER ops_workspace_outbox_acquisition ON hookstride_data.delivery_outbox;
CREATE TRIGGER ops_workspace_outbox_acquisition BEFORE UPDATE OF lease_token ON hookstride_data.delivery_outbox
FOR EACH ROW WHEN (false) EXECUTE FUNCTION hookstride_data.guard_ops_workspace_hold();
SET SESSION AUTHORIZATION ops_ws_publisher_fixture;
DO $$ BEGIN
    BEGIN
        PERFORM pg_temp.fixture_workspace_hold(true,0,gen_random_uuid(),true);
        RAISE EXCEPTION 'Invalid workspace guard accepted: conditional_guard';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;
END $$;
RESET SESSION AUTHORIZATION;
ROLLBACK TO SAVEPOINT conditional_guard;
RELEASE SAVEPOINT conditional_guard;

SAVEPOINT wrong_execution_mode;
ALTER FUNCTION hookstride_data.guard_ops_workspace_hold() SECURITY INVOKER;
SET SESSION AUTHORIZATION ops_ws_publisher_fixture;
DO $$ BEGIN
    BEGIN
        PERFORM pg_temp.fixture_workspace_hold(true,0,gen_random_uuid(),true);
        RAISE EXCEPTION 'Invalid workspace guard accepted: wrong_execution_mode';
    EXCEPTION WHEN object_not_in_prerequisite_state THEN NULL;
    END;
END $$;
RESET SESSION AUTHORIZATION;
ROLLBACK TO SAVEPOINT wrong_execution_mode;
RELEASE SAVEPOINT wrong_execution_mode;

SET SESSION AUTHORIZATION ops_ws_other_fixture;
DO $$ BEGIN
    BEGIN
        PERFORM pg_temp.fixture_workspace_hold(true,0,gen_random_uuid(),true);
        RAISE EXCEPTION 'Unrelated login suspended workspace';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END $$;
RESET SESSION AUTHORIZATION;
SET SESSION AUTHORIZATION ops_ws_publisher_fixture;
DO $$ BEGIN
    BEGIN
        PERFORM pg_temp.fixture_workspace_hold(true,0,gen_random_uuid(),false);
        RAISE EXCEPTION 'Partial workspace was accepted';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    IF pg_temp.fixture_workspace_hold(true,0,'71000000-0000-0000-0000-000000000010',true)<>1 THEN
        RAISE EXCEPTION 'Hold not confirmed';
    END IF;
END $$;
RESET SESSION AUTHORIZATION;

DO $$ BEGIN
    BEGIN
        INSERT INTO hookstride_data.events (project_id,destination_id,event_type,payload) VALUES
        ('71000000-0000-0000-0000-000000000011','71000000-0000-0000-0000-000000000011','fixture','{}');
        RAISE EXCEPTION 'Workspace admission did not stop';
    EXCEPTION WHEN SQLSTATE 'HSO01' THEN NULL;
    END;
    INSERT INTO hookstride_data.events (project_id,destination_id,event_type,payload) VALUES
    ('71000000-0000-0000-0000-000000000013','71000000-0000-0000-0000-000000000013','fixture','{}');
END $$;

SET SESSION AUTHORIZATION ops_ws_worker_fixture;
SET hookstride.delivery_epoch='4';
DO $$
DECLARE affected integer;
BEGIN
    IF (SELECT count(*) FROM hookstride_data.delivery_outbox
        WHERE hookstride_data.destination_ops_pause_allows_candidate(scope_project,scope_destination))<>1 THEN
        RAISE EXCEPTION 'Workspace claim filter did not preserve the sibling workspace';
    END IF;
    INSERT INTO hookstride_data.destination_permits(project_id,destination_id,lease_token,expires_at)
    SELECT scope_project,scope_destination,lease_token,now()+interval '1 minute'
    FROM hookstride_data.delivery_outbox;
    GET DIAGNOSTICS affected=ROW_COUNT;
    IF affected<>1 THEN RAISE EXCEPTION 'Workspace final permit scope wrong'; END IF;
    UPDATE hookstride_data.delivery_outbox SET lease_token=gen_random_uuid();
    GET DIAGNOSTICS affected=ROW_COUNT;
    IF affected<>1 THEN RAISE EXCEPTION 'Workspace claim scope wrong'; END IF;
END $$;
RESET SESSION AUTHORIZATION;

DO $$ BEGIN
    IF EXISTS (
        SELECT FROM hookstride_data.delivery_outbox o JOIN ops_ws_queue_before b USING(event_id)
        WHERE b.scope_project::text NOT LIKE '%3' AND o IS DISTINCT FROM b
    ) THEN
        RAISE EXCEPTION 'Suspending workspace mutated its backlog';
    END IF;
END $$;

SET SESSION AUTHORIZATION ops_ws_publisher_fixture;
DO $$ BEGIN
    BEGIN
        PERFORM pg_temp.fixture_workspace_hold(false,0,gen_random_uuid(),true);
        RAISE EXCEPTION 'Stale restore was accepted';
    EXCEPTION WHEN serialization_failure THEN NULL;
    END;
    IF pg_temp.fixture_workspace_hold(false,1,gen_random_uuid(),true)<>2 THEN
        RAISE EXCEPTION 'Restore not confirmed';
    END IF;
    IF pg_temp.fixture_workspace_hold(true,0,'71000000-0000-0000-0000-000000000010',true)<>1 THEN
        RAISE EXCEPTION 'Historical receipt was not returned';
    END IF;
END $$;
RESET SESSION AUTHORIZATION;
DO $$ BEGIN
    IF NOT EXISTS(SELECT FROM hookstride_data.ops_workspace_hold_projection WHERE version=2 AND NOT held) THEN
        RAISE EXCEPTION 'Retry re-applied the prior suspension';
    END IF;
    INSERT INTO hookstride_data.events (project_id,destination_id,event_type,payload) VALUES
    ('71000000-0000-0000-0000-000000000011','71000000-0000-0000-0000-000000000011','fixture','{}');
END $$;
ROLLBACK;
