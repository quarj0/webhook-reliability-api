-- Public source UUIDs select ciphertext only. The database role cannot
-- derive the acceptance capability: publisher stores its hash, while the
-- verifier derives the original from the private configuration key and blob.
CREATE FUNCTION hookstride_data.api_inbound_source(target_source uuid)
RETURNS TABLE(project text,activation text,config bytea)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT p.id::text,a.activation_id::text,c.config
    FROM hookstride_data.inbound_source_configs c
    JOIN hookstride_data.projects p ON p.id=c.project_id
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
    JOIN hookstride_data.managed_inbound_authority a ON a.project_id=p.id
    WHERE c.id=target_source AND c.commit_proof_digest IS NOT NULL
      AND p.environment='production' AND p.active AND p.config_expires_at>statement_timestamp()
      AND p.delivery_authority_epoch=1 AND p.delivery_authority_login=to_regrole('hookstride_prod_go_worker')::oid
      AND p.delivery_authority_handoff_epoch IS NOT NULL
      AND c.expires_at>statement_timestamp() AND a.expires_at>statement_timestamp()
      AND a.prepared_allocation_id IS NULL;
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_inbound_source(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hookstride_data.api_inbound_source(uuid) TO hookstride_prod_go_api;

CREATE FUNCTION hookstride_data.api_accept_inbound(
    target_source uuid, expected_activation uuid, source_proof bytea, messages jsonb
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    tenant uuid;
    allowance bigint;
    item record;
    delivery jsonb;
    receipt_id uuid;
    stored_fp bytea;
    item_fp bytea;
    routed_count integer;
    locked_count integer;
    charged bigint:=0;
    was_duplicate boolean;
    result_by_position jsonb:='{}';
    output jsonb;
    deliveries jsonb;
BEGIN
    IF source_proof IS NULL OR octet_length(source_proof)<>32 OR expected_activation IS NULL THEN
        RAISE EXCEPTION USING ERRCODE='HSA02', MESSAGE='source unavailable';
    END IF;
    -- Scope derives from a current source and possession of its private
    -- capability. Config, activation, credential freshness and project lock
    -- are checked again after HTTP-level signature and routing verification.
    SELECT p.id,p.monthly_limit INTO tenant,allowance
    FROM hookstride_data.inbound_source_configs c
    JOIN hookstride_data.projects p ON p.id=c.project_id
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
    JOIN hookstride_data.managed_inbound_authority a ON a.project_id=p.id
    WHERE c.id=target_source AND c.commit_proof_digest=sha256(source_proof)
      AND p.environment='production' AND p.active AND p.config_expires_at>clock_timestamp()
      AND p.delivery_authority_epoch=1 AND p.delivery_authority_login=to_regrole('hookstride_prod_go_worker')::oid
      AND p.delivery_authority_handoff_epoch IS NOT NULL
      AND c.expires_at>clock_timestamp() AND a.expires_at>clock_timestamp()
      AND a.activation_id=expected_activation AND a.prepared_allocation_id IS NULL
    FOR SHARE OF p,c,a,b;
    IF NOT FOUND OR NOT EXISTS (SELECT FROM public.ingress_incomingsource src
        WHERE src.id=target_source AND src.project_id=tenant AND src.is_active) THEN
        RAISE EXCEPTION USING ERRCODE='HSA02', MESSAGE='source unavailable';
    END IF;
    IF jsonb_typeof(messages) IS DISTINCT FROM 'array' OR octet_length(messages::text)>16777216 THEN
        RAISE invalid_parameter_value USING MESSAGE='invalid inbound batch';
    END IF;
    IF jsonb_array_length(messages) NOT BETWEEN 1 AND 250 THEN RAISE invalid_parameter_value; END IF;
    -- The Go verifier validates the signed body and provider-specific bound.
    -- Sort receipt locks consistently, while returning original input order.
    FOR item IN SELECT value AS message,ordinality AS position
        FROM jsonb_array_elements(messages) WITH ORDINALITY ORDER BY value->>'key',ordinality
    LOOP
        IF jsonb_typeof(item.message)<>'object'
           OR NOT (item.message ?& ARRAY['key','event_type','fingerprint','deliveries'])
           OR item.message-ARRAY['key','event_type','fingerprint','deliveries']<>'{}'::jsonb
           OR jsonb_typeof(item.message->'key')<>'string' OR length(item.message->>'key') NOT BETWEEN 1 AND 255
           OR jsonb_typeof(item.message->'event_type')<>'string'
           OR item.message->>'event_type' COLLATE "C" !~ '^[ -~]{1,160}$'
           OR jsonb_typeof(item.message->'fingerprint')<>'string' OR item.message->>'fingerprint' !~ '^[0-9a-f]{64}$'
           OR jsonb_typeof(item.message->'deliveries')<>'array' THEN
            RAISE invalid_parameter_value USING MESSAGE='invalid inbound item';
        END IF;
        deliveries:=item.message->'deliveries';
        routed_count:=jsonb_array_length(deliveries);
        IF routed_count>25 THEN RAISE invalid_parameter_value; END IF;
        FOR delivery IN SELECT value FROM jsonb_array_elements(deliveries) LOOP
            IF jsonb_typeof(delivery)<>'object' OR NOT (delivery ?& ARRAY['endpoint','event_type','payload'])
               OR delivery-ARRAY['endpoint','event_type','payload']<>'{}'::jsonb
               OR jsonb_typeof(delivery->'endpoint')<>'string'
               OR delivery->>'endpoint' !~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
               OR delivery->>'event_type' IS DISTINCT FROM item.message->>'event_type'
               OR octet_length((delivery->'payload')::text)>1048576 THEN
                RAISE invalid_parameter_value USING MESSAGE='invalid inbound destination';
            END IF;
        END LOOP;
        IF (SELECT count(DISTINCT d->>'endpoint') FROM jsonb_array_elements(deliveries) d)<>routed_count THEN
            RAISE invalid_parameter_value;
        END IF;
        item_fp:=decode(item.message->>'fingerprint','hex');
        was_duplicate:=false;
        INSERT INTO hookstride_data.inbound_receipts AS r(project_id,source_id,external_id,fingerprint,routed)
           VALUES(tenant,target_source,item.message->>'key',item_fp,routed_count)
           ON CONFLICT DO NOTHING RETURNING r.id INTO receipt_id;
        IF NOT FOUND THEN
            SELECT r.id,r.fingerprint,r.routed INTO STRICT receipt_id,stored_fp,routed_count
            FROM hookstride_data.inbound_receipts r
            WHERE r.project_id=tenant AND r.source_id=target_source AND r.external_id=item.message->>'key';
            IF stored_fp<>item_fp THEN RAISE EXCEPTION USING ERRCODE='HSA03', MESSAGE='inbound receipt conflict'; END IF;
            was_duplicate:=true;
        ELSE
            -- Enforce exact source route membership as well as tenant/destination
            -- identity. The private verifier alone evaluates signed conditions.
            SELECT count(*) INTO locked_count FROM (
                SELECT d.id FROM hookstride_data.destinations d
                WHERE d.project_id=tenant AND d.active AND d.transport='http'
                  AND d.id IN (SELECT (value->>'endpoint')::uuid FROM jsonb_array_elements(deliveries))
                  AND EXISTS(SELECT FROM public.ingress_eventroute r
                    JOIN public.ingress_incomingsource src ON src.id=r.source_id
                    WHERE r.source_id=target_source AND src.project_id=tenant AND src.is_active
                      AND r.endpoint_id=d.id AND r.is_active)
                ORDER BY d.id FOR SHARE OF d
            ) locked;
            IF locked_count<>routed_count THEN
                RAISE EXCEPTION USING ERRCODE='HSA02', MESSAGE='inbound destination unavailable';
            END IF;
            WITH inserted AS (
                INSERT INTO hookstride_data.events(project_id,destination_id,event_type,payload,idempotency_key,source_id)
                SELECT tenant,d.endpoint,d.event_type,coalesce(d.payload,'null'::jsonb),'inbound:'||receipt_id,target_source
                FROM jsonb_to_recordset(deliveries) AS d(endpoint uuid,event_type text,payload jsonb)
                RETURNING id,destination_id
            )
            INSERT INTO hookstride_data.delivery_outbox(event_id,scope_project,scope_destination)
                SELECT id,tenant,destination_id FROM inserted;
            GET DIAGNOSTICS locked_count=ROW_COUNT;
            IF locked_count<>routed_count THEN RAISE data_exception USING MESSAGE='incomplete inbound enqueue'; END IF;
            charged:=charged+1;
        END IF;
        result_by_position:=result_by_position||jsonb_build_object(item.position::text,
            jsonb_build_object('id',receipt_id,'event_type',item.message->>'event_type','routed',routed_count,'duplicate',was_duplicate));
    END LOOP;
    IF charged>0 THEN PERFORM hookstride_data.api_charge_acceptance(tenant,allowance,charged); END IF;
    SELECT jsonb_agg(value ORDER BY key::integer) INTO output FROM jsonb_each(result_by_position);
    RETURN output;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_accept_inbound(uuid,uuid,bytea,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hookstride_data.api_accept_inbound(uuid,uuid,bytea,jsonb) TO hookstride_prod_go_api;

CREATE FUNCTION hookstride_data.api_take_source_admission(target_source uuid, expected_activation uuid, expected_project uuid, source_proof bytea)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE tenant uuid;
BEGIN
    SELECT p.id INTO tenant
    FROM hookstride_data.inbound_source_configs c
    JOIN hookstride_data.projects p ON p.id=c.project_id
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
    JOIN hookstride_data.managed_inbound_authority a ON a.project_id=p.id
    WHERE c.id=target_source AND p.id=expected_project AND octet_length(source_proof)=32
      AND c.commit_proof_digest=sha256(source_proof)
      AND p.environment='production' AND p.active AND p.config_expires_at>clock_timestamp()
      AND p.delivery_authority_epoch=1 AND p.delivery_authority_handoff_epoch IS NOT NULL
      AND p.delivery_authority_login=to_regrole('hookstride_prod_go_worker')::oid
      AND c.expires_at>clock_timestamp() AND a.expires_at>clock_timestamp()
      AND a.activation_id=expected_activation AND a.prepared_allocation_id IS NULL
    FOR SHARE OF p,c,a,b;
    IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSA02', MESSAGE='source unavailable'; END IF;
    RETURN hookstride_data.take_project_tokens(tenant,interval '100 milliseconds',60,1)=1;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_take_source_admission(uuid,uuid,uuid,bytea) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hookstride_data.api_take_source_admission(uuid,uuid,uuid,bytea) TO hookstride_prod_go_api;
