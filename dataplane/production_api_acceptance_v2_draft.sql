-- Dormant release draft: production-only API v2 outbound acceptance.
-- Not installed by bootstrap, not granted to API. Test inside rolled-back fixture.
-- Versioned scope publisher, worker readiness and receipt/status adapter are
-- separate prerequisites; legacy signatures and readiness stay unchanged.
CREATE FUNCTION hookstride_data.api_v2_scope_allowed(grants text[], required_scope text)
RETURNS boolean LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    WITH catalog AS (
        SELECT ARRAY['events:write','events:read','events:replay','destinations:read',
          'destinations:write','sources:read','sources:write','routes:read','routes:write',
          'metrics:read','alerts:read','alerts:write','usage:read','destinations:test']::text[] AS allowed
    )
    SELECT CASE WHEN required_scope IS NULL OR NOT required_scope=ANY(allowed) THEN false
      WHEN grants IS NULL THEN required_scope<>'destinations:test'
      WHEN array_ndims(grants) IS DISTINCT FROM 1 THEN false
      ELSE coalesce(cardinality(grants)>0 AND array_position(grants,NULL::text) IS NULL
          AND grants<@allowed AND cardinality(grants)=(SELECT count(DISTINCT x) FROM unnest(grants) x)
          AND required_scope=ANY(grants),false) END FROM catalog;
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_v2_scope_allowed(text[],text) FROM PUBLIC;
CREATE FUNCTION hookstride_data.api_admission_project_v2(key_digest bytea, operation text)
RETURNS text LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT p.id::text FROM hookstride_data.api_keys k
    JOIN hookstride_data.projects p ON p.id = k.project_id
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id = p.id
    JOIN hookstride_data.workspace_intake_grants g ON (g.workspace_id,g.allocation_id,g.allocation_epoch)=
      (b.workspace_id,p.delivery_authority_allocation_id,p.delivery_authority_grant_epoch)
    JOIN hookstride_data.workspace_intake_grant_projects gp ON (gp.allocation_id,gp.project_id)=(g.allocation_id,p.id)
    WHERE k.digest = key_digest AND octet_length(key_digest)=32
      AND operation IN ('events:write','events:replay','destinations:test') AND session_user='hookstride_prod_go_api'
      AND hookstride_data.api_v2_scope_allowed(k.scopes,operation)
      AND p.environment='production' AND p.active AND k.revoked_at IS NULL
      AND (k.expires_at IS NULL OR k.expires_at>statement_timestamp())
      AND p.config_expires_at>statement_timestamp()
      AND p.delivery_authority_epoch=1 AND p.delivery_authority_handoff_epoch IS NOT NULL
      AND p.delivery_authority_login=to_regrole('hookstride_prod_go_worker')::oid
      AND g.month=date_trunc('month',clock_timestamp() AT TIME ZONE 'UTC')::date
      AND g.sealed_at IS NULL AND g.expires_at>clock_timestamp()
      AND NOT EXISTS(SELECT FROM hookstride_data.dashboard_read_keys dr WHERE dr.digest=k.digest);
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_admission_project_v2(bytea,text) FROM PUBLIC;


CREATE FUNCTION hookstride_data.api_accept_events_v2(
    key_digest bytea, receipt_key text, request_fingerprint bytea,
    deliveries jsonb, replay_source uuid, include_detail boolean, intent text, allow_hold boolean
) RETURNS TABLE(result jsonb, duplicate boolean, detail jsonb, accepted_at timestamptz, accepted_payload jsonb)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    tenant uuid;
    allowance bigint;
    can_read boolean;
    needed text := CASE intent WHEN 'live' THEN 'events:write' WHEN 'replay' THEN 'events:replay'
        WHEN 'destination-test' THEN 'destinations:test' END;
    held_id uuid;
    held_deadline timestamptz;
    hold_bytes bigint;
    receipt_scope text;
    stored_fingerprint bytea;
    item jsonb;
    item_count integer;
    locked_count integer;
    replay_row hookstride_data.events%ROWTYPE;
