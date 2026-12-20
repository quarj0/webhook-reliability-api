-- Installed in the private production bootstrap, after ownership columns and
-- restricted roles exist. No API table privileges are required.
CREATE FUNCTION hookstride_data.api_admission_project(key_digest bytea, operation text)
RETURNS text LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT p.id::text FROM hookstride_data.api_keys k
    JOIN hookstride_data.projects p ON p.id = k.project_id
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id = p.id
    WHERE k.digest = key_digest AND octet_length(key_digest)=32
      AND operation IN ('events:write','events:replay')
      AND hookstride_data.key_scope_allowed(k.scopes,operation)
      AND p.environment='production' AND p.active AND k.revoked_at IS NULL
      AND (k.expires_at IS NULL OR k.expires_at>statement_timestamp())
      AND p.config_expires_at>statement_timestamp()
      AND p.delivery_authority_epoch=1 AND p.delivery_authority_handoff_epoch IS NOT NULL
      AND p.delivery_authority_login=to_regrole('hookstride_prod_go_worker')::oid;
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_admission_project(bytea,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hookstride_data.api_admission_project(bytea,text) TO hookstride_prod_go_api;

-- Private helper, never granted to the runtime. The caller must hold the
-- authenticated project lock. The usage trigger debits the workspace escrow.
CREATE FUNCTION hookstride_data.api_charge_acceptance(tenant uuid, allowance bigint, units bigint)
RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF units <= 0 THEN RAISE invalid_parameter_value; END IF;
    INSERT INTO hookstride_data.monthly_usage(project_id,month,accepted)
        SELECT tenant,date_trunc('month',transaction_timestamp() AT TIME ZONE 'UTC')::date,units
        WHERE allowance IS NULL OR units <= allowance
    ON CONFLICT(project_id,month) DO UPDATE SET accepted=monthly_usage.accepted+excluded.accepted
        WHERE allowance IS NULL OR monthly_usage.accepted <= allowance-excluded.accepted;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HS429', MESSAGE='monthly quota exceeded';
    END IF;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_charge_acceptance(uuid,bigint,bigint) FROM PUBLIC;

CREATE FUNCTION hookstride_data.api_accept_events(
    key_digest bytea, receipt_key text, request_fingerprint bytea,
    deliveries jsonb, replay_source uuid, include_detail boolean
) RETURNS TABLE(result jsonb, duplicate boolean, detail jsonb, accepted_at timestamptz, accepted_payload jsonb)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    tenant uuid;
    allowance bigint;
    can_read boolean;
    needed text := CASE WHEN replay_source IS NULL THEN 'events:write' ELSE 'events:replay' END;
    receipt_scope text;
    stored_fingerprint bytea;
    item jsonb;
    item_count integer;
    locked_count integer;
    replay_row hookstride_data.events%ROWTYPE;
BEGIN
    -- Authorize and lock the canonical credential/project within this write.
    -- Caller cannot select a project, operation, receipt scope, or quota.
    SELECT p.id,p.monthly_limit,hookstride_data.key_scope_allowed(k.scopes,'events:read')
      INTO tenant,allowance,can_read
    FROM hookstride_data.api_keys k JOIN hookstride_data.projects p ON p.id=k.project_id
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
    WHERE k.digest=key_digest AND octet_length(key_digest)=32
      AND p.environment='production' AND p.active AND k.revoked_at IS NULL
      AND hookstride_data.key_scope_allowed(k.scopes,needed)
      AND (k.expires_at IS NULL OR k.expires_at>clock_timestamp())
      AND p.config_expires_at>clock_timestamp()
      AND p.delivery_authority_epoch=1 AND p.delivery_authority_handoff_epoch IS NOT NULL
      AND p.delivery_authority_login=to_regrole('hookstride_prod_go_worker')::oid
    FOR SHARE OF p,k,b;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSA01', MESSAGE='invalid credential';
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
              OR octet_length((item->'payload')::text)>1048576 THEN
                RAISE invalid_parameter_value USING MESSAGE='invalid delivery';
            END IF;
        END LOOP;
        IF (SELECT count(DISTINCT d->>'endpoint') FROM jsonb_array_elements(deliveries) d)<>item_count THEN
            RAISE invalid_parameter_value USING MESSAGE='duplicate destination';
        END IF;
        receipt_scope:=CASE WHEN item_count=1 THEN deliveries->0->>'endpoint' ELSE 'fanout' END;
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
        UPDATE hookstride_data.acceptance_receipts r SET result=api_accept_events.result
        WHERE r.project_id=tenant AND r.scope=receipt_scope AND r.idempotency_key=receipt_key;
    END IF;
    PERFORM hookstride_data.api_charge_acceptance(tenant,allowance,item_count);
    IF include_detail AND item_count=1 AND (replay_source IS NULL OR can_read) THEN
        accepted_payload:=deliveries->0->'payload';
    ELSE
        accepted_at:=NULL; -- compact response; never reveal replay payload to replay-only key.
    END IF;
    RETURN NEXT;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_accept_events(bytea,text,bytea,jsonb,uuid,boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hookstride_data.api_accept_events(bytea,text,bytea,jsonb,uuid,boolean) TO hookstride_prod_go_api;

-- Project admission consumes only a rate token, never a commercial credit.
-- A credential bound to another project/operation cannot exhaust this tenant.
CREATE FUNCTION hookstride_data.api_take_admission(key_digest bytea, operation text, expected_project uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE tenant uuid;
BEGIN
    SELECT p.id INTO tenant
    FROM hookstride_data.api_keys k JOIN hookstride_data.projects p ON p.id=k.project_id
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
    WHERE k.digest=key_digest AND octet_length(key_digest)=32 AND p.id=expected_project
      AND operation IN ('events:write','events:replay')
      AND hookstride_data.key_scope_allowed(k.scopes,operation)
      AND p.active AND p.environment='production' AND k.revoked_at IS NULL
      AND (k.expires_at IS NULL OR k.expires_at>clock_timestamp()) AND p.config_expires_at>clock_timestamp()
      AND p.delivery_authority_epoch=1 AND p.delivery_authority_handoff_epoch IS NOT NULL
      AND p.delivery_authority_login=to_regrole('hookstride_prod_go_worker')::oid
    FOR SHARE OF p,k,b;
    IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSA01', MESSAGE='invalid credential'; END IF;
    RETURN hookstride_data.take_project_tokens(tenant,interval '100 milliseconds',60,1)=1;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_take_admission(bytea,text,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hookstride_data.api_take_admission(bytea,text,uuid) TO hookstride_prod_go_api;
REVOKE ALL ON FUNCTION hookstride_data.take_project_tokens(uuid,interval,integer,integer) FROM PUBLIC;
