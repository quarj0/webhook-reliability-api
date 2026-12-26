-- Dormant indexed bindings for commissioned, managed reference-only intake.
-- Registration credentials are never present in the data-plane database.
CREATE UNIQUE INDEX IF NOT EXISTS inbound_source_configs_project_source_unique
    ON hookstride_data.inbound_source_configs(project_id, id);
CREATE TABLE IF NOT EXISTS hookstride_data.inbound_reference_bindings (
    project_id uuid NOT NULL REFERENCES hookstride_data.projects(id) ON DELETE CASCADE,
    source_id uuid NOT NULL,
    reference text COLLATE "C" NOT NULL CHECK (char_length(reference) BETWEEN 1 AND 255),
    destination_id uuid NOT NULL,
    activation_id uuid NOT NULL,
    binding_id uuid NOT NULL UNIQUE,
    PRIMARY KEY (project_id, source_id, reference),
    FOREIGN KEY (project_id, source_id)
        REFERENCES hookstride_data.inbound_source_configs(project_id, id) ON DELETE CASCADE,
    FOREIGN KEY (project_id, destination_id)
        REFERENCES hookstride_data.destinations(project_id, id) ON DELETE CASCADE
);
REVOKE ALL ON hookstride_data.inbound_reference_bindings FROM PUBLIC;

-- The regular source-config publisher attests this narrow mode separately
-- from the encrypted provider configuration; it is false until commissioned.
ALTER TABLE hookstride_data.inbound_source_configs
    ADD COLUMN IF NOT EXISTS trusted_reference_mode boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS trusted_reference_published_epoch uuid;

-- Only the immutable binding ID and tenant/source scope survive a deletion.
-- No raw reference value is retained for a retired binding.
CREATE TABLE IF NOT EXISTS hookstride_data.inbound_reference_tombstones (
    binding_id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES hookstride_data.projects(id) ON DELETE CASCADE,
    source_id uuid NOT NULL
);
REVOKE ALL ON hookstride_data.inbound_reference_tombstones FROM PUBLIC;

-- Execute-only audience. Schema owner/config-sync, intake writer, inherited
-- application roles, and PUBLIC are not accepted as web registration callers.
CREATE OR REPLACE FUNCTION hookstride_data.assert_trusted_reference_publisher(target_database uuid)
RETURNS void LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
DECLARE
    login_oid oid;
