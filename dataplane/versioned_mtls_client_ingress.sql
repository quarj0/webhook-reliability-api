-- Dormant separate inbound CLIENT mTLS audience for permanent versioned
-- billing lineage. No API key is fabricated, no role/grant/listener is
-- installed, and the normal public key path is unchanged.
ALTER TABLE hookstride_data.versioned_billing_role_commission
 DROP CONSTRAINT versioned_billing_role_commission_kind_check;
ALTER TABLE hookstride_data.versioned_billing_role_commission
 ADD CONSTRAINT versioned_billing_role_commission_kind_check
 CHECK(kind IN('outbound','inbound','event_scope','custom_scope','replay_worker','replay_publisher',
  'polling_runtime','polling_publisher','polling_control','inbound_scope','mtls_publisher',
  'mtls_inbound_publisher','mtls_listener','mtls_writer'));

CREATE TABLE hookstride_data.versioned_mtls_inbound_binding(
 external_digest bytea PRIMARY KEY CHECK(octet_length(external_digest)=32),
 internal_digest bytea NOT NULL UNIQUE CHECK(octet_length(internal_digest)=32),
 certificate_fingerprint bytea NOT NULL CHECK(octet_length(certificate_fingerprint)=32),
 credential_id uuid NOT NULL UNIQUE,
 generation uuid NOT NULL UNIQUE,
 workspace_id uuid NOT NULL, project_id uuid NOT NULL, target_id uuid NOT NULL,
 runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest~'^[a-f0-9]{64}$'),
 authority_kind text NOT NULL CHECK(authority_kind IN('custom','paid_purchase','legacy_flex')),
 authority_id uuid NOT NULL, authority_binding text NOT NULL,
 source_digest bytea NOT NULL CHECK(octet_length(source_digest)=32),
 publisher_login oid NOT NULL,
 expires_at timestamptz NOT NULL CHECK(isfinite(expires_at)), revoked_at timestamptz,
 CHECK(external_digest<>internal_digest)
);
CREATE INDEX versioned_mtls_inbound_project_idx ON hookstride_data.versioned_mtls_inbound_binding(project_id,workspace_id);

-- A listener-only lookup creates one short opaque handoff receipt. The
-- writer cannot substitute a project/leaf or mint a listener receipt itself.
-- Only its SHA-256 is stored; no raw token, certificate, payload or user key.
CREATE TABLE hookstride_data.versioned_mtls_listener_receipt(
 proof_digest bytea PRIMARY KEY CHECK(octet_length(proof_digest)=32),
 external_digest bytea NOT NULL,
 internal_digest bytea NOT NULL,
 certificate_fingerprint bytea NOT NULL,
 generation uuid NOT NULL,
 workspace_id uuid NOT NULL,project_id uuid NOT NULL,target_id uuid NOT NULL,
 runtime_manifest_digest text NOT NULL,
 listener_login oid NOT NULL,
 expires_at timestamptz NOT NULL CHECK(isfinite(expires_at)),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK(expires_at>created_at AND expires_at<=created_at+interval '10 seconds')
);
CREATE INDEX versioned_mtls_listener_generation_idx ON hookstride_data.versioned_mtls_listener_receipt(generation,expires_at);
CREATE INDEX versioned_mtls_listener_project_expiry_idx ON hookstride_data.versioned_mtls_listener_receipt(project_id,expires_at);

