-- Trusted commissioned fleet polling publisher. Only the current scoped fleet
-- publisher can project transport and the canonical Django allocation plan.
-- Does not remove the HTTP-only fence or install any runtime/publisher grant.
CREATE TABLE IF NOT EXISTS hookstride_data.polling_project_projection_receipts(
    project_id uuid PRIMARY KEY REFERENCES hookstride_data.projects(id) ON DELETE CASCADE,
    workspace_id uuid NOT NULL,
    target_id uuid NOT NULL,
    handoff_epoch uuid NOT NULL,
    allocation_id uuid NOT NULL,
    grant_epoch bigint NOT NULL,
    config_generation bigint NOT NULL,
    group_limit integer NOT NULL CHECK(group_limit IN (1,3,10))
);
REVOKE ALL ON TABLE hookstride_data.polling_project_projection_receipts FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.publish_polling_projection(
    expected_target uuid,target_project uuid,target_workspace uuid,target_handoff uuid,
    target_allocation uuid,target_grant_epoch bigint,target_generation bigint,
    approved_group_limit integer,requested_destinations jsonb
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
DECLARE
    runtime_oid oid;
    item record;
    desired uuid[] := '{}';
    affected integer;
    first_stream boolean;
    same_lease_snapshot boolean;
BEGIN
    IF expected_target IS NULL OR target_project IS NULL OR target_workspace IS NULL
        OR target_handoff IS NULL OR target_allocation IS NULL
        OR target_grant_epoch IS NULL OR target_generation IS NULL
        OR approved_group_limit IS NULL OR approved_group_limit NOT IN (0,1,3,10)
        OR requested_destinations IS NULL OR jsonb_typeof(requested_destinations)<>'array'
        OR jsonb_array_length(requested_destinations)>256
    THEN
        RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid polling projection';
    END IF;
    IF NOT EXISTS(SELECT FROM hookstride_data.workspace_escrow_authority WHERE singleton AND id=expected_target)
        OR NOT EXISTS(SELECT FROM pg_roles WHERE rolname=session_user AND rolcanlogin
            AND NOT (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls))
        OR session_user=current_user
    THEN
        RAISE insufficient_privilege USING MESSAGE='polling publication authority unavailable';
    END IF;
    IF current_database()='hookstride'
        AND NOT hookstride_data.polling_publisher_ready(expected_target) THEN
        RAISE insufficient_privilege USING MESSAGE='polling publication authority unavailable';
    END IF;
    -- Project/tenant/handoff/grant/generation, exact publisher identity. The
    -- prior authorized fleet transaction owns this lock in normal operation.
    PERFORM 1 FROM hookstride_data.projects p
    JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
    JOIN hookstride_data.workspace_intake_grants g ON
        (g.workspace_id,g.allocation_id,g.allocation_epoch)=
        (w.workspace_id,p.delivery_authority_allocation_id,p.delivery_authority_grant_epoch)
    JOIN hookstride_data.workspace_intake_grant_projects gp
        ON (gp.allocation_id,gp.project_id)=(g.allocation_id,p.id)
    WHERE p.id=target_project AND p.active AND p.environment='production'
      AND p.delivery_publisher_login=session_user::regrole::oid
      AND p.delivery_authority_epoch>0 AND p.delivery_authority_handoff_epoch=target_handoff
      AND p.config_generation=target_generation AND p.config_expires_at>clock_timestamp()
      AND w.workspace_id=target_workspace AND g.allocation_id=target_allocation
      AND g.allocation_epoch=target_grant_epoch AND g.sealed_at IS NULL
      AND g.expires_at>clock_timestamp()
    FOR UPDATE OF p;
    IF NOT FOUND THEN
        RAISE insufficient_privilege USING MESSAGE='polling project publication authority unavailable';
    END IF;

    -- Validate the entire projection before any mutations, including while the
    -- runtime is temporarily unready. UUID/name entries never include URL,
    -- credential, plan, or cross-tenant fields.
    IF EXISTS (
        SELECT FROM jsonb_array_elements(requested_destinations) AS entry(value)
        WHERE jsonb_typeof(entry.value)<>'object'
           OR NOT (entry.value ? 'id' AND entry.value ? 'name')
           OR (entry.value - ARRAY['id','name']) <> '{}'::jsonb
           OR jsonb_typeof(entry.value->'id')<>'string'
           OR jsonb_typeof(entry.value->'name')<>'string'
           OR (entry.value->>'id') !~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
           OR length(entry.value->>'name') NOT BETWEEN 1 AND 120
           OR btrim(entry.value->>'name')='' OR (entry.value->>'name') ~ '[[:cntrl:]]'
    ) THEN
        RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid polling destination projection';
    END IF;
    SELECT COALESCE(array_agg((entry.value->>'id')::uuid ORDER BY (entry.value->>'id')::uuid),'{}'::uuid[])
      INTO desired FROM jsonb_array_elements(requested_destinations) entry(value);
    IF cardinality(desired) <> (SELECT count(DISTINCT id) FROM unnest(desired) AS ids(id))
        OR '00000000-0000-0000-0000-000000000000'::uuid=ANY(desired)
    THEN
        RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid polling destination identity';
    END IF;

    -- Removal is safe even if the runtime has stopped. A project without
    -- active streams never acquires polling admission authority.
    IF cardinality(desired)=0 THEN
        UPDATE hookstride_data.destinations SET active=false
        WHERE project_id=target_project AND transport='polling' AND active;
        UPDATE hookstride_data.projects SET polling_admission_epoch=NULL,polling_lease_epoch=NULL WHERE id=target_project;
    END IF;

    -- Only the actual dedicated staging runtime reports a fresh receipt. This
    -- gates new admissions, not existing HTTP delivery or stored stream data.
    runtime_oid:=to_regrole('hookstride_go_polling_runtime')::oid;
    IF approved_group_limit=0 OR runtime_oid IS NULL OR NOT EXISTS (
        SELECT FROM hookstride_data.polling_runtime_receipts
        WHERE target_id=expected_target AND login_oid=runtime_oid AND expires_at>clock_timestamp()
          AND protocol='lease_v1'
    ) THEN
        UPDATE hookstride_data.projects SET polling_admission_epoch=NULL,polling_lease_epoch=NULL WHERE id=target_project;
        DELETE FROM hookstride_data.polling_project_projection_receipts WHERE project_id=target_project;
        RETURN false;
    END IF;
    SELECT EXISTS(
        SELECT FROM hookstride_data.polling_project_projection_receipts r
        WHERE r.project_id=target_project AND r.workspace_id=target_workspace
          AND r.target_id=expected_target AND r.handoff_epoch=target_handoff
          AND r.allocation_id=target_allocation AND r.grant_epoch=target_grant_epoch
          AND r.group_limit=approved_group_limit
          AND (SELECT COALESCE(jsonb_agg(jsonb_build_object('id',d.id::text,'name',d.name)
               ORDER BY d.id),'[]'::jsonb) FROM hookstride_data.destinations d
               WHERE d.project_id=target_project AND d.transport='polling' AND d.active)
              = (SELECT COALESCE(jsonb_agg(entry.value ORDER BY (entry.value->>'id')::uuid),'[]'::jsonb)
                 FROM jsonb_array_elements(requested_destinations) entry(value))
    ) INTO same_lease_snapshot;
    INSERT INTO hookstride_data.polling_project_projection_receipts(
      project_id,workspace_id,target_id,handoff_epoch,allocation_id,grant_epoch,config_generation,group_limit
    ) VALUES(target_project,target_workspace,expected_target,target_handoff,target_allocation,
             target_grant_epoch,target_generation,approved_group_limit)
    ON CONFLICT(project_id) DO UPDATE SET
       workspace_id=EXCLUDED.workspace_id,target_id=EXCLUDED.target_id,
       handoff_epoch=EXCLUDED.handoff_epoch,allocation_id=EXCLUDED.allocation_id,
       grant_epoch=EXCLUDED.grant_epoch,config_generation=EXCLUDED.config_generation,
       group_limit=EXCLUDED.group_limit;

    IF cardinality(desired)=0 THEN
        RETURN true;
    END IF;

    FOR item IN SELECT (entry.value->>'id')::uuid AS id,entry.value->>'name' AS name
        FROM jsonb_array_elements(requested_destinations) entry(value)
        ORDER BY (entry.value->>'id')::uuid
    LOOP
        INSERT INTO hookstride_data.destinations(project_id,id,name,active,transport)
        VALUES(target_project,item.id,item.name,true,'polling')
        ON CONFLICT(project_id,id) DO UPDATE SET name=EXCLUDED.name,active=true
        WHERE destinations.transport='polling';
        GET DIAGNOSTICS affected=ROW_COUNT;
        IF affected<>1 THEN
            RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='polling destination transport mismatch';
        END IF;
        SELECT NOT EXISTS(
            SELECT FROM hookstride_data.polling_streams
            WHERE project_id=target_project AND destination_id=item.id
        ) INTO first_stream;
        PERFORM hookstride_data.sync_polling_stream(target_project,item.id,approved_group_limit);
        IF first_stream THEN
            PERFORM hookstride_data.create_polling_consumer(target_project,item.id,'default');
        END IF;
    END LOOP;
    -- Pausing/omitting a pull destination never deletes items, receipts,
    -- consumer offsets or credentials. HTTP transport is untouched.
    UPDATE hookstride_data.destinations SET active=false
    WHERE project_id=target_project AND transport='polling' AND active AND NOT(id=ANY(desired));
    UPDATE hookstride_data.projects SET polling_admission_epoch=target_handoff,
        polling_lease_epoch=CASE WHEN same_lease_snapshot AND polling_lease_epoch IS NOT NULL
                                THEN polling_lease_epoch ELSE gen_random_uuid() END
    WHERE id=target_project;
    RETURN true;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.publish_polling_projection(uuid,uuid,uuid,uuid,uuid,bigint,bigint,integer,jsonb) FROM PUBLIC;

-- Read-only preflight for the separately connected, already commissioned
-- staging publisher. The owner connection must never impersonate this role.
CREATE OR REPLACE FUNCTION hookstride_data.polling_publisher_ready(expected_target uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
BEGIN
    IF current_database()='hookstride' THEN
        IF to_regprocedure('hookstride_data.polling_transport_schema_ready()') IS NULL THEN
            RETURN false;
        END IF;
        IF NOT hookstride_data.polling_transport_schema_ready() THEN
            RETURN false;
        END IF;
    END IF;
    RETURN expected_target IS NOT NULL AND current_database() IN ('hookstride_go_staging','hookstride')
        AND session_user='hookstride_go_fleet_publisher'
        AND session_user<>current_user
        AND EXISTS(SELECT FROM pg_roles WHERE rolname=session_user AND rolcanlogin
            AND NOT (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls))
        AND NOT EXISTS(SELECT FROM pg_auth_members WHERE member=session_user::regrole::oid)
        AND NOT has_schema_privilege(session_user,'hookstride_data','CREATE')
        AND (current_database()<>'hookstride' OR NOT EXISTS (
            SELECT FROM unnest(ARRAY[
                'polling_items','polling_consumers','polling_credentials','polling_group_leases',
                'polling_runtime_receipts','polling_project_projection_receipts',
                'polling_transport_install_receipt'
            ]) AS relation(name)
            WHERE has_table_privilege(session_user,to_regclass('hookstride_data.'||name),
                      'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
               OR has_any_column_privilege(session_user,to_regclass('hookstride_data.'||name),
                      'SELECT,INSERT,UPDATE,REFERENCES')
        ))
        AND has_function_privilege(session_user,
            'hookstride_data.publish_polling_projection(uuid,uuid,uuid,uuid,uuid,bigint,bigint,integer,jsonb)',
            'EXECUTE')
        AND NOT has_function_privilege(session_user,
            'hookstride_data.publish_polling_projection(uuid,uuid,uuid,uuid,uuid,bigint,bigint,integer,jsonb)',
            'EXECUTE WITH GRANT OPTION')
        AND EXISTS(SELECT FROM hookstride_data.workspace_escrow_authority WHERE singleton AND id=expected_target);
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.polling_publisher_ready(uuid) FROM PUBLIC;

-- Used after authenticated Django membership/role validation. A project with
-- no stream yet still needs the same confirmed allocation and runtime receipt.
CREATE OR REPLACE FUNCTION hookstride_data.polling_project_capability(
    expected_target uuid,target_workspace uuid,target_project uuid,target_handoff uuid
) RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
DECLARE result integer;
BEGIN
    IF current_database()='hookstride' THEN
        IF to_regprocedure('hookstride_data.polling_transport_schema_ready()') IS NULL THEN
            RETURN 0;
        END IF;
        IF NOT hookstride_data.polling_transport_schema_ready() THEN
            RETURN 0;
        END IF;
    END IF;
    IF NOT hookstride_data.polling_control_ready(expected_target)
      OR EXISTS(SELECT FROM pg_constraint WHERE conrelid='hookstride_data.destinations'::regclass
          AND conname='go_destination_http_transport_only')
      OR NOT EXISTS(SELECT FROM pg_constraint WHERE conrelid='hookstride_data.destinations'::regclass
          AND conname='go_destination_transport_valid' AND convalidated)
    THEN
        RETURN 0;
    END IF;
    SELECT r.group_limit INTO result
    FROM hookstride_data.polling_project_projection_receipts r
    JOIN hookstride_data.projects p ON p.id=r.project_id
    JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
    JOIN hookstride_data.workspace_intake_grants g
       ON (g.workspace_id,g.allocation_id,g.allocation_epoch)=
          (w.workspace_id,p.delivery_authority_allocation_id,p.delivery_authority_grant_epoch)
    JOIN hookstride_data.workspace_intake_grant_projects gp
       ON (gp.allocation_id,gp.project_id)=(g.allocation_id,p.id)
    WHERE r.project_id=target_project AND r.workspace_id=target_workspace
      AND w.workspace_id=target_workspace AND r.target_id=expected_target
      AND r.handoff_epoch=target_handoff AND p.delivery_authority_handoff_epoch=target_handoff
      AND p.config_generation=r.config_generation AND p.config_expires_at>clock_timestamp()
      AND p.active AND p.environment='production'
      AND g.allocation_id=r.allocation_id AND g.allocation_epoch=r.grant_epoch
      AND g.sealed_at IS NULL AND g.expires_at>clock_timestamp()
      AND EXISTS(SELECT FROM hookstride_data.polling_runtime_receipts
          WHERE target_id=expected_target AND login_oid=to_regrole('hookstride_go_polling_runtime')::oid
            AND expires_at>clock_timestamp() AND protocol='lease_v1');
    RETURN COALESCE(result,0);
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.polling_project_capability(uuid,uuid,uuid,uuid) FROM PUBLIC;
