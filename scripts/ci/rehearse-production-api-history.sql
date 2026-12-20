-- Disposable bootstrap fixture: all data and temporary constraint changes roll back.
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

SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$
DECLARE
    own_key bytea := decode(repeat('01',32),'hex');
    dashboard_key bytea := decode(repeat('11',32),'hex');
    own_event uuid := '33000000-0000-4000-8000-000000000001';
    foreign_event uuid := '33000000-0000-4000-8000-000000000002';
    forbidden bytea;
    result record;
BEGIN
    IF session_user <> 'hookstride_prod_go_api' OR current_user <> session_user THEN
        RAISE EXCEPTION 'Wrong runtime identity';
    END IF;
    IF NOT hookstride_data.api_contract_ready() THEN
        RAISE EXCEPTION 'complete restricted API contract is not ready';
    END IF;
    IF NOT hookstride_data.api_delivery_preview(dashboard_key,'11000000-0000-4000-8000-000000000001')
       OR hookstride_data.api_delivery_preview(dashboard_key,'11000000-0000-4000-8000-000000000002')
       OR hookstride_data.api_delivery_preview(own_key,'11000000-0000-4000-8000-000000000001') THEN
        RAISE EXCEPTION 'private preview scope escaped';
    END IF;
    IF NOT EXISTS(SELECT FROM hookstride_data.api_delivery_metrics(own_key,7) WHERE total=1
        AND project='11000000-0000-4000-8000-000000000001')
       OR EXISTS(SELECT FROM hookstride_data.api_delivery_metrics(decode(repeat('06',32),'hex'),7))
       OR EXISTS(SELECT FROM hookstride_data.api_delivery_metrics(own_key,999)) THEN
        RAISE EXCEPTION 'metrics scope or bounds failed';
    END IF;
    IF NOT EXISTS(SELECT FROM hookstride_data.api_destination_health(dashboard_key,'22000000-0000-4000-8000-000000000001',10001)
        WHERE destination='22000000-0000-4000-8000-000000000001' AND project='11000000-0000-4000-8000-000000000001')
       OR EXISTS(SELECT FROM hookstride_data.api_destination_health(own_key,'22000000-0000-4000-8000-000000000001',10001))
       OR NOT EXISTS(SELECT FROM hookstride_data.api_recovery_notices(dashboard_key,0,100) WHERE project='11000000-0000-4000-8000-000000000001')
       OR EXISTS(SELECT FROM hookstride_data.api_recovery_notices(own_key,0,100)) THEN
        RAISE EXCEPTION 'dashboard diagnostic scope failed';
    END IF;
    -- Credential possession, exact project, exact capability, no direct DML.
    SELECT * INTO STRICT result FROM hookstride_data.api_event_details(own_key,ARRAY[own_event]);
    IF result.authorized IS DISTINCT FROM true OR result.record->>'id' IS DISTINCT FROM own_event::text THEN
        RAISE EXCEPTION 'Owned detail missing';
    END IF;
    SELECT * INTO STRICT result FROM hookstride_data.api_event_details(own_key,ARRAY[foreign_event]);
    IF result.authorized IS DISTINCT FROM true OR result.record IS NOT NULL THEN
        RAISE EXCEPTION 'Foreign detail disclosed';
    END IF;
    SELECT * INTO STRICT result FROM hookstride_data.api_event_details(own_key,ARRAY[own_event,foreign_event]);
    IF result.record->>'id' IS DISTINCT FROM own_event::text THEN
        RAISE EXCEPTION 'Foreign batch detail disclosed';
    END IF;
    SELECT * INTO STRICT result FROM hookstride_data.api_event_list(own_key,'','','','','','',0,NULL,NULL,50,0,false,'','');
    IF result.total <> 1 OR result.results->0->>'id' IS DISTINCT FROM own_event::text THEN
        RAISE EXCEPTION 'List escaped project scope';
    END IF;
    IF EXISTS (SELECT FROM hookstride_data.api_event_list(own_key,'','','','','','',0,NULL,NULL,2000,0,true,'','')) THEN
        RAISE EXCEPTION 'Customer key exported private dashboard history';
    END IF;
    IF NOT EXISTS (SELECT FROM hookstride_data.api_event_list(dashboard_key,'','','','','','',0,NULL,NULL,2000,0,true,'','') WHERE total=1) THEN
        RAISE EXCEPTION 'Dashboard export unavailable';
    END IF;
    SELECT * INTO STRICT result FROM hookstride_data.api_event_stats(own_key);
    IF result.project IS DISTINCT FROM '11000000-0000-4000-8000-000000000001' OR result.total <> 1 THEN
        RAISE EXCEPTION 'Aggregate escaped project scope';
    END IF;
    FOR forbidden IN SELECT decode(repeat(k,32),'hex') FROM unnest(ARRAY['03','04','05','06','07','08','09','ff']) AS k LOOP
        SELECT * INTO STRICT result FROM hookstride_data.api_event_details(forbidden,ARRAY[own_event]);
        IF result.authorized IS DISTINCT FROM false OR result.record IS NOT NULL
            OR EXISTS (SELECT FROM hookstride_data.api_event_list(forbidden,'','','','','','',0,NULL,NULL,50,0,false,'',''))
            OR EXISTS (SELECT FROM hookstride_data.api_event_stats(forbidden)) THEN
            RAISE EXCEPTION 'Invalid identity, scope, environment, lease or ambiguous credential accepted';
        END IF;
    END LOOP;
    IF NOT EXISTS (SELECT FROM hookstride_data.api_event_stats(decode(repeat('10',32),'hex')) WHERE total=1)
       OR EXISTS (SELECT FROM hookstride_data.api_event_details(decode(repeat('10',32),'hex'),ARRAY[own_event]) WHERE authorized) THEN
        RAISE EXCEPTION 'Metrics-only credential could read event detail or could not read metrics';
    END IF;
    IF EXISTS (SELECT FROM hookstride_data.api_event_list(own_key,'','','','','','',0,NULL,NULL,NULL,0,false,'',''))
       OR EXISTS (SELECT FROM hookstride_data.api_event_details(own_key,array_fill(own_event,ARRAY[201])) WHERE authorized) THEN
        RAISE EXCEPTION 'Unbounded API history accepted';
    END IF;
    BEGIN
        PERFORM 1 FROM hookstride_data.api_keys;
        RAISE EXCEPTION 'Runtime accessed credential digests';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM 1 FROM hookstride_data.events;
        RAISE EXCEPTION 'Runtime bypassed scoped history';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        UPDATE hookstride_data.events SET payload='{}';
        RAISE EXCEPTION 'Runtime bypassed write authorization';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END;