CREATE TABLE hookstride_data.versioned_mtls_acceptance_marker(
 transaction_id xid8 PRIMARY KEY DEFAULT pg_current_xact_id(),
 proof_digest bytea NOT NULL UNIQUE,
 writer_login oid NOT NULL,
 external_digest bytea NOT NULL,internal_digest bytea NOT NULL,certificate_fingerprint bytea NOT NULL,
 generation uuid NOT NULL,workspace_id uuid NOT NULL,project_id uuid NOT NULL,target_id uuid NOT NULL,
 runtime_manifest_digest text NOT NULL
);
REVOKE ALL ON TABLE hookstride_data.versioned_mtls_inbound_binding,
 hookstride_data.versioned_mtls_listener_receipt,hookstride_data.versioned_mtls_acceptance_marker FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_mtls_inbound_pins_private()
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $private$
DECLARE owner_oid oid; relation_oid oid;
BEGIN
 SELECT nspowner INTO owner_oid FROM pg_namespace WHERE nspname='hookstride_data';
 IF NOT hookstride_data.versioned_mtls_pins_private() THEN RETURN false; END IF;
 FOREACH relation_oid IN ARRAY ARRAY[
   'hookstride_data.versioned_mtls_inbound_binding'::regclass::oid,
   'hookstride_data.versioned_mtls_listener_receipt'::regclass::oid,
   'hookstride_data.versioned_mtls_acceptance_marker'::regclass::oid
 ] LOOP
 IF NOT EXISTS(SELECT FROM pg_class c WHERE c.oid=relation_oid AND c.relowner=owner_oid AND c.relkind='r')
   OR EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
      WHERE c.oid=relation_oid AND a.grantee<>owner_oid)
   OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
      WHERE c.attrelid=relation_oid AND a.grantee<>owner_oid)
   OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
      AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
      AND (pg_has_role(r.oid,owner_oid,'MEMBER') OR pg_has_role(r.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
        OR pg_has_role(r.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
        OR has_table_privilege(r.oid,relation_oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
        OR has_any_column_privilege(r.oid,relation_oid,'SELECT,INSERT,UPDATE,REFERENCES')))
 THEN RETURN false; END IF;
 END LOOP;
 RETURN true;
END;
$private$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_inbound_pins_private() FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_mtls_inbound_role_state(requested_kind text)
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
   allowlist:=allowlist||to_regprocedure('hookstride_data.lookup_versioned_mtls_binding(bytea,bytea)')::oid;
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

CREATE FUNCTION hookstride_data.versioned_mtls_inbound_source_terms(
 tenant uuid,workspace uuid,target uuid,manifest text,requested_generation uuid DEFAULT NULL)
RETURNS TABLE(credential_id uuid,external_digest bytea,internal_digest bytea,
 certificate_fingerprint bytea,generation uuid,authority_kind text,authority_id uuid,
 authority_binding text,source_digest bytea,authority_until timestamptz)
LANGUAGE plpgsql SET search_path=pg_catalog SET TimeZone='UTC' AS $source$
DECLARE c record; scope record; deadline timestamptz;
BEGIN
 IF NOT hookstride_data.versioned_delivery_configuration_fresh(tenant,false) THEN RETURN; END IF;
 FOR c IN SELECT credential.*,p.config_expires_at
   FROM public.destinations_inboundmtlscredential credential
   JOIN public.webhooks_project source ON source.id=credential.project_id AND source.account_id=credential.account_id
   JOIN public.webhooks_account a ON a.id=source.account_id
   JOIN hookstride_data.projects p ON p.id=source.id
   JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=source.account_id
   WHERE credential.project_id=tenant AND credential.account_id=workspace
     AND credential.environment='production' AND source.environment='production'
     AND source.is_active AND a.is_active AND p.active AND p.environment='production'
     AND p.versioned_delivery_target_id=target AND p.versioned_billing_target_id=target
     AND p.config_expires_at>clock_timestamp() AND source.django_admission_epoch=p.delivery_authority_handoff_epoch
     AND credential.revoked_at IS NULL AND credential.expires_at>clock_timestamp()
     AND credential.certificate_expires_at>clock_timestamp() AND credential.expires_at<=credential.certificate_expires_at
     AND credential.external_digest~'^[a-f0-9]{64}$' AND credential.internal_digest~'^[a-f0-9]{64}$'
     AND credential.certificate_fingerprint~'^[a-f0-9]{64}$' AND credential.external_digest<>credential.internal_digest
     AND (requested_generation IS NULL OR credential.generation=requested_generation)
   ORDER BY credential.id LIMIT 11 FOR SHARE OF credential,source,a,p,b NOWAIT
 LOOP
   BEGIN
     SELECT * INTO STRICT scope FROM hookstride_data.versioned_mtls_paid_scope(
       tenant,workspace,target,manifest,true) s
     WHERE (s.authority_kind='custom' AND s.authority_binding=c.enterprise_contract_id::text
             AND c.paid_subscription_id IS NULL AND c.paid_security_epoch IS NULL
             AND c.versioned_purchase_id IS NULL AND c.versioned_activation_digest IS NULL)
        OR (s.authority_kind='paid_purchase' AND s.authority_id=c.versioned_purchase_id
             AND s.authority_binding=c.versioned_activation_digest
             AND c.enterprise_contract_id IS NULL AND c.paid_subscription_id IS NULL AND c.paid_security_epoch IS NULL)
        OR (s.authority_kind='legacy_flex'
             AND s.authority_binding=c.paid_subscription_id::text||':'||c.paid_security_epoch::text
             AND c.enterprise_contract_id IS NULL AND c.versioned_purchase_id IS NULL AND c.versioned_activation_digest IS NULL);
   EXCEPTION WHEN no_data_found OR too_many_rows THEN CONTINUE;
   END;
   deadline:=least(scope.authority_until,c.expires_at,c.certificate_expires_at,c.config_expires_at,
                   clock_timestamp()+interval '90 seconds');
   IF deadline<=clock_timestamp() THEN CONTINUE; END IF;
   RETURN QUERY SELECT c.id,decode(c.external_digest,'hex'),decode(c.internal_digest,'hex'),
     decode(c.certificate_fingerprint,'hex'),c.generation,
     scope.authority_kind,scope.authority_id,scope.authority_binding,
     sha256(convert_to(jsonb_build_object('credential',c.id,'workspace',workspace,'project',tenant,
       'environment',c.environment,'generation',c.generation,'external',c.external_digest,'internal',c.internal_digest,
       'leaf',c.certificate_fingerprint,'certificate_expires_at',c.certificate_expires_at,'expires_at',c.expires_at,
       'authority_kind',scope.authority_kind,'authority_id',scope.authority_id,'authority_binding',scope.authority_binding
     )::text,'UTF8')),deadline;
 END LOOP;
END;
$source$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_inbound_source_terms(uuid,uuid,uuid,text,uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.publish_versioned_mtls_inbound(
 requested_target uuid,manifest text,tenant uuid,expected_generation bigint)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $publish$
DECLARE pin record; workspace uuid; p hookstride_data.projects%ROWTYPE; observed record;
        count_rows integer:=0; seen uuid[]:='{}'; deadline timestamptz;
BEGIN
 SELECT * INTO pin FROM hookstride_data.versioned_mtls_inbound_role_state('mtls_inbound_publisher');
 IF pin.target_id IS DISTINCT FROM requested_target OR pin.runtime_manifest_digest IS DISTINCT FROM manifest
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS publisher target differs'; END IF;
 SELECT b.workspace_id INTO workspace FROM hookstride_data.workspace_intake_projects b WHERE b.project_id=tenant;
 IF workspace IS NULL OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||workspace::text,0))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS scope busy'; END IF;
 SELECT * INTO p FROM hookstride_data.projects WHERE id=tenant AND active AND environment='production'
   AND versioned_delivery_target_id=requested_target AND versioned_billing_target_id=requested_target
   AND config_generation=expected_generation AND config_expires_at>clock_timestamp() FOR UPDATE NOWAIT;
 IF NOT FOUND OR NOT hookstride_data.versioned_delivery_configuration_fresh(tenant,false)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS source config unavailable'; END IF;
 IF (SELECT count(*) FROM (SELECT 1 FROM public.destinations_inboundmtlscredential c
       WHERE c.project_id=tenant AND c.account_id=workspace AND c.environment='production'
         AND c.revoked_at IS NULL AND c.expires_at>clock_timestamp() LIMIT 11) active_source)>10
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS source inventory exceeds bounds'; END IF;
 FOR observed IN SELECT * FROM hookstride_data.versioned_mtls_inbound_source_terms(
   tenant,workspace,requested_target,manifest,NULL)
 LOOP
   deadline:=least(pin.commissioning_until,observed.authority_until);
   IF deadline<=clock_timestamp() THEN CONTINUE; END IF;
   INSERT INTO hookstride_data.versioned_mtls_inbound_binding
   VALUES(observed.external_digest,observed.internal_digest,observed.certificate_fingerprint,
      observed.credential_id,observed.generation,workspace,tenant,requested_target,manifest,
      observed.authority_kind,observed.authority_id,observed.authority_binding,observed.source_digest,
      session_user::regrole::oid,deadline,NULL)
   ON CONFLICT(external_digest) DO UPDATE SET expires_at=EXCLUDED.expires_at,revoked_at=NULL,publisher_login=EXCLUDED.publisher_login
   WHERE (versioned_mtls_inbound_binding.internal_digest,versioned_mtls_inbound_binding.certificate_fingerprint,
          versioned_mtls_inbound_binding.credential_id,versioned_mtls_inbound_binding.generation,
          versioned_mtls_inbound_binding.workspace_id,versioned_mtls_inbound_binding.project_id,
          versioned_mtls_inbound_binding.target_id,versioned_mtls_inbound_binding.runtime_manifest_digest,
          versioned_mtls_inbound_binding.authority_kind,versioned_mtls_inbound_binding.authority_id,
          versioned_mtls_inbound_binding.authority_binding,versioned_mtls_inbound_binding.source_digest)
      IS NOT DISTINCT FROM (EXCLUDED.internal_digest,EXCLUDED.certificate_fingerprint,EXCLUDED.credential_id,
          EXCLUDED.generation,EXCLUDED.workspace_id,EXCLUDED.project_id,EXCLUDED.target_id,EXCLUDED.runtime_manifest_digest,
          EXCLUDED.authority_kind,EXCLUDED.authority_id,EXCLUDED.authority_binding,EXCLUDED.source_digest);
   IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS audience lineage differs'; END IF;
   seen:=array_append(seen,observed.generation); count_rows:=count_rows+1;
 END LOOP;
 UPDATE hookstride_data.versioned_mtls_inbound_binding SET revoked_at=clock_timestamp()
 WHERE project_id=tenant AND workspace_id=workspace AND target_id=requested_target
   AND runtime_manifest_digest=manifest AND revoked_at IS NULL AND NOT(generation=ANY(seen));
 WITH expired AS (SELECT proof_digest FROM hookstride_data.versioned_mtls_listener_receipt
   WHERE project_id=tenant AND workspace_id=workspace AND target_id=requested_target
     AND expires_at<=clock_timestamp() ORDER BY expires_at LIMIT 100 FOR UPDATE SKIP LOCKED)
 DELETE FROM hookstride_data.versioned_mtls_listener_receipt r USING expired WHERE r.proof_digest=expired.proof_digest;
 RETURN count_rows;
END;
$publish$;
REVOKE ALL ON FUNCTION hookstride_data.publish_versioned_mtls_inbound(uuid,text,uuid,bigint) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_mtls_current_binding(external_key bytea,fingerprint bytea,target uuid,manifest text)
RETURNS SETOF hookstride_data.versioned_mtls_inbound_binding
LANGUAGE plpgsql SET search_path=pg_catalog AS $binding$
DECLARE binding hookstride_data.versioned_mtls_inbound_binding%ROWTYPE; source record;
BEGIN
 IF external_key IS NULL OR octet_length(external_key)<>32 OR fingerprint IS NULL OR octet_length(fingerprint)<>32
 THEN RETURN; END IF;
 SELECT b.* INTO binding FROM hookstride_data.versioned_mtls_inbound_binding b
 JOIN hookstride_data.versioned_billing_role_commission c ON c.kind='mtls_inbound_publisher'
   AND c.login_oid=b.publisher_login AND c.target_id=b.target_id AND c.runtime_manifest_digest=b.runtime_manifest_digest
 WHERE b.external_digest=external_key AND b.certificate_fingerprint=fingerprint
   AND b.target_id=target AND b.runtime_manifest_digest=manifest AND b.revoked_at IS NULL AND b.expires_at>clock_timestamp()
   AND c.commissioning_until>clock_timestamp() AND c.commissioning_until>=b.expires_at
   AND hookstride_data.versioned_billing_exact_role(b.publisher_login,ARRAY[
       to_regprocedure('hookstride_data.publish_versioned_mtls_inbound(uuid,text,uuid,bigint)')::oid,
       to_regprocedure('hookstride_data.versioned_mtls_inbound_role_state(text)')::oid,
       to_regprocedure('hookstride_data.versioned_billing_connection_identity()')::oid])
 FOR SHARE OF b,c NOWAIT;
 IF NOT FOUND THEN RETURN; END IF;
 SELECT * INTO source FROM hookstride_data.versioned_mtls_inbound_source_terms(
   binding.project_id,binding.workspace_id,target,manifest,binding.generation);
 IF NOT FOUND OR (binding.credential_id,binding.external_digest,binding.internal_digest,binding.certificate_fingerprint,
        binding.generation,binding.authority_kind,binding.authority_id,binding.authority_binding,binding.source_digest)
   IS DISTINCT FROM (source.credential_id,source.external_digest,source.internal_digest,source.certificate_fingerprint,
        source.generation,source.authority_kind,source.authority_id,source.authority_binding,source.source_digest)
   OR binding.expires_at>source.authority_until OR binding.expires_at<=clock_timestamp()
 THEN RETURN; END IF;
 RETURN NEXT binding;
END;
$binding$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_current_binding(bytea,bytea,uuid,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.lookup_versioned_mtls_binding(external_key bytea,fingerprint bytea)
RETURNS TABLE(internal_digest bytea,workspace_id text,project_id text,environment text,generation text,proof bytea)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $lookup$
DECLARE pin record; binding hookstride_data.versioned_mtls_inbound_binding%ROWTYPE; nonce bytea; observed_at timestamptz;
BEGIN
 SELECT * INTO pin FROM hookstride_data.versioned_mtls_inbound_role_state('mtls_listener');
 -- Serialize bounded nonce issuance by the exact digest, not by asserted project.
 IF external_key IS NULL OR octet_length(external_key)<>32 OR fingerprint IS NULL OR octet_length(fingerprint)<>32
   OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-mtls-listener:'||encode(external_key,'hex'),0))
 THEN RETURN; END IF;
 SELECT * INTO binding FROM hookstride_data.versioned_mtls_current_binding(external_key,fingerprint,pin.target_id,pin.runtime_manifest_digest);
 IF NOT FOUND THEN RETURN; END IF;
 DELETE FROM hookstride_data.versioned_mtls_listener_receipt r WHERE r.generation=binding.generation AND r.expires_at<=clock_timestamp();
 IF (SELECT count(*) FROM (SELECT 1 FROM hookstride_data.versioned_mtls_listener_receipt r
       WHERE r.generation=binding.generation AND r.expires_at>clock_timestamp() LIMIT 32) active_receipts)>=32
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS handoff busy'; END IF;
 nonce:=uuid_send(gen_random_uuid())||uuid_send(gen_random_uuid());
 observed_at:=clock_timestamp();
 IF least(pin.commissioning_until,binding.expires_at)<=observed_at THEN RETURN; END IF;
 INSERT INTO hookstride_data.versioned_mtls_listener_receipt
 VALUES(sha256(nonce),binding.external_digest,binding.internal_digest,binding.certificate_fingerprint,binding.generation,
        binding.workspace_id,binding.project_id,binding.target_id,binding.runtime_manifest_digest,
        session_user::regrole::oid,least(pin.commissioning_until,binding.expires_at,observed_at+interval '10 seconds'),observed_at);
 RETURN QUERY SELECT binding.internal_digest,binding.workspace_id::text,binding.project_id::text,
   'production'::text,binding.generation::text,nonce;
END;
$lookup$;
REVOKE ALL ON FUNCTION hookstride_data.lookup_versioned_mtls_binding(bytea,bytea) FROM PUBLIC;

-- The writer consumes an opaque listener-only proof after exact current
-- identity/scope recheck. The digest is not a normal API key.
CREATE FUNCTION hookstride_data.versioned_mtls_writer_receipt(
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
     to_regprocedure('hookstride_data.lookup_versioned_mtls_binding(bytea,bytea)')::oid])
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

CREATE FUNCTION hookstride_data.versioned_mtls_assert_marker(key_digest bytea,expected_project uuid DEFAULT NULL)
RETURNS TABLE(project_id uuid,workspace_id uuid,target_id uuid,runtime_manifest_digest text,authority_until timestamptz)
LANGUAGE plpgsql SET search_path=pg_catalog AS $marker$
DECLARE marker hookstride_data.versioned_mtls_acceptance_marker%ROWTYPE; observed record;
BEGIN
 SELECT * INTO marker FROM hookstride_data.versioned_mtls_acceptance_marker m
 WHERE m.transaction_id=pg_current_xact_id() AND m.writer_login=session_user::regrole::oid
   AND m.internal_digest=key_digest AND (expected_project IS NULL OR m.project_id=expected_project)
 FOR SHARE NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid mTLS event scope'; END IF;
 SELECT * INTO observed FROM hookstride_data.versioned_mtls_writer_receipt(
   marker.proof_digest,marker.external_digest,marker.certificate_fingerprint,marker.internal_digest,
   marker.workspace_id,marker.project_id,'production',marker.generation);
 IF NOT FOUND OR (observed.project_id,observed.workspace_id,observed.target_id,observed.runtime_manifest_digest)
     IS DISTINCT FROM (marker.project_id,marker.workspace_id,marker.target_id,marker.runtime_manifest_digest)
   OR observed.authority_until<=clock_timestamp()
 THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid mTLS event scope'; END IF;
 RETURN QUERY SELECT observed.project_id,observed.workspace_id,observed.target_id,observed.runtime_manifest_digest,observed.authority_until;
END;
$marker$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_assert_marker(bytea,uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.verify_versioned_mtls_marker_consumed()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $marker$
BEGIN
 IF EXISTS(SELECT FROM hookstride_data.versioned_mtls_acceptance_marker m
     WHERE m.transaction_id=NEW.transaction_id)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='unconsumed mTLS acceptance marker'; END IF;
 RETURN NULL;
END;
$marker$;
REVOKE ALL ON FUNCTION hookstride_data.verify_versioned_mtls_marker_consumed() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER versioned_mtls_acceptance_marker_consumed AFTER INSERT
 ON hookstride_data.versioned_mtls_acceptance_marker DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.verify_versioned_mtls_marker_consumed();

CREATE FUNCTION hookstride_data.versioned_mtls_request_token(
 raw_proof bytea,external_key bytea,fingerprint bytea,internal_key bytea,
 workspace uuid,tenant uuid,environment_name text,binding_generation uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $rate$
DECLARE observed record; next_token timestamptz;
BEGIN
 IF raw_proof IS NULL OR octet_length(raw_proof)<>32 THEN
   RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid mTLS event scope'; END IF;
 SELECT * INTO observed FROM hookstride_data.versioned_mtls_writer_receipt(
   sha256(raw_proof),external_key,fingerprint,internal_key,workspace,tenant,environment_name,binding_generation);
 IF observed.authority_until<=clock_timestamp() THEN
   RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid mTLS event scope'; END IF;
 -- Same fixed project GCRA as the established isolated mTLS listener.
 INSERT INTO hookstride_data.project_request_buckets(project_id,next_at)
 VALUES(tenant,statement_timestamp()+interval '100 milliseconds')
 ON CONFLICT(project_id) DO UPDATE SET
   next_at=greatest(project_request_buckets.next_at,EXCLUDED.next_at-interval '100 milliseconds')+interval '100 milliseconds'
 WHERE project_request_buckets.next_at<=EXCLUDED.next_at-interval '100 milliseconds'+59*interval '100 milliseconds'
 RETURNING project_request_buckets.next_at INTO next_token;
 RETURN FOUND;
END;
$rate$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_request_token(bytea,bytea,bytea,bytea,uuid,uuid,text,uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_mtls_accept_outbound(
 raw_proof bytea,external_key bytea,fingerprint bytea,internal_key bytea,
 workspace uuid,tenant uuid,environment_name text,binding_generation uuid,
 request_scope text,request_key text,canonical_json text,raw_payloads jsonb,allow_hold boolean)
RETURNS TABLE(result jsonb,duplicate boolean,accepted_at timestamptz,replay_payload jsonb)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $accept$
DECLARE observed record; accepted record; proof_hash bytea;
BEGIN
 IF raw_proof IS NULL OR octet_length(raw_proof)<>32 THEN
   RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid mTLS event scope'; END IF;
 proof_hash:=sha256(raw_proof);
 SELECT * INTO observed FROM hookstride_data.versioned_mtls_writer_receipt(
   proof_hash,external_key,fingerprint,internal_key,workspace,tenant,environment_name,binding_generation);
 IF observed.authority_until<=clock_timestamp() THEN
   RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid mTLS event scope'; END IF;
 INSERT INTO hookstride_data.versioned_mtls_acceptance_marker
 VALUES(pg_current_xact_id(),proof_hash,session_user::regrole::oid,external_key,internal_key,fingerprint,
   binding_generation,workspace,tenant,observed.target_id,observed.runtime_manifest_digest);
 SELECT * INTO STRICT accepted FROM hookstride_data.event_plan_accept_outbound(
   internal_key,request_scope,request_key,canonical_json,raw_payloads,NULL,allow_hold);
 -- Fresh exact scope after all normal receipt, event, hold and funding guards.
 PERFORM hookstride_data.versioned_mtls_assert_marker(internal_key,tenant);
 DELETE FROM hookstride_data.versioned_mtls_acceptance_marker m
 WHERE m.transaction_id=pg_current_xact_id() AND m.proof_digest=proof_hash;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS acceptance marker unavailable'; END IF;
 DELETE FROM hookstride_data.versioned_mtls_listener_receipt r WHERE r.proof_digest=proof_hash;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS listener proof unavailable'; END IF;
 RETURN QUERY SELECT accepted.result,accepted.duplicate,accepted.accepted_at,NULL::jsonb;
END;
$accept$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_accept_outbound(bytea,bytea,bytea,bytea,uuid,uuid,text,uuid,text,text,text,jsonb,boolean) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_accept_outbound(
    key_digest bytea, request_scope text, request_key text,
    canonical_json text, raw_payloads jsonb, requested_replay uuid, allow_hold boolean DEFAULT false
) RETURNS TABLE(result jsonb, duplicate boolean, accepted_at timestamptz, replay_payload jsonb)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $outbound$
DECLARE
    role_pin hookstride_data.event_plan_outbound_runtime%ROWTYPE;
    mtls_mode boolean:=false;
    mtls_marker record;
    caller oid;
    tenant uuid;
    workspace uuid;
    target uuid;
    input jsonb;
    item jsonb;
    endpoint uuid;
    original text;
    fingerprint bytea;
    prior_fingerprint bytea;
    new_event uuid;
    transport text;
    queue_kind text;
    locked_item jsonb;
    can_read boolean;
    replay_body jsonb;
    replay_type text;
    replay_status text;
    acceptance_kind text := 'outbound';
    expected_count integer;
    older_waiting boolean:=false;
    has_event_plan boolean; has_custom boolean:=false; custom_pin_valid boolean:=false;
    internal_scope text;
    internal_key text;
    output jsonb := '[]'::jsonb;
BEGIN
    SELECT oid INTO caller FROM pg_roles
    WHERE rolname=session_user AND rolcanlogin AND NOT rolsuper AND NOT rolbypassrls
      AND NOT rolinherit AND NOT rolcreaterole AND NOT rolcreatedb AND NOT rolreplication
      AND (rolvaliduntil IS NULL OR rolvaliduntil>clock_timestamp());
    mtls_mode:=EXISTS(SELECT FROM hookstride_data.versioned_mtls_acceptance_marker marker_row
       WHERE marker_row.transaction_id=pg_current_xact_id() AND marker_row.writer_login=caller);
    IF mtls_mode THEN
        IF caller IS NULL OR requested_replay IS NOT NULL THEN
           RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid mTLS event scope'; END IF;
        SELECT * INTO mtls_marker FROM hookstride_data.versioned_mtls_assert_marker(key_digest,NULL);
        role_pin.singleton:=true;
        role_pin.login_oid:=caller;
        role_pin.target_id:=mtls_marker.target_id;
        role_pin.runtime_manifest_digest:=mtls_marker.runtime_manifest_digest;
        role_pin.authority_until:=mtls_marker.authority_until;
    ELSE
        SELECT * INTO role_pin FROM hookstride_data.event_plan_outbound_runtime
        WHERE singleton AND login_oid=caller FOR SHARE NOWAIT;
        IF NOT FOUND OR caller IS NULL OR current_setting('role',true) IS DISTINCT FROM 'none'
           OR role_pin.authority_until<=clock_timestamp()
           OR role_pin.authority_until>clock_timestamp()+interval '120 seconds'
           OR pg_has_role(caller,current_user::regrole::oid,'MEMBER')
           OR pg_has_role(caller,'pg_read_all_data'::regrole::oid,'MEMBER')
           OR pg_has_role(caller,'pg_write_all_data'::regrole::oid,'MEMBER')
           OR EXISTS(SELECT FROM pg_auth_members WHERE member=caller OR roleid=caller)
           OR has_database_privilege(caller,current_database(),'CREATE,CONNECT WITH GRANT OPTION,TEMP WITH GRANT OPTION')
           OR EXISTS(SELECT FROM pg_namespace n WHERE n.nspname NOT IN('pg_catalog','information_schema')
               AND n.nspname !~ '^pg_(toast|temp)(_|$)'
               AND has_schema_privilege(caller,n.oid,'CREATE,USAGE WITH GRANT OPTION'))
           OR coalesce(has_function_privilege(caller,to_regprocedure('hookstride_data.versioned_billing_connection_identity()')::oid,
               'EXECUTE WITH GRANT OPTION'),false)
           OR coalesce(has_function_privilege(caller,to_regprocedure('hookstride_data.versioned_billing_role_heartbeat(text,uuid,text)')::oid,
               'EXECUTE WITH GRANT OPTION'),false)
           OR has_function_privilege(caller,
               'hookstride_data.event_plan_accept_outbound(bytea,text,text,text,jsonb,uuid,boolean)'::regprocedure::oid,
               'EXECUTE WITH GRANT OPTION')
           OR EXISTS(
               SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
               WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname !~ '^pg_(toast|temp)(_|$)'
                                AND c.relkind IN('r','p','v','m','f')
                 THEN has_table_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                      OR has_any_column_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,REFERENCES')
                 ELSE false END
           )
           OR EXISTS(
               SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
               WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname !~ '^pg_(toast|temp)(_|$)' AND c.relkind='S'
                   THEN has_sequence_privilege(caller,c.oid,'SELECT,USAGE,UPDATE') ELSE false END
           )
           OR EXISTS(
               SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
               WHERE n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname !~ '^pg_(toast|temp)(_|$)'
                 AND p.oid<>'hookstride_data.event_plan_accept_outbound(bytea,text,text,text,jsonb,uuid,boolean)'::regprocedure::oid
                 AND p.oid IS DISTINCT FROM to_regprocedure('hookstride_data.versioned_billing_role_heartbeat(text,uuid,text)')::oid
                 AND p.oid IS DISTINCT FROM to_regprocedure('hookstride_data.versioned_billing_connection_identity()')::oid
                 AND ((p.prosecdef AND has_function_privilege(caller,p.oid,'EXECUTE'))
                      OR EXISTS(SELECT FROM aclexplode(p.proacl) a WHERE a.grantee=caller))
           )
        THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned runtime unavailable';
        END IF;
    END IF;
    IF to_regprocedure('hookstride_data.versioned_billing_connection_identity()') IS NOT NULL THEN
        EXECUTE 'SELECT * FROM hookstride_data.versioned_billing_connection_identity()';
    END IF;
    SELECT id INTO target FROM hookstride_data.workspace_escrow_authority WHERE singleton;
    IF target IS DISTINCT FROM role_pin.target_id THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned target unavailable';
    END IF;
    IF key_digest IS NULL OR octet_length(key_digest)<>32 THEN
        RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid event scope';
    END IF;
    IF mtls_mode THEN
        tenant:=mtls_marker.project_id;
        workspace:=mtls_marker.workspace_id;
        can_read:=false;
        PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||workspace::text,0));
        PERFORM hookstride_data.versioned_mtls_assert_marker(key_digest,tenant);
    ELSE
        -- Discover, acquire the common lock, then independently recheck exact
        -- identity and scope under source and target locks using the real clock.
        SELECT k.project_id,b.workspace_id INTO tenant,workspace
        FROM hookstride_data.api_keys k
        JOIN hookstride_data.workspace_intake_projects b ON b.project_id=k.project_id
        WHERE k.digest=key_digest;
        IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid event scope';
        END IF;
        PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||workspace::text,0));
        SELECT hookstride_data.key_scope_allowed(k.scopes,'events:read') INTO can_read
        FROM hookstride_data.api_keys k
        JOIN hookstride_data.projects p ON p.id=k.project_id
        JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
        JOIN public.webhooks_project s ON s.id=p.id
        JOIN public.webhooks_account a ON a.id=s.account_id
        WHERE k.digest=key_digest AND k.project_id=tenant AND b.workspace_id=workspace
          AND s.account_id=workspace AND p.environment='production' AND s.environment='production'
          AND p.active AND s.is_active AND a.is_active AND k.revoked_at IS NULL
          AND hookstride_data.key_scope_allowed(k.scopes,
              CASE WHEN requested_replay IS NULL THEN 'events:write' ELSE 'events:replay' END)
          AND p.config_expires_at>clock_timestamp()
          AND (k.expires_at IS NULL OR k.expires_at>clock_timestamp())
        FOR SHARE OF k,p,b,s,a NOWAIT;
        IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid event scope';
        END IF;
        IF to_regclass('hookstride_data.versioned_billing_router_runtime') IS NOT NULL THEN
            PERFORM hookstride_data.versioned_billing_assert_source_key(key_digest,tenant,
                CASE WHEN requested_replay IS NULL THEN 'events:write' ELSE 'events:replay' END);
        END IF;
    END IF;
    IF role_pin.authority_until<=clock_timestamp() THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned runtime unavailable';
    END IF;
    IF requested_replay IS NOT NULL THEN
        IF canonical_json IS NOT NULL OR raw_payloads IS NOT NULL
           OR request_scope IS DISTINCT FROM 'replay:'||requested_replay::text
           OR request_key IS NULL OR char_length(request_key)>255 OR request_key<>btrim(request_key)
        THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid replay request';
        END IF;
        acceptance_kind:='manual_replay';
        fingerprint:=sha256(convert_to(request_scope,'UTF8'));
    ELSE
        IF canonical_json IS NULL OR octet_length(canonical_json)>25*(262144+1024)
           OR jsonb_typeof(raw_payloads) IS DISTINCT FROM 'object'
           OR request_scope IS NULL OR request_key IS NULL OR char_length(request_key)>255
           OR request_key<>btrim(request_key)
        THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid event request';
        END IF;
        input:=canonical_json::jsonb;
        IF jsonb_typeof(input) IS DISTINCT FROM 'array' THEN
            RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid event request';
        END IF;
        expected_count:=jsonb_array_length(input);
        IF expected_count NOT BETWEEN 1 AND 25
           OR (request_scope='fanout' AND (expected_count<2 OR request_key=''))
           OR (request_scope<>'fanout' AND (
               expected_count<>1 OR request_scope IS DISTINCT FROM input->0->>'endpoint'))
           OR (SELECT count(*) FROM jsonb_object_keys(raw_payloads))<>expected_count
           OR (SELECT count(DISTINCT value->>'endpoint') FROM jsonb_array_elements(input))
              <>expected_count
        THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid event destination set';
        END IF;
        -- The canonical digest is precisely the existing Go receipt fingerprint.
        -- Original UTF-8 body strings are transient: compute bytes in PostgreSQL,
        -- reject mismatches, and retain only canonical payload + numeric evidence.
        FOR item IN SELECT value FROM jsonb_array_elements(input) ORDER BY value->>'endpoint' LOOP
            IF jsonb_typeof(item) IS DISTINCT FROM 'object'
               OR item->>'endpoint' IS NULL
               OR item->>'endpoint' !~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
               OR jsonb_typeof(item->'event_type') IS DISTINCT FROM 'string'
               OR (item->>'event_type') COLLATE "C" !~ '^[ -~]{1,160}$'
               OR (SELECT count(*) FROM jsonb_object_keys(item))<>3
               OR NOT item ? 'payload'
               OR jsonb_typeof(raw_payloads->(item->>'endpoint')) IS DISTINCT FROM 'string'
            THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid event request';
            END IF;
            original:=raw_payloads->>(item->>'endpoint');
            IF octet_length(original) NOT BETWEEN 1 AND 262144
               OR original::jsonb IS DISTINCT FROM item->'payload'
            THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid measured event payload';
            END IF;
        END LOOP;
        fingerprint:=sha256(convert_to(canonical_json,'UTF8'));
    END IF;
    -- Return an existing exact receipt before any new meter or destination
    -- action. Legacy-funded historical receipts are never charged again.
    IF request_key<>'' THEN
        INSERT INTO hookstride_data.acceptance_receipts
            (project_id,scope,idempotency_key,fingerprint)
        VALUES (tenant,request_scope,request_key,fingerprint)
        ON CONFLICT DO NOTHING;
        IF NOT FOUND THEN
            SELECT r.fingerprint,r.result INTO prior_fingerprint,output
            FROM hookstride_data.acceptance_receipts r
            WHERE r.project_id=tenant AND r.scope=request_scope AND r.idempotency_key=request_key;
            IF prior_fingerprint IS DISTINCT FROM fingerprint THEN
                RAISE EXCEPTION USING ERRCODE='HS409',MESSAGE='idempotency differs';
            END IF;
            IF jsonb_typeof(output) IS DISTINCT FROM 'array' OR jsonb_array_length(output)=0 THEN
                RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='receipt unavailable';
            END IF;
            IF role_pin.authority_until<=clock_timestamp()
               OR (NOT mtls_mode AND NOT EXISTS(SELECT FROM hookstride_data.api_keys k
                   WHERE k.digest=key_digest AND k.project_id=tenant AND k.revoked_at IS NULL
                     AND (k.expires_at IS NULL OR k.expires_at>clock_timestamp()))))
               OR NOT EXISTS(SELECT FROM hookstride_data.projects p
                   WHERE p.id=tenant AND p.active AND p.config_expires_at>clock_timestamp())
            THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned authority expired';
            END IF;
            IF mtls_mode THEN
                PERFORM hookstride_data.versioned_mtls_assert_marker(key_digest,tenant);
            ELSIF to_regclass('hookstride_data.versioned_billing_router_runtime') IS NOT NULL THEN
                PERFORM hookstride_data.versioned_billing_assert_source_key(key_digest,tenant,
                    CASE WHEN requested_replay IS NULL THEN 'events:write' ELSE 'events:replay' END);
            END IF;
            RETURN QUERY SELECT output,true,clock_timestamp(),NULL::jsonb;
            RETURN;
        END IF;
    END IF;
    IF requested_replay IS NOT NULL THEN
        -- Existing manual replay contract: exact original project/HTTP
        -- destination and terminal status. A replay-only key receives no
        -- original payload; SQL works from the retained canonical event.
        SELECT e.payload,e.destination_id,e.event_type,e.status,d.transport
        INTO replay_body,endpoint,replay_type,replay_status,transport
        FROM hookstride_data.events e JOIN hookstride_data.destinations d
          ON d.project_id=e.project_id AND d.id=e.destination_id
        WHERE e.project_id=tenant AND e.id=requested_replay
        FOR SHARE OF e,d NOWAIT;
        IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HS404',MESSAGE='event unavailable';
        END IF;
        IF transport<>'http' OR replay_status NOT IN('delivered','failed') THEN
            RAISE EXCEPTION USING ERRCODE='HSR09',MESSAGE='event not replayable';
        END IF;
        IF octet_length(replay_body::text)>262144 THEN
            RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='stored replay payload exceeds limit';
        END IF;
        input:=jsonb_build_array(jsonb_build_object(
            'endpoint',endpoint,'event_type',replay_type,'payload',replay_body));
        raw_payloads:=jsonb_build_object(endpoint::text,replay_body::text);
    END IF;
    -- Select exactly one existing versioned financial authority, never a
    -- workspace flag or fallback to the legacy monthly meter. An unsealed
    -- Custom preparation/period excludes EventPlan, even if stale.
    SELECT EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots l
                  WHERE l.workspace_id=workspace AND l.sealed_at IS NULL)
      INTO has_event_plan;
    IF to_regclass('hookstride_data.custom_period_grants') IS NOT NULL THEN
        EXECUTE 'SELECT EXISTS(SELECT FROM hookstride_data.custom_period_grants g
                     WHERE g.workspace_id=$1 AND g.sealed_at IS NULL),
                 EXISTS(SELECT FROM hookstride_data.custom_period_grants g
                     JOIN hookstride_data.custom_period_current_projects gp ON gp.period_id=g.period_id
                       AND gp.workspace_id=g.workspace_id
                     WHERE g.workspace_id=$1 AND g.target_id=$2 AND gp.project_id=$3
                       AND g.runtime_manifest_digest=$4 AND g.sealed_at IS NULL
                       AND g.published_at=g.starts_at AND g.starts_at<=clock_timestamp()
                       AND g.ends_at>clock_timestamp() AND g.authority_until>clock_timestamp())'
          INTO has_custom,custom_pin_valid USING workspace,target,tenant,role_pin.runtime_manifest_digest;
    END IF;
    IF has_custom=has_event_plan THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned exclusive authority unavailable';
    END IF;
    IF has_custom THEN
        IF NOT custom_pin_valid OR
           to_regprocedure('hookstride_data.custom_debit_outbound(uuid,uuid,text,text,bytea,integer)') IS NULL THEN
            RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom authority unavailable';
        END IF;
    ELSIF NOT EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots l
                  WHERE l.workspace_id=workspace AND l.target_id=target AND l.sealed_at IS NULL)
       OR EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots l
                 WHERE l.workspace_id=workspace AND l.sealed_at IS NULL
                   AND (l.target_id<>target OR l.runtime_manifest_digest<>role_pin.runtime_manifest_digest))
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned authority unavailable';
    END IF;
    -- Lock each destination in deterministic order before accepting any event.
    FOR item IN SELECT value FROM jsonb_array_elements(input) ORDER BY value->>'endpoint' LOOP
        endpoint:=(item->>'endpoint')::uuid;
        SELECT d.transport INTO transport FROM hookstride_data.destinations d
        WHERE d.project_id=tenant AND d.id=endpoint AND d.active FOR SHARE NOWAIT;
        IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HS400',MESSAGE='destination unavailable';
        END IF;
        IF transport='polling' AND requested_replay IS NULL THEN
            PERFORM hookstride_data.assert_event_plan_polling(
                tenant,endpoint,target,role_pin.runtime_manifest_digest,true);
            PERFORM 1 FROM hookstride_data.polling_streams
            WHERE project_id=tenant AND destination_id=endpoint FOR UPDATE NOWAIT;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='polling stream unavailable';
            END IF;
        ELSIF transport<>'http' THEN
            RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned transport unavailable';
        END IF;
    END LOOP;
    -- Event/outbox and canonical acceptance receipt precede the meter;
    -- every change is still part of one indivisible statement transaction.
    BEGIN
    older_waiting:=hookstride_data.event_plan_older_hold_waiting(
        workspace,target,role_pin.runtime_manifest_digest);
    IF older_waiting THEN
        RAISE EXCEPTION USING ERRCODE='HS429',MESSAGE='older held events have funding priority';
    END IF;
    accepted_at:=clock_timestamp();
    FOR item IN SELECT value FROM jsonb_array_elements(input) ORDER BY value->>'endpoint' LOOP
        endpoint:=(item->>'endpoint')::uuid;
        new_event:=gen_random_uuid();
        INSERT INTO hookstride_data.events
            (id,project_id,destination_id,event_type,payload,idempotency_key,created_at,replayed_from)
        VALUES(new_event,tenant,endpoint,item->>'event_type',item->'payload',
               nullif(request_key,''),accepted_at,requested_replay);
        SELECT d.transport INTO queue_kind FROM hookstride_data.destinations d
        WHERE d.project_id=tenant AND d.id=endpoint;
        IF queue_kind='polling' THEN
            IF hookstride_data.publish_polling_item(tenant,endpoint,new_event)<=0 THEN
                RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='polling position unavailable';
            END IF;
        ELSE
            INSERT INTO hookstride_data.delivery_outbox(event_id,scope_project,scope_destination)
            VALUES(new_event,tenant,endpoint);
        END IF;
        output:=output||jsonb_build_array(jsonb_build_object(
            'id',new_event,'endpoint',endpoint,'event_type',item->>'event_type','status','pending',
            'replayed_from',requested_replay
        ));
    END LOOP;
    IF request_key<>'' THEN
        UPDATE hookstride_data.acceptance_receipts r SET result=output
        WHERE r.project_id=tenant AND r.scope=request_scope AND r.idempotency_key=request_key;
        IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='receipt unavailable';
        END IF;
    ELSE
        -- The ordinary single endpoint allows no client idempotency key.
        -- Preserve that behavior while tying its internal receipt to the
        -- server-generated event. This scope is never accepted from HTTP.
        INSERT INTO hookstride_data.acceptance_receipts
            (project_id,scope,idempotency_key,fingerprint,result)
        VALUES (tenant,CASE WHEN requested_replay IS NULL THEN 'versioned-outbound'
                            ELSE 'versioned-replay' END,new_event::text,fingerprint,output);
    END IF;
    IF mtls_mode THEN
        PERFORM hookstride_data.versioned_mtls_assert_marker(key_digest,tenant);
    ELSIF to_regclass('hookstride_data.versioned_billing_router_runtime') IS NOT NULL THEN
        PERFORM hookstride_data.versioned_billing_assert_source_key(key_digest,tenant,
            CASE WHEN requested_replay IS NULL THEN 'events:write' ELSE 'events:replay' END);
    END IF;
    FOR locked_item IN SELECT value FROM jsonb_array_elements(output) LOOP
        endpoint:=(locked_item->>'endpoint')::uuid;
        new_event:=(locked_item->>'id')::uuid;
        original:=raw_payloads->>endpoint::text;
        IF role_pin.authority_until<=clock_timestamp() THEN
            RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned runtime unavailable';
        END IF;
        internal_scope:=CASE WHEN request_key<>'' THEN request_scope
                             WHEN requested_replay IS NULL THEN 'versioned-outbound'
                             ELSE 'versioned-replay' END;
        internal_key:=CASE WHEN request_key='' THEN new_event::text ELSE request_key END;
        SELECT d.transport INTO queue_kind FROM hookstride_data.destinations d
        WHERE d.project_id=tenant AND d.id=endpoint;
        INSERT INTO hookstride_data.versioned_outbound_acceptance_witness
            (event_id,workspace_id,project_id,destination_id,target_id,queue_kind,receipt_scope,
             receipt_key,receipt_fingerprint,raw_payload_bytes,acceptance_kind,replayed_from)
        VALUES(new_event,workspace,tenant,endpoint,target,queue_kind,internal_scope,internal_key,
               fingerprint,octet_length(original),acceptance_kind,requested_replay);
        IF has_custom THEN
            EXECUTE 'SELECT hookstride_data.custom_debit_outbound($1,$2,$3,$4,$5,$6)'
                USING tenant,new_event,internal_scope,internal_key,fingerprint,octet_length(original);
        ELSE
            PERFORM hookstride_data.event_plan_debit_outbound(
                tenant,new_event,internal_scope,internal_key,fingerprint,octet_length(original));
        END IF;
        DELETE FROM hookstride_data.versioned_outbound_acceptance_witness WHERE event_id=new_event;
        IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='meter witness unavailable';
        END IF;
    END LOOP;
    EXCEPTION WHEN SQLSTATE 'HS429' THEN
        IF allow_hold IS DISTINCT FROM true OR requested_replay IS NOT NULL THEN RAISE; END IF;
        SELECT h.result,h.accepted_at INTO output,accepted_at
        FROM hookstride_data.event_plan_hold_outbound(
            workspace,tenant,target,role_pin.runtime_manifest_digest,request_scope,request_key,
            canonical_json,raw_payloads,older_waiting) h;
    END;
    IF role_pin.authority_until<=clock_timestamp()
       OR (NOT mtls_mode AND NOT EXISTS(SELECT FROM hookstride_data.api_keys k
                     WHERE k.digest=key_digest AND k.project_id=tenant AND k.revoked_at IS NULL
                       AND (k.expires_at IS NULL OR k.expires_at>clock_timestamp()))))
       OR NOT EXISTS(SELECT FROM hookstride_data.projects p
                     WHERE p.id=tenant AND p.active AND p.config_expires_at>clock_timestamp())
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned authority expired';
    END IF;
    FOR locked_item IN SELECT value FROM jsonb_array_elements(output) LOOP
        endpoint:=(locked_item->>'endpoint')::uuid;
        IF EXISTS(SELECT FROM hookstride_data.destinations d WHERE d.project_id=tenant
                  AND d.id=endpoint AND d.transport='polling') THEN
            PERFORM hookstride_data.assert_event_plan_polling(
                tenant,endpoint,target,role_pin.runtime_manifest_digest,true);
        END IF;
    END LOOP;
    IF mtls_mode THEN
        PERFORM hookstride_data.versioned_mtls_assert_marker(key_digest,tenant);
    ELSIF to_regclass('hookstride_data.versioned_billing_router_runtime') IS NOT NULL THEN
        PERFORM hookstride_data.versioned_billing_assert_source_key(key_digest,tenant,
            CASE WHEN requested_replay IS NULL THEN 'events:write' ELSE 'events:replay' END);
    END IF;
    RETURN QUERY SELECT output,false,accepted_at,
        CASE WHEN requested_replay IS NOT NULL AND can_read THEN replay_body ELSE NULL::jsonb END;
