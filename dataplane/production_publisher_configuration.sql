-- Trusted source configuration staging. This is an operator-installed,
-- bounded mailbox; the restricted publisher cannot write or read it directly.
-- No configuration lease or runtime authority is granted by staging.
CREATE TABLE hookstride_data.production_configuration_stage (
    workspace_id uuid PRIMARY KEY,
    stage_id uuid NOT NULL UNIQUE,
    allocation_id uuid NOT NULL,
    target_id uuid NOT NULL,
    handoff_epoch uuid NOT NULL,
    project_ids uuid[] NOT NULL CHECK (cardinality(project_ids) BETWEEN 1 AND 200),
    source_fingerprint bytea NOT NULL CHECK (octet_length(source_fingerprint) = 32),
    payload jsonb NOT NULL CHECK (octet_length(payload::text) <= 4194304),
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL CHECK (expires_at > created_at)
);
REVOKE ALL ON hookstride_data.production_configuration_stage FROM PUBLIC,
    hookstride_prod_go_api, hookstride_prod_go_worker, hookstride_prod_go_legacy,
    hookstride_prod_go_publisher;

-- Hash canonical source rows in a consistent snapshot, without returning
-- credentials or exposing their underlying tables. Adding source fields is
-- deliberately visible to the fingerprint, including environment/key scopes.
CREATE FUNCTION hookstride_data.configuration_source_fingerprint(
    workspace uuid, scope uuid[], allocation uuid
) RETURNS bytea
LANGUAGE plpgsql STABLE SET search_path = pg_catalog SET TimeZone = 'UTC'
SET DateStyle = 'ISO, YMD' SET bytea_output = 'hex' AS $$
BEGIN
    RETURN sha256(convert_to(jsonb_build_object(
        'account', (SELECT to_jsonb(a) FROM public.webhooks_account a WHERE id = workspace),
        'reservation', (SELECT to_jsonb(a) FROM public.billing_workspacegoallocation a
            WHERE a.id = allocation AND a.workspace_id = workspace),
        'projects', (SELECT jsonb_agg(to_jsonb(p) ORDER BY p.id)
            FROM public.webhooks_project p WHERE p.account_id = workspace),
        'keys', (SELECT jsonb_agg(to_jsonb(k) ORDER BY k.id)
            FROM public.webhooks_apikey k WHERE k.project_id = ANY(scope)),
        'destinations', (SELECT jsonb_agg(to_jsonb(e) ORDER BY e.id)
            FROM public.webhooks_endpoint e WHERE e.project_id = ANY(scope)),
        'contracts', (SELECT jsonb_agg(to_jsonb(c) ORDER BY c.endpoint_id)
            FROM public.ingress_endpointdeliverycontract c JOIN public.webhooks_endpoint e
              ON e.id = c.endpoint_id WHERE e.project_id = ANY(scope)),
        'sources', (SELECT jsonb_agg(to_jsonb(s) ORDER BY s.id)
            FROM public.ingress_incomingsource s WHERE s.project_id = ANY(scope)),
        'routes', (SELECT jsonb_agg(to_jsonb(r) ORDER BY r.id)
            FROM public.ingress_eventroute r JOIN public.ingress_incomingsource s
              ON s.id = r.source_id WHERE s.project_id = ANY(scope)),
        'subscriptions', (SELECT jsonb_agg(to_jsonb(s) ORDER BY s.id)
            FROM public.controlplane_projectsubscription s JOIN public.webhooks_project p
              ON p.id = s.project_id WHERE p.account_id = workspace)
    )::text, 'UTF8'));
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.configuration_source_fingerprint(uuid, uuid[], uuid) FROM PUBLIC,
    hookstride_prod_go_api, hookstride_prod_go_worker, hookstride_prod_go_legacy,
    hookstride_prod_go_publisher;

-- The source application must generate its encrypted payload and call this
-- operation in the *same* REPEATABLE READ source transaction. In particular,
-- a caller cannot present a fingerprint it computed from some other snapshot.
CREATE FUNCTION hookstride_data.stage_commissioned_workspace_config(
    target_workspace uuid, target_allocation uuid, expected_target uuid,
    expected_handoff uuid, configuration jsonb
) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog SET TimeZone = 'UTC'
SET lock_timeout = '3s' AS $$
DECLARE
    source public.billing_workspacegoallocation%ROWTYPE;
    source_scope uuid[];
    target_scope uuid[];
    reserved_scope uuid[];
    payload_scope uuid[];
    source_fenced boolean;
    authority_valid boolean;
    authority_allocations bigint;
    project_config jsonb;
    entry jsonb;
    scoped_project uuid;
    scope_keys text[];
    source_keys text[];
    scope_ids uuid[];
    canonical_ids uuid[];
    stage uuid := gen_random_uuid();
    staged_at timestamptz;
