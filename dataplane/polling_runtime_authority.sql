-- Dormant execute-only polling runtime authority. No grants or public routes.
-- Owners install using the verified schema owner; a distinct login receives
-- EXECUTE only on the two wrappers after the commissioning proof.
CREATE OR REPLACE FUNCTION hookstride_data.assert_polling_runtime_login()
RETURNS void LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
DECLARE login_oid oid;
BEGIN
    SELECT oid INTO login_oid FROM pg_roles
    WHERE rolname=session_user AND rolcanlogin AND NOT rolsuper AND NOT rolcreaterole
        AND NOT rolcreatedb AND NOT rolreplication AND NOT rolbypassrls;
    IF login_oid IS NULL OR pg_has_role(session_user,current_user,'MEMBER')
        OR EXISTS (SELECT 1 FROM pg_auth_members WHERE member=login_oid)
        OR EXISTS (
            SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='hookstride_data' AND c.relkind IN ('r','p','v','m','f')
                AND (has_table_privilege(login_oid,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                    OR has_any_column_privilege(login_oid,c.oid,'SELECT,INSERT,UPDATE,REFERENCES'))
        )
        OR has_schema_privilege(login_oid,'hookstride_data','CREATE')
    THEN
        RAISE insufficient_privilege USING MESSAGE='Polling runtime authority unavailable';
    END IF;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.assert_polling_runtime_login() FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.assert_commissioned_polling_runtime(
    key_digest bytea,target_project uuid,target_destination uuid,target_consumer uuid,operation text
) RETURNS void LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
BEGIN
    PERFORM hookstride_data.assert_polling_runtime_login();
    -- Authenticate the opaque scoped credential before examining commissioning
    -- or acquiring any additional locks on another tenant.
    PERFORM hookstride_data.authorize_polling_consumer(
        key_digest,target_project,target_destination,target_consumer,operation);
    -- A mixed staging schema need not have the production helper. Keep its
    -- reference in a separate PL/pgSQL statement, not an SQL AND expression.
    IF current_database()='hookstride' THEN
        IF session_user<>'hookstride_go_polling_runtime'
            OR to_regprocedure('hookstride_data.polling_transport_schema_ready()') IS NULL THEN
            RAISE EXCEPTION USING ERRCODE='HSP03',MESSAGE='invalid polling credential';
        END IF;
        IF NOT hookstride_data.polling_transport_schema_ready() THEN
            RAISE EXCEPTION USING ERRCODE='HSP03',MESSAGE='invalid polling credential';
        END IF;
    END IF;
    -- The owner-only legacy test primitive allows nullable configuration expiry.
    -- The public runtime requires a current, explicitly commissioned projection.
    PERFORM 1 FROM hookstride_data.projects p JOIN hookstride_data.destinations d ON d.project_id=p.id
    WHERE p.id=target_project AND p.active AND p.environment='production'
        AND p.polling_admission_epoch IS NOT NULL AND p.config_expires_at>clock_timestamp()
        AND d.id=target_destination AND d.active AND d.transport='polling'
    FOR SHARE OF p,d;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSP03',MESSAGE='invalid polling credential';
    END IF;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.assert_commissioned_polling_runtime(bytea,uuid,uuid,uuid,text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.poll_runtime_batch(
    key_digest bytea,target_project uuid,target_destination uuid,target_consumer uuid,batch_limit integer,max_bytes integer
) RETURNS TABLE(item_position bigint,item_event_id uuid,item_event_type text,item_payload jsonb,item_created_at timestamptz)
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
BEGIN
    PERFORM hookstride_data.assert_commissioned_polling_runtime(
        key_digest,target_project,target_destination,target_consumer,'read');
    RETURN QUERY SELECT b.item_position,b.item_event_id,e.event_type,b.item_payload,e.created_at
    FROM hookstride_data.read_polling_batch_bounded(target_project,target_destination,target_consumer,batch_limit,max_bytes) b
    JOIN hookstride_data.events e ON e.id=b.item_event_id AND e.project_id=target_project AND e.destination_id=target_destination
    ORDER BY b.item_position;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.poll_runtime_batch(bytea,uuid,uuid,uuid,integer,integer) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.poll_runtime_ack(
    key_digest bytea,target_project uuid,target_destination uuid,target_consumer uuid,requested_position bigint
) RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
BEGIN
    PERFORM hookstride_data.assert_commissioned_polling_runtime(
        key_digest,target_project,target_destination,target_consumer,'ack');
    RETURN hookstride_data.acknowledge_polling_position(target_project,target_destination,target_consumer,requested_position);
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.poll_runtime_ack(bytea,uuid,uuid,uuid,bigint) FROM PUBLIC;