EXCEPTION WHEN lock_not_available THEN
    RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned scope busy; retry';
END;
$outbound$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_accept_outbound(bytea,text,text,text,jsonb,uuid,boolean)
    FROM PUBLIC;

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
          AND p.active AND p.versioned_billing_target_id IS NULL AND p.config_expires_at>statement_timestamp()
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
      AND p.active AND p.versioned_billing_target_id IS NULL AND p.config_expires_at>statement_timestamp()
      AND k.revoked_at IS NULL AND k.expires_at>statement_timestamp()
      AND b.expires_at<=k.expires_at AND b.expires_at<=statement_timestamp()+interval '2 minutes'
      AND k.scopes=ARRAY['events:write']::text[]
      AND hookstride_data.check_mtls_listener_authority(b.project_id,b.workspace_id,false);
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.lookup_inbound_mtls_binding(bytea,bytea,boolean,bytea,uuid,uuid,text,uuid) FROM PUBLIC;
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
    WHERE p.id=target_project AND p.versioned_billing_target_id IS NULL AND w.workspace_id=target_workspace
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

CREATE OR REPLACE FUNCTION hookstride_data.publish_versioned_mtls_delivery(
 expected_target uuid,manifest text,tenant uuid,expected_generation bigint)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $publish$
DECLARE p hookstride_data.projects%ROWTYPE; workspace uuid; prep record; observed record; deadline timestamptz; published integer:=0;
BEGIN
 deadline:=hookstride_data.versioned_mtls_publisher_pin(expected_target,manifest);
 SELECT b.workspace_id INTO workspace FROM hookstride_data.workspace_intake_projects b WHERE b.project_id=tenant;
 IF workspace IS NULL OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||workspace::text,0))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS scope busy'; END IF;
 SELECT * INTO p FROM hookstride_data.projects WHERE id=tenant AND active AND environment='production'
   AND versioned_delivery_target_id=expected_target AND versioned_billing_target_id=expected_target
   AND config_generation=expected_generation AND config_expires_at>clock_timestamp() FOR UPDATE NOWAIT;
 IF NOT FOUND OR NOT hookstride_data.versioned_delivery_configuration_fresh(tenant,false)
   OR p.delivery_authority_login=session_user::regrole::oid
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS configuration unavailable'; END IF;
 -- Legacy listener authority is explicitly fenced by permanent billing
 -- lineage above. The separate versioned inbound role/table never shares
 -- this outbound authority row or its worker credentials.
 deadline:=least(deadline,p.config_expires_at,clock_timestamp()+interval '90 seconds');
 -- Preserve exact role separation; inbound listener/writer is not enabled
 -- by outbound credential publication.
 INSERT INTO hookstride_data.mtls_runtime_authority(project_id,workspace_id,publisher_login,worker_login,
   listener_login,ingress_writer_login,inbound_enabled,outbound_enabled,expires_at)
 VALUES(tenant,workspace,session_user::regrole::oid,p.delivery_authority_login,NULL,NULL,false,true,
        deadline)
 ON CONFLICT(project_id) DO UPDATE SET publisher_login=EXCLUDED.publisher_login,worker_login=EXCLUDED.worker_login,
   listener_login=NULL,ingress_writer_login=NULL,inbound_enabled=false,outbound_enabled=true,expires_at=EXCLUDED.expires_at
 WHERE mtls_runtime_authority.workspace_id=EXCLUDED.workspace_id;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS runtime workspace differs'; END IF;
 FOR prep IN SELECT stage.* FROM hookstride_data.versioned_mtls_delivery_preparation stage
   JOIN hookstride_data.versioned_delivery_configuration_receipt base ON base.project_id=stage.project_id
     AND base.workspace_id=stage.workspace_id AND base.target_id=stage.target_id
     AND base.generation=stage.config_generation AND base.transaction_id=stage.transaction_id
   WHERE stage.project_id=tenant AND stage.workspace_id=workspace AND stage.target_id=expected_target
     AND stage.runtime_manifest_digest=manifest AND stage.config_generation=expected_generation
   ORDER BY stage.destination_id FOR UPDATE OF stage NOWAIT
 LOOP
   IF prep.funded_only THEN
     SELECT * INTO observed FROM hookstride_data.versioned_mtls_historical_terms(
       tenant,prep.destination_id,workspace,expected_target,manifest,NULL);
   ELSE
     SELECT * INTO observed FROM hookstride_data.versioned_mtls_current_terms(
       tenant,prep.destination_id,workspace,expected_target,manifest,true);
   END IF;
   IF NOT FOUND OR prep.authority_id IS NULL OR prep.expires_at<=clock_timestamp()
     OR prep.expires_at>least(observed.authority_until,deadline)
     OR (prep.authority_kind,prep.authority_id,prep.authority_binding,prep.source_generation,prep.source_digest)
       IS DISTINCT FROM (observed.authority_kind,observed.authority_id,observed.authority_binding,observed.source_generation,observed.source_digest)
     OR prep.sealed_digest IS DISTINCT FROM sha256(prep.sealed_blob)
   THEN
     PERFORM hookstride_data.versioned_mtls_tombstone(tenant,prep.destination_id,workspace,prep.source_generation);
     CONTINUE;
   END IF;
   UPDATE hookstride_data.destinations SET active=true WHERE project_id=tenant AND id=prep.destination_id AND transport='http';
   IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS destination target unavailable'; END IF;
   INSERT INTO hookstride_data.destination_delivery(project_id,destination_id,config,expires_at,mtls_required,
      mtls_workspace,mtls_generation,mtls_projection_nonce,mtls_expires_at,auto_replay_policy,
      auto_replay_config_digest,auto_replay_activated_at)
   VALUES(tenant,prep.destination_id,prep.sealed_blob,prep.expires_at,true,workspace,prep.source_generation,
      gen_random_uuid(),prep.expires_at,prep.replay_policy,
      CASE WHEN prep.replay_policy IS NOT NULL THEN prep.sealed_digest END,
      CASE WHEN prep.replay_policy IS NOT NULL THEN clock_timestamp() END)
   ON CONFLICT(project_id,destination_id) DO UPDATE SET config=EXCLUDED.config,expires_at=EXCLUDED.expires_at,
     mtls_required=true,mtls_workspace=EXCLUDED.mtls_workspace,mtls_generation=EXCLUDED.mtls_generation,
     mtls_projection_nonce=EXCLUDED.mtls_projection_nonce,mtls_expires_at=EXCLUDED.mtls_expires_at,
     auto_replay_policy=EXCLUDED.auto_replay_policy,auto_replay_config_digest=EXCLUDED.auto_replay_config_digest,
     auto_replay_activated_at=CASE WHEN EXCLUDED.auto_replay_policy IS NULL THEN NULL
       WHEN destination_delivery.auto_replay_policy=EXCLUDED.auto_replay_policy
         AND destination_delivery.auto_replay_config_digest=sha256(destination_delivery.config)
       THEN coalesce(destination_delivery.auto_replay_activated_at,EXCLUDED.auto_replay_activated_at)
       ELSE EXCLUDED.auto_replay_activated_at END
   WHERE destination_delivery.mtls_required AND destination_delivery.mtls_workspace=workspace;
   IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='required mTLS marker missing'; END IF;
   INSERT INTO hookstride_data.versioned_mtls_delivery_receipt
   VALUES(tenant,prep.destination_id,workspace,expected_target,manifest,prep.source_generation,prep.authority_kind,prep.authority_id,
      prep.authority_binding,prep.source_digest,observed.leaf_fingerprint,prep.sealed_digest,
      session_user::regrole::oid,prep.expires_at,prep.funded_only)
   ON CONFLICT(project_id,destination_id) DO UPDATE SET source_generation=EXCLUDED.source_generation,
     authority_kind=EXCLUDED.authority_kind,authority_id=EXCLUDED.authority_id,authority_binding=EXCLUDED.authority_binding,source_digest=EXCLUDED.source_digest,
     leaf_fingerprint=EXCLUDED.leaf_fingerprint,sealed_digest=EXCLUDED.sealed_digest,
     publisher_login=EXCLUDED.publisher_login,expires_at=EXCLUDED.expires_at,funded_only=EXCLUDED.funded_only
   WHERE versioned_mtls_delivery_receipt.workspace_id=EXCLUDED.workspace_id
     AND versioned_mtls_delivery_receipt.target_id=EXCLUDED.target_id
     AND versioned_mtls_delivery_receipt.runtime_manifest_digest=EXCLUDED.runtime_manifest_digest;
   IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS receipt lineage differs'; END IF;
   published:=published+1;
 END LOOP;
 IF published=0 THEN
   UPDATE hookstride_data.mtls_runtime_authority SET outbound_enabled=false,expires_at=clock_timestamp()
      WHERE project_id=tenant AND workspace_id=workspace;
 END IF;
 RETURN published;
