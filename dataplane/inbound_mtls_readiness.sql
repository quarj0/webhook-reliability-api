-- Dormant owner-installed after existing mTLS and delivery-authority schema.
-- Read-only readiness attestation for the exact dedicated authentication
-- login, not a customer-facing key or role grant. It proves currently scoped
-- project/config/allocation authority against the pinned target identity.
CREATE OR REPLACE FUNCTION hookstride_data.check_inbound_mtls_readiness(
    target_workspace uuid,target_project uuid,target_identity uuid,
    target_allocation uuid,target_epoch bigint,target_handoff uuid
) RETURNS boolean LANGUAGE sql SECURITY DEFINER STABLE SET search_path TO pg_catalog AS $function$
    SELECT EXISTS(
      SELECT 1 FROM hookstride_data.mtls_runtime_authority a
      JOIN hookstride_data.projects p ON p.id=a.project_id
      JOIN hookstride_data.workspace_intake_projects w
        ON (w.workspace_id,w.project_id)=(a.workspace_id,p.id)
      JOIN hookstride_data.workspace_intake_grants g
        ON (g.workspace_id,g.allocation_id,g.allocation_epoch)
           =(w.workspace_id,p.delivery_authority_allocation_id,p.delivery_authority_grant_epoch)
      JOIN hookstride_data.workspace_intake_grant_projects gp
        ON (gp.allocation_id,gp.project_id)=(g.allocation_id,p.id)
      JOIN hookstride_data.workspace_escrow_authority t ON t.singleton
      JOIN pg_roles listener ON listener.oid=a.listener_login
      JOIN pg_roles writer ON writer.oid=a.ingress_writer_login
      JOIN pg_roles publisher ON publisher.oid=a.publisher_login
      WHERE a.workspace_id=target_workspace AND p.id=target_project
        AND t.id=target_identity AND g.allocation_id=target_allocation
        AND g.allocation_epoch=target_epoch AND p.delivery_authority_handoff_epoch=target_handoff
        AND a.listener_login=to_regrole(session_user)::oid
        AND listener.rolcanlogin AND writer.rolcanlogin
        AND (listener.rolvaliduntil IS NULL OR listener.rolvaliduntil>statement_timestamp())
        AND (writer.rolvaliduntil IS NULL OR writer.rolvaliduntil>statement_timestamp())
        AND NOT EXISTS(SELECT 1 FROM pg_auth_members m
            WHERE m.member IN(listener.oid,writer.oid,publisher.oid))
        -- A non-superuser may not assume the dedicated listener. Only the
        -- actual projects relation owner may assume the execute-only publisher
        -- (the existing pinned fleet configuration transaction needs SET ROLE).
        AND NOT EXISTS(
          SELECT 1 FROM pg_roles r
          WHERE NOT r.rolsuper AND r.oid NOT IN(listener.oid,publisher.oid)
            AND (
              pg_has_role(r.oid,listener.oid,'SET')
              OR (pg_has_role(r.oid,publisher.oid,'SET')
                AND r.oid<>(SELECT relowner FROM pg_class
                            WHERE oid='hookstride_data.projects'::regclass))
            )
        )
        AND NOT (listener.rolsuper OR listener.rolbypassrls OR listener.rolcreaterole
                 OR listener.rolcreatedb OR listener.rolreplication)
        AND NOT (writer.rolsuper OR writer.rolbypassrls OR writer.rolcreaterole
                 OR writer.rolcreatedb OR writer.rolreplication)
        AND NOT (publisher.rolsuper OR publisher.rolbypassrls OR publisher.rolcreaterole
                 OR publisher.rolcreatedb OR publisher.rolreplication)
        AND a.listener_login<>a.ingress_writer_login
        AND a.listener_login<>a.publisher_login AND a.ingress_writer_login<>a.publisher_login
        AND a.worker_login=p.delivery_authority_login AND p.delivery_authority_epoch>0
        AND a.inbound_enabled AND a.expires_at>statement_timestamp()
        AND p.active AND p.environment='production' AND p.config_generation>0
        AND p.config_expires_at>statement_timestamp() AND g.expires_at>statement_timestamp()
        AND g.sealed_at IS NULL
        AND has_function_privilege(a.listener_login,
          'hookstride_data.lookup_inbound_mtls_binding(bytea,bytea,boolean,bytea,uuid,uuid,text,uuid)','EXECUTE')
        AND has_function_privilege(a.ingress_writer_login,
          'hookstride_data.lookup_inbound_mtls_binding(bytea,bytea,boolean,bytea,uuid,uuid,text,uuid)','EXECUTE')
        AND has_function_privilege(a.publisher_login,
          'hookstride_data.publish_inbound_mtls_binding(uuid,uuid,bytea,bytea,bytea,uuid,timestamptz)','EXECUTE')
        AND has_function_privilege(a.publisher_login,
          'hookstride_data.revoke_missing_inbound_mtls_bindings(uuid,uuid,bytea[])','EXECUTE')
        AND NOT EXISTS(
          SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
          WHERE n.nspname !~ '^pg_' AND n.nspname<>'information_schema'
            AND CASE
              WHEN c.relkind IN('r','p','v','m','f') THEN
                has_table_privilege(listener.oid,c.oid,
                    'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                OR has_any_column_privilege(listener.oid,c.oid,'SELECT,INSERT,UPDATE,REFERENCES')
                OR has_table_privilege(publisher.oid,c.oid,
                    'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                OR has_any_column_privilege(publisher.oid,c.oid,'SELECT,INSERT,UPDATE,REFERENCES')
                OR (n.nspname<>'hookstride_data' AND (
                  has_table_privilege(writer.oid,c.oid,
                    'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                  OR has_any_column_privilege(writer.oid,c.oid,'SELECT,INSERT,UPDATE,REFERENCES')
                ))
              WHEN c.relkind='S' THEN
                has_sequence_privilege(listener.oid,c.oid,'USAGE,SELECT,UPDATE')
                OR has_sequence_privilege(publisher.oid,c.oid,'USAGE,SELECT,UPDATE')
                OR (n.nspname<>'hookstride_data' AND
                    has_sequence_privilege(writer.oid,c.oid,'USAGE,SELECT,UPDATE'))
              ELSE false
            END
        )
        AND NOT EXISTS(
          SELECT 1 FROM pg_namespace n
          WHERE n.nspname !~ '^pg_' AND n.nspname<>'information_schema'
            AND (has_schema_privilege(listener.oid,n.oid,'CREATE')
              OR has_schema_privilege(listener.oid,n.oid,'USAGE WITH GRANT OPTION')
              OR has_schema_privilege(publisher.oid,n.oid,'CREATE')
              OR has_schema_privilege(publisher.oid,n.oid,'USAGE WITH GRANT OPTION')
              OR has_schema_privilege(writer.oid,n.oid,'CREATE')
              OR has_schema_privilege(writer.oid,n.oid,'USAGE WITH GRANT OPTION'))
        )
        AND NOT has_database_privilege(listener.oid,current_database(),'CREATE')
        AND NOT has_database_privilege(publisher.oid,current_database(),'CREATE')
        AND NOT has_database_privilege(writer.oid,current_database(),'CREATE')
        AND NOT has_function_privilege(listener.oid,
          'hookstride_data.lookup_inbound_mtls_binding(bytea,bytea,boolean,bytea,uuid,uuid,text,uuid)',
          'EXECUTE WITH GRANT OPTION')
        AND NOT has_function_privilege(listener.oid,
          'hookstride_data.check_inbound_mtls_readiness(uuid,uuid,uuid,uuid,bigint,uuid)',
          'EXECUTE WITH GRANT OPTION')
        AND NOT has_function_privilege(writer.oid,
          'hookstride_data.lookup_inbound_mtls_binding(bytea,bytea,boolean,bytea,uuid,uuid,text,uuid)',
          'EXECUTE WITH GRANT OPTION')
        AND NOT has_function_privilege(publisher.oid,
          'hookstride_data.publish_inbound_mtls_binding(uuid,uuid,bytea,bytea,bytea,uuid,timestamptz)',
          'EXECUTE WITH GRANT OPTION')
        AND NOT has_function_privilege(publisher.oid,
          'hookstride_data.revoke_missing_inbound_mtls_bindings(uuid,uuid,bytea[])',
          'EXECUTE WITH GRANT OPTION')
        AND NOT has_function_privilege(publisher.oid,
          'hookstride_data.publish_mtls_delivery_projection(uuid,uuid,uuid,uuid,bytea,timestamptz,bytea)',
          'EXECUTE WITH GRANT OPTION')
        AND NOT has_function_privilege(publisher.oid,
          'hookstride_data.tombstone_required_mtls_delivery(uuid,uuid,uuid,uuid)',
          'EXECUTE WITH GRANT OPTION')
        AND NOT EXISTS(
          SELECT 1 FROM pg_proc f JOIN pg_namespace n ON n.oid=f.pronamespace
          WHERE n.nspname !~ '^pg_' AND n.nspname<>'information_schema'
            AND f.prosecdef
            AND f.prorettype NOT IN('pg_catalog.trigger'::regtype,'pg_catalog.event_trigger'::regtype)
            AND (
              (f.oid IS DISTINCT FROM to_regprocedure('hookstride_data.lookup_inbound_mtls_binding(bytea,bytea,boolean,bytea,uuid,uuid,text,uuid)')::oid
               AND f.oid IS DISTINCT FROM to_regprocedure('hookstride_data.check_inbound_mtls_readiness(uuid,uuid,uuid,uuid,bigint,uuid)')::oid
               AND has_function_privilege(listener.oid,f.oid,'EXECUTE'))
              OR (f.oid IS DISTINCT FROM to_regprocedure('hookstride_data.publish_mtls_delivery_projection(uuid,uuid,uuid,uuid,bytea,timestamptz,bytea)')::oid
               AND f.oid IS DISTINCT FROM to_regprocedure('hookstride_data.tombstone_required_mtls_delivery(uuid,uuid,uuid,uuid)')::oid
               AND f.oid IS DISTINCT FROM to_regprocedure('hookstride_data.publish_inbound_mtls_binding(uuid,uuid,bytea,bytea,bytea,uuid,timestamptz)')::oid
               AND f.oid IS DISTINCT FROM to_regprocedure('hookstride_data.revoke_missing_inbound_mtls_bindings(uuid,uuid,bytea[])')::oid
               AND has_function_privilege(publisher.oid,f.oid,'EXECUTE'))
              OR (n.nspname<>'hookstride_data' AND has_function_privilege(writer.oid,f.oid,'EXECUTE'))
            )
        )
    )
$function$;
REVOKE ALL ON FUNCTION hookstride_data.check_inbound_mtls_readiness(
    uuid,uuid,uuid,uuid,bigint,uuid
) FROM PUBLIC;
