
SET SESSION AUTHORIZATION hookstride_prod_go_worker;
INSERT INTO hookstride_data.delivery_attempts(event_id,attempt_number,http_status,outcome,event_age_ms,internal_pre_dispatch_us,receiver_response_us,due_wait_ms,failure_type)
VALUES ('33000000-0000-4000-8000-000000000001',2,429,'retry',2,1400,22000,0,'synthetic_internal_untrusted_text');
INSERT INTO hookstride_data.delivery_attempts(event_id,attempt_number,http_status,outcome,event_age_ms,internal_pre_dispatch_us,receiver_response_us,due_wait_ms,failure_type,dispatch_duration_us,observed_dns_us,observed_connect_us,observed_tls_us)
VALUES ('33000000-0000-4000-8000-000000000001',3,200,'delivered',3,1500,27000,0,NULL,28750,NULL,1250,2200),
       ('33000000-0000-4000-8000-000000000002',1,200,'delivered',3,1500,27000,0,NULL,999999,888888,777777,666666);
DO $$ BEGIN
    BEGIN
        INSERT INTO hookstride_data.delivery_attempts(event_id,attempt_number,outcome,event_age_ms,internal_pre_dispatch_us,observed_dns_us)
        VALUES ('33000000-0000-4000-8000-000000000001',4,'failed',0,0,-1);
        RAISE EXCEPTION 'Negative timing accepted';
    EXCEPTION WHEN check_violation THEN NULL; END;
END $$;
RESET SESSION AUTHORIZATION;
-- A corrupted denormalized outbox tuple does not expose foreign queue timing.
INSERT INTO hookstride_data.delivery_outbox(event_id,scope_project,scope_destination,available_at)
VALUES ('33000000-0000-4000-8000-000000000001','11000000-0000-4000-8000-000000000002',
 '22000000-0000-4000-8000-000000000001',now()+interval '1 hour');
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$ BEGIN
    IF hookstride_data.api_contract_ready() IS DISTINCT FROM true
       OR hookstride_data.api_contract_ready_v2() IS DISTINCT FROM false THEN
        RAISE EXCEPTION 'Legacy inventory readiness before timing grants';
    END IF;
    BEGIN
        PERFORM * FROM hookstride_data.api_event_details_v2(decode(repeat('01',32),'hex'),ARRAY['33000000-0000-4000-8000-000000000001']::uuid[]);
        RAISE EXCEPTION 'Dormant wrapper was accessible';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END $$;
RESET SESSION AUTHORIZATION;
GRANT EXECUTE ON FUNCTION hookstride_data.api_event_details_v2(bytea,uuid[]) TO hookstride_prod_go_api;
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$ BEGIN
    IF hookstride_data.api_contract_ready() OR hookstride_data.api_contract_ready_v2() THEN
        RAISE EXCEPTION 'Partial inventory accepted';
    END IF;
END $$;
RESET SESSION AUTHORIZATION;
GRANT EXECUTE ON FUNCTION hookstride_data.api_event_list_v2(bytea,text,text,text,text,text,text,integer,timestamptz,timestamptz,bigint,bigint,boolean,text,text) TO hookstride_prod_go_api;
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$
DECLARE
    own_key bytea := decode(repeat('01',32),'hex');
    dashboard_key bytea := decode(repeat('11',32),'hex');
    own_event uuid := '33000000-0000-4000-8000-000000000001';
    foreign_event uuid := '33000000-0000-4000-8000-000000000002';
    forbidden bytea;
    r record;