EXCEPTION WHEN lock_not_available THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS scope busy';
END;
$publish$;
REVOKE ALL ON FUNCTION hookstride_data.publish_versioned_mtls_delivery(uuid,text,uuid,bigint) FROM PUBLIC;

-- Even the table owner cannot stamp a runtime audience or listener receipt
-- through ordinary DML. The authenticated specialized login and fresh exact
-- source/target scope must be witnessed by the definer path.
CREATE FUNCTION hookstride_data.guard_versioned_mtls_inbound_binding()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
DECLARE pin record; source record;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS audience lineage immutable'; END IF;
 SELECT * INTO pin FROM hookstride_data.versioned_mtls_inbound_role_state('mtls_inbound_publisher');
 IF pin.target_id IS DISTINCT FROM NEW.target_id OR pin.runtime_manifest_digest IS DISTINCT FROM NEW.runtime_manifest_digest
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS audience target differs'; END IF;
 IF TG_OP='UPDATE' AND
    (NEW.external_digest,NEW.internal_digest,NEW.certificate_fingerprint,NEW.credential_id,NEW.generation,
     NEW.workspace_id,NEW.project_id,NEW.target_id,NEW.runtime_manifest_digest,NEW.authority_kind,
     NEW.authority_id,NEW.authority_binding,NEW.source_digest)
    IS DISTINCT FROM (OLD.external_digest,OLD.internal_digest,OLD.certificate_fingerprint,OLD.credential_id,
      OLD.generation,OLD.workspace_id,OLD.project_id,OLD.target_id,OLD.runtime_manifest_digest,
      OLD.authority_kind,OLD.authority_id,OLD.authority_binding,OLD.source_digest)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS audience lineage immutable'; END IF;
 IF NEW.revoked_at IS NOT NULL THEN
   IF TG_OP<>'UPDATE' OR OLD.revoked_at IS NOT NULL OR NEW.revoked_at>clock_timestamp()
      OR NEW.expires_at IS DISTINCT FROM OLD.expires_at OR NEW.publisher_login IS DISTINCT FROM OLD.publisher_login
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS audience revocation differs'; END IF;
   RETURN NEW;
 END IF;
 SELECT * INTO source FROM hookstride_data.versioned_mtls_inbound_source_terms(
   NEW.project_id,NEW.workspace_id,NEW.target_id,NEW.runtime_manifest_digest,NEW.generation);
 IF NOT FOUND OR (NEW.credential_id,NEW.external_digest,NEW.internal_digest,NEW.certificate_fingerprint,
       NEW.generation,NEW.authority_kind,NEW.authority_id,NEW.authority_binding,NEW.source_digest)
   IS DISTINCT FROM (source.credential_id,source.external_digest,source.internal_digest,source.certificate_fingerprint,
       source.generation,source.authority_kind,source.authority_id,source.authority_binding,source.source_digest)
   OR NEW.publisher_login<>session_user::regrole::oid
   OR NEW.expires_at<=clock_timestamp() OR NEW.expires_at>least(pin.commissioning_until,source.authority_until)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS audience source unavailable'; END IF;
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_mtls_inbound_binding() FROM PUBLIC;
CREATE TRIGGER versioned_mtls_inbound_binding_guard BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.versioned_mtls_inbound_binding FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_versioned_mtls_inbound_binding();

