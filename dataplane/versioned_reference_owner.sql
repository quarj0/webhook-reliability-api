-- Same-database versioned reference registration owner path. No new
-- service role or public grants. Existing legacy execute-only writer untouched.
CREATE FUNCTION hookstride_data.versioned_reference_owner_target(
 workspace uuid,tenant uuid,require_live boolean
) RETURNS uuid LANGUAGE plpgsql SET search_path=pg_catalog AS $reference$
DECLARE pinned uuid; manifest text; inbound_login oid; scope_login oid;
BEGIN
 IF require_live IS NULL OR current_user<>session_user OR current_setting('role',true) IS DISTINCT FROM 'none'
    OR current_user::regrole::oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
    OR NOT hookstride_data.versioned_billing_connection_pins_private()
 THEN RETURN NULL; END IF;
 SELECT pin.target_id,pin.runtime_manifest_digest INTO pinned,manifest
 FROM hookstride_data.versioned_billing_connection_pin pin
 CROSS JOIN hookstride_data.workspace_escrow_authority authority
 CROSS JOIN pg_control_system() system
 JOIN pg_database db ON db.datname=current_database()
 JOIN hookstride_data.projects p ON p.id=tenant
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=workspace
 JOIN public.webhooks_project src ON src.id=p.id AND src.account_id=workspace
 JOIN public.webhooks_account account ON account.id=src.account_id
 WHERE pin.singleton AND authority.singleton AND authority.id=pin.target_id
   AND pin.commissioning_until>clock_timestamp() AND pin.database_oid=db.oid
   AND pin.server_address=inet_server_addr() AND pin.server_port=inet_server_port()
   AND pin.system_identifier_sha256=encode(sha256(convert_to(system.system_identifier::text,'UTF8')),'hex')
   AND NOT pg_is_in_recovery() AND p.environment='production' AND src.environment='production'
   AND p.versioned_billing_target_id=pin.target_id AND p.versioned_delivery_target_id=pin.target_id
   AND p.delivery_authority_handoff_epoch=src.django_admission_epoch
 FOR SHARE OF pin,authority,p,b,src,account NOWAIT;
 IF pinned IS NULL THEN RETURN NULL; END IF;
 IF require_live THEN
   IF hookstride_data.versioned_billing_route_mode(tenant,pinned) IS DISTINCT FROM 'versioned'
      OR NOT hookstride_data.versioned_delivery_configuration_fresh(tenant,false)
   THEN RETURN NULL; END IF;
   SELECT incoming.login_oid INTO inbound_login
    FROM hookstride_data.event_plan_inbound_runtime incoming
    JOIN hookstride_data.versioned_billing_role_commission role_pin ON role_pin.login_oid=incoming.login_oid
     AND role_pin.kind='inbound' AND role_pin.target_id=incoming.target_id
     AND role_pin.runtime_manifest_digest=incoming.runtime_manifest_digest
   WHERE incoming.singleton AND incoming.target_id=pinned AND incoming.runtime_manifest_digest=manifest
     AND incoming.authority_until>clock_timestamp() AND role_pin.commissioning_until>clock_timestamp()
   FOR SHARE OF incoming,role_pin NOWAIT;
   SELECT login_oid INTO scope_login
    FROM hookstride_data.versioned_billing_role_commission role_pin
   WHERE role_pin.kind='inbound_scope' AND role_pin.target_id=pinned
     AND role_pin.runtime_manifest_digest=manifest AND role_pin.commissioning_until>clock_timestamp()
   FOR SHARE NOWAIT;
   IF inbound_login IS NULL OR scope_login IS NULL
      OR NOT hookstride_data.versioned_billing_exact_role(inbound_login,ARRAY[
         'hookstride_data.versioned_billing_role_heartbeat(text,uuid,text)'::regprocedure::oid,
         'hookstride_data.versioned_billing_connection_identity()'::regprocedure::oid,
         'hookstride_data.event_plan_inbound_snapshot(uuid,uuid)'::regprocedure::oid,
         'hookstride_data.event_plan_accept_inbound(uuid,uuid,uuid,bytea,text,text,text,text[])'::regprocedure::oid])
      OR NOT hookstride_data.versioned_billing_exact_role(scope_login,ARRAY[
         'hookstride_data.versioned_billing_connection_identity()'::regprocedure::oid,
         'hookstride_data.publish_versioned_inbound_source(uuid,text,uuid,uuid)'::regprocedure::oid])
   THEN RETURN NULL; END IF;
 END IF;
 RETURN pinned;
EXCEPTION WHEN lock_not_available THEN RETURN NULL;
END;
$reference$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_reference_owner_target(uuid,uuid,boolean) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_reference_owner_write(
 operation text,target uuid,workspace uuid,tenant uuid,source uuid,destination uuid,binding uuid,signed_ref text
) RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $reference$
DECLARE scope hookstride_data.event_plan_inbound_source_projection%ROWTYPE;
 manifest text; existing hookstride_data.inbound_reference_bindings%ROWTYPE; changed uuid;
