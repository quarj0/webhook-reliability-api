-- Read-only, operator-installed proofs for the recurring production publisher.
-- No general-purpose table reads or owner credentials are required.
CREATE FUNCTION hookstride_data.verify_production_publisher(expected_target uuid)
RETURNS boolean LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    RETURN (
        session_user = 'hookstride_prod_go_publisher'
        AND current_user = (SELECT pg_get_userbyid(relowner) FROM pg_class
            WHERE oid = 'hookstride_data.projects'::regclass)
        AND current_setting('session_replication_role') = 'origin'
        AND expected_target IS NOT NULL
        AND expected_target <> '00000000-0000-0000-0000-000000000000'::uuid
        AND (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
            IS NOT DISTINCT FROM expected_target
        AND (SELECT count(*) = 4 FROM pg_roles r
            WHERE rolname IN ('hookstride_prod_go_api','hookstride_prod_go_worker',
                              'hookstride_prod_go_legacy','hookstride_prod_go_publisher')
              AND rolcanlogin AND NOT (rolsuper OR rolcreaterole OR rolcreatedb
                  OR rolreplication OR rolbypassrls OR rolinherit)
              AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member = r.oid))
        AND EXISTS (SELECT FROM hookstride_data.compatible_delivery_logins
            WHERE login_oid = to_regrole('hookstride_prod_go_worker')::oid)
        AND EXISTS (SELECT FROM pg_constraint
            WHERE conrelid = 'hookstride_data.projects'::regclass
                AND conname = 'projects_paid_pending_inert' AND contype = 'c' AND convalidated)
        AND to_regprocedure('hookstride_data.prune_commissioned_history(uuid)') IS NOT NULL
        AND has_function_privilege('hookstride_prod_go_worker',
            'hookstride_data.prune_commissioned_history(uuid)', 'EXECUTE')
        AND NOT EXISTS (
            SELECT FROM (VALUES
                ('recovery_notice_sequences', 'recovery_notice_sequences_delivery_login'),
                ('recovery_notices', 'recovery_notices_delivery_login'),
                ('destination_circuits', 'circuits_delivery_login'),
                ('destination_dispatch_limits', 'dispatch_limits_delivery_login'),
                ('destination_permits', 'permits_delivery_login'),
                ('destination_delivery', 'destination_publisher_login'),
                ('delivery_outbox', 'outbox_delivery_claim_login'),
                ('events', 'event_delivery_login'),
                ('delivery_attempts', 'attempt_delivery_login'),
                ('projects', 'projects_delivery_authority_guard'),
                ('monthly_usage', 'workspace_intake_usage_guard'),
                ('acceptance_receipts', 'legacy_acceptance_receipt_guard')
            ) AS guard(rel, name)
            WHERE NOT EXISTS (SELECT FROM pg_trigger
                WHERE tgrelid = to_regclass('hookstride_data.' || guard.rel)
                  AND tgname = guard.name AND tgenabled IN ('O', 'A')
                  AND tgfoid = CASE guard.rel
                    WHEN 'projects' THEN to_regprocedure('hookstride_data.check_delivery_authority_change()')
                    WHEN 'monthly_usage' THEN to_regprocedure('hookstride_data.reserve_workspace_intake()')
                    WHEN 'acceptance_receipts' THEN to_regprocedure('hookstride_data.guard_legacy_acceptance_receipt()')
                    ELSE to_regprocedure('hookstride_data.check_delivery_claim_login()') END))
        AND NOT has_schema_privilege(session_user, 'public', 'CREATE')
        AND NOT has_schema_privilege(session_user, 'hookstride_data', 'CREATE')
        AND NOT EXISTS (
            SELECT FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname IN ('public', 'hookstride_data')
              AND CASE WHEN c.relkind IN ('r', 'p', 'v', 'm', 'f') THEN (
                has_table_privilege(session_user, c.oid,
                    'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                OR has_any_column_privilege(session_user, c.oid, 'INSERT,UPDATE,REFERENCES')
                OR (c.oid <> 'hookstride_data.workspace_escrow_authority'::regclass
                    AND has_any_column_privilege(session_user, c.oid, 'SELECT'))
              ) WHEN c.relkind = 'S' THEN has_sequence_privilege(session_user, c.oid,'USAGE,SELECT,UPDATE')
              ELSE false END)
    ) IS TRUE;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.verify_production_publisher(uuid)
    FROM PUBLIC, hookstride_prod_go_api, hookstride_prod_go_worker, hookstride_prod_go_legacy;
GRANT EXECUTE ON FUNCTION hookstride_data.verify_production_publisher(uuid) TO hookstride_prod_go_publisher;

-- Return ONLY the currently bound handoff and grant for the exact active
-- Django workspace. A fully unfenced, inactive target is not commissioned;
-- partial ownership, foreign bindings and stale source grants are errors.
CREATE FUNCTION hookstride_data.commissioned_workspace_binding(target_workspace uuid, expected_target uuid)
RETURNS TABLE(handoff_epoch uuid, allocation_id uuid)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    source_scope uuid[];
    target_scope uuid[];
    handoffs uuid[];
    allocations uuid[];
    active_source_fenced boolean;
    unfenced boolean;
    authority_valid boolean;
    source public.billing_workspacegoallocation%ROWTYPE;
    target_grant hookstride_data.workspace_intake_grants%ROWTYPE;
    grant_scope uuid[];
    reserved_scope uuid[];
BEGIN
    IF target_workspace IS NULL OR NOT hookstride_data.verify_production_publisher(expected_target) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Production publisher preflight refused';
    END IF;
    IF NOT EXISTS (SELECT FROM public.webhooks_account a
        WHERE a.id = target_workspace AND a.is_active) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Production binding workspace unavailable';
    END IF;
    IF EXISTS (SELECT FROM public.webhooks_project p WHERE p.account_id = target_workspace
        AND coalesce(to_jsonb(p)->>'environment', 'production') <> 'production'
        AND p.django_admission_epoch IS NOT NULL) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Non-Production project has a legacy admission fence';
    END IF;
    SELECT array_agg(q.id ORDER BY q.id), bool_and(q.django_admission_epoch IS NULL),
        bool_and(q.django_admission_epoch IS NOT NULL AND q.production)
      INTO source_scope, unfenced, active_source_fenced
    FROM (
        SELECT p.id, p.django_admission_epoch,
            coalesce(to_jsonb(p)->>'environment','production') = 'production' AS production
        FROM public.webhooks_project p WHERE p.account_id = target_workspace AND p.is_active
          AND coalesce(to_jsonb(p)->>'environment', 'production') = 'production'
        ORDER BY p.id LIMIT 201
    ) q;
    IF source_scope IS NULL OR cardinality(source_scope) NOT BETWEEN 1 AND 200 THEN
        RAISE insufficient_privilege USING MESSAGE = 'Production binding source scope refused';
    END IF;
    SELECT array_agg(q.id ORDER BY q.id), array_agg(DISTINCT q.handoff),
        array_agg(DISTINCT q.allocation), bool_and(q.authority_ok)
      INTO target_scope, handoffs, allocations, authority_valid
    FROM (
        SELECT p.id, p.delivery_authority_handoff_epoch AS handoff,
            p.delivery_authority_allocation_id AS allocation,
            (b.workspace_id = target_workspace
                AND p.delivery_authority_epoch = 1
                AND p.delivery_authority_login = to_regrole('hookstride_prod_go_worker')::oid
                AND p.delivery_publisher_login = to_regrole('hookstride_prod_go_publisher')::oid
                AND p.paid_pending_allocation_id IS NULL AND p.paid_pending_allocation_epoch IS NULL
                AND coalesce(to_jsonb(p)->>'environment','production') = 'production'
                AND EXISTS (SELECT FROM hookstride_data.workspace_intake_grants g
                    WHERE g.allocation_id = p.delivery_authority_allocation_id
                      AND g.allocation_epoch = p.delivery_authority_grant_epoch
                      AND g.workspace_id = target_workspace)
                AND EXISTS (SELECT FROM hookstride_data.managed_inbound_authority a
                    WHERE a.project_id = p.id AND a.prepared_allocation_id IS NULL)
            ) IS TRUE AS authority_ok
        FROM hookstride_data.projects p LEFT JOIN hookstride_data.workspace_intake_projects b
          ON b.project_id = p.id
        WHERE p.active AND (p.id = ANY(source_scope) OR b.workspace_id = target_workspace)
        ORDER BY p.id LIMIT 201
    ) q;
    IF target_scope IS NULL AND unfenced IS TRUE THEN
        RETURN NEXT;
        RETURN;
    END IF;
    IF target_scope IS DISTINCT FROM source_scope OR authority_valid IS DISTINCT FROM true
       OR active_source_fenced IS DISTINCT FROM true
       OR cardinality(handoffs) <> 1 OR handoffs[1] IS NULL
       OR handoffs[1] = '00000000-0000-0000-0000-000000000000'::uuid
       OR cardinality(allocations) <> 1 OR allocations[1] IS NULL
       OR EXISTS (SELECT FROM public.webhooks_project p WHERE p.account_id = target_workspace
           AND coalesce(to_jsonb(p)->>'environment', 'production') = 'production'
           AND p.django_admission_epoch IS DISTINCT FROM handoffs[1]) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Production binding requires explicit ownership reconciliation';
    END IF;
    SELECT * INTO source FROM public.billing_workspacegoallocation a
        WHERE a.id = allocations[1] AND a.workspace_id = target_workspace;
    IF NOT FOUND OR source.target_id IS DISTINCT FROM expected_target
       OR jsonb_typeof(source.project_ids) IS DISTINCT FROM 'array'
       OR jsonb_array_length(source.project_ids) NOT BETWEEN 1 AND 200 THEN
        RAISE insufficient_privilege USING MESSAGE = 'Production binding reservation refused';
    END IF;
    SELECT array_agg(value::uuid ORDER BY value::uuid) INTO reserved_scope
        FROM jsonb_array_elements_text(source.project_ids);
    SELECT * INTO target_grant FROM hookstride_data.workspace_intake_grants g
        WHERE g.allocation_id = source.id AND g.workspace_id = target_workspace;
    IF NOT FOUND OR reserved_scope IS DISTINCT FROM source_scope
       OR target_grant.month IS DISTINCT FROM source.month
       OR target_grant.allocation_epoch IS DISTINCT FROM source.epoch
       OR target_grant.expires_at IS DISTINCT FROM source.expires_at
       OR target_grant.allocated > source.units OR target_grant.allocated <= 0
       OR (target_grant.allocated <> source.units AND source.source <> 'flex')
       OR (source.consumed IS NOT NULL AND (
           target_grant.sealed_at IS NULL OR target_grant.consumed <> source.consumed))
       THEN
        RAISE insufficient_privilege USING MESSAGE = 'Production binding grant refused';
    END IF;
    SELECT array_agg(gp.project_id ORDER BY gp.project_id) INTO grant_scope
        FROM hookstride_data.workspace_intake_grant_projects gp WHERE gp.allocation_id = source.id;
    IF grant_scope IS DISTINCT FROM source_scope THEN
        RAISE insufficient_privilege USING MESSAGE = 'Production binding grant membership refused';
    END IF;
    handoff_epoch := handoffs[1];
    allocation_id := allocations[1];
    RETURN NEXT;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.commissioned_workspace_binding(uuid,uuid)
    FROM PUBLIC, hookstride_prod_go_api, hookstride_prod_go_worker, hookstride_prod_go_legacy;
GRANT EXECUTE ON FUNCTION hookstride_data.commissioned_workspace_binding(uuid,uuid)
    TO hookstride_prod_go_publisher;