BEGIN
    IF session_user <> (SELECT pg_get_userbyid(relowner) FROM pg_class
            WHERE oid = 'public.webhooks_project'::regclass)
       OR session_user IN ('hookstride_prod_go_api', 'hookstride_prod_go_worker',
                           'hookstride_prod_go_legacy', 'hookstride_prod_go_publisher')
       OR current_user <> (SELECT pg_get_userbyid(relowner) FROM pg_class
            WHERE oid = 'hookstride_data.projects'::regclass)
       OR current_setting('session_replication_role') <> 'origin'
       OR current_setting('transaction_isolation') <> 'repeatable read'
       OR target_workspace IS NULL OR target_allocation IS NULL
       OR expected_target IS NULL OR expected_handoff IS NULL
       OR expected_handoff = '00000000-0000-0000-0000-000000000000'::uuid
       OR (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
          IS DISTINCT FROM expected_target THEN
        RAISE insufficient_privilege USING MESSAGE = 'Configuration source identity or authority pin refused';
    END IF;
    -- Source-side lock only. Do not acquire the Go advisory lock while holding
    -- source rows: the publisher acquires advisory then source locks.
    PERFORM 1 FROM public.webhooks_account
        WHERE id = target_workspace AND is_active FOR NO KEY UPDATE;
    IF NOT FOUND THEN
        RAISE insufficient_privilege USING MESSAGE = 'Configuration source workspace unavailable';
    END IF;
    SELECT array_agg(q.id ORDER BY q.id), bool_and(q.fenced)
      INTO source_scope, source_fenced
      FROM (
        SELECT p.id, (p.django_admission_epoch IS NOT DISTINCT FROM expected_handoff
          AND coalesce(to_jsonb(p)->>'environment', 'production') = 'production') AS fenced
        FROM public.webhooks_project p
        WHERE p.account_id = target_workspace AND p.is_active
        ORDER BY p.id LIMIT 201 FOR NO KEY UPDATE
      ) q;
    IF source_scope IS NULL OR cardinality(source_scope) NOT BETWEEN 1 AND 200
       OR source_fenced IS DISTINCT FROM true THEN
        RAISE insufficient_privilege USING MESSAGE = 'Configuration source project scope refused';
    END IF;
    SELECT * INTO source FROM public.billing_workspacegoallocation
        WHERE id = target_allocation AND workspace_id = target_workspace FOR SHARE;
    IF NOT FOUND OR source.target_id IS DISTINCT FROM expected_target
       OR source.consumed IS NOT NULL OR source.refund_seal_requested_at IS NOT NULL
       OR source.month <> date_trunc('month', statement_timestamp() AT TIME ZONE 'UTC')::date
       OR NOT isfinite(source.expires_at) OR source.expires_at <= clock_timestamp()
       OR source.units <= 0 OR jsonb_typeof(source.project_ids) <> 'array'
       OR jsonb_array_length(source.project_ids) NOT BETWEEN 1 AND 200 THEN
        RAISE insufficient_privilege USING MESSAGE = 'Configuration source reservation refused';
    END IF;
    SELECT array_agg(value::uuid ORDER BY value::uuid) INTO reserved_scope
        FROM jsonb_array_elements_text(source.project_ids);
    IF reserved_scope IS DISTINCT FROM source_scope THEN
        RAISE insufficient_privilege USING MESSAGE = 'Configuration source allocation scope refused';
    END IF;

    -- Read-only evidence from the same database snapshot: staging cannot
    -- activate a dormant project, steal an unrelated binding, or move authority.
    SELECT array_agg(q.id ORDER BY q.id), bool_and(q.authority_ok),
           count(DISTINCT q.allocation_id)
      INTO target_scope, authority_valid, authority_allocations
      FROM (
        SELECT p.id, p.delivery_authority_allocation_id AS allocation_id,
            (b.workspace_id = target_workspace
             AND coalesce(to_jsonb(p)->>'environment', 'production') = 'production'
             AND p.delivery_authority_handoff_epoch = expected_handoff
             AND p.delivery_authority_epoch = 1
             AND p.delivery_authority_login = to_regrole('hookstride_prod_go_worker')::oid
             AND p.delivery_publisher_login = to_regrole('hookstride_prod_go_publisher')::oid
             AND EXISTS (SELECT FROM hookstride_data.workspace_intake_grants g
                JOIN hookstride_data.workspace_intake_grant_projects gp
                  ON gp.allocation_id = g.allocation_id
                WHERE g.workspace_id = target_workspace AND gp.project_id = p.id
                  AND g.allocation_id = p.delivery_authority_allocation_id
                  AND g.allocation_epoch = p.delivery_authority_grant_epoch
                  AND NOT EXISTS (SELECT FROM hookstride_data.workspace_intake_grant_projects extra
                    WHERE extra.allocation_id = g.allocation_id
                      AND NOT (extra.project_id = ANY(source_scope))))) IS TRUE AS authority_ok
        FROM hookstride_data.projects p
        JOIN hookstride_data.workspace_intake_projects b ON b.project_id = p.id
        WHERE p.active AND (p.id = ANY(source_scope) OR b.workspace_id = target_workspace)
        ORDER BY p.id LIMIT 201
      ) q;
    IF target_scope IS DISTINCT FROM source_scope OR authority_valid IS DISTINCT FROM true
       OR authority_allocations <> 1 THEN
        RAISE insufficient_privilege USING MESSAGE = 'Configuration target project scope refused';
    END IF;

    IF configuration IS NULL OR jsonb_typeof(configuration) <> 'object'
       OR octet_length(configuration::text) > 4194304
       OR configuration - ARRAY['version', 'projects'] <> '{}'::jsonb
       OR configuration->'version' IS DISTINCT FROM '1'::jsonb
       OR jsonb_typeof(configuration->'projects') IS DISTINCT FROM 'array'
       OR jsonb_array_length(configuration->'projects') NOT BETWEEN 1 AND 200 THEN
        RAISE insufficient_privilege USING MESSAGE = 'Configuration envelope refused';
    END IF;
    SELECT array_agg((value->>'project_id')::uuid ORDER BY (value->>'project_id')::uuid)
      INTO payload_scope FROM jsonb_array_elements(configuration->'projects');
    IF payload_scope IS DISTINCT FROM source_scope THEN
        RAISE insufficient_privilege USING MESSAGE = 'Configuration payload scope refused';
    END IF;

    FOR project_config IN SELECT value FROM jsonb_array_elements(configuration->'projects') LOOP
        scoped_project := (project_config->>'project_id')::uuid;
        IF jsonb_typeof(project_config) <> 'object'
           OR project_config - ARRAY['project_id','retention_days','history_digest','dashboard_replay_digest',
                                     'keys','destinations','inbound'] <> '{}'::jsonb
           OR NOT (project_config ?& ARRAY['project_id','retention_days','history_digest',
                                           'keys','destinations','inbound'])
           OR jsonb_typeof(project_config->'retention_days') <> 'number'
           OR (project_config->>'retention_days') !~ '^[1-9][0-9]{0,2}$'
           OR (project_config->>'retention_days')::integer > 365
           OR (project_config->'history_digest' <> 'null'::jsonb
             AND (jsonb_typeof(project_config->'history_digest') <> 'string'
               OR project_config->>'history_digest' !~ '^[0-9a-f]{64}$'))
           OR (project_config ? 'dashboard_replay_digest' AND
               (jsonb_typeof(project_config->'dashboard_replay_digest') <> 'string'
                OR project_config->>'dashboard_replay_digest' !~ '^[0-9a-f]{64}$'))
           OR jsonb_typeof(project_config->'keys') <> 'array'
           OR jsonb_typeof(project_config->'destinations') <> 'array'
           OR jsonb_typeof(project_config->'inbound') <> 'array' THEN
            RAISE insufficient_privilege USING MESSAGE = 'Configuration project envelope refused';
        END IF;

        -- V1 projects contain only legacy unscoped keys. Never drop explicit
        -- scopes if an additive backend migration introduces them.
        IF EXISTS (SELECT FROM public.webhooks_apikey k WHERE k.project_id = scoped_project
            AND k.is_active AND k.revoked_at IS NULL
            AND coalesce(to_jsonb(k)->'scopes', 'null'::jsonb) <> 'null'::jsonb) THEN
            RAISE insufficient_privilege USING MESSAGE = 'Configuration explicit key scopes require a newer contract';
        END IF;
        FOR entry IN SELECT value FROM jsonb_array_elements(project_config->'keys') LOOP
            IF jsonb_typeof(entry) <> 'object'
               OR entry - ARRAY['digest','expires_at'] <> '{}'::jsonb
               OR NOT (entry ?& ARRAY['digest','expires_at'])
               OR jsonb_typeof(entry->'digest') <> 'string'
               OR entry->>'digest' !~ '^[0-9a-f]{64}$'
               OR NOT EXISTS (SELECT FROM public.webhooks_apikey k
                   WHERE k.project_id = scoped_project AND k.is_active AND k.revoked_at IS NULL
                     AND k.key_hash = entry->>'digest'
                     AND k.expires_at IS NOT DISTINCT FROM (entry->>'expires_at')::timestamptz) THEN
                RAISE insufficient_privilege USING MESSAGE = 'Configuration API key scope refused';
            END IF;
        END LOOP;
        SELECT coalesce(array_agg(value->>'digest' ORDER BY value->>'digest'), '{}')
          INTO scope_keys FROM jsonb_array_elements(project_config->'keys');
        SELECT coalesce(array_agg(k.key_hash::text ORDER BY k.key_hash), '{}') INTO source_keys
        FROM public.webhooks_apikey k WHERE k.project_id = scoped_project
          AND k.is_active AND k.revoked_at IS NULL;
        IF scope_keys IS DISTINCT FROM source_keys THEN
            RAISE insufficient_privilege USING MESSAGE = 'Configuration incomplete API key scope';
        END IF;

        FOR entry IN SELECT value FROM jsonb_array_elements(project_config->'destinations') LOOP
            IF jsonb_typeof(entry) <> 'object'
               OR entry - ARRAY['id','name','config','replay_policy'] <> '{}'::jsonb
               OR NOT (entry ?& ARRAY['id','name','config','replay_policy'])
               OR jsonb_typeof(entry->'config') <> 'string'
               OR entry->>'config' !~ '^[0-9a-f]{56,}$'
               OR length(entry->>'config') % 2 <> 0
               OR jsonb_typeof(entry->'name') <> 'string'
               OR (entry->'replay_policy' <> 'null'::jsonb AND
                   (source.source = 'free' OR jsonb_typeof(entry->'replay_policy') <> 'string'
                    OR entry->>'replay_policy' !~ '^[0-9a-f]{64}$'))
               OR NOT EXISTS (SELECT FROM public.webhooks_endpoint e
                   WHERE e.project_id = scoped_project AND e.is_active
                     AND e.id::text = entry->>'id' AND e.name = entry->>'name') THEN
                RAISE insufficient_privilege USING MESSAGE = 'Configuration destination scope refused';
            END IF;
        END LOOP;
        SELECT coalesce(array_agg((value->>'id')::uuid ORDER BY (value->>'id')::uuid), '{}')
          INTO scope_ids FROM jsonb_array_elements(project_config->'destinations');
        SELECT coalesce(array_agg(e.id ORDER BY e.id), '{}') INTO canonical_ids
          FROM public.webhooks_endpoint e WHERE e.project_id = scoped_project AND e.is_active;
        IF scope_ids IS DISTINCT FROM canonical_ids THEN
            RAISE insufficient_privilege USING MESSAGE = 'Configuration incomplete destination scope';
        END IF;

        FOR entry IN SELECT value FROM jsonb_array_elements(project_config->'inbound') LOOP
            IF jsonb_typeof(entry) <> 'object' OR entry - ARRAY['id','config','commit_proof_digest'] <> '{}'::jsonb
               OR NOT (entry ?& ARRAY['id','config','commit_proof_digest']) OR jsonb_typeof(entry->'config') <> 'string'
               OR jsonb_typeof(entry->'commit_proof_digest') <> 'string'
               OR entry->>'commit_proof_digest' !~ '^[0-9a-f]{64}$'
               OR entry->>'config' !~ '^[0-9a-f]{56,}$' OR length(entry->>'config') % 2 <> 0
               OR NOT EXISTS (SELECT FROM public.ingress_incomingsource s
                   WHERE s.project_id = scoped_project AND s.is_active AND s.id::text = entry->>'id') THEN
                RAISE insufficient_privilege USING MESSAGE = 'Configuration inbound scope refused';
            END IF;
        END LOOP;
        SELECT coalesce(array_agg((value->>'id')::uuid ORDER BY (value->>'id')::uuid), '{}')
          INTO scope_ids FROM jsonb_array_elements(project_config->'inbound');
        SELECT coalesce(array_agg(s.id ORDER BY s.id), '{}') INTO canonical_ids
          FROM public.ingress_incomingsource s WHERE s.project_id = scoped_project AND s.is_active;
        IF scope_ids IS DISTINCT FROM canonical_ids THEN
            RAISE insufficient_privilege USING MESSAGE = 'Configuration incomplete inbound scope';
        END IF;
    END LOOP;

    staged_at := clock_timestamp();
    IF source.expires_at <= staged_at THEN
        RAISE insufficient_privilege USING MESSAGE = 'Configuration reservation expired while staging';
    END IF;
    INSERT INTO hookstride_data.production_configuration_stage
        (workspace_id, stage_id, allocation_id, target_id, handoff_epoch, project_ids,
         source_fingerprint, payload, created_at, expires_at)
    VALUES (target_workspace, stage, target_allocation, expected_target, expected_handoff,
        source_scope, hookstride_data.configuration_source_fingerprint(target_workspace, source_scope, target_allocation),
        configuration, staged_at, least(staged_at + interval '60 seconds', source.expires_at))
    ON CONFLICT (workspace_id) DO UPDATE SET stage_id = EXCLUDED.stage_id,
        allocation_id = EXCLUDED.allocation_id, target_id = EXCLUDED.target_id,
        handoff_epoch = EXCLUDED.handoff_epoch, project_ids = EXCLUDED.project_ids,
        source_fingerprint = EXCLUDED.source_fingerprint, payload = EXCLUDED.payload,
        created_at = EXCLUDED.created_at, expires_at = EXCLUDED.expires_at;
    RETURN stage;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.stage_commissioned_workspace_config(uuid, uuid, uuid, uuid, jsonb)
    FROM PUBLIC, hookstride_prod_go_api, hookstride_prod_go_worker, hookstride_prod_go_legacy,
    hookstride_prod_go_publisher;
DO $$
DECLARE source_owner name;
BEGIN
    SELECT pg_get_userbyid(relowner) INTO STRICT source_owner FROM pg_class
        WHERE oid = 'public.webhooks_project'::regclass;
    IF source_owner IN ('hookstride_prod_go_api', 'hookstride_prod_go_worker',
                        'hookstride_prod_go_legacy', 'hookstride_prod_go_publisher') THEN
        RAISE insufficient_privilege USING MESSAGE = 'Configuration source role cannot be a Go login';
    END IF;
    EXECUTE format('GRANT USAGE ON SCHEMA hookstride_data TO %I', source_owner);
    EXECUTE format('GRANT SELECT (singleton, id) ON hookstride_data.workspace_escrow_authority TO %I', source_owner);
    EXECUTE format('GRANT EXECUTE ON FUNCTION hookstride_data.stage_commissioned_workspace_config(uuid,uuid,uuid,uuid,jsonb) TO %I', source_owner);
END;
$$;

-- The publisher can consume only the latest source-attested snapshot. Locks
-- precede the fingerprint recheck so a concurrent source mutation cannot
-- commit between accepting the witness and publishing its configuration.
CREATE FUNCTION hookstride_data.publish_commissioned_workspace_config(
    target_workspace uuid, target_allocation uuid, expected_target uuid,
    expected_handoff uuid, expected_stage uuid
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog SET TimeZone = 'UTC'
SET lock_timeout = '3s' AS $$
DECLARE
    staged hookstride_data.production_configuration_stage%ROWTYPE;
    source public.billing_workspacegoallocation%ROWTYPE;
    scope uuid[];
    project_config jsonb;
    entry jsonb;
    scoped_project uuid;
    lease_until timestamptz;
    published_at timestamptz;
BEGIN
    IF session_user <> 'hookstride_prod_go_publisher'
       OR current_user <> (SELECT pg_get_userbyid(relowner) FROM pg_class
            WHERE oid = 'hookstride_data.projects'::regclass)
       OR current_setting('session_replication_role') <> 'origin'
       OR current_setting('transaction_isolation') <> 'read committed'
       OR target_workspace IS NULL OR target_allocation IS NULL OR expected_stage IS NULL
       OR expected_target IS NULL OR expected_handoff IS NULL
       OR expected_handoff = '00000000-0000-0000-0000-000000000000'::uuid
       OR NOT EXISTS (SELECT FROM pg_roles r WHERE r.rolname = session_user AND r.rolcanlogin
            AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication
                     OR r.rolbypassrls OR r.rolinherit)
            AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member = r.oid))
       OR (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
          IS DISTINCT FROM expected_target THEN
        RAISE insufficient_privilege USING MESSAGE = 'Configuration publisher identity or pin refused';
    END IF;

    PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:' || target_workspace::text, 0));
    -- Strong parent row locks prevent new FK children from committing until
    -- publication ends; child locks protect the already existing rows. This
    -- is deliberately broader than a lock on only the active project list.
    PERFORM 1 FROM public.webhooks_account WHERE id = target_workspace AND is_active FOR UPDATE;
    IF NOT FOUND THEN
        RAISE insufficient_privilege USING MESSAGE = 'Configuration publisher workspace unavailable';
    END IF;
    PERFORM 1 FROM public.webhooks_project WHERE account_id = target_workspace ORDER BY id FOR UPDATE;
    SELECT array_agg(p.id ORDER BY p.id) INTO scope FROM public.webhooks_project p
        WHERE p.account_id = target_workspace AND p.is_active;
    IF scope IS NULL OR cardinality(scope) NOT BETWEEN 1 AND 200
       OR EXISTS (SELECT FROM public.webhooks_project p WHERE p.id = ANY(scope)
          AND (p.django_admission_epoch IS DISTINCT FROM expected_handoff
               OR coalesce(to_jsonb(p)->>'environment','production') <> 'production')) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Configuration publisher source scope refused';
    END IF;
    PERFORM 1 FROM public.webhooks_apikey WHERE project_id = ANY(scope) ORDER BY id FOR SHARE;
    PERFORM 1 FROM public.webhooks_endpoint WHERE project_id = ANY(scope) ORDER BY id FOR UPDATE;
    PERFORM 1 FROM public.ingress_incomingsource WHERE project_id = ANY(scope) ORDER BY id FOR UPDATE;
    PERFORM 1 FROM public.ingress_endpointdeliverycontract c JOIN public.webhooks_endpoint e
        ON e.id = c.endpoint_id WHERE e.project_id = ANY(scope) ORDER BY c.endpoint_id FOR SHARE OF c;
    PERFORM 1 FROM public.ingress_eventroute r JOIN public.ingress_incomingsource s
        ON s.id = r.source_id WHERE s.project_id = ANY(scope) ORDER BY r.id FOR SHARE OF r;
    PERFORM 1 FROM public.controlplane_projectsubscription s JOIN public.webhooks_project p
        ON p.id = s.project_id WHERE p.account_id = target_workspace ORDER BY s.id FOR SHARE OF s;
    -- Reservation mutations must serialize with fingerprint verification too.
    PERFORM 1 FROM public.billing_workspacegoallocation
        WHERE id = target_allocation AND workspace_id = target_workspace FOR SHARE;
    IF NOT FOUND THEN
        RAISE insufficient_privilege USING MESSAGE = 'Configuration publisher reservation unavailable';
    END IF;
    SELECT * INTO staged FROM hookstride_data.production_configuration_stage
        WHERE workspace_id = target_workspace FOR UPDATE;
    IF NOT FOUND OR staged.stage_id IS DISTINCT FROM expected_stage
       OR staged.allocation_id IS DISTINCT FROM target_allocation
       OR staged.target_id IS DISTINCT FROM expected_target
       OR staged.handoff_epoch IS DISTINCT FROM expected_handoff
       OR staged.project_ids IS DISTINCT FROM scope OR staged.expires_at <= clock_timestamp()
       OR staged.source_fingerprint IS DISTINCT FROM
           hookstride_data.configuration_source_fingerprint(target_workspace, scope, target_allocation) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Configuration stage missing, stale or outside scope';
    END IF;

    -- Revalidate the durable source reservation and exact active Go
    -- workspace/membership/role scope. If any subsequent write fails, grant
    -- changes and all project changes roll back with it.
    PERFORM hookstride_data.publish_commissioned_workspace_grant(
        target_workspace, target_allocation, expected_target, expected_handoff);
    SELECT * INTO STRICT source FROM public.billing_workspacegoallocation
        WHERE id = target_allocation AND workspace_id = target_workspace FOR SHARE;
    published_at := clock_timestamp();
    lease_until := least(published_at + interval '5 minutes', source.expires_at);
    IF staged.expires_at <= published_at OR lease_until <= published_at
       OR EXISTS (SELECT FROM hookstride_data.projects p WHERE p.id = ANY(scope)
           AND (coalesce(to_jsonb(p)->>'environment','production') <> 'production'
             OR p.paid_pending_allocation_id IS NOT NULL OR p.paid_pending_allocation_epoch IS NOT NULL))
       OR EXISTS (SELECT FROM hookstride_data.api_keys k WHERE k.project_id = ANY(scope)
           AND coalesce(to_jsonb(k)->'scopes','null'::jsonb) <> 'null'::jsonb) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Configuration publisher target contract refused';
    END IF;

    FOR project_config IN SELECT value FROM jsonb_array_elements(staged.payload->'projects') LOOP
        scoped_project := (project_config->>'project_id')::uuid;
        UPDATE hookstride_data.projects p SET
            monthly_limit = NULL, config_generation = config_generation + 1,
            config_expires_at = lease_until, log_retention_days = (project_config->>'retention_days')::integer,
            delivery_authority_allocation_id = source.id, delivery_authority_grant_epoch = source.epoch
        WHERE p.id = scoped_project AND p.active AND p.id = ANY(scope)
          AND p.delivery_authority_handoff_epoch = expected_handoff AND p.delivery_authority_epoch = 1
          AND p.delivery_authority_login = to_regrole('hookstride_prod_go_worker')::oid
          AND p.delivery_publisher_login = to_regrole(session_user)::oid
          AND EXISTS (SELECT FROM hookstride_data.workspace_intake_projects b
              JOIN hookstride_data.workspace_intake_grant_projects gp ON gp.project_id = b.project_id
              WHERE b.project_id = p.id AND b.workspace_id = target_workspace AND gp.allocation_id = source.id);
        IF NOT FOUND THEN
            RAISE insufficient_privilege USING MESSAGE = 'Configuration project authority changed';
        END IF;
        -- Expired inbound leases cannot revive an old activation identifier.
        UPDATE hookstride_data.managed_inbound_authority
            SET expires_at = source.expires_at,
                activation_id = CASE WHEN expires_at <= published_at THEN gen_random_uuid() ELSE activation_id END
            WHERE project_id = scoped_project AND prepared_allocation_id IS NULL;
        IF NOT FOUND THEN
            RAISE insufficient_privilege USING MESSAGE = 'Configuration inbound authority unavailable';
        END IF;

        -- A missing digest leaves any previous generation unusable.
        -- Derive bulk eligibility from the locked allocation, never the caller.
        IF project_config ? 'dashboard_replay_digest' THEN
            INSERT INTO hookstride_data.dashboard_replay_keys
                (project_id,workspace_id,handoff_epoch,generation,digest,bulk_allowed,expires_at)
            SELECT p.id,target_workspace,expected_handoff,p.config_generation,
                decode(project_config->>'dashboard_replay_digest','hex'),
                source.source IN ('flex','team'),lease_until
            FROM hookstride_data.projects p WHERE p.id=scoped_project
            ON CONFLICT(project_id) DO UPDATE SET
                workspace_id=EXCLUDED.workspace_id,handoff_epoch=EXCLUDED.handoff_epoch,
                generation=EXCLUDED.generation,digest=EXCLUDED.digest,
                bulk_allowed=EXCLUDED.bulk_allowed,expires_at=EXCLUDED.expires_at;
        END IF;
        IF project_config->>'history_digest' IS NULL THEN
            DELETE FROM hookstride_data.dashboard_read_keys WHERE project_id = scoped_project;
        ELSE
            INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest)
                VALUES (scoped_project,decode(project_config->>'history_digest','hex'))
            ON CONFLICT (project_id) DO UPDATE SET digest = EXCLUDED.digest;
        END IF;
        FOR entry IN SELECT value FROM jsonb_array_elements(project_config->'keys') LOOP
            INSERT INTO hookstride_data.api_keys(digest,project_id,expires_at)
                VALUES (decode(entry->>'digest','hex'), scoped_project, (entry->>'expires_at')::timestamptz)
            ON CONFLICT (digest) DO UPDATE SET expires_at = EXCLUDED.expires_at, revoked_at = NULL
                WHERE api_keys.project_id = EXCLUDED.project_id;
            IF NOT FOUND THEN
                RAISE insufficient_privilege USING MESSAGE = 'Configuration API key belongs to another project';
            END IF;
        END LOOP;
        UPDATE hookstride_data.api_keys k SET revoked_at = published_at
            WHERE k.project_id = scoped_project AND k.revoked_at IS NULL
              AND NOT EXISTS (SELECT FROM jsonb_array_elements(project_config->'keys') e
                WHERE decode(e->>'digest','hex') = k.digest);

        FOR entry IN SELECT value FROM jsonb_array_elements(project_config->'destinations') LOOP
            INSERT INTO hookstride_data.destinations(project_id,id,active,name)
                VALUES (scoped_project,(entry->>'id')::uuid,true,entry->>'name')
            ON CONFLICT (project_id,id) DO UPDATE SET active = true,name = EXCLUDED.name;
            INSERT INTO hookstride_data.destination_delivery(project_id,destination_id,config,
                auto_replay_policy,auto_replay_config_digest,auto_replay_activated_at,expires_at)
            VALUES (scoped_project,(entry->>'id')::uuid,decode(entry->>'config','hex'),
                decode(entry->>'replay_policy','hex'),
                CASE WHEN entry->>'replay_policy' IS NOT NULL THEN sha256(decode(entry->>'config','hex')) END,
                CASE WHEN entry->>'replay_policy' IS NOT NULL THEN published_at END,lease_until)
            ON CONFLICT (project_id,destination_id) DO UPDATE SET config = EXCLUDED.config,
                auto_replay_policy = EXCLUDED.auto_replay_policy,
                auto_replay_config_digest = EXCLUDED.auto_replay_config_digest,
                auto_replay_activated_at = CASE
                    WHEN EXCLUDED.auto_replay_policy IS NULL THEN NULL
                    WHEN destination_delivery.auto_replay_policy = EXCLUDED.auto_replay_policy
                         AND destination_delivery.auto_replay_config_digest = sha256(destination_delivery.config)
                    THEN coalesce(destination_delivery.auto_replay_activated_at, EXCLUDED.auto_replay_activated_at)
                    ELSE EXCLUDED.auto_replay_activated_at END,
                expires_at = EXCLUDED.expires_at;
        END LOOP;
        UPDATE hookstride_data.destinations d SET active = false
            WHERE d.project_id = scoped_project AND d.active
              AND NOT EXISTS (SELECT FROM jsonb_array_elements(project_config->'destinations') e
                WHERE (e->>'id')::uuid = d.id);
        UPDATE hookstride_data.destination_delivery d
            SET config = ''::bytea, auto_replay_policy = NULL, auto_replay_config_digest = NULL,
                auto_replay_activated_at = NULL, expires_at = least(d.expires_at,published_at)
            WHERE d.project_id = scoped_project AND octet_length(d.config) > 0
              AND NOT EXISTS (SELECT FROM jsonb_array_elements(project_config->'destinations') e
                WHERE (e->>'id')::uuid = d.destination_id);
        FOR entry IN SELECT value FROM jsonb_array_elements(project_config->'inbound') LOOP
            INSERT INTO hookstride_data.inbound_source_configs(id,project_id,config,commit_proof_digest,expires_at)
                VALUES ((entry->>'id')::uuid,scoped_project,decode(entry->>'config','hex'),
                    decode(entry->>'commit_proof_digest','hex'),lease_until)
            ON CONFLICT (id) DO UPDATE SET config = EXCLUDED.config,
                commit_proof_digest=EXCLUDED.commit_proof_digest,expires_at = EXCLUDED.expires_at
                WHERE inbound_source_configs.project_id = EXCLUDED.project_id;
            IF NOT FOUND THEN
                RAISE insufficient_privilege USING MESSAGE = 'Configuration source belongs to another project';
            END IF;
        END LOOP;
        DELETE FROM hookstride_data.inbound_source_configs c WHERE c.project_id = scoped_project
            AND NOT EXISTS (SELECT FROM jsonb_array_elements(project_config->'inbound') e
                WHERE (e->>'id')::uuid = c.id);
    END LOOP;
    -- Single-use witness: a retry after an unknown commit outcome must stage
    -- a fresh snapshot; a consumed ID cannot extend an existing lease.
    DELETE FROM hookstride_data.production_configuration_stage
        WHERE workspace_id = target_workspace AND stage_id = expected_stage
          AND expires_at > clock_timestamp();
    IF NOT FOUND OR lease_until <= clock_timestamp() THEN
        RAISE insufficient_privilege USING MESSAGE = 'Configuration stage expired while publishing';
    END IF;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.publish_commissioned_workspace_config(uuid,uuid,uuid,uuid,uuid)
    FROM PUBLIC, hookstride_prod_go_api, hookstride_prod_go_worker, hookstride_prod_go_legacy;
GRANT EXECUTE ON FUNCTION hookstride_data.publish_commissioned_workspace_config(uuid,uuid,uuid,uuid,uuid)
    TO hookstride_prod_go_publisher;
