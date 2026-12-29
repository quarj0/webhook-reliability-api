-- Dormant Production workspace event traffic budget. No install, runtime grant,
-- API wiring or publisher activation here. This is traffic, not event credit.
CREATE TABLE hookstride_data.workspace_event_rates (
    workspace_id uuid PRIMARY KEY,
    target_id uuid NOT NULL,
    allocation_id uuid NOT NULL,
    handoff_epoch uuid NOT NULL,
    events_per_second integer NOT NULL CHECK (events_per_second IN (10,50,100)),
    valid_until timestamptz NOT NULL CHECK (isfinite(valid_until)),
    next_at timestamptz NOT NULL DEFAULT '-infinity'
);
CREATE TABLE hookstride_data.workspace_event_rate_projects (
    workspace_id uuid NOT NULL REFERENCES hookstride_data.workspace_event_rates(workspace_id),
    project_id uuid PRIMARY KEY REFERENCES hookstride_data.projects(id),
    config_generation bigint NOT NULL CHECK (config_generation>=0)
);
REVOKE ALL ON hookstride_data.workspace_event_rates,hookstride_data.workspace_event_rate_projects
 FROM PUBLIC,hookstride_prod_go_api,hookstride_prod_go_worker,
 hookstride_prod_go_publisher,hookstride_prod_go_legacy;

-- Both callers first take source locks in the established publication order:
-- workspace, all source projects, subscriptions, reservation, then target
-- projects/bindings/grant. No customer data is returned by this helper.
CREATE FUNCTION hookstride_data.lock_workspace_event_rate_scope_v1(
    target_workspace uuid, target_allocation uuid, exclusive_workspace boolean
) RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    IF exclusive_workspace THEN
        PERFORM 1 FROM public.webhooks_account WHERE id=target_workspace AND is_active FOR UPDATE;
    ELSE
        PERFORM 1 FROM public.webhooks_account WHERE id=target_workspace AND is_active FOR SHARE;
    END IF;
    IF NOT FOUND THEN RAISE insufficient_privilege USING MESSAGE='Workspace rate unavailable'; END IF;
    PERFORM 1 FROM public.webhooks_project WHERE account_id=target_workspace ORDER BY id FOR SHARE;
    PERFORM 1 FROM public.controlplane_projectsubscription s JOIN public.webhooks_project p
      ON p.id=s.project_id WHERE p.account_id=target_workspace ORDER BY s.id FOR SHARE OF s;
    PERFORM 1 FROM public.billing_workspacegoallocation
        WHERE id=target_allocation AND workspace_id=target_workspace FOR SHARE;
    IF NOT FOUND THEN RAISE insufficient_privilege USING MESSAGE='Workspace rate unavailable'; END IF;
    PERFORM 1 FROM hookstride_data.projects p
      WHERE EXISTS(SELECT FROM public.webhooks_project dp WHERE dp.id=p.id AND dp.account_id=target_workspace)
        OR EXISTS(SELECT FROM hookstride_data.workspace_intake_projects b
              WHERE b.project_id=p.id AND b.workspace_id=target_workspace)
      ORDER BY p.id FOR SHARE;
    PERFORM 1 FROM hookstride_data.workspace_intake_projects b
        WHERE b.workspace_id=target_workspace ORDER BY b.project_id FOR SHARE;
    PERFORM 1 FROM hookstride_data.workspace_intake_grant_projects gp
        WHERE gp.allocation_id=target_allocation ORDER BY gp.project_id FOR SHARE;
    PERFORM 1 FROM hookstride_data.workspace_intake_grants g
        WHERE g.workspace_id=target_workspace AND g.allocation_id=target_allocation FOR SHARE;
    IF NOT FOUND THEN RAISE insufficient_privilege USING MESSAGE='Workspace rate unavailable'; END IF;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.lock_workspace_event_rate_scope_v1(uuid,uuid,boolean) FROM PUBLIC,hookstride_prod_go_api,hookstride_prod_go_worker,hookstride_prod_go_publisher,hookstride_prod_go_legacy;

-- Exact source workspace entitlement (legacy Free/Flex/Team only), reservation,
-- complete source/target roster, delivery handoff and finite config/grant lease.
-- No caller can choose the tier/rate or create a commercial grant. Custom is
-- intentionally excluded until separately commissioned commercial authority.
CREATE FUNCTION hookstride_data.workspace_event_rate_authority_v1(
    target_workspace uuid, target_allocation uuid, expected_target uuid, expected_handoff uuid, observed_at timestamptz
) RETURNS TABLE(rate integer, lease_until timestamptz, scope uuid[])
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE source public.billing_workspacegoallocation%ROWTYPE;
    target_grant hookstride_data.workspace_intake_grants%ROWTYPE;
    target_scope uuid[];
    reserved_scope uuid[];
    grant_scope uuid[];
    leases timestamptz;
    valid boolean;
