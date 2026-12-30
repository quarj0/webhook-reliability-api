-- First-ownership path for a pristine single-project direct Free workspace.
-- The publisher may only consume a durable Django reservation; never supply
-- quota, project roster, login, config payload, or commercial entitlement.
CREATE FUNCTION hookstride_data.publish_initial_free_workspace(
    target_workspace uuid, target_allocation uuid, expected_target uuid
) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog SET lock_timeout = '3s' AS $$
DECLARE
    source public.billing_workspacegoallocation%ROWTYPE;
    project public.webhooks_project%ROWTYPE;
    existing_handoff uuid;
    existing_allocation uuid;
    month_start date := date_trunc('month',clock_timestamp() AT TIME ZONE 'UTC')::date;
BEGIN
    IF target_workspace IS NULL OR target_allocation IS NULL OR expected_target IS NULL
       OR NOT hookstride_data.verify_production_publisher(expected_target)
       OR current_user<>(SELECT pg_get_userbyid(relowner) FROM pg_class
                          WHERE oid='public.billing_workspacegoallocation'::regclass)
       OR current_user<>(SELECT pg_get_userbyid(relowner) FROM pg_class
                          WHERE oid='public.webhooks_project'::regclass)
       OR current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE insufficient_privilege USING MESSAGE='Initial Free publisher authority refused';
    END IF;
    PERFORM set_config('synchronous_commit','on',true);
    PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||target_workspace::text,0));
    -- The same source table guards and locks used by freeze_workspace_admission.
    LOCK TABLE public.webhooks_usagemonthly,public.webhooks_event,public.webhooks_endpoint,
               public.webhooks_project IN ROW EXCLUSIVE MODE;
    IF NOT EXISTS (SELECT FROM pg_trigger
         WHERE tgrelid='public.webhooks_usagemonthly'::regclass AND tgname='hookstride_django_admission_guard'
           AND tgfoid=to_regprocedure('public.hookstride_django_admission_guard()') AND tgenabled IN ('O','A'))
       OR NOT EXISTS (SELECT FROM pg_trigger
         WHERE tgrelid='public.webhooks_project'::regclass AND tgname='hookstride_django_admission_epoch_guard'
           AND tgfoid=to_regprocedure('public.hookstride_django_admission_epoch_guard()') AND tgenabled IN ('O','A'))
       OR NOT EXISTS (SELECT FROM pg_trigger
         WHERE tgrelid='public.webhooks_endpoint'::regclass AND tgname='hookstride_endpoint_scope_guard'
           AND tgfoid=to_regprocedure('public.hookstride_endpoint_scope_guard()') AND tgenabled IN ('O','A'))
       OR NOT EXISTS (SELECT FROM pg_trigger
         WHERE tgrelid='public.webhooks_event'::regclass AND tgname='hookstride_django_event_admission_guard'
           AND tgfoid=to_regprocedure('public.hookstride_django_event_admission_guard()')
           AND tgenabled IN ('O','A') AND tgconstraint<>0 AND tgdeferrable AND tginitdeferred) THEN
        RAISE insufficient_privilege USING MESSAGE='Initial Free source admission guards unavailable';
    END IF;
    PERFORM 1 FROM public.webhooks_account WHERE id=target_workspace AND is_active FOR NO KEY UPDATE;
    IF NOT FOUND THEN RAISE insufficient_privilege USING MESSAGE='Initial Free workspace unavailable'; END IF;
    -- Idempotent unknown-result retry only for the exact already-published
    -- allocation and handoff. It cannot create another grant or alter config.
    SELECT handoff_epoch,allocation_id INTO STRICT existing_handoff,existing_allocation
        FROM hookstride_data.commissioned_workspace_binding(target_workspace,expected_target);
    IF existing_handoff IS NOT NULL THEN
        IF (existing_handoff,existing_allocation) IS DISTINCT FROM (target_allocation,target_allocation) THEN
            RAISE insufficient_privilege USING MESSAGE='Initial Free workspace already owned';
        END IF;
        SELECT * INTO STRICT project FROM public.webhooks_project WHERE account_id=target_workspace AND is_active;
        RETURN project.id;
    END IF;
    SELECT p.* INTO STRICT project FROM public.webhooks_project p
        WHERE p.account_id=target_workspace ORDER BY p.id LIMIT 1 FOR NO KEY UPDATE;
    IF NOT project.is_active OR project.environment<>'production'
       OR project.django_admission_epoch IS NOT NULL
       OR project.monthly_event_quota IS NULL OR project.monthly_event_quota<=0
       OR EXISTS (SELECT FROM public.webhooks_project p WHERE p.account_id=target_workspace AND p.id<>project.id)
       OR NOT EXISTS (SELECT FROM public.controlplane_accountmembership m JOIN public.auth_user u ON u.id=m.user_id
                     WHERE m.account_id=target_workspace AND m.is_active AND m.role='owner' AND u.is_active)
       OR NOT EXISTS (SELECT FROM public.controlplane_projectsubscription s WHERE s.project_id=project.id
            AND s.provider='direct' AND s.plan_code='free' AND s.status='active'
            AND s.external_customer_id='' AND s.external_subscription_id='' AND s.current_period_end IS NULL)
       OR EXISTS (SELECT FROM public.controlplane_billingrecord r JOIN public.controlplane_projectsubscription s
            ON s.id=r.subscription_id WHERE s.project_id=project.id)
       OR EXISTS (SELECT FROM public.webhooks_usagemonthly u WHERE u.project_id=project.id
            AND (u.events_ingested<>0 OR coalesce(u.monthly_plan_events,0)<>0 OR u.go_events_ingested<>0
                 OR u.delivery_attempts<>0 OR u.events_delivered<>0 OR u.events_failed<>0))
       OR EXISTS (SELECT FROM public.webhooks_acceptancereceipt r WHERE r.project_id=project.id)
       OR EXISTS (SELECT FROM public.webhooks_event e JOIN public.webhooks_endpoint d ON d.id=e.endpoint_id
            WHERE d.project_id=project.id)
       OR EXISTS (SELECT FROM public.ingress_incomingmessage m JOIN public.ingress_incomingsource s ON s.id=m.source_id
            WHERE s.project_id=project.id)
       OR EXISTS (SELECT FROM public.ingress_incomingreceipt r JOIN public.ingress_incomingsource s ON s.id=r.source_id
            WHERE s.project_id=project.id)
       OR EXISTS (SELECT FROM public.ingress_localforwardingsession f JOIN public.ingress_incomingsource s ON s.id=f.source_id
            WHERE s.project_id=project.id AND f.revoked_at IS NULL) THEN
        RAISE insufficient_privilege USING MESSAGE='Initial Free requires pristine single-project source';
    END IF;
    PERFORM 1 FROM public.controlplane_projectsubscription s WHERE s.project_id=project.id
        AND s.provider='direct' AND s.plan_code='free' AND s.status='active'
        AND s.external_customer_id='' AND s.external_subscription_id='' AND s.current_period_end IS NULL FOR SHARE;
    IF NOT FOUND THEN RAISE insufficient_privilege USING MESSAGE='Initial Free subscription changed'; END IF;
    PERFORM 1 FROM public.controlplane_accountmembership m JOIN public.auth_user u ON u.id=m.user_id
        WHERE m.account_id=target_workspace AND m.is_active AND m.role='owner' AND u.is_active
        FOR SHARE OF m,u;
    IF NOT FOUND THEN RAISE insufficient_privilege USING MESSAGE='Initial Free owner changed'; END IF;
    SELECT * INTO source FROM public.billing_workspacegoallocation
        WHERE id=target_allocation AND workspace_id=target_workspace FOR SHARE;
    IF NOT FOUND OR source.target_id IS DISTINCT FROM expected_target OR source.epoch<>1
       OR source.source<>'free' OR source.subscription_id IS NOT NULL OR source.period_start IS NOT NULL
       OR source.month<>month_start OR source.expires_at<=clock_timestamp()
       OR source.expires_at IS DISTINCT FROM ((month_start+interval '1 month')::timestamp AT TIME ZONE 'UTC')
       OR source.units<>least(project.monthly_event_quota,50000)
       OR source.project_ids IS DISTINCT FROM jsonb_build_array(project.id::text)
       OR source.consumed IS NOT NULL OR source.observed_consumed IS NOT NULL
       OR source.usage_observed_at IS NOT NULL OR source.project_usage IS NOT NULL
       OR source.refund_seal_requested_at IS NOT NULL
       OR EXISTS (SELECT FROM public.billing_workspacegoallocation a
            WHERE a.workspace_id=target_workspace AND a.id<>source.id)
       OR EXISTS (SELECT FROM hookstride_data.projects p WHERE p.id=project.id)
       OR EXISTS (SELECT FROM hookstride_data.workspace_intake_projects b WHERE b.workspace_id=target_workspace OR b.project_id=project.id)
       OR EXISTS (SELECT FROM hookstride_data.workspace_intake_grants g WHERE g.workspace_id=target_workspace OR g.allocation_id=source.id)
       OR EXISTS (SELECT FROM hookstride_data.workspace_intake_grant_projects gp WHERE gp.project_id=project.id OR gp.allocation_id=source.id) THEN
        RAISE insufficient_privilege USING MESSAGE='Initial Free reservation or target is not pristine';
    END IF;

    -- First prepare exactly one inert target with the same existing authority
    -- helper and grant binding; no API key, destination or ingress projection.
    INSERT INTO hookstride_data.projects(id,active,monthly_limit,config_expires_at,
        paid_pending_allocation_id,paid_pending_allocation_epoch,delivery_publisher_login)
    VALUES(project.id,false,0,source.expires_at,source.id,source.epoch,
        to_regrole('hookstride_prod_go_publisher')::oid);
    INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id)
    VALUES(project.id,target_workspace);
    INSERT INTO hookstride_data.workspace_intake_grants(workspace_id,month,allocation_id,allocation_epoch,allocated,expires_at)
    VALUES(target_workspace,source.month,source.id,source.epoch,source.units,source.expires_at);
    INSERT INTO hookstride_data.workspace_intake_grant_projects(allocation_id,project_id)
    VALUES(source.id,project.id);
    INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at,prepared_allocation_id)
    VALUES(project.id,source.expires_at,source.id);
    PERFORM hookstride_data.prepare_paid_delivery_claim_login(project.id,'hookstride_prod_go_worker',
        'hookstride_prod_go_legacy',target_workspace,source.id,source.epoch,source.id);

    -- Both planes share this database. Source admission and target authority
    -- commit atomically: concurrent old metering/event admission is locked or
    -- denied by the existing immutable epoch and deferred event guards.
    UPDATE public.webhooks_project SET django_admission_epoch=source.id
       WHERE id=project.id AND account_id=target_workspace AND django_admission_epoch IS NULL;
    IF NOT FOUND THEN RAISE insufficient_privilege USING MESSAGE='Initial Free source scope changed'; END IF;
    UPDATE hookstride_data.managed_inbound_authority SET prepared_allocation_id=NULL
        WHERE project_id=project.id AND prepared_allocation_id=source.id;
    IF NOT FOUND THEN RAISE insufficient_privilege USING MESSAGE='Initial Free inbound authority changed'; END IF;
    UPDATE hookstride_data.projects SET active=true,monthly_limit=NULL,config_expires_at=clock_timestamp(),
        paid_pending_allocation_id=NULL,paid_pending_allocation_epoch=NULL
        WHERE id=project.id AND NOT active AND delivery_authority_handoff_epoch=source.id
          AND delivery_authority_allocation_id=source.id AND delivery_authority_grant_epoch=source.epoch;
    IF NOT FOUND THEN RAISE insufficient_privilege USING MESSAGE='Initial Free target scope changed'; END IF;
    -- No credentials exist and configuration is deliberately expired until
    -- the existing verified source snapshot and publisher refresh completes.
    RETURN project.id;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.publish_initial_free_workspace(uuid,uuid,uuid)
    FROM PUBLIC,hookstride_prod_go_api,hookstride_prod_go_worker,hookstride_prod_go_legacy;