BEGIN
 IF operation IS NULL OR operation NOT IN('publish','retire') OR target IS NULL OR workspace IS NULL OR tenant IS NULL
    OR source IS NULL OR destination IS NULL OR binding IS NULL OR signed_ref IS NULL
    OR length(signed_ref) NOT BETWEEN 1 AND 255
    OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||workspace::text,0))
 THEN RETURN false; END IF;
 IF hookstride_data.versioned_reference_owner_target(workspace,tenant,operation='publish') IS DISTINCT FROM target
 THEN RETURN false; END IF;
 -- The exact accepted, source-authorized binding exists in this same
 -- transaction; a target-only invented UUID cannot publish or retire it.
 IF NOT EXISTS(SELECT FROM public.ingress_referencebinding r
     JOIN public.ingress_incomingsource s ON s.id=r.source_id AND s.project_id=tenant
     JOIN public.webhooks_endpoint e ON e.id=r.endpoint_id AND e.project_id=s.project_id
     WHERE r.id=binding AND r.source_id=source AND r.endpoint_id=destination
       AND r.reference COLLATE "C"=signed_ref COLLATE "C" AND s.provider='custom'
       AND s.go_managed AND s.routing='reference' AND e.transport='http'
       AND (operation='retire' OR (s.is_active AND e.is_active))
     FOR SHARE OF r,s,e NOWAIT)
 THEN RETURN false; END IF;
 IF NOT pg_try_advisory_xact_lock(hashtextextended(tenant::text||':'||source::text||':'||signed_ref,53))
 THEN RETURN false; END IF;
 IF operation='publish' THEN
   SELECT runtime_manifest_digest INTO STRICT manifest FROM hookstride_data.versioned_billing_connection_pin
    WHERE singleton AND target_id=target FOR SHARE NOWAIT;
   scope:=hookstride_data.event_plan_inbound_scope(source,tenant,target,manifest);
   IF scope.source_id IS NULL OR scope.workspace_id<>workspace
      OR NOT hookstride_data.versioned_inbound_reference_mode(scope)
      OR NOT EXISTS(SELECT FROM hookstride_data.destinations d WHERE d.id=destination
         AND d.project_id=tenant AND d.active AND d.transport='http' FOR SHARE NOWAIT)
      OR EXISTS(SELECT FROM hookstride_data.inbound_reference_tombstones t WHERE t.binding_id=binding)
   THEN RETURN false; END IF;
   INSERT INTO hookstride_data.inbound_reference_bindings AS prior
     (project_id,source_id,reference,destination_id,activation_id,binding_id)
   VALUES(tenant,source,signed_ref,destination,scope.activation_id,binding)
   ON CONFLICT(project_id,source_id,reference) DO UPDATE SET activation_id=EXCLUDED.activation_id
    WHERE prior.destination_id=EXCLUDED.destination_id AND prior.binding_id=EXCLUDED.binding_id
   RETURNING binding_id INTO changed;
   IF changed IS NULL THEN RETURN false; END IF;
   IF hookstride_data.event_plan_inbound_scope(source,tenant,target,manifest) IS DISTINCT FROM scope
      OR hookstride_data.versioned_reference_owner_target(workspace,tenant,true) IS DISTINCT FROM target
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='reference publication authority expired'; END IF;
   RETURN true;
 END IF;
 SELECT * INTO existing FROM hookstride_data.inbound_reference_bindings r
 WHERE r.binding_id=binding FOR UPDATE NOWAIT;
 IF existing.binding_id IS NOT NULL
    AND (existing.project_id,existing.source_id,existing.reference,existing.destination_id)
         IS DISTINCT FROM (tenant,source,signed_ref,destination)
 THEN RETURN false; END IF;
 IF EXISTS(SELECT FROM hookstride_data.inbound_reference_bindings r
      WHERE r.project_id=tenant AND r.source_id=source AND r.reference=signed_ref
        AND r.binding_id<>binding)
 THEN RETURN false; END IF;
 INSERT INTO hookstride_data.inbound_reference_tombstones(binding_id,project_id,source_id)
 VALUES(binding,tenant,source) ON CONFLICT(binding_id) DO NOTHING;
 IF NOT EXISTS(SELECT FROM hookstride_data.inbound_reference_tombstones t
   WHERE t.binding_id=binding AND t.project_id=tenant AND t.source_id=source)
 THEN RETURN false; END IF;
 DELETE FROM hookstride_data.inbound_reference_bindings r
 WHERE r.binding_id=binding AND r.project_id=tenant AND r.source_id=source
  AND r.reference=signed_ref AND r.destination_id=destination;
 RETURN true;
EXCEPTION WHEN lock_not_available THEN RETURN false;
END;
$reference$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_reference_owner_write(
 text,uuid,uuid,uuid,uuid,uuid,uuid,text
) FROM PUBLIC;

DO $acl$
DECLARE owner_oid oid:=current_user::regrole::oid; object_oid oid;
BEGIN
 IF current_user<>session_user OR owner_oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
 OR EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
     WHERE d.defaclrole=owner_oid AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
       AND d.defaclobjtype='f' AND a.grantee<>owner_oid)
 THEN RAISE insufficient_privilege USING MESSAGE='reference owner ACL unavailable'; END IF;
 FOREACH object_oid IN ARRAY ARRAY[
   'hookstride_data.versioned_reference_owner_target(uuid,uuid,boolean)'::regprocedure::oid,
   'hookstride_data.versioned_reference_owner_write(text,uuid,uuid,uuid,uuid,uuid,uuid,text)'::regprocedure::oid
 ] LOOP
   IF EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
       WHERE p.oid=object_oid AND (p.proowner<>owner_oid OR p.prosecdef OR a.grantee<>owner_oid))
   THEN RAISE insufficient_privilege USING MESSAGE='reference owner ACL unavailable'; END IF;
 END LOOP;
END;
$acl$;
