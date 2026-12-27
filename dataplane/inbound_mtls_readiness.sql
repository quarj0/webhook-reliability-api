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
        AND NOT has_table_privilege(a.listener_login,'hookstride_data.inbound_mtls_keys',
          'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
        AND NOT has_table_privilege(a.listener_login,'hookstride_data.projects','SELECT')
        AND NOT has_table_privilege(a.listener_login,'hookstride_data.events','INSERT')
        AND NOT has_table_privilege(a.listener_login,'hookstride_data.api_keys',
          'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
    )
$function$;
REVOKE ALL ON FUNCTION hookstride_data.check_inbound_mtls_readiness(
    uuid,uuid,uuid,uuid,bigint,uuid
) FROM PUBLIC;
