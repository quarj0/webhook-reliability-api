-- Validate no implicit install or grant: legacy readiness still exact, new
-- functions and their internal helpers have no API/PUBLIC/other-role access.
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$ BEGIN
    IF (NOT hookstride_data.api_contract_ready()) IS DISTINCT FROM FALSE THEN RAISE EXCEPTION 'Legacy readiness changed by dormant draft'; END IF;
    BEGIN
        PERFORM hookstride_data.api_event_details_v2(decode(repeat('01',32),'hex'),ARRAY['33000000-0000-4000-8000-000000000001'::uuid],false);
        RAISE EXCEPTION 'Dormant function executable';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END; $$;
RESET SESSION AUTHORIZATION;
-- Temporary fixture-only grants. Existing deployed readiness intentionally
-- rejects any extra executable definer until a future exact v2 activation.
GRANT EXECUTE ON FUNCTION hookstride_data.api_event_details_v2(bytea,uuid[],boolean),
    hookstride_data.api_event_list_v2(bytea,text,text,text,text,text,text,integer,timestamptz,timestamptz,bigint,bigint,boolean,text,text,boolean,boolean),
    hookstride_data.api_event_stats_v2(bytea) TO hookstride_prod_go_api;
SET ROLE hookstride_prod_go_api;
DO $$ BEGIN
    IF (EXISTS(SELECT FROM hookstride_data.api_event_details_v2(
        decode(repeat('01',32),'hex'),ARRAY['33000000-0000-4000-8000-000000000001'::uuid],false)
        WHERE authorized OR record IS NOT NULL)) IS DISTINCT FROM FALSE THEN RAISE EXCEPTION 'SET ROLE fooled v2 history'; END IF;
END; $$;
RESET ROLE;
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$
DECLARE
    read_key bytea:=decode(repeat('01',32),'hex');
    dashboard_key bytea:=decode(repeat('11',32),'hex');
    export_key bytea:=decode(repeat('12',32),'hex');
    legacy_key bytea:=decode(repeat('13',32),'hex');
    metrics_key bytea:=decode(repeat('10',32),'hex');
    own_event uuid:='33000000-0000-4000-8000-000000000001';
    foreign_event uuid:='33000000-0000-4000-8000-000000000002';
    expired_id uuid;
    denied bytea;
    r record;