CREATE FUNCTION hookstride_data.guard_versioned_mtls_listener_receipt()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
DECLARE pin record; binding hookstride_data.versioned_mtls_inbound_binding%ROWTYPE;
BEGIN
 IF TG_OP='UPDATE' THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS listener proof immutable'; END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 SELECT * INTO pin FROM hookstride_data.versioned_mtls_inbound_role_state('mtls_listener');
 SELECT * INTO binding FROM hookstride_data.versioned_mtls_current_binding(
   NEW.external_digest,NEW.certificate_fingerprint,pin.target_id,pin.runtime_manifest_digest);
 IF NOT FOUND OR (NEW.internal_digest,NEW.workspace_id,NEW.project_id,NEW.target_id,NEW.runtime_manifest_digest,NEW.generation)
    IS DISTINCT FROM (binding.internal_digest,binding.workspace_id,binding.project_id,binding.target_id,
                      binding.runtime_manifest_digest,binding.generation)
   OR NEW.listener_login<>session_user::regrole::oid
   OR NEW.created_at>clock_timestamp() OR NEW.expires_at>least(pin.commissioning_until,binding.expires_at)
   OR NEW.expires_at<=clock_timestamp()
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS listener scope unavailable'; END IF;
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_mtls_listener_receipt() FROM PUBLIC;
CREATE TRIGGER versioned_mtls_listener_receipt_guard BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.versioned_mtls_listener_receipt FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_versioned_mtls_listener_receipt();

