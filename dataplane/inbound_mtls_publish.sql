-- Dormant, owner-installed, execute-only projection. No PUBLIC access, no
-- grants, no activation of the dedicated listener. The trusted publisher
-- maps its exact Django contract/project snapshot to the canonical Go scope.
-- The installer must independently commission each exact project and role.
-- No publisher can grant itself access to another valid project/workspace pair.
CREATE TABLE IF NOT EXISTS hookstride_data.mtls_runtime_authority (
    project_id uuid PRIMARY KEY REFERENCES hookstride_data.projects(id) ON DELETE CASCADE,
    workspace_id uuid NOT NULL,
    publisher_login oid NOT NULL,
    worker_login oid NOT NULL,
    listener_login oid,
    ingress_writer_login oid,
    inbound_enabled boolean NOT NULL DEFAULT false,
    outbound_enabled boolean NOT NULL DEFAULT false,
    expires_at timestamptz NOT NULL CHECK (isfinite(expires_at))
);
REVOKE ALL ON TABLE hookstride_data.mtls_runtime_authority FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.check_mtls_publication_authority(
    target_project uuid,target_workspace uuid, inbound boolean, require_active boolean
) RETURNS boolean LANGUAGE sql SECURITY DEFINER STABLE SET search_path TO pg_catalog AS $function$
    SELECT EXISTS(SELECT 1 FROM hookstride_data.mtls_runtime_authority a
      WHERE a.project_id=target_project AND a.workspace_id=target_workspace
        AND a.publisher_login=to_regrole(CASE WHEN current_setting('role')='none' THEN session_user ELSE current_setting('role') END)::oid
        AND (NOT require_active OR (a.expires_at>statement_timestamp()
             AND CASE WHEN inbound THEN a.inbound_enabled ELSE a.outbound_enabled END)))
