-- Internal commissioning contract. Intentionally not embedded/installed by
-- runtime schema initialization. Only an independently owned, future Testing
-- commissioning role may install and run it. Do not grant Production roles.
CREATE TABLE hookstride_data.testing_provisioning_policy (
    workspace_id uuid PRIMARY KEY,
    max_monthly_units bigint NOT NULL CHECK (max_monthly_units > 0),
    expires_at timestamptz NOT NULL CHECK (isfinite(expires_at))
);

CREATE TABLE hookstride_data.testing_provisioning_audit (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    workspace_id uuid NOT NULL,
    project_id uuid,
    source_id uuid,
    activation_id uuid,
    action text NOT NULL CHECK (action IN ('provision', 'revoke_source', 'revoke_grant')),
    principal name NOT NULL DEFAULT session_user,
    change_ref text NOT NULL CHECK (change_ref ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}$'),
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

-- The commissioning principal must resolve this workspace and project from
-- authenticated control-plane authority, not from browser input, callback URL
-- or a Production grant. A workspace-month allocation cannot be restocked
-- or extended here. Revoked/expired source IDs cannot be reissued.
CREATE FUNCTION hookstride_data.provision_testing_callback(
    target_workspace uuid, target_project uuid, target_source uuid, lease uuid,
    source_until timestamptz, grant_units bigint, grant_until timestamptz, change_ref text
) RETURNS void LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
DECLARE
    current_month date := date_trunc('month', clock_timestamp() AT TIME ZONE 'UTC')::date;
    month_end timestamptz := ((current_month + interval '1 month') AT TIME ZONE 'UTC');
    policy_until timestamptz;
    max_units bigint;
BEGIN
    SELECT policy.max_monthly_units, policy.expires_at INTO max_units, policy_until
    FROM hookstride_data.testing_provisioning_policy policy
    WHERE policy.workspace_id = target_workspace AND policy.expires_at > clock_timestamp()
    FOR SHARE;
    IF max_units IS NULL OR grant_units IS NULL OR grant_units <= 0 OR grant_units > max_units
        OR grant_until IS NULL OR grant_until <= clock_timestamp() OR grant_until > month_end
        OR grant_until > policy_until OR source_until IS NULL OR source_until <= clock_timestamp()
        OR source_until > grant_until THEN
        RAISE EXCEPTION USING ERRCODE = 'HSB02', MESSAGE = 'finite Testing allocation not authorized';
    END IF;

    PERFORM 1 FROM hookstride_data.projects p
    WHERE p.id = target_project AND p.environment = 'testing' AND p.active
        AND p.config_expires_at IS NOT NULL AND p.config_expires_at >= source_until
    FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'HSB02', MESSAGE = 'Testing project identity unavailable';
    END IF;
    -- This operation may not mint its own workspace scope. A separate trusted
    -- control-plane publisher must pre-attest the canonical Testing binding.
    PERFORM 1 FROM hookstride_data.testing_intake_projects binding
    WHERE binding.project_id = target_project AND binding.workspace_id = target_workspace
    FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'HSB02', MESSAGE = 'Testing project workspace mismatch';
    END IF;

    INSERT INTO hookstride_data.testing_callback_sources(source_id, project_id, activation_id, expires_at)
    VALUES(target_source, target_project, lease, source_until) ON CONFLICT (source_id) DO NOTHING;
    PERFORM 1 FROM hookstride_data.testing_callback_sources source
    WHERE source.source_id = target_source AND source.project_id = target_project
        AND source.activation_id = lease AND source.expires_at = source_until
    FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'HSB02', MESSAGE = 'Testing source authority mismatch';
    END IF;

    INSERT INTO hookstride_data.testing_intake_grants(workspace_id, month, allocated, expires_at)
    VALUES(target_workspace, current_month, grant_units, grant_until)
    ON CONFLICT (workspace_id, month) DO NOTHING;
    PERFORM 1 FROM hookstride_data.testing_intake_grants grant_row
    WHERE grant_row.workspace_id = target_workspace AND grant_row.month = current_month
        AND grant_row.allocated = grant_units AND grant_row.expires_at = grant_until
        AND grant_row.expires_at > clock_timestamp() AND source_until > clock_timestamp()
        AND current_month = date_trunc('month', clock_timestamp() AT TIME ZONE 'UTC')::date
    FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'HSB02', MESSAGE = 'Testing grant differs or is unavailable';
    END IF;
    INSERT INTO hookstride_data.testing_provisioning_audit
        (workspace_id, project_id, source_id, activation_id, action, change_ref)
    VALUES(target_workspace, target_project, target_source, lease, 'provision', change_ref);
END;
$function$;

CREATE FUNCTION hookstride_data.revoke_testing_callback(
    target_workspace uuid, target_project uuid, target_source uuid, lease uuid, change_ref text
) RETURNS boolean LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
BEGIN
    UPDATE hookstride_data.testing_callback_sources source
    SET expires_at = clock_timestamp()
    FROM hookstride_data.testing_intake_projects binding
    WHERE source.source_id = target_source AND source.project_id = target_project
        AND source.activation_id = lease AND source.expires_at > clock_timestamp()
        AND binding.project_id = target_project AND binding.workspace_id = target_workspace;
    IF NOT FOUND THEN
        RETURN false;
    END IF;
    INSERT INTO hookstride_data.testing_provisioning_audit
        (workspace_id, project_id, source_id, activation_id, action, change_ref)
    VALUES(target_workspace, target_project, target_source, lease, 'revoke_source', change_ref);
    RETURN true;
END;
$function$;

CREATE FUNCTION hookstride_data.revoke_testing_grant(target_workspace uuid, change_ref text)
RETURNS boolean LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
BEGIN
    UPDATE hookstride_data.testing_intake_grants grant_row
    SET expires_at = clock_timestamp()
    WHERE grant_row.workspace_id = target_workspace
        AND grant_row.month = date_trunc('month', clock_timestamp() AT TIME ZONE 'UTC')::date
        AND grant_row.expires_at > clock_timestamp();
    IF NOT FOUND THEN
        RETURN false;
    END IF;
    INSERT INTO hookstride_data.testing_provisioning_audit(workspace_id, action, change_ref)
    VALUES(target_workspace, 'revoke_grant', change_ref);
    RETURN true;
END;
$function$;

REVOKE ALL ON TABLE hookstride_data.testing_provisioning_policy, hookstride_data.testing_provisioning_audit FROM PUBLIC;
REVOKE ALL ON FUNCTION
    hookstride_data.provision_testing_callback(uuid, uuid, uuid, uuid, timestamptz, bigint, timestamptz, text),
    hookstride_data.revoke_testing_callback(uuid, uuid, uuid, uuid, text),
    hookstride_data.revoke_testing_grant(uuid, text)
FROM PUBLIC;
