-- Dormant non-event typed readiness. No grants or legacy allocation alias.
CREATE FUNCTION hookstride_data.versioned_mtls_source_physical_pin_matches()
RETURNS boolean LANGUAGE sql SET search_path=pg_catalog AS $physical$
 SELECT hookstride_data.versioned_billing_connection_pins_private()
   AND NOT pg_is_in_recovery()
   AND EXISTS(SELECT FROM hookstride_data.versioned_billing_connection_pin pin
      JOIN pg_database d ON d.datname=current_database() AND d.oid=pin.database_oid
      JOIN hookstride_data.workspace_escrow_authority a ON a.singleton AND a.id=pin.target_id
      CROSS JOIN pg_control_system() control
      WHERE pin.singleton AND pin.commissioning_until>clock_timestamp()
        AND pin.server_address=inet_server_addr() AND pin.server_port=inet_server_port()
        AND pin.system_identifier_sha256=encode(
          sha256(convert_to(control.system_identifier::text,'UTF8')),'hex')
        AND (session_user::regrole::oid=(
           SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
             OR EXISTS(SELECT FROM pg_stat_ssl WHERE pid=pg_backend_pid() AND ssl)));
$physical$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_source_physical_pin_matches() FROM PUBLIC;
CREATE FUNCTION hookstride_data.versioned_mtls_ready_authority_hash(
 tenant uuid,workspace uuid,target uuid,manifest text,handoff uuid,generation bigint)
RETURNS text LANGUAGE plpgsql SET search_path=pg_catalog AS $scope$
DECLARE evidence jsonb; observed_count integer;
BEGIN
 IF NOT EXISTS(SELECT FROM public.webhooks_project s
   JOIN public.webhooks_account a ON a.id=s.account_id
   JOIN hookstride_data.projects p ON p.id=s.id
   JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=s.account_id
   WHERE s.id=tenant AND s.account_id=workspace AND s.is_active AND a.is_active
     AND s.environment='production' AND p.active AND p.environment='production'
     AND p.versioned_billing_target_id=target AND p.versioned_delivery_target_id=target
     AND s.django_admission_epoch=handoff AND p.delivery_authority_handoff_epoch=handoff
     AND p.config_generation=generation AND p.config_expires_at>clock_timestamp()
   FOR SHARE OF s,a,p,b NOWAIT)
   OR NOT hookstride_data.versioned_delivery_configuration_fresh(tenant,false)
 THEN RETURN NULL; END IF;
 SELECT jsonb_agg(jsonb_build_array(scope.authority_kind,scope.authority_id,scope.authority_binding)
    ORDER BY scope.authority_kind,scope.authority_id,scope.authority_binding),count(*)
 INTO evidence,observed_count FROM hookstride_data.versioned_mtls_paid_scope(
    tenant,workspace,target,manifest,true) scope;
 IF observed_count NOT BETWEEN 1 AND 64 OR evidence IS NULL THEN RETURN NULL; END IF;
 RETURN encode(sha256(convert_to(evidence::text,'UTF8')),'hex');
END;
$scope$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_ready_authority_hash(uuid,uuid,uuid,text,uuid,bigint) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_mtls_source_readiness_scope(
 tenant uuid,workspace uuid,handoff uuid)
RETURNS TABLE(target_id uuid,runtime_manifest_digest text,config_generation bigint,authority_sha256 text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $scope$
DECLARE pin record; p record; evidence text;
BEGIN
 IF current_setting('role',true) IS DISTINCT FROM 'none'
    OR session_user::regrole::oid<>(SELECT relowner FROM pg_class WHERE oid='public.webhooks_project'::regclass)
    OR session_user::regrole::oid<>(SELECT relowner FROM pg_class WHERE oid='public.destinations_inboundmtlscredential'::regclass)
    OR NOT hookstride_data.versioned_mtls_inbound_pins_private()
    OR NOT hookstride_data.versioned_mtls_source_physical_pin_matches()
 THEN RETURN; END IF;
 SELECT * INTO pin FROM hookstride_data.versioned_billing_connection_pin c WHERE c.singleton
   AND c.commissioning_until>clock_timestamp() FOR SHARE NOWAIT;
 IF NOT FOUND THEN RETURN; END IF;
 SELECT project.config_generation INTO p FROM hookstride_data.projects project
 WHERE project.id=tenant AND project.versioned_billing_target_id=pin.target_id FOR SHARE NOWAIT;
 IF NOT FOUND THEN RETURN; END IF;
 evidence:=hookstride_data.versioned_mtls_ready_authority_hash(
    tenant,workspace,pin.target_id,pin.runtime_manifest_digest,handoff,p.config_generation);
 IF evidence IS NOT NULL THEN RETURN QUERY SELECT pin.target_id,pin.runtime_manifest_digest,p.config_generation,evidence; END IF;
EXCEPTION WHEN lock_not_available OR SQLSTATE 'HSB02' THEN RETURN;
END;
$scope$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_source_readiness_scope(uuid,uuid,uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.check_versioned_mtls_client_readiness(
 workspace uuid,tenant uuid,target uuid,manifest text,handoff uuid,generation bigint,authority_sha256 text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $ready$
DECLARE pin record; evidence text;
BEGIN
 SELECT * INTO pin FROM hookstride_data.versioned_mtls_inbound_role_state('mtls_listener');
 IF pin.target_id IS DISTINCT FROM target OR pin.runtime_manifest_digest IS DISTINCT FROM manifest
   OR authority_sha256 IS NULL OR authority_sha256!~'^[a-f0-9]{64}$'
 THEN RETURN false; END IF;
 IF NOT EXISTS(SELECT FROM hookstride_data.versioned_billing_role_commission c
   WHERE c.kind='mtls_inbound_publisher' AND c.target_id=target AND c.runtime_manifest_digest=manifest
     AND c.commissioning_until>clock_timestamp()
     AND hookstride_data.versioned_billing_exact_role(c.login_oid,ARRAY[
       to_regprocedure('hookstride_data.versioned_mtls_inbound_role_state(text)')::oid,
       to_regprocedure('hookstride_data.versioned_billing_connection_identity()')::oid,
       to_regprocedure('hookstride_data.publish_versioned_mtls_inbound(uuid,text,uuid,bigint)')::oid])
   FOR SHARE NOWAIT) THEN RETURN false; END IF;
 evidence:=hookstride_data.versioned_mtls_ready_authority_hash(tenant,workspace,target,manifest,handoff,generation);
 RETURN evidence IS NOT NULL AND evidence=authority_sha256;
EXCEPTION WHEN lock_not_available OR SQLSTATE 'HSB02' THEN RETURN false;
END;
$ready$;
REVOKE ALL ON FUNCTION hookstride_data.check_versioned_mtls_client_readiness(uuid,uuid,uuid,text,uuid,bigint,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.observe_versioned_mtls_client_binding(
 external_key bytea,fingerprint bytea,internal_key bytea,workspace uuid,tenant uuid,binding_generation uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $ready$
DECLARE pin record; actual record;
BEGIN
 SELECT * INTO pin FROM hookstride_data.versioned_mtls_inbound_role_state('mtls_listener');
 SELECT * INTO actual FROM hookstride_data.versioned_mtls_current_binding(
   external_key,fingerprint,pin.target_id,pin.runtime_manifest_digest);
 RETURN FOUND AND (actual.internal_digest,actual.workspace_id,actual.project_id,actual.generation)
   IS NOT DISTINCT FROM (internal_key,workspace,tenant,binding_generation);
EXCEPTION WHEN lock_not_available OR SQLSTATE 'HSB02' THEN RETURN false;
END;
$ready$;
REVOKE ALL ON FUNCTION hookstride_data.observe_versioned_mtls_client_binding(bytea,bytea,bytea,uuid,uuid,uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.versioned_mtls_inbound_role_state(requested_kind text)
RETURNS TABLE(target_id uuid,runtime_manifest_digest text,commissioning_until timestamptz)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $role$
DECLARE pin hookstride_data.versioned_billing_role_commission%ROWTYPE; actual_target uuid; allowlist oid[];
BEGIN
 SELECT * INTO pin FROM hookstride_data.versioned_billing_role_commission c
 WHERE c.kind=requested_kind AND c.login_oid=session_user::regrole::oid
   AND c.commissioning_until>clock_timestamp() FOR SHARE NOWAIT;
 IF NOT FOUND OR current_setting('role',true) IS DISTINCT FROM 'none'
   OR NOT hookstride_data.versioned_mtls_inbound_pins_private()
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS role unavailable'; END IF;
 allowlist:=ARRAY[
   to_regprocedure('hookstride_data.versioned_mtls_inbound_role_state(text)')::oid,
   to_regprocedure('hookstride_data.versioned_billing_connection_identity()')::oid];
 IF requested_kind='mtls_listener' THEN
   allowlist:=allowlist||ARRAY[
     to_regprocedure('hookstride_data.lookup_versioned_mtls_binding(bytea,bytea)')::oid,
     to_regprocedure('hookstride_data.check_versioned_mtls_client_readiness(uuid,uuid,uuid,text,uuid,bigint,text)')::oid,
     to_regprocedure('hookstride_data.observe_versioned_mtls_client_binding(bytea,bytea,bytea,uuid,uuid,uuid)')::oid];
 ELSIF requested_kind='mtls_writer' THEN
   allowlist:=allowlist||ARRAY[
     to_regprocedure('hookstride_data.versioned_mtls_accept_outbound(bytea,bytea,bytea,bytea,uuid,uuid,text,uuid,text,text,text,jsonb,boolean)')::oid,
     to_regprocedure('hookstride_data.versioned_mtls_request_token(bytea,bytea,bytea,bytea,uuid,uuid,text,uuid)')::oid];
 ELSIF requested_kind='mtls_inbound_publisher' THEN
   allowlist:=allowlist||to_regprocedure('hookstride_data.publish_versioned_mtls_inbound(uuid,text,uuid,bigint)')::oid;
 ELSE RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS role unavailable';
 END IF;
 IF array_position(allowlist,NULL::oid) IS NOT NULL
   OR NOT hookstride_data.versioned_billing_exact_role(pin.login_oid,allowlist)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS role unavailable'; END IF;
 SELECT identity.target_id INTO actual_target FROM hookstride_data.versioned_billing_connection_identity() identity;
 IF actual_target IS DISTINCT FROM pin.target_id THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS physical target differs'; END IF;
 RETURN QUERY SELECT pin.target_id,pin.runtime_manifest_digest,pin.commissioning_until;
END;
$role$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_inbound_role_state(text) FROM PUBLIC;
CREATE OR REPLACE FUNCTION hookstride_data.versioned_mtls_writer_receipt(
 proof_hash bytea,external_key bytea,fingerprint bytea,internal_key bytea,
 workspace uuid,tenant uuid,environment_name text,binding_generation uuid)
RETURNS TABLE(project_id uuid,workspace_id uuid,target_id uuid,runtime_manifest_digest text,authority_until timestamptz)
LANGUAGE plpgsql SET search_path=pg_catalog AS $writer$
DECLARE pin record; receipt hookstride_data.versioned_mtls_listener_receipt%ROWTYPE;
        binding hookstride_data.versioned_mtls_inbound_binding%ROWTYPE;
BEGIN
 IF proof_hash IS NULL OR octet_length(proof_hash)<>32 OR external_key IS NULL OR octet_length(external_key)<>32
   OR fingerprint IS NULL OR octet_length(fingerprint)<>32 OR internal_key IS NULL OR octet_length(internal_key)<>32
   OR workspace IS NULL OR tenant IS NULL OR environment_name IS DISTINCT FROM 'production'
   OR binding_generation IS NULL
 THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid mTLS event scope'; END IF;
 SELECT * INTO pin FROM hookstride_data.versioned_mtls_inbound_role_state('mtls_writer');
 SELECT receipt_row.* INTO receipt FROM hookstride_data.versioned_mtls_listener_receipt receipt_row
 JOIN hookstride_data.versioned_billing_role_commission c ON c.kind='mtls_listener'
   AND c.login_oid=receipt_row.listener_login AND c.target_id=receipt_row.target_id
   AND c.runtime_manifest_digest=receipt_row.runtime_manifest_digest
 WHERE receipt_row.proof_digest=proof_hash AND receipt_row.external_digest=external_key
   AND receipt_row.certificate_fingerprint=fingerprint AND receipt_row.internal_digest=internal_key
   AND receipt_row.workspace_id=workspace AND receipt_row.project_id=tenant
   AND receipt_row.generation=binding_generation AND receipt_row.target_id=pin.target_id
   AND receipt_row.runtime_manifest_digest=pin.runtime_manifest_digest
   AND receipt_row.expires_at>clock_timestamp() AND c.commissioning_until>=receipt_row.expires_at
   AND receipt_row.listener_login<>session_user::regrole::oid
   AND hookstride_data.versioned_billing_exact_role(receipt_row.listener_login,ARRAY[
     to_regprocedure('hookstride_data.versioned_mtls_inbound_role_state(text)')::oid,
     to_regprocedure('hookstride_data.versioned_billing_connection_identity()')::oid,
     to_regprocedure('hookstride_data.lookup_versioned_mtls_binding(bytea,bytea)')::oid,
     to_regprocedure('hookstride_data.check_versioned_mtls_client_readiness(uuid,uuid,uuid,text,uuid,bigint,text)')::oid,
     to_regprocedure('hookstride_data.observe_versioned_mtls_client_binding(bytea,bytea,bytea,uuid,uuid,uuid)')::oid])
 FOR UPDATE OF receipt_row NOWAIT FOR SHARE OF c NOWAIT;
 IF NOT FOUND OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||workspace::text,0))
 THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid mTLS event scope'; END IF;
 SELECT * INTO binding FROM hookstride_data.versioned_mtls_current_binding(external_key,fingerprint,pin.target_id,pin.runtime_manifest_digest);
 IF NOT FOUND OR (binding.internal_digest,binding.workspace_id,binding.project_id,binding.generation)
      IS DISTINCT FROM (internal_key,workspace,tenant,binding_generation)
   OR receipt.expires_at<=clock_timestamp() OR binding.expires_at<=clock_timestamp()
 THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid mTLS event scope'; END IF;
 RETURN QUERY SELECT tenant,workspace,pin.target_id,pin.runtime_manifest_digest,
     least(receipt.expires_at,binding.expires_at,pin.commissioning_until);
END;
$writer$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_writer_receipt(bytea,bytea,bytea,bytea,uuid,uuid,text,uuid) FROM PUBLIC;
-- A source credential operation needs only typed paid authority metadata, not
-- target-table SELECT. The exact source owner can inspect its own active
-- Production tenant under the committed physical target and current roster.
CREATE FUNCTION hookstride_data.versioned_mtls_source_paid_authorities(
 tenant uuid,workspace uuid)
RETURNS TABLE(authority_kind text,authority_id uuid,authority_binding text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $scope$
DECLARE pin record; p record;
BEGIN
 IF current_setting('role',true) IS DISTINCT FROM 'none'
    OR session_user::regrole::oid<>(SELECT relowner FROM pg_class WHERE oid='public.webhooks_project'::regclass)
    OR session_user::regrole::oid<>(SELECT relowner FROM pg_class WHERE oid='public.destinations_inboundmtlscredential'::regclass)
    OR NOT hookstride_data.versioned_mtls_inbound_pins_private()
    OR NOT hookstride_data.versioned_mtls_source_physical_pin_matches()
 THEN RETURN; END IF;
 SELECT * INTO pin FROM hookstride_data.versioned_billing_connection_pin c WHERE c.singleton
   AND c.commissioning_until>clock_timestamp() FOR SHARE NOWAIT;
 IF NOT FOUND THEN RETURN; END IF;
 SELECT project.id INTO p FROM hookstride_data.projects project
 JOIN public.webhooks_project source ON source.id=project.id AND source.account_id=workspace
 JOIN public.webhooks_account account ON account.id=source.account_id
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=project.id AND b.workspace_id=workspace
 WHERE project.id=tenant AND project.versioned_billing_target_id=pin.target_id
   AND project.active AND project.environment='production'
   AND project.config_expires_at>clock_timestamp()
   AND source.is_active AND source.environment='production' AND account.is_active
 FOR SHARE OF project,source,account,b NOWAIT;
 IF NOT FOUND THEN RETURN; END IF;
 RETURN QUERY SELECT scope.authority_kind,scope.authority_id,scope.authority_binding
 FROM hookstride_data.versioned_mtls_paid_scope(
   tenant,workspace,pin.target_id,pin.runtime_manifest_digest,true) scope;
EXCEPTION WHEN lock_not_available OR SQLSTATE 'HSB02' THEN RETURN;
END;
$scope$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_source_paid_authorities(uuid,uuid) FROM PUBLIC;

-- Fresh dormant install must begin with exact owner-only metadata functions.
DO $source_metadata_acl$
DECLARE owner_oid oid; object_oid oid;
BEGIN
 SELECT nspowner INTO owner_oid FROM pg_namespace WHERE nspname='hookstride_data';
 FOREACH object_oid IN ARRAY ARRAY[
  'hookstride_data.versioned_mtls_source_physical_pin_matches()'::regprocedure::oid,
  'hookstride_data.versioned_mtls_source_readiness_scope(uuid,uuid,uuid)'::regprocedure::oid,
  'hookstride_data.versioned_mtls_source_paid_authorities(uuid,uuid)'::regprocedure::oid
 ] LOOP
  IF (SELECT proowner FROM pg_proc WHERE oid=object_oid) IS DISTINCT FROM owner_oid
    OR EXISTS(SELECT FROM pg_proc p
      CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
      WHERE p.oid=object_oid AND a.grantee<>owner_oid)
  THEN RAISE insufficient_privilege USING MESSAGE='mTLS source metadata function ACL unavailable'; END IF;
 END LOOP;
END;
$source_metadata_acl$;
