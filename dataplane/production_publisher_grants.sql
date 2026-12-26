-- Installed only by the reviewed shared-database production bootstrap.
-- The runtime publisher may provision/extend an already commissioned
-- workspace's grant from a durable Django reservation. No caller supplies
-- a balance, mutable role, tenant scope, or project list.
CREATE FUNCTION hookstride_data.publish_commissioned_workspace_grant(
    target_workspace uuid, target_allocation uuid, expected_target uuid, expected_handoff uuid
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    source public.billing_workspacegoallocation%ROWTYPE;
    current_grant hookstride_data.workspace_intake_grants%ROWTYPE;
    source_scope uuid[];
    reserved_scope uuid[];
    bound_scope uuid[];
    grant_scope uuid[];
    authority_valid boolean;
    source_fenced boolean;
    grant_versions bigint;
BEGIN
    -- session_user is the authenticated login even inside SECURITY DEFINER.
    -- SET ROLE, a privileged/membership-bearing login, or a schema-owner
    -- connection must not impersonate the recurring publisher.
    IF session_user <> 'hookstride_prod_go_publisher'
       OR current_user <> (
           SELECT pg_get_userbyid(relowner) FROM pg_class
           WHERE oid = 'hookstride_data.projects'::regclass
       )
       OR current_setting('session_replication_role') <> 'origin'
       OR NOT EXISTS (
           SELECT FROM pg_roles r WHERE r.rolname = session_user AND r.rolcanlogin
             AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR
                      r.rolreplication OR r.rolbypassrls OR r.rolinherit)
             AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member = r.oid)
       )
       OR expected_target IS NULL OR expected_handoff IS NULL
       OR expected_handoff = '00000000-0000-0000-0000-000000000000'::uuid
       OR (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
          IS DISTINCT FROM expected_target THEN
        RAISE insufficient_privilege USING MESSAGE = 'Publisher identity or authority pin refused';
    END IF;

    -- Serialize with ordinary escrow operations and canonical Django workspace
    -- mutations. This function is called after committing the source reservation,
    -- not while a second connection holds its account/project locks.
    PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:' ||
        target_workspace::text, 0));
    PERFORM 1 FROM public.webhooks_account
        WHERE id = target_workspace AND is_active FOR NO KEY UPDATE;
    IF NOT FOUND THEN
        RAISE insufficient_privilege USING MESSAGE = 'Publisher workspace unavailable';
    END IF;

    PERFORM 1 FROM public.webhooks_project WHERE account_id = target_workspace
        ORDER BY id FOR NO KEY UPDATE;
    IF EXISTS (SELECT FROM public.webhooks_project p WHERE p.account_id = target_workspace
        AND coalesce(to_jsonb(p)->>'environment', 'production') <> 'production'
        AND p.django_admission_epoch IS NOT NULL) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Non-Production project has a legacy admission fence';
    END IF;
    SELECT array_agg(q.id ORDER BY q.id),
           bool_and(q.django_admission_epoch IS NOT DISTINCT FROM expected_handoff)
      INTO source_scope, source_fenced
      FROM (
        SELECT p.id, p.django_admission_epoch FROM public.webhooks_project p
        WHERE p.account_id = target_workspace AND p.is_active
          AND coalesce(to_jsonb(p)->>'environment', 'production') = 'production'
        ORDER BY p.id LIMIT 201 FOR NO KEY UPDATE
      ) q;
    IF source_scope IS NULL OR cardinality(source_scope) NOT BETWEEN 1 AND 200
       OR source_fenced IS DISTINCT FROM true THEN
        RAISE insufficient_privilege USING MESSAGE = 'Publisher source handoff scope refused';
    END IF;

    SELECT * INTO source FROM public.billing_workspacegoallocation
    WHERE id = target_allocation AND workspace_id = target_workspace FOR SHARE;
    IF NOT FOUND OR source.target_id IS DISTINCT FROM expected_target
       OR source.consumed IS NOT NULL OR source.refund_seal_requested_at IS NOT NULL
       OR source.month <> date_trunc('month', statement_timestamp() AT TIME ZONE 'UTC')::date
       OR NOT isfinite(source.expires_at) OR source.expires_at <= clock_timestamp()
       OR source.units <= 0 OR jsonb_typeof(source.project_ids) <> 'array'
       OR jsonb_array_length(source.project_ids) NOT BETWEEN 1 AND 200 THEN
        RAISE insufficient_privilege USING MESSAGE = 'Publisher reservation unavailable';
    END IF;
    SELECT array_agg(value::uuid ORDER BY value::uuid) INTO reserved_scope
        FROM jsonb_array_elements_text(source.project_ids);
    IF reserved_scope IS DISTINCT FROM source_scope THEN
        RAISE insufficient_privilege USING MESSAGE = 'Publisher reservation scope refused';
    END IF;

    -- Compare the entire active target workspace, not just caller-requested
    -- IDs. No foreign/missing/extra project or stale authority may be repaired
    -- implicitly by this role. A previous grant must have settled in Django
    -- before a different allocation is allowed to fund the same workspace.
    SELECT array_agg(q.id ORDER BY q.id), bool_and(q.authority_ok),
           count(DISTINCT q.delivery_authority_allocation_id)
      INTO bound_scope, authority_valid, grant_versions
      FROM (
        SELECT p.id, p.delivery_authority_allocation_id,
          (b.workspace_id = target_workspace
           AND coalesce(to_jsonb(p)->>'environment','production') = 'production'
           AND p.delivery_authority_handoff_epoch = expected_handoff
           AND p.delivery_authority_epoch = 1
           AND p.delivery_authority_login = to_regrole('hookstride_prod_go_worker')::oid
           AND p.delivery_publisher_login = to_regrole(session_user)::oid
           AND EXISTS (
              SELECT FROM hookstride_data.workspace_intake_grants g
              JOIN hookstride_data.workspace_intake_grant_projects gp
                ON gp.allocation_id = g.allocation_id
              WHERE g.workspace_id = target_workspace AND gp.project_id = p.id
                AND g.allocation_id = p.delivery_authority_allocation_id
                AND g.allocation_epoch = p.delivery_authority_grant_epoch
                AND NOT EXISTS (
                    SELECT FROM hookstride_data.workspace_intake_grant_projects foreign_scope
                    WHERE foreign_scope.allocation_id = g.allocation_id
                      AND NOT (foreign_scope.project_id = ANY(source_scope))
                )
                AND (
                  (g.allocation_id = source.id AND g.month = source.month)
                  OR (g.month < source.month AND g.sealed_at IS NOT NULL
                    AND g.expires_at <= clock_timestamp() AND EXISTS (
                      SELECT FROM public.billing_workspacegoallocation old
                      WHERE old.id = g.allocation_id AND old.epoch = g.allocation_epoch
                        AND old.workspace_id = target_workspace AND old.month = g.month
                        AND old.target_id = expected_target AND old.consumed = g.consumed
                        AND old.project_ids @> to_jsonb(source_scope)
                        AND jsonb_array_length(old.project_ids) = cardinality(source_scope)
                        AND g.allocated <= old.units
                        AND (g.allocated = old.units OR old.source = 'flex')
                    ))
                )
           )) IS TRUE AS authority_ok
        FROM hookstride_data.projects p
        JOIN hookstride_data.workspace_intake_projects b ON b.project_id = p.id
        WHERE p.active AND (p.id = ANY(source_scope) OR b.workspace_id = target_workspace)
        ORDER BY p.id LIMIT 201 FOR UPDATE OF p, b
      ) q;
    IF bound_scope IS DISTINCT FROM source_scope OR authority_valid IS DISTINCT FROM true
       OR grant_versions <> 1 THEN
        RAISE insufficient_privilege USING MESSAGE = 'Publisher target workspace scope refused';
    END IF;

    INSERT INTO hookstride_data.workspace_intake_grants
      (workspace_id, month, allocation_id, allocation_epoch, allocated, expires_at)
    VALUES (source.workspace_id, source.month, source.id, source.epoch, source.units, source.expires_at)
    ON CONFLICT (workspace_id, month) DO NOTHING;
    SELECT * INTO current_grant FROM hookstride_data.workspace_intake_grants
      WHERE workspace_id = source.workspace_id AND month = source.month FOR UPDATE;
    IF current_grant.allocation_id IS DISTINCT FROM source.id
       OR current_grant.allocation_epoch IS DISTINCT FROM source.epoch
       OR current_grant.expires_at IS DISTINCT FROM source.expires_at
       OR current_grant.sealed_at IS NOT NULL OR current_grant.expires_at <= clock_timestamp()
       OR current_grant.allocated > source.units
       OR (current_grant.allocated <> source.units AND source.source <> 'flex') THEN
        RAISE insufficient_privilege USING MESSAGE = 'Publisher grant identity or balance refused';
    END IF;

    -- Never move bindings or remove membership. An unexpected existing
    -- project is an authority discrepancy, not a row to delete.
    IF EXISTS (
        SELECT FROM hookstride_data.workspace_intake_grant_projects
        WHERE allocation_id = source.id AND NOT (project_id = ANY(source_scope))
    ) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Publisher grant membership refused';
    END IF;
    INSERT INTO hookstride_data.workspace_intake_grant_projects (allocation_id, project_id)
        SELECT source.id, unnest(source_scope) ON CONFLICT DO NOTHING;
    SELECT array_agg(project_id ORDER BY project_id) INTO grant_scope
        FROM hookstride_data.workspace_intake_grant_projects WHERE allocation_id = source.id;
    IF grant_scope IS DISTINCT FROM source_scope THEN
        RAISE insufficient_privilege USING MESSAGE = 'Publisher grant membership refused';
    END IF;

    -- Source-side Flex top-ups are committed before this call. Publish only
    -- the cumulative held units; never touch consumed, expiry or seal state.
    IF current_grant.allocated < source.units THEN
        UPDATE hookstride_data.workspace_intake_grants SET allocated = source.units
          WHERE workspace_id = source.workspace_id AND month = source.month
            AND allocation_id = source.id AND allocation_epoch = source.epoch
            AND allocated = current_grant.allocated AND sealed_at IS NULL;
        IF NOT FOUND THEN
            RAISE insufficient_privilege USING MESSAGE = 'Publisher grant changed';
        END IF;
    END IF;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.publish_commissioned_workspace_grant(uuid, uuid, uuid, uuid)
    FROM PUBLIC;