BEGIN
    IF target_workspace IS NULL OR expected_target IS NULL OR expected_handoff IS NULL
       OR expected_handoff='00000000-0000-0000-0000-000000000000'::uuid
       OR (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton) IS DISTINCT FROM expected_target
       OR NOT EXISTS(SELECT FROM public.webhooks_account WHERE id=target_workspace AND is_active)
       THEN RETURN; END IF;
    SELECT a.* INTO source FROM public.billing_workspacegoallocation a
      WHERE a.id=target_allocation AND a.workspace_id=target_workspace AND a.target_id=expected_target
        AND a.source IN ('free','flex','team') AND a.consumed IS NULL AND a.refund_seal_requested_at IS NULL
        AND isfinite(a.expires_at) AND a.expires_at>observed_at
        AND a.month=date_trunc('month',observed_at AT TIME ZONE 'UTC')::date;
    IF NOT FOUND OR jsonb_typeof(source.project_ids) IS DISTINCT FROM 'array' THEN RETURN; END IF;
    IF jsonb_array_length(source.project_ids) NOT BETWEEN 1 AND 200 THEN RETURN; END IF;
    SELECT array_agg(p.id ORDER BY p.id),bool_and(p.environment='production'
       AND p.django_admission_epoch=expected_handoff) INTO scope,valid
      FROM (SELECT * FROM public.webhooks_project WHERE account_id=target_workspace AND is_active
        ORDER BY id LIMIT 201) p;
    IF scope IS NULL OR cardinality(scope) NOT BETWEEN 1 AND 200 OR valid IS DISTINCT FROM true THEN RETURN; END IF;
    SELECT array_agg(value::uuid ORDER BY value::uuid) INTO reserved_scope
      FROM jsonb_array_elements_text(source.project_ids);
    IF reserved_scope IS DISTINCT FROM scope THEN RETURN; END IF;
    SELECT * INTO target_grant FROM hookstride_data.workspace_intake_grants
      WHERE workspace_id=target_workspace AND allocation_id=target_allocation AND allocation_epoch=source.epoch
        AND month=source.month AND expires_at=source.expires_at AND allocated>0
        AND allocated<=source.units AND (allocated=source.units OR source.source='flex')
        AND sealed_at IS NULL AND isfinite(expires_at) AND expires_at>observed_at;
    IF NOT FOUND THEN RETURN; END IF;
    SELECT array_agg(gp.project_id ORDER BY gp.project_id) INTO grant_scope
      FROM hookstride_data.workspace_intake_grant_projects gp WHERE gp.allocation_id=target_allocation;
    IF grant_scope IS DISTINCT FROM scope THEN RETURN; END IF;
    SELECT array_agg(p.id ORDER BY p.id),min(p.config_expires_at),bool_and(
      b.workspace_id=target_workspace AND p.environment='production'
      AND p.delivery_authority_epoch=1 AND p.delivery_authority_handoff_epoch=expected_handoff
      AND p.delivery_authority_allocation_id=target_allocation AND p.delivery_authority_grant_epoch=source.epoch
      AND p.delivery_authority_login=to_regrole('hookstride_prod_go_worker')::oid
      AND p.delivery_publisher_login=to_regrole('hookstride_prod_go_publisher')::oid
      AND p.paid_pending_allocation_id IS NULL AND p.paid_pending_allocation_epoch IS NULL
      AND p.config_generation>=0 AND isfinite(p.config_expires_at)
      AND p.config_expires_at>observed_at AND p.config_expires_at<=source.expires_at)
      INTO target_scope,leases,valid
      FROM (SELECT q.* FROM hookstride_data.projects q
        LEFT JOIN hookstride_data.workspace_intake_projects m ON m.project_id=q.id
        WHERE q.active AND (q.id=ANY(scope) OR m.workspace_id=target_workspace)
        ORDER BY q.id LIMIT 201) p
      LEFT JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id;
    IF target_scope IS DISTINCT FROM scope OR valid IS DISTINCT FROM true OR leases IS NULL THEN RETURN; END IF;
    SELECT CASE WHEN EXISTS(SELECT FROM public.controlplane_projectsubscription s
       JOIN public.webhooks_project p ON p.id=s.project_id
       WHERE p.account_id=target_workspace AND p.environment='production'
         AND s.provider IN ('direct','manual') AND s.status='active' AND s.plan_code='team'
         AND (s.current_period_end IS NULL OR s.current_period_end>observed_at)) THEN 100
      WHEN EXISTS(SELECT FROM public.controlplane_projectsubscription s
       JOIN public.webhooks_project p ON p.id=s.project_id
       WHERE p.account_id=target_workspace AND p.environment='production'
         AND s.provider IN ('direct','manual') AND s.status='active' AND s.plan_code='flex') THEN 50 ELSE 10 END
      INTO rate;
    lease_until := least(leases,source.expires_at);
    RETURN NEXT;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.workspace_event_rate_authority_v1(uuid,uuid,uuid,uuid,timestamptz) FROM PUBLIC,hookstride_prod_go_api,hookstride_prod_go_worker,hookstride_prod_go_publisher,hookstride_prod_go_legacy;

