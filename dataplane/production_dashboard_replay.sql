CREATE TABLE IF NOT EXISTS hookstride_data.dashboard_replay_keys (
    project_id uuid PRIMARY KEY REFERENCES hookstride_data.projects(id) ON DELETE CASCADE,
    workspace_id uuid NOT NULL,
    handoff_epoch uuid NOT NULL,
    generation bigint NOT NULL CHECK (generation >= 0),
    digest bytea NOT NULL UNIQUE CHECK (octet_length(digest) = 32),
    bulk_allowed boolean NOT NULL,
    expires_at timestamptz NOT NULL CHECK (isfinite(expires_at))
);
REVOKE ALL ON TABLE hookstride_data.dashboard_replay_keys FROM PUBLIC;
REVOKE ALL ON hookstride_data.dashboard_replay_keys FROM hookstride_prod_go_api,
    hookstride_prod_go_worker,hookstride_prod_go_publisher,hookstride_prod_go_legacy;

-- Both IDs absent is a capability check. Every write reauthorizes under
-- lock and returns only an opaque event ID, including on a duplicate.
CREATE FUNCTION hookstride_data.api_dashboard_replay(
    credential bytea, tenant uuid, workspace uuid, handoff uuid, bulk boolean,
    original uuid, request_id uuid
) RETURNS TABLE(result_id uuid, duplicate boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE
    allowance bigint;
    lease timestamptz;
    item hookstride_data.events%ROWTYPE;
    receipt_key text := 'dashboard:' || request_id::text;
    receipt_scope text := 'dashboard-replay:' || original::text;
    signature bytea := sha256(convert_to(receipt_scope,'UTF8'));
    stored jsonb;
BEGIN
    SELECT p.monthly_limit, least(k.expires_at,p.config_expires_at,g.expires_at)
    INTO allowance,lease
    FROM hookstride_data.dashboard_replay_keys k
    JOIN hookstride_data.projects p ON p.id=k.project_id
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
    JOIN hookstride_data.workspace_intake_grants g ON
      (g.workspace_id,g.allocation_id,g.allocation_epoch) =
      (b.workspace_id,p.delivery_authority_allocation_id,p.delivery_authority_grant_epoch)
    JOIN hookstride_data.workspace_intake_grant_projects gp ON
      (gp.allocation_id,gp.project_id)=(g.allocation_id,p.id)
    WHERE k.digest=credential AND p.id=tenant AND k.workspace_id=workspace AND b.workspace_id=workspace
      AND k.handoff_epoch=handoff AND p.delivery_authority_handoff_epoch=handoff
      AND p.delivery_authority_epoch=1 AND p.delivery_authority_login=to_regrole('hookstride_prod_go_worker')::oid
      AND p.active AND p.environment='production' AND k.generation=p.config_generation
      AND bulk IS NOT NULL AND (NOT bulk OR k.bulk_allowed)
      AND p.config_expires_at IS NOT NULL AND g.sealed_at IS NULL
      AND g.month=date_trunc('month',clock_timestamp() AT TIME ZONE 'UTC')::date
    FOR SHARE OF p,k,b,gp;
    IF NOT FOUND OR lease<=clock_timestamp() THEN
        RAISE EXCEPTION USING ERRCODE='HSA01', MESSAGE='invalid replay credential';
    END IF;
    IF original IS NULL AND request_id IS NULL THEN
        RETURN QUERY SELECT tenant,false;
        RETURN;
    END IF;
    IF original IS NULL OR request_id IS NULL THEN RAISE invalid_parameter_value; END IF;

    INSERT INTO hookstride_data.acceptance_receipts(project_id,scope,idempotency_key,fingerprint)
    VALUES(tenant,receipt_scope,receipt_key,signature) ON CONFLICT DO NOTHING;
    IF NOT FOUND THEN
        SELECT r.result INTO stored FROM hookstride_data.acceptance_receipts r
        WHERE r.project_id=tenant AND r.scope=receipt_scope AND r.idempotency_key=receipt_key
          AND r.fingerprint=signature;
        IF stored->0->>'id' IS NULL THEN RAISE EXCEPTION USING ERRCODE='HSA03', MESSAGE='receipt conflict'; END IF;
        RETURN QUERY SELECT (stored->0->>'id')::uuid,true;
        RETURN;
    END IF;

    SELECT e.* INTO item FROM hookstride_data.events e
    WHERE e.project_id=tenant AND e.id=original FOR SHARE;
    IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSA04', MESSAGE='event unavailable'; END IF;
    IF item.status NOT IN ('failed','delivered') OR (bulk AND item.status<>'failed') THEN
        RAISE EXCEPTION USING ERRCODE='HSA05', MESSAGE='event not replayable';
    END IF;
    PERFORM 1 FROM hookstride_data.destinations d WHERE d.project_id=tenant
      AND d.id=item.destination_id AND d.active AND d.transport='http' FOR SHARE;
    IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSA02', MESSAGE='destination unavailable'; END IF;
    IF hookstride_data.take_project_tokens(tenant,interval '100 milliseconds',60,1) IS DISTINCT FROM 1 THEN
        RAISE EXCEPTION USING ERRCODE='HS429', MESSAGE='project rate limit';
    END IF;
    IF lease<=clock_timestamp() THEN RAISE EXCEPTION USING ERRCODE='HSA01', MESSAGE='expired lease'; END IF;
    PERFORM hookstride_data.api_charge_acceptance(tenant,allowance,1);
    INSERT INTO hookstride_data.events(project_id,destination_id,event_type,payload,replayed_from,idempotency_key)
    VALUES(tenant,item.destination_id,item.event_type,item.payload,original,receipt_key)
    RETURNING id INTO result_id;
    INSERT INTO hookstride_data.delivery_outbox(event_id,scope_project,scope_destination)
    VALUES(result_id,tenant,item.destination_id);
    UPDATE hookstride_data.acceptance_receipts r SET result=jsonb_build_array(jsonb_build_object('id',result_id))
    WHERE r.project_id=tenant AND r.scope=receipt_scope AND r.idempotency_key=receipt_key;
    duplicate:=false;
    RETURN NEXT;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_dashboard_replay(bytea,uuid,uuid,uuid,boolean,uuid,uuid)
 FROM PUBLIC,hookstride_prod_go_worker,hookstride_prod_go_publisher,hookstride_prod_go_legacy;
GRANT EXECUTE ON FUNCTION hookstride_data.api_dashboard_replay(bytea,uuid,uuid,uuid,boolean,uuid,uuid)
 TO hookstride_prod_go_api;