GRANT USAGE ON SCHEMA hookstride_data TO hookstride_prod_go_publisher;
GRANT SELECT (singleton, id) ON hookstride_data.workspace_escrow_authority
    TO hookstride_prod_go_publisher;
GRANT EXECUTE ON FUNCTION hookstride_data.publish_commissioned_workspace_grant(uuid, uuid, uuid, uuid)
    TO hookstride_prod_go_publisher;

-- Return only verified metering totals for the current commissioned scope.
-- Expired grants may be sealed, but a caller cannot terminate live capacity,
-- choose a counter, settle Django credits, or modify project bindings.
CREATE FUNCTION hookstride_data.snapshot_commissioned_workspace_grant(
    target_workspace uuid, target_allocation uuid, expected_target uuid,
    expected_handoff uuid, seal_expired boolean
) RETURNS TABLE(consumed bigint, project_usage jsonb, observed_at timestamptz, sealed_at timestamptz)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog SET lock_timeout = '2s' AS $$
DECLARE
    source public.billing_workspacegoallocation%ROWTYPE;
    current_grant hookstride_data.workspace_intake_grants%ROWTYPE;
    source_scope uuid[];
    reserved_scope uuid[];
    target_scope uuid[];
    grant_scope uuid[];
    source_fenced boolean;
    authority_valid boolean;
    usage_scoped boolean;
    usage_total numeric;