-- Trusted recurring publisher can stamp only an already exact commissioned
-- workspace. Old publishers do not stamp and advance config_generation;
-- activating a new API against old config therefore fails closed.
CREATE FUNCTION hookstride_data.publisher_stamp_workspace_event_rate_v1(
    target_workspace uuid,target_allocation uuid,expected_target uuid,expected_handoff uuid
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog
SET lock_timeout='3s' AS $$
DECLARE authority record;
BEGIN
    IF session_user<>'hookstride_prod_go_publisher'
       OR NOT hookstride_data.verify_production_publisher(expected_target)
       OR current_setting('transaction_isolation')<>'read committed'
       THEN RAISE insufficient_privilege USING MESSAGE='Workspace rate unavailable'; END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||target_workspace::text,0));
    PERFORM hookstride_data.lock_workspace_event_rate_scope_v1(target_workspace,target_allocation,true);
    SELECT * INTO authority FROM hookstride_data.workspace_event_rate_authority_v1(
      target_workspace,target_allocation,expected_target,expected_handoff,clock_timestamp());
    IF NOT FOUND OR NOT EXISTS(SELECT FROM pg_roles r WHERE r.rolname=session_user
      AND (r.rolvaliduntil IS NULL OR r.rolvaliduntil>clock_timestamp()))
      THEN RAISE insufficient_privilege USING MESSAGE='Workspace rate unavailable'; END IF;
    INSERT INTO hookstride_data.workspace_event_rates AS r
      (workspace_id,target_id,allocation_id,handoff_epoch,events_per_second,valid_until)
      VALUES(target_workspace,expected_target,target_allocation,expected_handoff,authority.rate,authority.lease_until)
      ON CONFLICT(workspace_id) DO UPDATE SET target_id=excluded.target_id,
        allocation_id=excluded.allocation_id,handoff_epoch=excluded.handoff_epoch,
        events_per_second=excluded.events_per_second,valid_until=excluded.valid_until;
    -- Preserve virtual debt across renewals and plan changes; never reset next_at.
    DELETE FROM hookstride_data.workspace_event_rate_projects WHERE workspace_id=target_workspace
      AND NOT project_id=ANY(authority.scope);
    INSERT INTO hookstride_data.workspace_event_rate_projects AS p(workspace_id,project_id,config_generation)
      SELECT target_workspace,q.id,q.config_generation FROM hookstride_data.projects q WHERE q.id=ANY(authority.scope)
      ON CONFLICT(project_id) DO UPDATE SET config_generation=excluded.config_generation
        WHERE p.workspace_id=excluded.workspace_id;
    IF (SELECT count(*) FROM hookstride_data.workspace_event_rate_projects
      WHERE workspace_id=target_workspace AND project_id=ANY(authority.scope))<>cardinality(authority.scope)
      THEN RAISE insufficient_privilege USING MESSAGE='Workspace rate unavailable'; END IF;
    RETURN true;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.publisher_stamp_workspace_event_rate_v1(uuid,uuid,uuid,uuid)
  FROM PUBLIC,hookstride_prod_go_api,hookstride_prod_go_worker,hookstride_prod_go_legacy,hookstride_prod_go_publisher;

-- API-only weighted event budget. Exact bearer, operation and project are
-- independently checked after locks. A retry consumes traffic capacity,
-- never commercial credits. No caller chooses workspace or its rate.
CREATE FUNCTION hookstride_data.api_take_workspace_events_v1(
 key_digest bytea,expected_project uuid,event_count integer
) RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog
SET lock_timeout='1s' AS $$
DECLARE workspace uuid; allocation uuid; stamp hookstride_data.workspace_event_rates%ROWTYPE;
    authority record; now_at timestamptz; due timestamptz;
