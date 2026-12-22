-- Dormant web-control management authority. Installation and role grants
-- are separate; no ordinary data-plane role receives EXECUTE implicitly.
-- Only narrowly scoped metadata and polling lifecycle operations are exposed.
-- The caller's Django control-plane API must first authorize the canonical
-- workspace/project, resource IDs, operation and current resource allowance.

CREATE OR REPLACE FUNCTION hookstride_data.assert_polling_control_authority(
    target_project uuid, target_destination uuid, need_active boolean
) RETURNS void LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
DECLARE
    login_oid oid;
BEGIN
    -- A mixed staging schema need not have the production helper. Keep its
    -- reference in a separate PL/pgSQL statement, not an SQL AND expression.
    IF current_database()='hookstride' THEN
        IF session_user<>'hookstride_go_polling_control'
            OR to_regprocedure('hookstride_data.polling_transport_schema_ready()') IS NULL THEN
            RAISE insufficient_privilege USING MESSAGE='polling control authority unavailable';
        END IF;
        IF NOT hookstride_data.polling_transport_schema_ready() THEN
            RAISE insufficient_privilege USING MESSAGE='polling control authority unavailable';
        END IF;
    END IF;
    SELECT oid INTO login_oid FROM pg_roles
    WHERE rolname=session_user AND rolcanlogin AND NOT rolsuper AND NOT rolcreaterole
        AND NOT rolcreatedb AND NOT rolreplication AND NOT rolbypassrls;
    -- The web DB connection must not accidentally use the schema owner,
    -- privileged sync login, or an inherited application-read role.
    IF login_oid IS NULL OR pg_has_role(session_user,current_user,'MEMBER')
        OR EXISTS (SELECT 1 FROM pg_auth_members WHERE member=login_oid)
        OR EXISTS (
            SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='hookstride_data' AND c.relkind IN ('r','p','v','m','f')
                AND (has_table_privilege(login_oid,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                    OR has_any_column_privilege(login_oid,c.oid,'SELECT,INSERT,UPDATE,REFERENCES'))
        )
        OR has_schema_privilege(login_oid,'hookstride_data','CREATE') THEN
        RAISE insufficient_privilege USING MESSAGE='Polling management authority unavailable';
    END IF;
    PERFORM 1 FROM hookstride_data.projects p
    JOIN hookstride_data.destinations d ON d.project_id=p.id
    WHERE p.id=target_project AND p.active AND p.environment='production'
        -- Revocation, inventory and confirmed deletion must still work on a
        -- paused stream; new consumer/credential issuance never can.
        AND (NOT need_active OR p.polling_admission_epoch IS NOT NULL)
        AND p.config_expires_at > clock_timestamp()
        AND d.id=target_destination AND d.transport='polling'
        AND (NOT need_active OR d.active)
    FOR SHARE OF p,d;
    IF NOT FOUND THEN
        RAISE no_data_found USING MESSAGE='Polling destination unavailable';
    END IF;
    PERFORM 1 FROM hookstride_data.polling_streams
    WHERE project_id=target_project AND destination_id=target_destination;
    IF NOT FOUND THEN
        RAISE no_data_found USING MESSAGE='Polling stream unavailable';
    END IF;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.assert_polling_control_authority(uuid,uuid,boolean) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.polling_control_inventory(
    target_project uuid,target_destination uuid
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
DECLARE result jsonb;
BEGIN
    PERFORM hookstride_data.assert_polling_control_authority(target_project,target_destination,false);
    SELECT jsonb_build_object(
        'group_limit',s.consumer_group_limit,'group_count',s.consumer_group_count,
        'retained_from',s.retained_from::text,'next_position',s.next_position::text,
        'groups',COALESCE((
            SELECT jsonb_agg(jsonb_build_object('id', c.id, 'name',c.name,
                'acknowledged_position',c.acknowledged_position::text,
                'delivered_position',c.delivered_position::text,
                'retained_backlog',(s.next_position-1-GREATEST(c.acknowledged_position,s.retained_from-1))::text,
                'lag',(s.next_position-1-c.acknowledged_position)::text,
                'oldest_unacknowledged_age_seconds',(
                    SELECT GREATEST(0,EXTRACT(epoch FROM statement_timestamp()-e.created_at))::bigint
                    FROM hookstride_data.polling_items i
                    JOIN hookstride_data.events e ON (e.project_id,e.destination_id,e.id)=
                        (i.project_id,i.destination_id,i.event_id)
                    LEFT JOIN hookstride_data.polling_group_leases l
                      ON (l.project_id,l.destination_id,l.consumer_id,l.position)=
                         (i.project_id,i.destination_id,c.id,i.position)
                    WHERE i.project_id=c.project_id AND i.destination_id=c.destination_id
                      AND i.position>c.acknowledged_position AND l.acknowledged_at IS NULL
                    ORDER BY i.position LIMIT 1
                ),
                'retention_gap',c.acknowledged_position<s.retained_from-1,
                'created_at',c.created_at,'last_fetch_at',c.last_fetch_at,'last_ack_at',c.last_ack_at)
                ORDER BY c.name,c.id)
            FROM hookstride_data.polling_consumers c
            WHERE c.project_id=s.project_id AND c.destination_id=s.destination_id
        ),'[]'::jsonb)
    ) INTO result FROM hookstride_data.polling_streams s
    WHERE s.project_id=target_project AND s.destination_id=target_destination;
    RETURN result;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.polling_control_inventory(uuid,uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.polling_control_create_group(
    target_project uuid,target_destination uuid,group_name text,current_group_limit integer
) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
BEGIN
    PERFORM hookstride_data.assert_polling_control_authority(target_project,target_destination,true);
    -- The caller derives current allowance from the canonical workspace plan.
    -- Clamp immediately after downgrade; an upgrade is effective only once
    -- the independent trusted publisher has projected the new allocation.
    IF current_group_limit IS NULL OR current_group_limit NOT IN (0,1,3,10) THEN
        RAISE invalid_parameter_value USING MESSAGE='Invalid current polling group allowance';
    END IF;
    PERFORM hookstride_data.lock_polling_management_stream(target_project,target_destination);
    IF NOT EXISTS(SELECT 1 FROM hookstride_data.polling_streams
        WHERE project_id=target_project AND destination_id=target_destination
            AND consumer_group_count<LEAST(current_group_limit,consumer_group_limit)) THEN
        RAISE EXCEPTION USING ERRCODE='HSP04',MESSAGE='Polling group allowance reached';
    END IF;
    RETURN hookstride_data.create_polling_consumer(target_project,target_destination,group_name);
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.polling_control_create_group(uuid,uuid,text,integer) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.polling_control_delete_group(
    target_project uuid,target_destination uuid,target_consumer uuid,confirmation_name text
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
BEGIN
    PERFORM hookstride_data.assert_polling_control_authority(target_project,target_destination,false);
    -- Lock stream and the exact consumer in the same order as deletion. A
    -- paused stream can be cleaned up; never discard accepted stream items.
    PERFORM 1 FROM hookstride_data.polling_streams
    WHERE project_id=target_project AND destination_id=target_destination FOR UPDATE;
    PERFORM 1 FROM hookstride_data.polling_consumers
    WHERE project_id=target_project AND destination_id=target_destination
        AND id=target_consumer AND name=confirmation_name FOR UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;
    RETURN hookstride_data.delete_polling_consumer(target_project,target_destination,target_consumer);
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.polling_control_delete_group(uuid,uuid,uuid,text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.polling_control_list_credentials(
    target_project uuid,target_destination uuid,target_consumer uuid,after_id uuid,page_size integer
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
DECLARE result jsonb;
BEGIN
    PERFORM hookstride_data.assert_polling_control_authority(target_project,target_destination,false);
    IF page_size IS NULL OR page_size NOT BETWEEN 1 AND 50 THEN
        RAISE invalid_parameter_value USING MESSAGE='Invalid credential page size';
    END IF;
    PERFORM 1 FROM hookstride_data.polling_consumers
    WHERE project_id=target_project AND destination_id=target_destination AND id=target_consumer;
    IF NOT FOUND THEN RAISE no_data_found USING MESSAGE='Polling consumer unavailable'; END IF;
    IF after_id IS NOT NULL AND NOT EXISTS(
        SELECT 1 FROM hookstride_data.polling_credentials
        WHERE project_id=target_project AND destination_id=target_destination
            AND consumer_id=target_consumer AND credential_id=after_id
    ) THEN RAISE no_data_found USING MESSAGE='Polling credential cursor unavailable'; END IF;
    SELECT COALESCE(jsonb_agg(jsonb_build_object(
        'id',k.credential_id,'prefix',k.display_prefix,'allow_read',k.can_read,'allow_ack',k.can_ack,
        'created_at',k.created_at,'expires_at',k.expires_at,'revoked_at',k.revoked_at
    ) ORDER BY k.created_at DESC,k.credential_id DESC),'[]'::jsonb) INTO result
    FROM (
        SELECT credential_id,display_prefix,can_read,can_ack,created_at,expires_at,revoked_at
        FROM hookstride_data.polling_credentials
        WHERE project_id=target_project AND destination_id=target_destination AND consumer_id=target_consumer
            AND (after_id IS NULL OR (created_at,credential_id)<(
                SELECT previous.created_at,previous.credential_id
                FROM hookstride_data.polling_credentials previous
                WHERE previous.project_id=target_project AND previous.destination_id=target_destination
                    AND previous.consumer_id=target_consumer AND previous.credential_id=after_id
            ))
        ORDER BY created_at DESC,credential_id DESC LIMIT page_size+1
    ) k;
    RETURN result;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.polling_control_list_credentials(uuid,uuid,uuid,uuid,integer) FROM PUBLIC;

-- The token is generated in the authenticated Django process and only its
-- digest and masked prefix reach PostgreSQL. This operation cannot grant
-- project API privileges. Expiry and active credential bounds are mandatory.
CREATE OR REPLACE FUNCTION hookstride_data.polling_control_issue(
    target_project uuid,target_destination uuid,target_consumer uuid,key_digest bytea,masked_prefix text,
    read_grant boolean,ack_grant boolean,expiration timestamptz
) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
DECLARE credential_handle uuid;
BEGIN
    PERFORM hookstride_data.assert_polling_control_authority(target_project,target_destination,true);
    IF masked_prefix IS NULL OR masked_prefix !~ '^whpc_[a-f0-9]{8}\.\.\.[a-f0-9]{4}$'
        OR expiration IS NULL OR expiration>clock_timestamp()+interval '365 days' THEN
        RAISE invalid_parameter_value USING MESSAGE='Invalid polling credential grant';
    END IF;
    PERFORM hookstride_data.issue_polling_credential(
        target_project,target_destination,target_consumer,key_digest,read_grant,ack_grant,expiration);
    UPDATE hookstride_data.polling_credentials SET display_prefix=masked_prefix
    WHERE digest=key_digest AND project_id=target_project
        AND destination_id=target_destination AND consumer_id=target_consumer
    RETURNING credential_id INTO STRICT credential_handle;
    RETURN credential_handle;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.polling_control_issue(uuid,uuid,uuid,bytea,text,boolean,boolean,timestamptz) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.polling_control_rotate(
    target_project uuid,target_destination uuid,target_consumer uuid,previous_id uuid,key_digest bytea,
    masked_prefix text,expiration timestamptz
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
DECLARE read_grant boolean; ack_grant boolean; replacement uuid;
BEGIN
    PERFORM hookstride_data.assert_polling_control_authority(target_project,target_destination,true);
    PERFORM hookstride_data.lock_polling_management_stream(target_project,target_destination);
    PERFORM 1 FROM hookstride_data.polling_consumers
    WHERE project_id=target_project AND destination_id=target_destination
        AND id=target_consumer FOR UPDATE;
    IF NOT FOUND THEN RAISE no_data_found USING MESSAGE='Polling consumer unavailable'; END IF;
    -- Preserve the predecessor's actual permissions; no scope escalation as a
    -- side effect of rotating. Atomic rollback restores it if issuance fails.
    UPDATE hookstride_data.polling_credentials k SET revoked_at=clock_timestamp()
    WHERE k.project_id=target_project AND k.destination_id=target_destination
        AND k.consumer_id=target_consumer AND k.credential_id=previous_id
        AND k.revoked_at IS NULL AND k.expires_at>clock_timestamp()
    RETURNING k.can_read,k.can_ack INTO read_grant,ack_grant;
    IF NOT FOUND THEN RAISE no_data_found USING MESSAGE='Polling credential unavailable'; END IF;
    replacement:=hookstride_data.polling_control_issue(
        target_project,target_destination,target_consumer,key_digest,masked_prefix,
        read_grant,ack_grant,expiration);
    RETURN jsonb_build_object('id',replacement,'allow_read',read_grant,'allow_ack',ack_grant);
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.polling_control_rotate(uuid,uuid,uuid,uuid,bytea,text,timestamptz) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.polling_control_revoke(
    target_project uuid,target_destination uuid,target_consumer uuid,credential_handle uuid
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
BEGIN
    PERFORM hookstride_data.assert_polling_control_authority(target_project,target_destination,false);
    UPDATE hookstride_data.polling_credentials k SET revoked_at=COALESCE(k.revoked_at,clock_timestamp())
    WHERE k.project_id=target_project AND k.destination_id=target_destination
        AND k.consumer_id=target_consumer AND k.credential_id=credential_handle;
    RETURN FOUND;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.polling_control_revoke(uuid,uuid,uuid,uuid) FROM PUBLIC;
