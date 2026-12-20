-- Run against an empty disposable UTF-8 PostgreSQL database as its owner.
\set ON_ERROR_STOP on
\ir schema.sql
\ir delivery_schema.sql
\ir workspace_budget.sql
\ir delivery_claim_authority_draft.sql
\ir ops_fleet_queue_draft.sql

BEGIN;
CREATE ROLE hookstride_ops_fleet_reader LOGIN;
GRANT USAGE ON SCHEMA hookstride_data TO hookstride_ops_fleet_reader;
GRANT EXECUTE ON FUNCTION hookstride_data.ops_fleet_queue_page_v1(uuid, uuid)
    TO hookstride_ops_fleet_reader;

UPDATE hookstride_data.workspace_escrow_authority
SET id = '20000000-0000-0000-0000-000000000001';
INSERT INTO hookstride_data.projects
    (id, active, config_expires_at, delivery_authority_login, delivery_publisher_login,
     delivery_authority_epoch)
SELECT
    format('10000000-0000-0000-0000-%s', lpad(n::text, 12, '0'))::uuid,
    n IS DISTINCT FROM 22, now() + interval '1 hour', session_user::regrole, session_user::regrole,
    CASE WHEN n = 23 THEN 0 ELSE 1 END
FROM generate_series(1, 24) n;
INSERT INTO hookstride_data.workspace_intake_projects (project_id, workspace_id)
SELECT id, '30000000-0000-0000-0000-000000000001'
FROM hookstride_data.projects WHERE id IS DISTINCT FROM '10000000-0000-0000-0000-000000000024';
INSERT INTO hookstride_data.destinations (project_id, id)
SELECT id, '40000000-0000-0000-0000-000000000001'
FROM hookstride_data.projects;

-- One ordinary queue and an oversized queue that can only return a lower bound.
WITH fixtures AS (
    INSERT INTO hookstride_data.events (project_id, destination_id, event_type, payload, status)
    SELECT p.id, '40000000-0000-0000-0000-000000000001', 'private.event', '{"private":true}',
           CASE WHEN n = 2 AND right(p.id::text, 1) = '1' THEN 'delivering' ELSE 'pending' END
    FROM hookstride_data.projects p
    CROSS JOIN LATERAL generate_series(
        1, CASE WHEN right(p.id::text, 1) = '1' THEN 2 ELSE 1001 END
    ) n
    WHERE p.id IN ('10000000-0000-0000-0000-000000000001', '10000000-0000-0000-0000-000000000002')
    RETURNING id, project_id, destination_id
)
INSERT INTO hookstride_data.delivery_outbox (event_id, scope_project, scope_destination, available_at)
SELECT id, project_id, destination_id, now() - interval '7 seconds' FROM fixtures;

SET SESSION AUTHORIZATION hookstride_ops_fleet_reader;
DO $$
DECLARE
    target uuid := '20000000-0000-0000-0000-000000000001';
    first_page jsonb;
    second_page jsonb;
BEGIN
    BEGIN
        PERFORM payload FROM hookstride_data.events LIMIT 1;
        RAISE EXCEPTION 'Fleet read role can read event payloads';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM hookstride_data.ops_fleet_queue_page_v1(gen_random_uuid(), NULL);
        RAISE EXCEPTION 'Unpinned target passed';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    first_page := hookstride_data.ops_fleet_queue_page_v1(target, NULL);
    IF (first_page->>'contractVersion')::int IS DISTINCT FROM 1
       OR jsonb_array_length(first_page->'projects') IS DISTINCT FROM 20
       OR first_page->>'next' IS DISTINCT FROM '10000000-0000-0000-0000-000000000020'
       OR first_page #>> '{projects,0,queue,due}' IS DISTINCT FROM '1'
       OR first_page #>> '{projects,0,queue,delivering}' IS DISTINCT FROM '1'
       OR first_page #>> '{projects,0,queue,expired}' IS DISTINCT FROM '1'
       OR COALESCE((first_page #>> '{projects,0,queue,oldest_due_seconds}')::int, 0) < 7
       OR first_page #> '{projects,1,queue}' IS DISTINCT FROM 'null'::jsonb
       OR first_page #>> '{projects,1,queueLowerBound}' IS DISTINCT FROM '1001'
       OR first_page::text LIKE '%private%' THEN
        RAISE EXCEPTION 'Incorrect first-page queue projection: %', first_page;
    END IF;
    second_page := hookstride_data.ops_fleet_queue_page_v1(target, (first_page->>'next')::uuid);
    IF jsonb_array_length(second_page->'projects') IS DISTINCT FROM 1
       OR second_page #>> '{projects,0,projectId}' IS DISTINCT FROM '10000000-0000-0000-0000-000000000021'
       OR second_page #>> '{projects,0,queue,due}' IS DISTINCT FROM '0'
       OR second_page->'next' IS DISTINCT FROM 'null'::jsonb THEN
        RAISE EXCEPTION 'Incorrect coverage or keyset paging: %', second_page;
    END IF;
END
$$;
RESET SESSION AUTHORIZATION;
GRANT SELECT (payload) ON hookstride_data.events TO hookstride_ops_fleet_reader;
SET SESSION AUTHORIZATION hookstride_ops_fleet_reader;
DO $$
BEGIN
    BEGIN
        PERFORM hookstride_data.ops_fleet_queue_page_v1(
            '20000000-0000-0000-0000-000000000001', NULL
        );
        RAISE EXCEPTION 'A fleet role with excess table rights passed';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END
$$;
RESET SESSION AUTHORIZATION;
ROLLBACK;