BEGIN
    IF session_user <> 'hookstride_prod_go_publisher'
       OR current_user <> (
           SELECT pg_get_userbyid(relowner) FROM pg_class
           WHERE oid = 'hookstride_data.projects'::regclass
       )
       OR current_setting('session_replication_role') <> 'origin'
       OR current_setting('transaction_isolation') <> 'read committed'
       OR NOT EXISTS (
           SELECT FROM pg_roles r WHERE r.rolname = session_user AND r.rolcanlogin
             AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR
                      r.rolreplication OR r.rolbypassrls OR r.rolinherit)
             AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member = r.oid)
       )
       OR expected_target IS NULL OR expected_handoff IS NULL OR seal_expired IS NULL
       OR expected_handoff = '00000000-0000-0000-0000-000000000000'::uuid
       OR (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
          IS DISTINCT FROM expected_target THEN
        RAISE insufficient_privilege USING MESSAGE = 'Publisher snapshot identity refused';
    END IF;

    PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:' ||
        target_workspace::text, 0));
    PERFORM 1 FROM public.webhooks_account
        WHERE id = target_workspace AND is_active FOR NO KEY UPDATE;
    IF NOT FOUND THEN
        RAISE insufficient_privilege USING MESSAGE = 'Publisher snapshot workspace unavailable';
    END IF;
    PERFORM 1 FROM public.webhooks_project WHERE account_id = target_workspace
        ORDER BY id FOR NO KEY UPDATE;
    IF EXISTS (SELECT FROM public.webhooks_project p WHERE p.account_id = target_workspace
        AND coalesce(to_jsonb(p)->>'environment', 'production') <> 'production'
        AND p.django_admission_epoch IS NOT NULL) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Non-Production project has a legacy admission fence';
    END IF;
    SELECT array_agg(q.id ORDER BY q.id),
           bool_and(q.django_admission_epoch IS NOT DISTINCT FROM expected_handoff)
      INTO source_scope, source_fenced
      FROM (
        SELECT p.id, p.django_admission_epoch FROM public.webhooks_project p
        WHERE p.account_id = target_workspace AND p.is_active
          AND coalesce(to_jsonb(p)->>'environment', 'production') = 'production'
        ORDER BY p.id LIMIT 201 FOR NO KEY UPDATE
      ) q;
    IF source_scope IS NULL OR cardinality(source_scope) NOT BETWEEN 1 AND 200
       OR source_fenced IS DISTINCT FROM true THEN
        RAISE insufficient_privilege USING MESSAGE = 'Publisher snapshot source scope refused';
    END IF;
    SELECT * INTO source FROM public.billing_workspacegoallocation
        WHERE id = target_allocation AND workspace_id = target_workspace FOR SHARE;
    IF NOT FOUND OR source.target_id IS DISTINCT FROM expected_target
       OR source.consumed IS NOT NULL OR NOT isfinite(source.expires_at)
       OR source.units <= 0 OR jsonb_typeof(source.project_ids) <> 'array'
       OR jsonb_array_length(source.project_ids) NOT BETWEEN 1 AND 200
       OR (NOT seal_expired AND source.refund_seal_requested_at IS NOT NULL) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Publisher snapshot reservation refused';
    END IF;
    SELECT array_agg(value::uuid ORDER BY value::uuid) INTO reserved_scope
        FROM jsonb_array_elements_text(source.project_ids);
    IF reserved_scope IS DISTINCT FROM source_scope THEN
        RAISE insufficient_privilege USING MESSAGE = 'Publisher snapshot reservation scope refused';
    END IF;

    SELECT array_agg(q.id ORDER BY q.id), bool_and(q.authority_ok)
      INTO target_scope, authority_valid
      FROM (
        SELECT p.id, (b.workspace_id = target_workspace
          AND coalesce(to_jsonb(p)->>'environment','production') = 'production'
          AND p.delivery_authority_handoff_epoch = expected_handoff
          AND p.delivery_authority_epoch = 1
          AND p.delivery_authority_login = to_regrole('hookstride_prod_go_worker')::oid
          AND p.delivery_publisher_login = to_regrole(session_user)::oid
          AND p.delivery_authority_allocation_id = source.id
          AND p.delivery_authority_grant_epoch = source.epoch) IS TRUE AS authority_ok
        FROM hookstride_data.projects p
        JOIN hookstride_data.workspace_intake_projects b ON b.project_id = p.id
        WHERE p.active AND (p.id = ANY(source_scope) OR b.workspace_id = target_workspace)
        ORDER BY p.id LIMIT 201 FOR UPDATE OF p, b
      ) q;
    IF target_scope IS DISTINCT FROM source_scope OR authority_valid IS DISTINCT FROM true THEN
        RAISE insufficient_privilege USING MESSAGE = 'Publisher snapshot target scope refused';
    END IF;

    -- A grant row lock serializes the observation with the monthly_usage
    -- trigger. Read counters in a subsequent READ COMMITTED statement, not
    -- the pre-lock snapshot, and do not lock usage rows in reverse order.
    SELECT * INTO current_grant FROM hookstride_data.workspace_intake_grants g
      WHERE g.workspace_id = source.workspace_id AND g.month = source.month FOR UPDATE;
    IF NOT FOUND OR current_grant.allocation_id IS DISTINCT FROM source.id
       OR current_grant.allocation_epoch IS DISTINCT FROM source.epoch
       OR current_grant.expires_at IS DISTINCT FROM source.expires_at
       -- A source-side Flex extension may have committed just before a
       -- crash or expiry. Settle the actual, smaller published capacity;
       -- this exception cannot be used to observe an open or oversized grant.
       OR (current_grant.allocated <> source.units AND NOT (
           seal_expired AND source.source = 'flex'
           AND current_grant.allocated > 0 AND current_grant.allocated < source.units))
       OR (seal_expired AND current_grant.expires_at > clock_timestamp())
       OR (NOT seal_expired AND current_grant.sealed_at IS NOT NULL) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Publisher snapshot grant identity refused';
    END IF;
    SELECT array_agg(gp.project_id ORDER BY gp.project_id) INTO grant_scope
        FROM hookstride_data.workspace_intake_grant_projects gp
        WHERE gp.allocation_id = source.id;
    IF grant_scope IS DISTINCT FROM source_scope THEN
        RAISE insufficient_privilege USING MESSAGE = 'Publisher snapshot membership refused';
    END IF;

    SELECT COALESCE(sum(u.accepted), 0),
           COALESCE(jsonb_object_agg(u.project_id::text, u.accepted), '{}'::jsonb),
           COALESCE(bool_and(u.project_id = ANY(source_scope)), true)
      INTO usage_total, project_usage, usage_scoped
      FROM hookstride_data.workspace_intake_projects b
      JOIN hookstride_data.monthly_usage u ON u.project_id = b.project_id
      WHERE b.workspace_id = source.workspace_id AND u.month = source.month AND u.accepted > 0;
    IF usage_scoped IS DISTINCT FROM true OR usage_total <> current_grant.consumed THEN
        RAISE insufficient_privilege USING MESSAGE = 'Publisher snapshot usage mismatch';
    END IF;
    consumed := current_grant.consumed;
    sealed_at := current_grant.sealed_at;
    IF seal_expired AND sealed_at IS NULL THEN
        UPDATE hookstride_data.workspace_intake_grants g SET sealed_at = clock_timestamp()
          WHERE g.allocation_id = source.id AND g.allocation_epoch = source.epoch
            AND g.sealed_at IS NULL AND g.expires_at <= clock_timestamp()
          RETURNING g.sealed_at INTO sealed_at;
        IF NOT FOUND THEN
            RAISE insufficient_privilege USING MESSAGE = 'Publisher snapshot seal changed';
        END IF;
    END IF;
    observed_at := clock_timestamp();
    RETURN NEXT;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.snapshot_commissioned_workspace_grant(uuid, uuid, uuid, uuid, boolean)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hookstride_data.snapshot_commissioned_workspace_grant(uuid, uuid, uuid, uuid, boolean)
    TO hookstride_prod_go_publisher;