BEGIN
    IF NOT hookstride_data.api_contract_ready() OR NOT hookstride_data.api_contract_ready_v2() THEN
        RAISE EXCEPTION 'Complete exact timing inventory refused';
    END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_event_details(own_key,ARRAY[own_event]);
    IF r.record->'attempts'->0->>'duration_ms' IS NOT NULL THEN
        RAISE EXCEPTION 'Legacy response changed';
    END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_event_details_v2(own_key,ARRAY[own_event,foreign_event]);
    IF r.authorized IS DISTINCT FROM true OR r.record->>'id' IS DISTINCT FROM own_event::text
        OR r.record->>'next_attempt_at' IS NOT NULL
        OR (r.record->'attempts'->0->>'duration_ms')::numeric IS DISTINCT FROM 28.75
        OR (r.record->'attempts'->0->>'observed_connect_ms')::numeric IS DISTINCT FROM 1.25
        OR (r.record->'attempts'->0->>'observed_tls_ms')::numeric IS DISTINCT FROM 2.2
        OR r.record->'attempts'->0->>'observed_dns_ms' IS NOT NULL
        OR r.record->'attempts'->1->>'duration_ms' IS NOT NULL
        OR r.record->'attempts'->1->>'error' IS DISTINCT FROM 'unknown'
        OR r.record->'attempts'->2->>'duration_ms' IS NOT NULL
        OR r.record->'attempts'->0->>'status_code' IS DISTINCT FROM '200' THEN
        RAISE EXCEPTION 'Timing units, absent trace, legacy writes, or project scope failed';
    END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_event_details_v2(own_key,ARRAY[foreign_event]);
    IF r.record IS NOT NULL THEN RAISE EXCEPTION 'Foreign details'; END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_event_list_v2(own_key,'','','','','','',0,NULL,NULL,50,0,false,'','');
    IF r.total <> 1 OR r.results->0->>'id' IS DISTINCT FROM own_event::text OR r.results->0->>'next_attempt_at' IS NOT NULL THEN
        RAISE EXCEPTION 'Foreign list/outbox scope';
    END IF;
    IF EXISTS(SELECT FROM hookstride_data.api_event_list_v2(own_key,'','','','','','',0,NULL,NULL,50,0,true,'',''))
       OR NOT EXISTS(SELECT FROM hookstride_data.api_event_list_v2(dashboard_key,'','','','','','',0,NULL,NULL,50,0,true,'',''))
       OR EXISTS(SELECT FROM hookstride_data.api_event_list_v2(dashboard_key,'','','','','','',0,NULL,NULL,50,1,true,'',''))
       OR EXISTS(SELECT FROM hookstride_data.api_event_list_v2(own_key,'','','','','','',0,NULL,NULL,50,1000001,false,'',''))
       OR EXISTS(SELECT FROM hookstride_data.api_event_details_v2(own_key,array_fill(own_event,ARRAY[201])) WHERE authorized)
       OR EXISTS(SELECT FROM hookstride_data.api_event_details_v2(own_key,ARRAY[own_event,NULL::uuid]) WHERE authorized)
       OR EXISTS(SELECT FROM hookstride_data.api_event_details_v2(own_key,ARRAY[[own_event],[foreign_event]]) WHERE authorized)
       OR EXISTS(SELECT FROM hookstride_data.api_event_list_v2(own_key,'','','invalid-uuid','','','',0,NULL,NULL,50,0,false,'',''))
       OR EXISTS(SELECT FROM hookstride_data.api_event_list_v2(own_key,'','','','','','not-uuid',0,NULL,NULL,50,0,false,'',''))
       OR EXISTS(SELECT FROM hookstride_data.api_event_list_v2(own_key,'','','','','','',0,NULL,NULL,50,0,false,'bad',''))
       OR EXISTS(SELECT FROM hookstride_data.api_event_list_v2(own_key,'invalid','','','','','',0,NULL,NULL,50,0,false,'',''))
       OR EXISTS(SELECT FROM hookstride_data.api_event_list_v2(own_key,'','','','','','',600,NULL,NULL,50,0,false,'',''))
       OR EXISTS(SELECT FROM hookstride_data.api_event_list_v2(own_key,'','','','','','',0,'infinity',NULL,50,0,false,'','')) THEN
        RAISE EXCEPTION 'Export or history bounds broadened';
    END IF;
    FOR forbidden IN SELECT decode(repeat(k,32),'hex') FROM unnest(ARRAY['03','04','05','06','07','08','09','10','ff']) k LOOP
        IF EXISTS(SELECT FROM hookstride_data.api_event_details_v2(forbidden,ARRAY[own_event]) WHERE authorized)
           OR EXISTS(SELECT FROM hookstride_data.api_event_list_v2(forbidden,'','','','','','',0,NULL,NULL,50,0,false,'','')) THEN
            RAISE EXCEPTION 'Unauthorized timing or list';
        END IF;
    END LOOP;
    BEGIN
        PERFORM observed_dns_us FROM hookstride_data.delivery_attempts;
        RAISE EXCEPTION 'Direct table read';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
    BEGIN
        UPDATE hookstride_data.delivery_attempts SET observed_dns_us=0;
        RAISE EXCEPTION 'Direct table update';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END $$;
RESET SESSION AUTHORIZATION;
-- Extra PUBLIC access or an unsafe definer search path invalidates both generations.
GRANT EXECUTE ON FUNCTION hookstride_data.api_event_details_v2(bytea,uuid[]) TO PUBLIC;
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$ BEGIN
    IF hookstride_data.api_contract_ready() OR hookstride_data.api_contract_ready_v2() THEN RAISE EXCEPTION 'Public wrapper grant accepted'; END IF;
END $$;
RESET SESSION AUTHORIZATION;
REVOKE EXECUTE ON FUNCTION hookstride_data.api_event_details_v2(bytea,uuid[]) FROM PUBLIC;
ALTER FUNCTION hookstride_data.api_event_details_v2(bytea,uuid[]) SET search_path TO public;
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$ BEGIN
    IF hookstride_data.api_contract_ready() OR hookstride_data.api_contract_ready_v2() THEN RAISE EXCEPTION 'Unsafe definer path accepted'; END IF;
END $$;
RESET SESSION AUTHORIZATION;
ALTER FUNCTION hookstride_data.api_event_details_v2(bytea,uuid[]) SET search_path TO pg_catalog;
-- Unexpected definer or direct read grant must invalidate both generations.
CREATE FUNCTION hookstride_data.timing_fixture_unknown() RETURNS integer LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$ SELECT 1 $$;
REVOKE ALL ON FUNCTION hookstride_data.timing_fixture_unknown() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hookstride_data.timing_fixture_unknown() TO hookstride_prod_go_api;
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$ BEGIN
    IF hookstride_data.api_contract_ready() OR hookstride_data.api_contract_ready_v2() THEN RAISE EXCEPTION 'Unknown definer accepted'; END IF;
END $$;
RESET SESSION AUTHORIZATION;
REVOKE EXECUTE ON FUNCTION hookstride_data.timing_fixture_unknown() FROM hookstride_prod_go_api;
GRANT SELECT(observed_dns_us) ON hookstride_data.delivery_attempts TO hookstride_prod_go_api;
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$ BEGIN
    IF hookstride_data.api_contract_ready() OR hookstride_data.api_contract_ready_v2() THEN RAISE EXCEPTION 'Extra direct column privilege accepted'; END IF;
END $$;
RESET SESSION AUTHORIZATION;
REVOKE SELECT(observed_dns_us) ON hookstride_data.delivery_attempts FROM hookstride_prod_go_api;
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$ BEGIN
    IF NOT hookstride_data.api_contract_ready() OR NOT hookstride_data.api_contract_ready_v2() THEN RAISE EXCEPTION 'Restored exact inventory refused'; END IF;
END $$;
RESET SESSION AUTHORIZATION;
ROLLBACK;