CREATE FUNCTION hookstride_data.guard_versioned_mtls_acceptance_marker()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
DECLARE actual record;
BEGIN
 IF TG_OP='UPDATE' THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS acceptance marker immutable'; END IF;
 IF TG_OP='DELETE' THEN
   IF OLD.transaction_id<>pg_current_xact_id() OR OLD.writer_login<>session_user::regrole::oid
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS acceptance marker scope differs'; END IF;
   RETURN OLD;
 END IF;
 SELECT * INTO actual FROM hookstride_data.versioned_mtls_writer_receipt(
   NEW.proof_digest,NEW.external_digest,NEW.certificate_fingerprint,NEW.internal_digest,
   NEW.workspace_id,NEW.project_id,'production',NEW.generation);
 IF NOT FOUND OR NEW.transaction_id<>pg_current_xact_id() OR NEW.writer_login<>session_user::regrole::oid
   OR (actual.project_id,actual.workspace_id,actual.target_id,actual.runtime_manifest_digest)
     IS DISTINCT FROM (NEW.project_id,NEW.workspace_id,NEW.target_id,NEW.runtime_manifest_digest)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS acceptance marker unavailable'; END IF;
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_mtls_acceptance_marker() FROM PUBLIC;
CREATE TRIGGER versioned_mtls_acceptance_marker_guard BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.versioned_mtls_acceptance_marker FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_versioned_mtls_acceptance_marker();