-- Refuse unexpected privileges inherited from PUBLIC or pre-existing default
-- ACLs. Never silently revoke shared application privileges to make this pass.
DO $$
BEGIN
    IF has_schema_privilege('hookstride_prod_go_publisher', 'public', 'CREATE')
       OR has_schema_privilege('hookstride_prod_go_publisher', 'hookstride_data', 'CREATE')
       OR EXISTS (
           SELECT FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE n.nspname IN ('public', 'hookstride_data')
             AND CASE WHEN c.relkind IN ('r', 'p', 'v', 'm', 'f') THEN (
               has_table_privilege('hookstride_prod_go_publisher', c.oid,
                   'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
               OR has_any_column_privilege('hookstride_prod_go_publisher', c.oid,
                   'INSERT,UPDATE,REFERENCES')
               OR (c.oid <> 'hookstride_data.workspace_escrow_authority'::regclass
                   AND has_any_column_privilege('hookstride_prod_go_publisher', c.oid, 'SELECT'))
             ) ELSE false END
       )
       OR EXISTS (
           SELECT FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE n.nspname IN ('public', 'hookstride_data')
             AND CASE WHEN c.relkind = 'S' THEN
                 has_sequence_privilege('hookstride_prod_go_publisher', c.oid,
                     'USAGE,SELECT,UPDATE') ELSE false END
       ) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Publisher has unexpected direct privileges';
    END IF;
END;
$$;
