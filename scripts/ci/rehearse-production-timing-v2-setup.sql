-- Isolated timing/history compatibility rehearsal, rolled back in full.
\set ON_ERROR_STOP on
BEGIN;
DO $$
BEGIN
    IF current_database() <> 'hookstride_production_fixture'
       OR session_user <> 'ci' OR current_user <> 'ci'
       OR EXISTS (SELECT FROM hookstride_data.projects) THEN
        RAISE EXCEPTION 'API rehearsal requires the empty CI bootstrap fixture';
    END IF;
END;
$$;

-- Exercise the future restricted-scope/environment conditions without changing
-- the actual production-only/legacy-key rollout fences.
ALTER TABLE hookstride_data.api_keys DROP CONSTRAINT go_api_key_legacy_scope_only;
ALTER TABLE hookstride_data.projects DROP CONSTRAINT go_project_environment_production_only;
INSERT INTO hookstride_data.projects (id, active, config_expires_at, environment)
VALUES
 ('11000000-0000-4000-8000-000000000001', true, now() + interval '1 day', 'production'),
 ('11000000-0000-4000-8000-000000000002', true, now() + interval '1 day', 'production'),
 ('11000000-0000-4000-8000-000000000003', true, now() + interval '1 day', 'testing'),
 ('11000000-0000-4000-8000-000000000004', true, NULL, 'production'),
 ('11000000-0000-4000-8000-000000000005', true, now() - interval '1 day', 'production');
INSERT INTO hookstride_data.destinations (project_id,id)
SELECT id, '22000000-0000-4000-8000-000000000001' FROM hookstride_data.projects;
INSERT INTO hookstride_data.events (id,project_id,destination_id,event_type,payload)
SELECT ('33000000-0000-4000-8000-00000000000' || right(id::text,1))::uuid,
    id, '22000000-0000-4000-8000-000000000001', 'fixture.event', jsonb_build_object('project', id)
FROM hookstride_data.projects;
INSERT INTO hookstride_data.api_keys(digest,project_id,scopes,expires_at,revoked_at)
VALUES
 (decode(repeat('01',32),'hex'), '11000000-0000-4000-8000-000000000001', ARRAY['events:read','metrics:read'], NULL, NULL),
 (decode(repeat('02',32),'hex'), '11000000-0000-4000-8000-000000000002', NULL, NULL, NULL),
 (decode(repeat('03',32),'hex'), '11000000-0000-4000-8000-000000000003', NULL, NULL, NULL),
 (decode(repeat('04',32),'hex'), '11000000-0000-4000-8000-000000000004', NULL, NULL, NULL),
 (decode(repeat('05',32),'hex'), '11000000-0000-4000-8000-000000000005', NULL, NULL, NULL),
 (decode(repeat('06',32),'hex'), '11000000-0000-4000-8000-000000000001', ARRAY['events:write'], NULL, NULL),
 (decode(repeat('07',32),'hex'), '11000000-0000-4000-8000-000000000001', NULL, NULL, now()),
 (decode(repeat('08',32),'hex'), '11000000-0000-4000-8000-000000000001', NULL, now() - interval '1 day', NULL),
 (decode(repeat('09',32),'hex'), '11000000-0000-4000-8000-000000000001', ARRAY['events:read'], NULL, NULL),
 (decode(repeat('10',32),'hex'), '11000000-0000-4000-8000-000000000001', ARRAY['metrics:read'], NULL, NULL);
INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest)
VALUES ('11000000-0000-4000-8000-000000000001',decode(repeat('11',32),'hex')),
       ('11000000-0000-4000-8000-000000000002',decode(repeat('09',32),'hex'));


-- Legacy INSERT statement must work both before and after the additive columns.
SET SESSION AUTHORIZATION hookstride_prod_go_worker;
INSERT INTO hookstride_data.delivery_attempts(event_id,attempt_number,http_status,outcome,event_age_ms,internal_pre_dispatch_us,receiver_response_us,due_wait_ms,failure_type)
VALUES ('33000000-0000-4000-8000-000000000001',1,503,'retry',1,1200,18000,0,NULL);
RESET SESSION AUTHORIZATION;
-- Apply candidate SQL here, inside the isolated transaction only.