BEGIN
    IF session_user<>'hookstride_prod_go_api' OR needed IS NULL OR allow_hold IS NULL
       OR (intent='replay') IS DISTINCT FROM (replay_source IS NOT NULL)
       OR (allow_hold AND (intent<>'live' OR receipt_key IS NULL OR receipt_key=''))
       OR (intent='destination-test' AND include_detail IS DISTINCT FROM false) THEN
        RAISE EXCEPTION USING ERRCODE='HSA01', MESSAGE='invalid acceptance intent';
    END IF;
    -- Authorize and lock the canonical credential/project within this write.
    -- Caller cannot select a project, operation, receipt scope, or quota.
    SELECT p.id,p.monthly_limit,hookstride_data.api_v2_scope_allowed(k.scopes,'events:read')
      INTO tenant,allowance,can_read
    FROM hookstride_data.api_keys k JOIN hookstride_data.projects p ON p.id=k.project_id
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
    JOIN hookstride_data.workspace_intake_grants g ON (g.workspace_id,g.allocation_id,g.allocation_epoch)=
      (b.workspace_id,p.delivery_authority_allocation_id,p.delivery_authority_grant_epoch)
    JOIN hookstride_data.workspace_intake_grant_projects gp ON (gp.allocation_id,gp.project_id)=(g.allocation_id,p.id)
    WHERE k.digest=key_digest AND octet_length(key_digest)=32
      AND p.environment='production' AND p.active AND k.revoked_at IS NULL
      AND hookstride_data.api_v2_scope_allowed(k.scopes,needed)
      AND (k.expires_at IS NULL OR k.expires_at>clock_timestamp())
      AND p.config_expires_at>clock_timestamp()
      AND p.delivery_authority_epoch=1 AND p.delivery_authority_handoff_epoch IS NOT NULL
      AND p.delivery_authority_login=to_regrole('hookstride_prod_go_worker')::oid
      AND g.month=date_trunc('month',clock_timestamp() AT TIME ZONE 'UTC')::date
      AND g.sealed_at IS NULL AND g.expires_at>clock_timestamp()
      AND NOT EXISTS (SELECT FROM hookstride_data.dashboard_read_keys dr WHERE dr.digest=k.digest)
    FOR SHARE OF p,k,b,gp;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSA01', MESSAGE='invalid credential';
    END IF;
    -- Recheck time-bounded credentials after acquiring locks.
    IF NOT EXISTS (SELECT FROM hookstride_data.api_keys k JOIN hookstride_data.projects p ON p.id=k.project_id
       WHERE k.digest=key_digest AND p.id=tenant AND p.config_expires_at>clock_timestamp()
       AND (k.expires_at IS NULL OR k.expires_at>clock_timestamp())) THEN
        RAISE EXCEPTION USING ERRCODE='HSA01', MESSAGE='expired credential';
    END IF;
    IF receipt_key IS NULL OR length(receipt_key)>255 OR include_detail IS NULL
       OR request_fingerprint IS NULL OR octet_length(request_fingerprint)<>32 THEN
        RAISE invalid_parameter_value USING MESSAGE='invalid acceptance input';
    END IF;
    IF replay_source IS NULL THEN
        IF jsonb_typeof(deliveries) IS DISTINCT FROM 'array' THEN RAISE invalid_parameter_value; END IF;
        item_count:=jsonb_array_length(deliveries);
        IF item_count NOT BETWEEN 1 AND 25 OR (item_count>1 AND receipt_key='') THEN
            RAISE invalid_parameter_value USING MESSAGE='invalid batch size';
        END IF;
        FOR item IN SELECT value FROM jsonb_array_elements(deliveries) LOOP
            IF jsonb_typeof(item)<>'object' OR NOT (item ?& ARRAY['endpoint','event_type','payload'])
              OR item - ARRAY['endpoint','event_type','payload'] <> '{}'::jsonb
              OR jsonb_typeof(item->'endpoint')<>'string'
              OR item->>'endpoint' !~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
              OR jsonb_typeof(item->'event_type')<>'string'
              OR item->>'event_type' COLLATE "C" !~ '^[ -~]{1,160}$'
              OR octet_length((item->'payload')::text)>262144 THEN
                RAISE invalid_parameter_value USING MESSAGE='invalid delivery';
            END IF;
        END LOOP;
        IF (SELECT count(DISTINCT d->>'endpoint') FROM jsonb_array_elements(deliveries) d)<>item_count THEN
            RAISE invalid_parameter_value USING MESSAGE='duplicate destination';
        END IF;
        IF intent='destination-test' THEN
            IF item_count<>1 OR deliveries->0->>'event_type'<>'webhook.test'
               OR deliveries->0->'payload' IS DISTINCT FROM '{"source":"destination_test"}'::jsonb THEN
                RAISE invalid_parameter_value USING MESSAGE='invalid destination test';
            END IF;
            receipt_scope:='destination-test:'||(deliveries->0->>'endpoint');
        ELSE
            receipt_scope:=CASE WHEN item_count=1 THEN deliveries->0->>'endpoint' ELSE 'fanout' END;
        END IF;
    ELSE
        IF deliveries IS NOT NULL AND deliveries<>'[]'::jsonb THEN RAISE invalid_parameter_value; END IF;
        item_count:=1;
        receipt_scope:='replay:'||replay_source::text;
        -- A replay credential may not set the original payload or fingerprint.
        IF request_fingerprint<>sha256(convert_to(receipt_scope,'UTF8')) THEN RAISE invalid_parameter_value; END IF;
    END IF;

    duplicate:=false;
    IF receipt_key<>'' THEN
        INSERT INTO hookstride_data.acceptance_receipts(project_id,scope,idempotency_key,fingerprint)
        VALUES(tenant,receipt_scope,receipt_key,request_fingerprint) ON CONFLICT DO NOTHING;
        IF NOT FOUND THEN
            SELECT r.fingerprint,r.result INTO STRICT stored_fingerprint,result
            FROM hookstride_data.acceptance_receipts r
            WHERE r.project_id=tenant AND r.scope=receipt_scope AND r.idempotency_key=receipt_key;
            IF stored_fingerprint<>request_fingerprint THEN
                RAISE EXCEPTION USING ERRCODE='HSA03', MESSAGE='receipt conflict';
            END IF;
            IF jsonb_array_length(result)=0 THEN RAISE data_exception USING MESSAGE='empty receipt'; END IF;
            duplicate:=true;
            IF include_detail AND can_read AND item_count=1 THEN
                SELECT d.record INTO detail FROM hookstride_data.api_event_details(
                    key_digest,ARRAY[(result->0->>'id')::uuid]) d WHERE d.authorized;
            END IF;
            RETURN NEXT;
            RETURN;
        END IF;
    END IF;
    IF replay_source IS NOT NULL THEN
        SELECT e.* INTO replay_row FROM hookstride_data.events e
        WHERE e.project_id=tenant AND e.id=replay_source FOR SHARE;
        IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSA04', MESSAGE='event unavailable'; END IF;
        IF replay_row.status NOT IN ('delivered','failed') THEN
            RAISE EXCEPTION USING ERRCODE='HSA05', MESSAGE='event not replayable';
        END IF;
        deliveries:=jsonb_build_array(jsonb_build_object(
            'endpoint',replay_row.destination_id,'event_type',replay_row.event_type,'payload',replay_row.payload));
    END IF;

    SELECT count(*) INTO locked_count FROM (
        SELECT d.id FROM hookstride_data.destinations d
        WHERE d.project_id=tenant AND d.active AND d.transport='http'
          AND d.id IN (SELECT (value->>'endpoint')::uuid FROM jsonb_array_elements(deliveries))
        ORDER BY d.id FOR SHARE
    ) locked;
    IF locked_count<>item_count THEN
        RAISE EXCEPTION USING ERRCODE='HSA02', MESSAGE='destination unavailable';
    END IF;
    BEGIN
    -- Debit first under the same transaction. Never trust a caller-supplied
    -- funding GUC; ordinary intake does not release previously held credit.
    PERFORM set_config('hookstride.credit_hold_funding','',true);
    PERFORM hookstride_data.api_charge_acceptance(tenant,allowance,item_count);
    WITH inserted AS (
        INSERT INTO hookstride_data.events(project_id,destination_id,event_type,payload,replayed_from,idempotency_key)
        SELECT tenant,d.endpoint,d.event_type,coalesce(d.payload,'null'::jsonb),replay_source,nullif(receipt_key,'')
        FROM jsonb_to_recordset(deliveries) AS d(endpoint uuid,event_type text,payload jsonb)
        RETURNING id,destination_id,event_type,status,replayed_from,created_at
    ), queued AS (
        INSERT INTO hookstride_data.delivery_outbox(event_id,scope_project,scope_destination)
        SELECT id,tenant,destination_id FROM inserted RETURNING event_id
    )
    SELECT jsonb_agg(jsonb_build_object('id',i.id,'endpoint',i.destination_id,
       'event_type',i.event_type,'status',i.status,'replayed_from',i.replayed_from) ORDER BY i.destination_id),
       max(i.created_at) INTO result,accepted_at FROM inserted i JOIN queued q ON q.event_id=i.id;
    IF jsonb_array_length(result) IS DISTINCT FROM item_count THEN RAISE data_exception USING MESSAGE='incomplete acceptance'; END IF;
    IF receipt_key<>'' THEN
        UPDATE hookstride_data.acceptance_receipts r SET result=api_accept_events_v2.result
        WHERE r.project_id=tenant AND r.scope=receipt_scope AND r.idempotency_key=receipt_key;
    END IF;
    EXCEPTION WHEN SQLSTATE 'HS429' THEN
        IF NOT allow_hold THEN RAISE; END IF;
        SELECT coalesce(sum(pg_column_size(e.value)+octet_length(e.value::text)+256),0)::bigint
          INTO hold_bytes FROM jsonb_array_elements(deliveries) AS e(value);
        hold_bytes:=hold_bytes+octet_length(receipt_key)+octet_length(receipt_scope)+item_count*256;
        SELECT hold_id,deadline INTO STRICT held_id,held_deadline FROM hookstride_data.reserve_credit_hold(
          tenant,item_count,item_count,item_count,hold_bytes,NULL);
        WITH inserted AS (
          INSERT INTO hookstride_data.events(project_id,destination_id,event_type,payload,idempotency_key,
              status,credit_hold_id,credit_hold_expires_at)
          SELECT tenant,d.endpoint,d.event_type,coalesce(d.payload,'null'::jsonb),receipt_key,
              'held_for_credits',held_id,held_deadline
          FROM jsonb_to_recordset(deliveries) AS d(endpoint uuid,event_type text,payload jsonb)
          RETURNING id,destination_id,event_type,status,created_at
        ) SELECT jsonb_agg(jsonb_build_object('id',i.id,'endpoint',i.destination_id,'event_type',i.event_type,
                'status',i.status,'credit_hold_expires_at',held_deadline) ORDER BY i.destination_id),max(i.created_at)
            INTO result,accepted_at FROM inserted i;
        IF jsonb_array_length(result) IS DISTINCT FROM item_count THEN RAISE data_exception; END IF;
        UPDATE hookstride_data.acceptance_receipts r SET result=api_accept_events_v2.result,credit_hold_id=held_id
        WHERE r.project_id=tenant AND r.scope=receipt_scope AND r.idempotency_key=receipt_key;
        IF NOT FOUND THEN RAISE data_exception; END IF;
    END;
    -- Metering/hold reservation acquires the authoritative grant row. Recheck
    -- the exact commissioned binding and wall-clock validity after any lock wait;
    -- stale authority aborts the entire receipt/event/hold/ledger transaction.
    PERFORM 1 FROM hookstride_data.projects p
      JOIN hookstride_data.api_keys k ON k.project_id=p.id
      JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
      JOIN hookstride_data.workspace_intake_grants g ON (g.workspace_id,g.allocation_id,g.allocation_epoch)=
        (b.workspace_id,p.delivery_authority_allocation_id,p.delivery_authority_grant_epoch)
      JOIN hookstride_data.workspace_intake_grant_projects gp ON (gp.allocation_id,gp.project_id)=(g.allocation_id,p.id)
      WHERE p.id=tenant AND k.digest=key_digest AND p.config_expires_at>clock_timestamp()
        AND (k.expires_at IS NULL OR k.expires_at>clock_timestamp())
        AND g.month=date_trunc('month',clock_timestamp() AT TIME ZONE 'UTC')::date
        AND g.sealed_at IS NULL AND g.expires_at>clock_timestamp() FOR SHARE OF g;
    IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSA01',MESSAGE='acceptance authority expired'; END IF;
    IF include_detail AND item_count=1 AND (replay_source IS NULL OR can_read) THEN
        accepted_payload:=deliveries->0->'payload';
    ELSE
        accepted_at:=NULL; -- compact response; never reveal replay payload to replay-only key.
    END IF;
    RETURN NEXT;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_accept_events_v2(bytea,text,bytea,jsonb,uuid,boolean,text,boolean) FROM PUBLIC;