BEGIN
    SELECT oid INTO login_oid FROM pg_roles WHERE rolname=session_user AND rolcanlogin
        AND NOT (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls);
    IF login_oid IS NULL OR pg_has_role(session_user,current_user,'MEMBER')
        OR EXISTS (SELECT FROM pg_auth_members WHERE member=login_oid)
        OR has_schema_privilege(login_oid,'hookstride_data','CREATE')
        OR EXISTS (
            SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='hookstride_data' AND c.relkind IN ('r','p','v','m','f')
                AND (has_table_privilege(login_oid,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                    OR has_any_column_privilege(login_oid,c.oid,'SELECT,INSERT,UPDATE,REFERENCES'))
        )
        OR NOT EXISTS (SELECT FROM hookstride_data.workspace_escrow_authority
            WHERE singleton AND id=target_database) THEN
        RAISE insufficient_privilege USING MESSAGE='Reference publication authority unavailable';
    END IF;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.assert_trusted_reference_publisher(uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.publish_trusted_reference_binding(
    target_database uuid, target_workspace uuid, target_project uuid,
    target_source uuid, target_destination uuid, target_binding uuid, target_reference text
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
DECLARE
    activation uuid;
    published uuid;
BEGIN
    PERFORM hookstride_data.assert_trusted_reference_publisher(target_database);
    IF target_workspace IS NULL OR target_project IS NULL OR target_source IS NULL
        OR target_destination IS NULL OR target_binding IS NULL OR target_reference IS NULL
        OR char_length(target_reference) NOT BETWEEN 1 AND 255 THEN
        RAISE invalid_parameter_value USING MESSAGE='Reference publication scope invalid';
    END IF;
    SELECT a.activation_id INTO activation
    FROM hookstride_data.projects p
    JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
    JOIN hookstride_data.inbound_source_configs c ON c.project_id=p.id
    JOIN hookstride_data.managed_inbound_authority a ON a.project_id=p.id
    JOIN hookstride_data.destinations d ON d.project_id=p.id
    WHERE p.id=target_project AND p.environment='production' AND p.active
        AND p.config_expires_at>clock_timestamp() AND w.workspace_id=target_workspace
        AND c.id=target_source AND c.trusted_reference_mode AND c.expires_at>clock_timestamp()
        AND c.trusted_reference_published_epoch=a.activation_id
        AND a.expires_at>clock_timestamp() AND a.prepared_allocation_id IS NULL
        AND d.id=target_destination AND d.active AND d.transport='http'
    FOR SHARE OF p,c,a,d;
    IF activation IS NULL THEN
        RETURN false;
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(
        target_project::text || ':' || target_source::text || ':' || target_reference, 53
    ));
    IF EXISTS (SELECT FROM hookstride_data.inbound_reference_tombstones WHERE binding_id=target_binding) THEN
        RETURN false;
    END IF;
    INSERT INTO hookstride_data.inbound_reference_bindings AS existing
        (project_id,source_id,reference,destination_id,activation_id,binding_id)
    VALUES(target_project,target_source,target_reference,target_destination,activation,target_binding)
    ON CONFLICT(project_id,source_id,reference) DO UPDATE
        SET activation_id=EXCLUDED.activation_id
        WHERE existing.destination_id=EXCLUDED.destination_id AND existing.binding_id=EXCLUDED.binding_id
    RETURNING binding_id INTO published;
    RETURN published IS NOT NULL;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.publish_trusted_reference_binding(
    uuid,uuid,uuid,uuid,uuid,uuid,text
) FROM PUBLIC;


CREATE OR REPLACE FUNCTION hookstride_data.retire_trusted_reference_binding(
    target_database uuid, target_workspace uuid, target_project uuid,
    target_source uuid, target_destination uuid, target_binding uuid, target_reference text
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
DECLARE
    matching_scope boolean;
BEGIN
    PERFORM hookstride_data.assert_trusted_reference_publisher(target_database);
    IF target_workspace IS NULL OR target_project IS NULL OR target_source IS NULL
        OR target_destination IS NULL OR target_binding IS NULL OR target_reference IS NULL
        OR char_length(target_reference) NOT BETWEEN 1 AND 255 THEN
        RAISE invalid_parameter_value USING MESSAGE='Reference retirement scope invalid';
    END IF;
    -- Paused/expired sources must still be able to remove an existing route.
    -- No operation may use the old publication path to change scope or destination.
    SELECT true INTO matching_scope
    FROM hookstride_data.projects p
    JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
    JOIN hookstride_data.inbound_source_configs c ON c.project_id=p.id
    JOIN hookstride_data.destinations d ON d.project_id=p.id
    WHERE p.id=target_project AND p.environment='production' AND w.workspace_id=target_workspace
        AND c.id=target_source AND d.id=target_destination AND d.transport='http'
    FOR SHARE OF p,c,d;
    IF matching_scope IS DISTINCT FROM true THEN
        RETURN false;
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(
        target_project::text || ':' || target_source::text || ':' || target_reference, 53
    ));
    IF EXISTS (
        SELECT FROM hookstride_data.inbound_reference_bindings
        WHERE binding_id=target_binding AND
            (project_id,source_id,reference,destination_id) <>
            (target_project,target_source,target_reference,target_destination)
    ) THEN
        RETURN false;
    END IF;
    INSERT INTO hookstride_data.inbound_reference_tombstones AS retired(binding_id,project_id,source_id)
    VALUES(target_binding,target_project,target_source)
    ON CONFLICT(binding_id) DO NOTHING;
    IF NOT EXISTS (
        SELECT FROM hookstride_data.inbound_reference_tombstones
        WHERE binding_id=target_binding AND project_id=target_project AND source_id=target_source
    ) THEN
        RETURN false;
    END IF;
    DELETE FROM hookstride_data.inbound_reference_bindings
    WHERE binding_id=target_binding AND project_id=target_project AND source_id=target_source
      AND reference=target_reference AND destination_id=target_destination;
    RETURN true;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.retire_trusted_reference_binding(
    uuid,uuid,uuid,uuid,uuid,uuid,text
) FROM PUBLIC;


-- Read-only readiness for the same execute-only audience. No binding or project
-- is read or changed. Keep this explicitly granted alongside the two writes.
CREATE OR REPLACE FUNCTION hookstride_data.trusted_reference_publisher_ready(target_database uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
BEGIN
    PERFORM hookstride_data.assert_trusted_reference_publisher(target_database);
    RETURN COALESCE(has_function_privilege(session_user, to_regprocedure(
        'hookstride_data.publish_trusted_reference_binding(uuid,uuid,uuid,uuid,uuid,uuid,text)'
    )::oid, 'EXECUTE'),false)
    AND COALESCE(has_function_privilege(session_user, to_regprocedure(
        'hookstride_data.retire_trusted_reference_binding(uuid,uuid,uuid,uuid,uuid,uuid,text)'
    )::oid, 'EXECUTE'),false);
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.trusted_reference_publisher_ready(uuid) FROM PUBLIC;