$function$;
REVOKE ALL ON FUNCTION hookstride_data.check_mtls_publication_authority(uuid,uuid,boolean,boolean) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.check_mtls_listener_authority(
    target_project uuid,target_workspace uuid, lock_authority boolean
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
BEGIN
    IF lock_authority THEN
        PERFORM 1 FROM hookstride_data.mtls_runtime_authority a
        WHERE a.project_id=target_project AND a.workspace_id=target_workspace
          AND a.ingress_writer_login=to_regrole(session_user)::oid AND a.inbound_enabled
          AND a.expires_at>statement_timestamp() FOR SHARE;
        RETURN FOUND;
    END IF;
    RETURN EXISTS(SELECT 1 FROM hookstride_data.mtls_runtime_authority a
        WHERE a.project_id=target_project AND a.workspace_id=target_workspace
          AND a.listener_login=to_regrole(session_user)::oid AND a.inbound_enabled
          AND a.expires_at>statement_timestamp());
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.check_mtls_listener_authority(uuid,uuid,boolean) FROM PUBLIC;

-- Dedicated certificate lookup exposes only a single exact authorized binding.
-- Reader receives EXECUTE only; writer repeats it with row locks inside the
-- actual event admission transaction. Neither caller needs direct key-table
-- access for the TLS proof.
CREATE OR REPLACE FUNCTION hookstride_data.lookup_inbound_mtls_binding(
    external_key bytea,fingerprint bytea, lock_binding boolean,
    expected_internal bytea DEFAULT NULL, expected_workspace uuid DEFAULT NULL,
    expected_project uuid DEFAULT NULL, expected_environment text DEFAULT NULL,
    expected_generation uuid DEFAULT NULL
) RETURNS TABLE(internal_digest bytea,workspace_id text,project_id text,environment text,generation text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
BEGIN
    IF external_key IS NULL OR octet_length(external_key)<>32
        OR fingerprint IS NULL OR octet_length(fingerprint)<>32 OR lock_binding IS NULL THEN RETURN; END IF;
    IF lock_binding THEN
        IF expected_internal IS NULL OR octet_length(expected_internal)<>32
           OR expected_workspace IS NULL OR expected_project IS NULL
           OR expected_environment IS DISTINCT FROM 'production' OR expected_generation IS NULL THEN RETURN; END IF;
        RETURN QUERY SELECT b.internal_digest,b.workspace_id::text,b.project_id::text,b.environment,b.generation::text
        FROM hookstride_data.inbound_mtls_keys b
        JOIN hookstride_data.projects p ON p.id=b.project_id AND p.environment=b.environment
        JOIN hookstride_data.workspace_intake_projects w ON w.project_id=b.project_id AND w.workspace_id=b.workspace_id
        JOIN hookstride_data.api_keys k ON k.digest=b.internal_digest AND k.project_id=b.project_id
        WHERE b.external_digest=external_key AND b.certificate_fingerprint=fingerprint
          AND b.internal_digest=expected_internal AND b.workspace_id=expected_workspace
          AND b.project_id=expected_project AND b.environment=expected_environment
          AND b.generation=expected_generation AND b.revoked_at IS NULL
          AND b.expires_at>statement_timestamp() AND b.environment='production'
          AND p.active AND p.config_expires_at>statement_timestamp()
          AND k.revoked_at IS NULL AND k.expires_at>statement_timestamp()
          AND b.expires_at<=k.expires_at AND b.expires_at<=statement_timestamp()+interval '2 minutes'
          AND k.scopes=ARRAY['events:write']::text[]
          AND hookstride_data.check_mtls_listener_authority(b.project_id,b.workspace_id,true)
        FOR SHARE OF b,p,w,k;
        RETURN;
    END IF;
    RETURN QUERY SELECT b.internal_digest,b.workspace_id::text,b.project_id::text,b.environment,b.generation::text
    FROM hookstride_data.inbound_mtls_keys b
    JOIN hookstride_data.projects p ON p.id=b.project_id AND p.environment=b.environment
    JOIN hookstride_data.workspace_intake_projects w ON w.project_id=b.project_id AND w.workspace_id=b.workspace_id
    JOIN hookstride_data.api_keys k ON k.digest=b.internal_digest AND k.project_id=b.project_id
    WHERE b.external_digest=external_key AND b.certificate_fingerprint=fingerprint
      AND b.revoked_at IS NULL AND b.expires_at>statement_timestamp() AND b.environment='production'
      AND p.active AND p.config_expires_at>statement_timestamp()
      AND k.revoked_at IS NULL AND k.expires_at>statement_timestamp()
      AND b.expires_at<=k.expires_at AND b.expires_at<=statement_timestamp()+interval '2 minutes'
      AND k.scopes=ARRAY['events:write']::text[]
      AND hookstride_data.check_mtls_listener_authority(b.project_id,b.workspace_id,false);
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.lookup_inbound_mtls_binding(bytea,bytea,boolean,bytea,uuid,uuid,text,uuid) FROM PUBLIC;

CREATE INDEX IF NOT EXISTS inbound_mtls_keys_project_workspace_idx
    ON hookstride_data.inbound_mtls_keys(project_id,workspace_id);

CREATE OR REPLACE FUNCTION hookstride_data.publish_inbound_mtls_binding(
    target_project uuid, target_workspace uuid, external_key bytea,
    internal_key bytea, fingerprint bytea, binding_generation uuid,
    expiry timestamptz
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
DECLARE
    prior record;
    config_expiry timestamptz;
BEGIN
    IF target_project IS NULL OR target_workspace IS NULL
        OR external_key IS NULL OR octet_length(external_key)<>32
        OR internal_key IS NULL OR octet_length(internal_key)<>32 OR internal_key=external_key
        OR fingerprint IS NULL OR octet_length(fingerprint)<>32
        OR binding_generation IS NULL OR expiry IS NULL OR NOT isfinite(expiry)
        OR expiry<=statement_timestamp() OR expiry>statement_timestamp()+interval '2 minutes' THEN
        RETURN false;
    END IF;
    SELECT p.config_expires_at INTO config_expiry
    FROM hookstride_data.projects p
    JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
    WHERE p.id=target_project AND w.workspace_id=target_workspace
      AND p.environment='production' AND p.active
      AND p.config_expires_at>statement_timestamp()
    FOR SHARE OF p,w;
    IF NOT FOUND OR expiry>config_expiry OR NOT hookstride_data.check_mtls_publication_authority(target_project,target_workspace,true,true) THEN RETURN false; END IF;

    -- Serialize new/refresh/revoke for the scoped project. All normal
    -- configuration publishers must already use their project-scope lock.
    PERFORM pg_advisory_xact_lock(hashtextextended('hookstride:mtls-publish:'||target_project::text,0));
    SELECT * INTO prior FROM hookstride_data.inbound_mtls_keys
    WHERE external_digest=external_key FOR UPDATE;
    IF FOUND THEN
        IF prior.revoked_at IS NOT NULL OR prior.internal_digest<>internal_key OR prior.project_id<>target_project
            OR prior.workspace_id<>target_workspace OR prior.environment<>'production'
            OR prior.certificate_fingerprint<>fingerprint OR prior.generation<>binding_generation THEN
            RETURN false;
        END IF;
        UPDATE hookstride_data.api_keys SET expires_at=expiry,revoked_at=NULL
        WHERE digest=internal_key AND project_id=target_project AND scopes=ARRAY['events:write']::text[];
        IF NOT FOUND THEN RETURN false; END IF;
        UPDATE hookstride_data.inbound_mtls_keys SET expires_at=expiry,revoked_at=NULL
        WHERE external_digest=external_key AND project_id=target_project;
        RETURN FOUND;
    END IF;

    -- Never adopt an existing ordinary/synthetic API key digest. Preserve
    -- the distinct audience even if the publisher mistakenly reuses a digest.
    IF EXISTS(SELECT 1 FROM hookstride_data.inbound_mtls_keys
              WHERE internal_digest=internal_key OR generation=binding_generation
                 OR external_digest=internal_key OR internal_digest=external_key)
       OR EXISTS(SELECT 1 FROM hookstride_data.api_keys
                 WHERE digest IN(internal_key,external_key)) THEN RETURN false; END IF;
    BEGIN
        INSERT INTO hookstride_data.api_keys(digest,project_id,expires_at,scopes)
        VALUES(internal_key,target_project,expiry,ARRAY['events:write']::text[]);
        INSERT INTO hookstride_data.inbound_mtls_keys(
            external_digest,internal_digest,certificate_fingerprint,
            workspace_id,project_id,environment,generation,expires_at
        ) VALUES(external_key,internal_key,fingerprint,target_workspace,target_project,
                 'production',binding_generation,expiry);
    EXCEPTION WHEN unique_violation OR foreign_key_violation OR check_violation THEN
        RETURN false;
    END;
    RETURN true;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.publish_inbound_mtls_binding(
    uuid,uuid,bytea,bytea,bytea,uuid,timestamptz
) FROM PUBLIC;


CREATE OR REPLACE FUNCTION hookstride_data.revoke_missing_inbound_mtls_bindings(
    target_project uuid, target_workspace uuid, active_external bytea[]
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
BEGIN
    IF target_project IS NULL OR target_workspace IS NULL OR active_external IS NULL
        OR cardinality(active_external)>10
        OR EXISTS(SELECT 1 FROM unnest(active_external) AS x(d)
                  WHERE d IS NULL OR octet_length(d)<>32)
        OR cardinality(active_external)<>(SELECT count(DISTINCT d) FROM unnest(active_external) AS x(d)) THEN
        RETURN false;
    END IF;
    PERFORM 1 FROM hookstride_data.projects p
    JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
    WHERE p.id=target_project AND w.workspace_id=target_workspace AND p.environment='production'
    FOR SHARE OF p,w;
    IF NOT FOUND OR NOT hookstride_data.check_mtls_publication_authority(target_project,target_workspace,true,false) THEN RETURN false; END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('hookstride:mtls-publish:'||target_project::text,0));
    -- Revoke synthetic key and certificate binding atomically, never any
    -- ordinary key or another workspace's grant. Inactive projects can revoke.
    WITH changed AS (
        UPDATE hookstride_data.inbound_mtls_keys
        SET revoked_at=statement_timestamp()
        WHERE project_id=target_project AND workspace_id=target_workspace
          AND environment='production' AND revoked_at IS NULL
          AND NOT (external_digest=ANY(active_external))
        RETURNING internal_digest
    )
    UPDATE hookstride_data.api_keys k SET revoked_at=statement_timestamp()
    FROM changed c WHERE k.digest=c.internal_digest AND k.project_id=target_project;
    RETURN true;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.revoke_missing_inbound_mtls_bindings(
    uuid,uuid,bytea[]
) FROM PUBLIC;

-- Short-lived evidence that the exact dedicated service has bound its TLS
-- listener. This is telemetry only: ingestion still independently verifies
-- the certificate, bearer and current project/workspace authority.
CREATE TABLE IF NOT EXISTS hookstride_data.mtls_listener_presence (
    listener_login oid NOT NULL,
    writer_login oid NOT NULL,
    hostname text NOT NULL,
    expires_at timestamptz NOT NULL CHECK (isfinite(expires_at)),
    PRIMARY KEY(listener_login,writer_login)
);
REVOKE ALL ON TABLE hookstride_data.mtls_listener_presence FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.record_mtls_listener_presence(
    writer_name text, listener_host text, certificate_expiry timestamptz
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
DECLARE
    listener oid := to_regrole(session_user)::oid;
    writer oid;
BEGIN
    IF writer_name IS NULL OR length(writer_name)>63 OR listener_host IS NULL
        OR length(listener_host)>253
        OR listener_host !~ '^mtls(-dev)?\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$'
        OR certificate_expiry IS NULL OR NOT isfinite(certificate_expiry)
        OR certificate_expiry<=statement_timestamp() THEN RETURN false; END IF;
    SELECT oid INTO writer FROM pg_roles WHERE rolname=writer_name;
    IF writer IS NULL OR writer=listener OR NOT EXISTS (
        SELECT 1 FROM hookstride_data.mtls_runtime_authority a
        JOIN hookstride_data.projects p ON p.id=a.project_id
        JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
        WHERE a.listener_login=listener AND a.ingress_writer_login=writer
            AND a.workspace_id=w.workspace_id AND a.inbound_enabled
            AND a.expires_at>statement_timestamp() AND p.active
            AND p.environment='production' AND p.config_expires_at>statement_timestamp()
    ) THEN RETURN false; END IF;
    INSERT INTO hookstride_data.mtls_listener_presence(listener_login,writer_login,hostname,expires_at)
    VALUES(listener,writer,listener_host,LEAST(certificate_expiry,statement_timestamp()+interval '90 seconds'))
    ON CONFLICT(listener_login,writer_login) DO UPDATE
    SET hostname=EXCLUDED.hostname,expires_at=EXCLUDED.expires_at;
    RETURN true;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.record_mtls_listener_presence(text,text,timestamptz) FROM PUBLIC;

-- Execute-only, read-only pin for the dedicated listener and intake writer.
-- It exposes no database identifier, tenant material, or broader relation access.
CREATE OR REPLACE FUNCTION hookstride_data.mtls_service_target_ready(expected_target uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path TO pg_catalog AS $function$
    SELECT expected_target IS NOT NULL AND current_database()='hookstride'
        AND EXISTS (SELECT FROM hookstride_data.workspace_escrow_authority
            WHERE singleton AND id=expected_target)
        AND EXISTS (SELECT FROM pg_roles r WHERE r.rolname=session_user AND r.rolcanlogin
            AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls)
            AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member=r.oid))
        AND current_setting('role',true)='none'
        AND has_function_privilege(session_user,
            'hookstride_data.lookup_inbound_mtls_binding(bytea,bytea,boolean,bytea,uuid,uuid,text,uuid)',
            'EXECUTE')
$function$;
REVOKE ALL ON FUNCTION hookstride_data.mtls_service_target_ready(uuid) FROM PUBLIC;