GRANT EXECUTE ON FUNCTION hookstride_data.publish_initial_free_workspace(uuid,uuid,uuid)
    TO hookstride_prod_go_publisher;

-- Source owner compensation, same shared DB only. A failed/ambiguous initial
-- grant attempt may have left a source reservation, not a target grant.
-- Never delete a reservation if any ownership/fence/grant could exist.
CREATE FUNCTION hookstride_data.release_unpublished_initial_free(
    target_workspace uuid,target_allocation uuid,expected_target uuid
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog SET lock_timeout='3s' AS $$
DECLARE
    source public.billing_workspacegoallocation%ROWTYPE;
    reserved_project uuid;
BEGIN
    IF session_user<>(SELECT pg_get_userbyid(relowner) FROM pg_class
                        WHERE oid='public.billing_workspacegoallocation'::regclass)
       OR current_user<>(SELECT pg_get_userbyid(relowner) FROM pg_class
                        WHERE oid='hookstride_data.projects'::regclass)
       OR session_user<>current_user
       OR session_user IN ('hookstride_prod_go_api','hookstride_prod_go_worker',
                            'hookstride_prod_go_publisher','hookstride_prod_go_legacy')
       OR current_setting('transaction_isolation')<>'read committed'
       OR current_setting('session_replication_role')<>'origin'
       OR expected_target IS NULL OR (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
             IS DISTINCT FROM expected_target THEN
        RAISE insufficient_privilege USING MESSAGE='Initial reservation release authority refused';
    END IF;
    PERFORM set_config('synchronous_commit','on',true);
    PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||target_workspace::text,0));
    PERFORM 1 FROM public.webhooks_account WHERE id=target_workspace FOR NO KEY UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;
    PERFORM p.id FROM public.webhooks_project p WHERE p.account_id=target_workspace
        ORDER BY p.id FOR NO KEY UPDATE;
    SELECT * INTO source FROM public.billing_workspacegoallocation a
        WHERE a.id=target_allocation AND a.workspace_id=target_workspace FOR UPDATE;
    IF NOT FOUND OR source.target_id IS DISTINCT FROM expected_target OR source.source<>'free'
       OR source.epoch<>1 OR source.subscription_id IS NOT NULL OR source.period_start IS NOT NULL
       OR source.consumed IS NOT NULL OR source.observed_consumed IS NOT NULL
       OR source.usage_observed_at IS NOT NULL OR source.project_usage IS NOT NULL
       OR source.refund_seal_requested_at IS NOT NULL
       OR jsonb_typeof(source.project_ids) IS DISTINCT FROM 'array'
       OR jsonb_array_length(source.project_ids)<>1 THEN
        RETURN false;
    END IF;
    reserved_project:=(source.project_ids->>0)::uuid;
    IF reserved_project IS NULL OR NOT EXISTS (SELECT FROM public.webhooks_project p
          WHERE p.id=reserved_project AND p.account_id=target_workspace)
       OR EXISTS (SELECT FROM public.webhooks_project p WHERE p.account_id=target_workspace AND p.django_admission_epoch IS NOT NULL)
       OR EXISTS (SELECT FROM public.billing_workspacegoallocation a WHERE a.workspace_id=target_workspace AND a.id<>source.id)
       OR EXISTS (SELECT FROM hookstride_data.projects p WHERE p.id IN (SELECT src.id FROM public.webhooks_project src WHERE src.account_id=target_workspace)
                        OR p.delivery_authority_allocation_id=source.id
                    OR p.paid_pending_allocation_id=source.id)
       OR EXISTS (SELECT FROM hookstride_data.workspace_intake_projects b WHERE b.workspace_id=target_workspace OR b.project_id IN (
            SELECT src.id FROM public.webhooks_project src WHERE src.account_id=target_workspace))
       OR EXISTS (SELECT FROM hookstride_data.workspace_intake_grants g WHERE g.workspace_id=target_workspace OR g.allocation_id=source.id)
       OR EXISTS (SELECT FROM hookstride_data.workspace_intake_grant_projects gp WHERE gp.project_id IN (SELECT src.id FROM public.webhooks_project src WHERE src.account_id=target_workspace)
            OR gp.allocation_id=source.id)
       THEN RETURN false;
    END IF;
    -- The only release permitted is an unobserved source-only reservation
    -- proven never published under the same target/workspace lock. No
    -- metered or possibly owned grant is changed. A fresh retry may reserve
    -- the canonical same-month identity again, or the new UTC month.
    DELETE FROM public.billing_workspacegoallocation a
      WHERE a.id=source.id AND a.workspace_id=target_workspace;
    RETURN FOUND;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.release_unpublished_initial_free(uuid,uuid,uuid)
  FROM PUBLIC,hookstride_prod_go_api,hookstride_prod_go_worker,hookstride_prod_go_publisher,hookstride_prod_go_legacy;

DO $initial_release_grant$
DECLARE source_owner name;
BEGIN
    SELECT pg_get_userbyid(relowner) INTO STRICT source_owner FROM pg_class
        WHERE oid='public.billing_workspacegoallocation'::regclass;
    EXECUTE format('GRANT EXECUTE ON FUNCTION hookstride_data.release_unpublished_initial_free(uuid,uuid,uuid) TO %I',source_owner);
END;
$initial_release_grant$;