BEGIN
    IF (hookstride_data.api_contract_ready()) IS DISTINCT FROM FALSE THEN
        RAISE EXCEPTION 'Legacy readiness did not reject uncommissioned additional grants';
    END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_event_details(read_key,ARRAY[own_event]);
    IF (NOT r.authorized OR r.record->>'id'<>own_event::text
       OR r.record->'attempts'->0->>'response_body'<>'') IS DISTINCT FROM FALSE THEN
        RAISE EXCEPTION 'Legacy signature or body redaction changed';
    END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_event_stats(read_key);
    IF (r.total<>9 OR r.project<>'11000000-0000-4000-8000-000000000001') IS DISTINCT FROM FALSE THEN
        RAISE EXCEPTION 'Legacy stats shape changed';
    END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_event_details_v2(read_key,ARRAY[own_event,foreign_event],false);
    IF (NOT r.authorized OR r.record->>'id'<>own_event::text
       OR (r.record->'attempts'->0->>'duration_ms')::numeric<>5
       OR (r.record->'attempts'->0->>'observed_dns_ms')::numeric<>0.1
       OR (r.record->'attempts'->0->>'observed_connect_ms')::numeric<>0.2
       OR (r.record->'attempts'->0->>'observed_tls_ms')::numeric<>0.3
       OR (r.record->>'last_receiver_response_ms')::numeric<>2.5
       OR r.record->'attempts'->0->>'response_body'<>''
       OR r.record->'attempts'->0->'request_headers' IS DISTINCT FROM
         jsonb_build_object('Content-Type','application/json','Authorization','[REDACTED]',
             'X-Webhook-Id',own_event::text,'X-Webhook-Signature','[REDACTED]')
       OR r.record->'attempts'->0->'response_headers' IS DISTINCT FROM
         '{"Content-Type":"application/json","Content-Length":"42","Retry-After":"7"}'::jsonb
       OR r.record::text LIKE '%synthetic-secret%') IS DISTINCT FROM FALSE THEN
        RAISE EXCEPTION 'V2 detail evidence or scope failed';
    END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_event_details_v2(read_key,ARRAY[foreign_event],false);
    IF (NOT r.authorized OR r.record IS NOT NULL) IS DISTINCT FROM FALSE THEN RAISE EXCEPTION 'Foreign v2 detail leaked'; END IF;
    FOR expired_id IN SELECT unnest(ARRAY[
       '33000000-0000-4000-8000-000000000011','33000000-0000-4000-8000-000000000012',
       '33000000-0000-4000-8000-000000000013']::uuid[]) LOOP
       SELECT * INTO STRICT r FROM hookstride_data.api_event_details_v2(read_key,ARRAY[expired_id],false);
       IF (r.record->>'status'<>'expired_for_credits' OR r.record->'payload'<>'null'::jsonb) IS DISTINCT FROM FALSE THEN
           RAISE EXCEPTION 'Expired held payload leaked';
       END IF;
    END LOOP;
    SELECT * INTO STRICT r FROM hookstride_data.api_event_details_v2(read_key,ARRAY['33000000-0000-4000-8000-000000000009'::uuid],false);
    IF (r.record->>'transport'<>'polling' OR r.record->'polling' IS DISTINCT FROM
       '{"position":"1","consumer_groups":2,"polled_groups":2,"acknowledged_groups":2,"state":"acknowledged"}'::jsonb) IS DISTINCT FROM FALSE THEN
       RAISE EXCEPTION 'Polling group scope/lease ACK evidence mismatch';
    END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_event_stats_v2(metrics_key);
    IF (r.project<>'11000000-0000-4000-8000-000000000001' OR r.total<>5 OR r.delivered<>1
       OR r.failed<>1 OR r.pending<>2 OR r.polling<>1 OR r.held_for_credits<>1 OR r.expired_for_credits<>3) IS DISTINCT FROM FALSE THEN
        RAISE EXCEPTION 'Expanded stats mismatch';
    END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_event_list_v2(read_key,'','','','','','',0,NULL,NULL,50,0,false,'','',false,false);
    IF (r.total<>9 OR jsonb_array_length(r.results)<>9 OR r.results::text LIKE '%expired_secret%'
       OR r.results::text LIKE '%payload_preview%' OR r.results::text LIKE '%33000000-0000-4000-8000-000000000002%') IS DISTINCT FROM FALSE THEN
        RAISE EXCEPTION 'List incorrectly exposed or omitted records';
    END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_event_list_v2(read_key,'expired_for_credits','','','','','',0,NULL,NULL,50,0,false,'','',false,false);
    IF (r.total<>3) IS DISTINCT FROM FALSE THEN RAISE EXCEPTION 'Expiry filter mismatch'; END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_event_list_v2(read_key,'','','','','503','',0,NULL,NULL,50,0,false,'','',false,false);
    IF (r.total<>1 OR r.results->0->>'id'<>'33000000-0000-4000-8000-000000000008') IS DISTINCT FROM FALSE THEN RAISE EXCEPTION 'HTTP search mismatch'; END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_event_list_v2(read_key,'','','','','','',-2,NULL,NULL,50,0,false,'','',false,false);
    IF (r.total<>1 OR r.results->0->>'id'<>own_event::text) IS DISTINCT FROM FALSE THEN RAISE EXCEPTION 'HTTP class mismatch'; END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_event_list_v2(read_key,'','','','incoming','','',0,NULL,NULL,50,0,false,'44000000-0000-4000-8000-000000000001','idem-fixture',false,false);
    IF (r.total<>1 OR r.results->0->>'id'<>'33000000-0000-4000-8000-000000000007') IS DISTINCT FROM FALSE THEN RAISE EXCEPTION 'Source/idempotency mismatch'; END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_event_details_v2(read_key,ARRAY['33000000-0000-4000-8000-000000000007'::uuid],false);
    IF (r.record->'next_attempt_at' <> 'null'::jsonb) IS DISTINCT FROM FALSE THEN
        RAISE EXCEPTION 'Mismatched outbox scope leaked into detail';
    END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_event_list_v2(read_key,'pending','fixture.pending','','','','',0,NULL,NULL,50,0,false,'','',false,false);
    IF (r.total<>1 OR r.results->0->'next_attempt_at'<>'null'::jsonb) IS DISTINCT FROM FALSE THEN
        RAISE EXCEPTION 'Mismatched outbox scope leaked into list';
    END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_event_details_v2(read_key,ARRAY['33000000-0000-4000-8000-000000000015'::uuid],false);
    IF (r.record->>'next_attempt_at' IS NULL OR (r.record->>'next_attempt_at')::timestamptz<>now()+interval '2 hour') IS DISTINCT FROM FALSE THEN
        RAISE EXCEPTION 'Exact matching outbox scope lost detail timing';
    END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_event_list_v2(read_key,'pending','fixture.valid_queue','','','','',0,NULL,NULL,50,0,false,'','',false,false);
    IF (r.total<>1 OR (r.results->0->>'next_attempt_at')::timestamptz<>now()+interval '2 hour') IS DISTINCT FROM FALSE THEN
        RAISE EXCEPTION 'Exact matching outbox scope lost list timing';
    END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_event_list_v2(dashboard_key,'','fixture.event','','','',own_event::text,0,NULL,NULL,50,0,false,'','',false,true);
    IF (r.total<>1 OR NOT (r.results->0 ? 'payload_preview')) IS DISTINCT FROM FALSE THEN RAISE EXCEPTION 'Dashboard preview missing'; END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_event_list_v2(dashboard_key,'expired_for_credits','','','','','',0,NULL,NULL,50,0,false,'','',false,true);
    IF (r.total<>3 OR r.results::text LIKE '%payload_preview%') IS DISTINCT FROM FALSE THEN RAISE EXCEPTION 'Expired preview leaked'; END IF;
    IF (NOT EXISTS(SELECT FROM hookstride_data.api_event_list_v2(dashboard_key,'','','','','','',0,NULL,NULL,2000,0,true,'','',false,false) WHERE total=9)
       OR NOT EXISTS(SELECT FROM hookstride_data.api_event_list_v2(export_key,'','','','','','',0,NULL,NULL,200,0,false,'','',true,false) WHERE total=9)
       OR EXISTS(SELECT FROM hookstride_data.api_event_list_v2(export_key,'','','','','','',0,NULL,NULL,200,0,false,'','',false,false))
       OR EXISTS(SELECT FROM hookstride_data.api_event_list_v2(read_key,'','','','','','',0,NULL,NULL,200,0,false,'','',true,false))
       OR EXISTS(SELECT FROM hookstride_data.api_event_list_v2(legacy_key,'','','','','','',0,NULL,NULL,200,0,false,'','',true,false))
       OR EXISTS(SELECT FROM hookstride_data.api_event_list_v2(dashboard_key,'','','','','','',0,NULL,NULL,200,0,false,'','',true,false))
       OR EXISTS(SELECT FROM hookstride_data.api_event_list_v2(read_key,'','','','','','',0,NULL,NULL,200,0,true,'','',false,false))
       OR EXISTS(SELECT FROM hookstride_data.api_event_list_v2(read_key,'','','','','','',0,NULL,NULL,50,0,false,'','',false,true))
       OR NOT EXISTS(SELECT FROM hookstride_data.api_event_details_v2(export_key,ARRAY[own_event],true) WHERE authorized AND record IS NOT NULL)
       OR EXISTS(SELECT FROM hookstride_data.api_event_details_v2(export_key,ARRAY[own_event],false) WHERE authorized)
       OR EXISTS(SELECT FROM hookstride_data.api_event_details_v2(legacy_key,ARRAY[own_event],true) WHERE authorized)) IS DISTINCT FROM FALSE THEN
        RAISE EXCEPTION 'Project export/dashboard/ordinary scope escaped';
    END IF;
    FOR denied IN SELECT decode(repeat(k,32),'hex') FROM unnest(ARRAY['03','04','05','06','07','08','09','14','15','16','ff']) AS k LOOP
        IF (EXISTS(SELECT FROM hookstride_data.api_event_details_v2(denied,ARRAY[own_event],false) WHERE authorized OR record IS NOT NULL)
           OR EXISTS(SELECT FROM hookstride_data.api_event_list_v2(denied,'','','','','','',0,NULL,NULL,50,0,false,'','',false,false))
           OR EXISTS(SELECT FROM hookstride_data.api_event_stats_v2(denied))) IS DISTINCT FROM FALSE THEN
            RAISE EXCEPTION 'Invalid identity/role/lease/scope accepted';
        END IF;
    END LOOP;
    IF (EXISTS(SELECT FROM hookstride_data.api_event_details_v2(read_key,array_fill(own_event,ARRAY[201]),false) WHERE authorized)
       OR EXISTS(SELECT FROM hookstride_data.api_event_details_v2(read_key,ARRAY[[own_event],[own_event]],false) WHERE authorized)
       OR EXISTS(SELECT FROM hookstride_data.api_event_details_v2(read_key,ARRAY[NULL::uuid],false) WHERE authorized)
       OR EXISTS(SELECT FROM hookstride_data.api_event_details_v2(decode('01','hex'),ARRAY[own_event],false) WHERE authorized)
       OR EXISTS(SELECT FROM hookstride_data.api_event_list_v2(read_key,'','','','','','',0,NULL,NULL,-1,0,false,'','',false,false))
       OR EXISTS(SELECT FROM hookstride_data.api_event_list_v2(read_key,'','','','','','',0,NULL,NULL,50,-1,false,'','',false,false))
       OR EXISTS(SELECT FROM hookstride_data.api_event_list_v2(read_key,'','','invalid','','','',0,NULL,NULL,50,0,false,'','',false,false))
       OR EXISTS(SELECT FROM hookstride_data.api_event_list_v2(read_key,'','','','','','',0,NULL,NULL,50,1000001,false,'','',false,false))) IS DISTINCT FROM FALSE THEN
       RAISE EXCEPTION 'Malformed/unbounded input accepted';
    END IF;
    BEGIN
        PERFORM 1 FROM hookstride_data.events;
        RAISE EXCEPTION 'Direct event access granted';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
    BEGIN
        PERFORM 1 FROM hookstride_data.api_keys;
        RAISE EXCEPTION 'Direct credential access granted';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
    BEGIN
        UPDATE hookstride_data.events SET payload='{}';
        RAISE EXCEPTION 'Direct event mutation granted';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
    BEGIN
        PERFORM hookstride_data.event_history_v2_authorized(read_key,'events:read',false);
        RAISE EXCEPTION 'Internal helper granted to runtime';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END;
$$;
RESET SESSION AUTHORIZATION;
SET SESSION AUTHORIZATION hookstride_prod_go_worker;
DO $$ BEGIN
    BEGIN
        PERFORM hookstride_data.api_event_details_v2(decode(repeat('01',32),'hex'),
            ARRAY['33000000-0000-4000-8000-000000000001'::uuid],false);
        RAISE EXCEPTION 'Worker inherited v2 read permission';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END; $$;
RESET SESSION AUTHORIZATION;
REVOKE EXECUTE ON FUNCTION hookstride_data.api_event_details_v2(bytea,uuid[],boolean),
    hookstride_data.api_event_list_v2(bytea,text,text,text,text,text,text,integer,timestamptz,timestamptz,bigint,bigint,boolean,text,text,boolean,boolean),
    hookstride_data.api_event_stats_v2(bytea) FROM hookstride_prod_go_api;
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$ BEGIN
    IF (NOT hookstride_data.api_contract_ready()) IS DISTINCT FROM FALSE THEN RAISE EXCEPTION 'Exact legacy readiness was not restored'; END IF;
END; $$;
RESET SESSION AUTHORIZATION;
ROLLBACK;
\echo 'Versioned restricted history fixture passed; dormant draft and all changes rolled back'