$$;
RESET SESSION AUTHORIZATION;
GRANT SELECT ON hookstride_data.events TO hookstride_prod_go_api;
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$ BEGIN
    IF hookstride_data.api_contract_ready() THEN RAISE EXCEPTION 'direct grant escaped readiness'; END IF;
END; $$;
RESET SESSION AUTHORIZATION;
REVOKE SELECT ON hookstride_data.events FROM hookstride_prod_go_api;
REVOKE EXECUTE ON FUNCTION hookstride_data.api_accept_events(bytea,text,bytea,jsonb,uuid,boolean) FROM hookstride_prod_go_api;
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$ BEGIN
    IF hookstride_data.api_contract_ready() THEN RAISE EXCEPTION 'missing acceptance permission escaped readiness'; END IF;
END; $$;
RESET SESSION AUTHORIZATION;
GRANT EXECUTE ON FUNCTION hookstride_data.api_accept_events(bytea,text,bytea,jsonb,uuid,boolean) TO hookstride_prod_go_api;
SET SESSION AUTHORIZATION hookstride_prod_go_worker;
DO $$
BEGIN
    BEGIN
        PERFORM hookstride_data.api_event_details(decode(repeat('01',32),'hex'),ARRAY['33000000-0000-4000-8000-000000000001'::uuid]);
        RAISE EXCEPTION 'Worker inherited API function permission';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END;
$$;
RESET SESSION AUTHORIZATION;
ROLLBACK;