BEGIN
    IF session_user<>'hookstride_prod_go_api'
       OR current_user<>(SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid='hookstride_data.projects'::regclass)
       OR current_setting('session_replication_role')<>'origin'
       OR current_setting('transaction_isolation')<>'read committed'
       OR octet_length(key_digest) IS DISTINCT FROM 32 OR expected_project IS NULL
       OR event_count IS NULL OR event_count NOT BETWEEN 1 AND 25
       OR NOT EXISTS(SELECT FROM pg_roles r WHERE r.rolname=session_user AND r.rolcanlogin
           AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls OR r.rolinherit)
           AND (r.rolvaliduntil IS NULL OR r.rolvaliduntil>clock_timestamp())
           AND NOT EXISTS(SELECT FROM pg_auth_members m WHERE m.member=r.oid))
       THEN RAISE EXCEPTION USING ERRCODE='HSA01',MESSAGE='Invalid credential'; END IF;
    SELECT b.workspace_id,p.delivery_authority_allocation_id INTO workspace,allocation
      FROM hookstride_data.api_keys k JOIN hookstride_data.projects p ON p.id=k.project_id
      JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
      WHERE k.digest=key_digest AND p.id=expected_project AND p.active AND p.environment='production'
       AND hookstride_data.key_scope_allowed(k.scopes,'events:write') AND k.revoked_at IS NULL
       AND (k.expires_at IS NULL OR k.expires_at>clock_timestamp());
    IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSA01',MESSAGE='Invalid credential'; END IF;
    PERFORM hookstride_data.lock_workspace_event_rate_scope_v1(workspace,allocation,false);
    PERFORM 1 FROM hookstride_data.api_keys k WHERE k.digest=key_digest AND k.project_id=expected_project
      FOR SHARE;
    SELECT * INTO stamp FROM hookstride_data.workspace_event_rates r WHERE r.workspace_id=workspace FOR UPDATE;
    IF NOT FOUND THEN RAISE insufficient_privilege USING MESSAGE='Workspace rate unavailable'; END IF;
    now_at:=clock_timestamp();
    IF NOT EXISTS(SELECT FROM pg_roles r WHERE r.rolname=session_user
        AND (r.rolvaliduntil IS NULL OR r.rolvaliduntil>now_at))
        THEN RAISE EXCEPTION USING ERRCODE='HSA01',MESSAGE='Invalid credential'; END IF;
    IF NOT EXISTS(SELECT FROM hookstride_data.api_keys k JOIN hookstride_data.projects p ON p.id=k.project_id
        JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
        WHERE k.digest=key_digest AND p.id=expected_project AND b.workspace_id=workspace
          AND p.active AND p.environment='production' AND hookstride_data.key_scope_allowed(k.scopes,'events:write')
          AND k.revoked_at IS NULL AND (k.expires_at IS NULL OR k.expires_at>now_at)
          AND p.delivery_authority_allocation_id=allocation)
       THEN RAISE EXCEPTION USING ERRCODE='HSA01',MESSAGE='Invalid credential'; END IF;
    SELECT * INTO authority FROM hookstride_data.workspace_event_rate_authority_v1(
       workspace,allocation,stamp.target_id,stamp.handoff_epoch,now_at);
    IF NOT FOUND OR stamp.allocation_id IS DISTINCT FROM allocation
        OR stamp.events_per_second IS DISTINCT FROM authority.rate OR stamp.valid_until<=now_at
        OR stamp.valid_until IS DISTINCT FROM authority.lease_until
        OR (SELECT array_agg(p.project_id ORDER BY p.project_id)
           FROM hookstride_data.workspace_event_rate_projects p
           JOIN hookstride_data.projects q ON q.id=p.project_id
           WHERE p.workspace_id=workspace AND p.config_generation=q.config_generation)
           IS DISTINCT FROM authority.scope
       THEN RAISE insufficient_privilege USING MESSAGE='Workspace rate unavailable'; END IF;
    due:=greatest(now_at,stamp.next_at)+interval '1 second'/stamp.events_per_second*event_count;
    IF due<=now_at+interval '5 seconds' THEN
       UPDATE hookstride_data.workspace_event_rates SET next_at=due WHERE workspace_id=workspace;
       RETURN 0;
    END IF;
    RETURN greatest(1,ceil(extract(epoch FROM due-now_at))-5)::integer;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_take_workspace_events_v1(bytea,uuid,integer)
 FROM PUBLIC,hookstride_prod_go_api,hookstride_prod_go_worker,hookstride_prod_go_legacy,hookstride_prod_go_publisher;