CREATE FUNCTION hookstride_data.api_take_admission_v2(key_digest bytea, operation text, expected_project uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE tenant uuid;
BEGIN
    SELECT p.id INTO tenant
    FROM hookstride_data.api_keys k JOIN hookstride_data.projects p ON p.id=k.project_id
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
    JOIN hookstride_data.workspace_intake_grants g ON (g.workspace_id,g.allocation_id,g.allocation_epoch)=
      (b.workspace_id,p.delivery_authority_allocation_id,p.delivery_authority_grant_epoch)
    JOIN hookstride_data.workspace_intake_grant_projects gp ON (gp.allocation_id,gp.project_id)=(g.allocation_id,p.id)
    WHERE k.digest=key_digest AND octet_length(key_digest)=32 AND p.id=expected_project
      AND operation IN ('events:write','events:replay','destinations:test') AND session_user='hookstride_prod_go_api'
      AND hookstride_data.api_v2_scope_allowed(k.scopes,operation)
      AND p.active AND p.environment='production' AND k.revoked_at IS NULL
      AND (k.expires_at IS NULL OR k.expires_at>clock_timestamp()) AND p.config_expires_at>clock_timestamp()
      AND p.delivery_authority_epoch=1 AND p.delivery_authority_handoff_epoch IS NOT NULL
      AND p.delivery_authority_login=to_regrole('hookstride_prod_go_worker')::oid
      AND g.month=date_trunc('month',clock_timestamp() AT TIME ZONE 'UTC')::date
      AND g.sealed_at IS NULL AND g.expires_at>clock_timestamp()
      AND NOT EXISTS(SELECT FROM hookstride_data.dashboard_read_keys dr WHERE dr.digest=k.digest)
    FOR SHARE OF p,k,b,gp;
    IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSA01', MESSAGE='invalid credential'; END IF;
    RETURN hookstride_data.take_project_tokens(tenant,interval '100 milliseconds',60,1)=1;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_take_admission_v2(bytea,text,uuid) FROM PUBLIC;



-- Exact legacy-plus-outbound candidate metadata proof. Not the ultimate
-- production-v2 inventory (other versioned route contracts must be composed).
-- Invoker-only, metadata proof. A successful connection or target-pin read
-- is not sufficient. A privilege regression makes the actual API unready.
CREATE FUNCTION hookstride_data.api_outbound_v2_contract_ready_draft()
RETURNS boolean LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
WITH required(signature) AS (VALUES
    ('hookstride_data.api_event_details(bytea,uuid[])'),
    ('hookstride_data.api_event_list(bytea,text,text,text,text,text,text,integer,timestamptz,timestamptz,bigint,bigint,boolean,text,text)'),
    ('hookstride_data.api_event_stats(bytea)'),
    ('hookstride_data.api_admission_project(bytea,text)'),
    ('hookstride_data.api_accept_events(bytea,text,bytea,jsonb,uuid,boolean)'),
    ('hookstride_data.api_take_admission(bytea,text,uuid)'),
    ('hookstride_data.api_inbound_source(uuid)'),
    ('hookstride_data.api_accept_inbound(uuid,uuid,bytea,jsonb)'),
    ('hookstride_data.api_take_source_admission(uuid,uuid,uuid,bytea)'),
    ('hookstride_data.api_delivery_preview(bytea,uuid)'),
    ('hookstride_data.api_destination_health(bytea,uuid,integer)'),
    ('hookstride_data.api_recovery_notices(bytea,bigint,integer)'),
    ('hookstride_data.api_delivery_metrics(bytea,integer)'),
    ('hookstride_data.api_admission_project_v2(bytea,text)'),
    ('hookstride_data.api_take_admission_v2(bytea,text,uuid)'),
    ('hookstride_data.api_accept_events_v2(bytea,text,bytea,jsonb,uuid,boolean,text,boolean)')
), functions AS (SELECT to_regprocedure(signature)::oid AS oid FROM required)
SELECT session_user='hookstride_prod_go_api' AND current_user=session_user
    AND NOT has_schema_privilege('hookstride_data','CREATE')
    AND NOT has_schema_privilege('public','CREATE')
    AND NOT EXISTS (
        SELECT FROM functions f LEFT JOIN pg_proc p ON p.oid=f.oid
        WHERE p.oid IS NULL OR NOT p.prosecdef
          OR p.proowner<>(SELECT relowner FROM pg_class WHERE oid=to_regclass('hookstride_data.projects'))
          OR NOT coalesce(p.proconfig @> ARRAY['search_path=pg_catalog'],false)
          OR NOT has_function_privilege(p.oid,'EXECUTE')
          OR EXISTS(SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
             WHERE a.grantee=0 AND a.privilege_type='EXECUTE')
    )
    AND NOT EXISTS (
        SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='hookstride_data' AND p.prosecdef
          AND has_function_privilege(p.oid,'EXECUTE')
          AND NOT EXISTS(SELECT FROM functions f WHERE f.oid=p.oid)
    )
    AND NOT EXISTS (
        SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname IN ('hookstride_data','public') AND c.relkind IN ('r','p','v','m','f')
          AND (has_table_privilege(c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
            OR has_any_column_privilege(c.oid,'INSERT,UPDATE,REFERENCES')
            OR (c.oid<>to_regclass('hookstride_data.workspace_escrow_authority')
                AND has_any_column_privilege(c.oid,'SELECT')))
    )
    AND has_column_privilege('hookstride_data.workspace_escrow_authority','id','SELECT')
    AND has_column_privilege('hookstride_data.workspace_escrow_authority','singleton','SELECT');
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_outbound_v2_contract_ready_draft() FROM PUBLIC;

