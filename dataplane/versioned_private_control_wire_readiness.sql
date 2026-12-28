-- Distinct actual private wire round-trip evidence, not a product switch,
-- customer command, event, credit debit or role grant.
CREATE TABLE hookstride_data.versioned_private_control_wire_challenge(
 proof_digest bytea PRIMARY KEY CHECK(octet_length(proof_digest)=32),
 challenge_id uuid NOT NULL UNIQUE,
 target_id uuid NOT NULL,runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest~'^[a-f0-9]{64}$'),
 key_id text NOT NULL CHECK(key_id~'^[a-f0-9]{64}$'),
 listener_oid oid NOT NULL,
 created_at timestamptz NOT NULL CHECK(isfinite(created_at)),
 expires_at timestamptz NOT NULL CHECK(isfinite(expires_at) AND expires_at>created_at
                                      AND expires_at<=created_at+interval '10 seconds'),
 source_deadline timestamptz NOT NULL CHECK(isfinite(source_deadline) AND source_deadline>=expires_at
                                      AND source_deadline<=created_at+interval '15 seconds'),
 consumed_at timestamptz CHECK(consumed_at IS NULL OR (consumed_at>=created_at AND consumed_at<=expires_at))
);
CREATE TABLE hookstride_data.versioned_private_control_wire_receipt(
 singleton boolean PRIMARY KEY CHECK(singleton),
 challenge_id uuid NOT NULL,
 target_id uuid NOT NULL,runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest~'^[a-f0-9]{64}$'),
 key_id text NOT NULL CHECK(key_id~'^[a-f0-9]{64}$'),
 listener_oid oid NOT NULL,writer_oid oid NOT NULL CHECK(writer_oid<>listener_oid),
 observed_at timestamptz NOT NULL CHECK(isfinite(observed_at)),
 expires_at timestamptz NOT NULL CHECK(isfinite(expires_at) AND expires_at>observed_at
                                      AND expires_at<=observed_at+interval '90 seconds'),
 confirmed_at timestamptz CHECK(confirmed_at IS NULL OR
    (confirmed_at>=observed_at AND confirmed_at<expires_at))
);
REVOKE ALL ON TABLE hookstride_data.versioned_private_control_wire_challenge,
 hookstride_data.versioned_private_control_wire_receipt FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.versioned_private_control_pins_private()
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $acl$
DECLARE owner_oid oid; relation_id oid;
BEGIN
 SELECT nspowner INTO owner_oid FROM pg_namespace WHERE nspname='hookstride_data';
 IF NOT hookstride_data.versioned_billing_connection_pins_private() OR EXISTS(
   SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
   WHERE d.defaclrole=owner_oid AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
   AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_oid)
 THEN RETURN false; END IF;
 FOREACH relation_id IN ARRAY ARRAY[
   'hookstride_data.versioned_private_control_verifier'::regclass::oid,
   'hookstride_data.versioned_private_control_proof'::regclass::oid,
   'hookstride_data.versioned_private_control_marker'::regclass::oid,
   'hookstride_data.versioned_private_control_wire_challenge'::regclass::oid,
   'hookstride_data.versioned_private_control_wire_receipt'::regclass::oid] LOOP
  IF NOT EXISTS(SELECT FROM pg_class c WHERE c.oid=relation_id AND c.relowner=owner_oid AND c.relkind='r')
   OR EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
     WHERE c.oid=relation_id AND a.grantee<>owner_oid)
   OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
     WHERE c.attrelid=relation_id AND a.grantee<>owner_oid)
   OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
     AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
     AND (pg_has_role(r.oid,owner_oid,'MEMBER') OR pg_has_role(r.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
       OR pg_has_role(r.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
       OR has_table_privilege(r.oid,relation_id,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
       OR has_any_column_privilege(r.oid,relation_id,'SELECT,INSERT,UPDATE,REFERENCES')))
  THEN RETURN false; END IF;
 END LOOP;
 RETURN true;
END;
$acl$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_private_control_pins_private() FROM PUBLIC;
CREATE OR REPLACE FUNCTION hookstride_data.versioned_private_control_role_state(requested_kind text)
RETURNS TABLE(target_id uuid,runtime_manifest_digest text,commissioning_until timestamptz)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $role$
DECLARE pin hookstride_data.versioned_billing_role_commission%ROWTYPE; allowlist oid[]; actual_target uuid;
BEGIN
 IF current_setting('role',true) IS DISTINCT FROM 'none'
   OR requested_kind NOT IN('private_control_listener','private_control_writer')
   OR NOT hookstride_data.versioned_private_control_pins_private()
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private control role unavailable'; END IF;
 SELECT * INTO STRICT pin FROM hookstride_data.versioned_billing_role_commission c
 WHERE c.kind=requested_kind AND c.login_oid=session_user::regrole::oid
   AND c.commissioning_until>clock_timestamp() FOR SHARE NOWAIT;
 allowlist:=ARRAY[to_regprocedure('hookstride_data.versioned_private_control_role_state(text)')::oid,
   to_regprocedure('hookstride_data.versioned_billing_connection_identity()')::oid];
 IF requested_kind='private_control_listener' THEN
   allowlist:=allowlist||ARRAY[
     to_regprocedure('hookstride_data.versioned_private_control_read_verifier()')::oid,
     to_regprocedure('hookstride_data.versioned_private_control_capability(jsonb,text)')::oid,
     to_regprocedure('hookstride_data.versioned_private_control_observe(jsonb,bytea,text,uuid)')::oid,
     to_regprocedure('hookstride_data.versioned_private_control_wire_observe(uuid,uuid,text,text,bigint,bigint)')::oid];
 ELSE
   allowlist:=allowlist||ARRAY[to_regprocedure('hookstride_data.versioned_private_control_accept(bytea,text,jsonb,uuid)')::oid,
     to_regprocedure('hookstride_data.versioned_private_control_wire_record(bytea)')::oid];
 END IF;
 IF array_position(allowlist,NULL::oid) IS NOT NULL
   OR NOT hookstride_data.versioned_billing_exact_role(pin.login_oid,allowlist)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private control role unavailable'; END IF;
 SELECT physical.target_id INTO actual_target FROM hookstride_data.versioned_billing_connection_identity() physical;
 IF actual_target IS DISTINCT FROM pin.target_id THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private control physical target differs'; END IF;
 RETURN QUERY SELECT pin.target_id,pin.runtime_manifest_digest,pin.commissioning_until;
EXCEPTION WHEN no_data_found OR too_many_rows OR lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private control role unavailable';
END;
$role$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_private_control_role_state(text) FROM PUBLIC;
CREATE OR REPLACE FUNCTION hookstride_data.versioned_private_control_current_proof(proof_hash bytea)
RETURNS SETOF hookstride_data.versioned_private_control_proof LANGUAGE plpgsql SET search_path=pg_catalog AS $proof$
DECLARE pin record; proof hookstride_data.versioned_private_control_proof%ROWTYPE; listener record;
BEGIN
 SELECT * INTO STRICT pin FROM hookstride_data.versioned_private_control_role_state('private_control_writer');
 SELECT * INTO STRICT proof FROM hookstride_data.versioned_private_control_proof p
 WHERE p.proof_digest=proof_hash AND p.target_id=pin.target_id
   AND p.runtime_manifest_digest=pin.runtime_manifest_digest AND p.expires_at>clock_timestamp()
 FOR UPDATE NOWAIT;
 SELECT c.* INTO STRICT listener FROM hookstride_data.versioned_billing_role_commission c
 WHERE c.kind='private_control_listener' AND c.login_oid=proof.listener_login
   AND c.target_id=proof.target_id AND c.runtime_manifest_digest=proof.runtime_manifest_digest
   AND c.commissioning_until>clock_timestamp() FOR SHARE NOWAIT;
 IF NOT hookstride_data.versioned_billing_exact_role(listener.login_oid,ARRAY[
     to_regprocedure('hookstride_data.versioned_private_control_role_state(text)')::oid,
     to_regprocedure('hookstride_data.versioned_billing_connection_identity()')::oid,
     to_regprocedure('hookstride_data.versioned_private_control_read_verifier()')::oid,
     to_regprocedure('hookstride_data.versioned_private_control_capability(jsonb,text)')::oid,
     to_regprocedure('hookstride_data.versioned_private_control_observe(jsonb,bytea,text,uuid)')::oid,
     to_regprocedure('hookstride_data.versioned_private_control_wire_observe(uuid,uuid,text,text,bigint,bigint)')::oid])
   OR NOT EXISTS(SELECT FROM hookstride_data.versioned_private_control_current_verifier(
       proof.target_id,proof.runtime_manifest_digest,proof.verifier_key_id))
   OR hookstride_data.versioned_private_control_scope(proof.actor_id,proof.session_id,proof.membership_id,
       proof.workspace_id,proof.project_id,proof.handoff_epoch,proof.config_generation,
       proof.member_role,proof.action,proof.command_expires,proof.deferred_mfa) IS DISTINCT FROM proof.config_generation
   OR proof.expires_at<=clock_timestamp()
 THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private control proof unavailable'; END IF;
 RETURN NEXT proof;
EXCEPTION WHEN no_data_found OR too_many_rows OR lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private control proof unavailable';
END;
$proof$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_private_control_current_proof(bytea) FROM PUBLIC;
CREATE OR REPLACE FUNCTION hookstride_data.versioned_billing_role_readback(
 role_kind text,caller oid,target uuid,manifest text,commission_until timestamptz)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $role$
DECLARE signature_names text[]; allowed oid[]; runtime_table regclass; fresh boolean;
BEGIN
 IF caller IS NULL OR commission_until<=clock_timestamp()
   OR NOT EXISTS(SELECT FROM pg_roles r WHERE r.oid=caller AND r.rolcanlogin AND NOT r.rolsuper
       AND NOT r.rolbypassrls AND NOT r.rolinherit AND NOT r.rolcreaterole
       AND NOT r.rolcreatedb AND NOT r.rolreplication
       AND (r.rolvaliduntil IS NULL OR r.rolvaliduntil>clock_timestamp()))
   OR pg_has_role(caller,(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data'),'MEMBER')
   OR pg_has_role(caller,'pg_read_all_data'::regrole::oid,'MEMBER')
   OR pg_has_role(caller,'pg_write_all_data'::regrole::oid,'MEMBER')
   OR EXISTS(SELECT FROM pg_auth_members WHERE member=caller OR roleid=caller)
   OR has_database_privilege(caller,current_database(),'CREATE,CONNECT WITH GRANT OPTION,TEMP WITH GRANT OPTION')
   OR NOT has_function_privilege(caller,'hookstride_data.versioned_billing_connection_identity()','EXECUTE')
   OR has_function_privilege(caller,'hookstride_data.versioned_billing_connection_identity()','EXECUTE WITH GRANT OPTION')
   OR EXISTS(SELECT FROM pg_namespace n WHERE n.nspname NOT IN('pg_catalog','information_schema')
      AND n.nspname !~ '^pg_(toast|temp)(_|$)'
      AND has_schema_privilege(caller,n.oid,'CREATE,USAGE WITH GRANT OPTION'))
 THEN RETURN false; END IF;
 -- Legacy base remains a distinct compatibility reader. This does not
 -- infer permission to create versioned funded events from its old grants.
 IF role_kind='base' THEN RETURN true;
 ELSIF role_kind='router' THEN
   RETURN hookstride_data.versioned_billing_router_role(caller)
    AND EXISTS(SELECT FROM hookstride_data.versioned_billing_router_runtime r
      WHERE r.singleton AND r.login_oid=caller AND r.target_id=target
        AND r.runtime_manifest_digest=manifest AND r.authority_until>clock_timestamp()
        AND r.authority_until<=least(commission_until,clock_timestamp()+interval '120 seconds'));
 ELSIF role_kind='hold_worker' THEN
   RETURN hookstride_data.event_plan_hold_worker_role(caller)
    AND EXISTS(SELECT FROM hookstride_data.event_plan_hold_runtime r
      WHERE r.singleton AND r.worker_login_oid=caller AND r.target_id=target
        AND r.runtime_manifest_digest=manifest AND r.worker_until>clock_timestamp()
        AND r.worker_until<=least(commission_until,clock_timestamp()+interval '120 seconds'));
 ELSIF role_kind IN('polling_runtime','polling_publisher','polling_control') THEN
   RETURN hookstride_data.versioned_polling_pins_private()
      AND hookstride_data.versioned_polling_role_acl(caller,role_kind)
      AND (role_kind<>'polling_runtime' OR
         hookstride_data.versioned_polling_runtime_fresh(caller,target,manifest));
 ELSIF role_kind='replay_worker' THEN
   -- The actual scoped worker retains approved delivery DML; a fresh
   -- independently produced dispatch heartbeat is required, not inferred
   -- from a publisher or the base connection.
   RETURN EXISTS(SELECT FROM hookstride_data.versioned_replay_worker_receipt r
     WHERE r.login_oid=caller AND r.target_id=target AND r.runtime_manifest_digest=manifest
       AND r.epoch>0 AND r.expires_at>clock_timestamp()
       AND r.expires_at<=least(commission_until,clock_timestamp()+interval '120 seconds'))
    AND EXISTS(SELECT FROM hookstride_data.compatible_delivery_logins WHERE login_oid=caller)
    AND NOT has_any_column_privilege(caller,'hookstride_data.events','INSERT')
    AND NOT has_any_column_privilege(caller,'hookstride_data.delivery_outbox','INSERT')
    AND NOT has_table_privilege(caller,'hookstride_data.events','DELETE,TRUNCATE')
    AND NOT EXISTS(SELECT FROM pg_attribute a WHERE a.attnum>0 AND NOT a.attisdropped
       AND ((a.attrelid='hookstride_data.events'::regclass AND a.attname<>'status')
        OR (a.attrelid='hookstride_data.delivery_outbox'::regclass
           AND a.attname NOT IN('lease_token','available_at','completed_attempts','payload_contract_snapshot')))
      AND has_column_privilege(caller,a.attrelid,a.attnum,'UPDATE'))
    AND NOT EXISTS(SELECT FROM unnest(ARRAY[
      'hookstride_data.refresh_versioned_replay_worker()',
      'hookstride_data.reserve_scheduled_replay(uuid,uuid)',
      'hookstride_data.advance_lease_replay(uuid,uuid,integer)',
      'hookstride_data.due_scheduled_replay_destinations(uuid,integer)',
      'hookstride_data.staging_replay_dispatch_allowed(uuid,uuid)',
      'hookstride_data.custom_dispatch_authorize(uuid,uuid,uuid,uuid)',
      'hookstride_data.prune_commissioned_history(uuid)'
     ]) signature WHERE to_regprocedure(signature) IS NULL
      OR NOT coalesce(has_function_privilege(caller,to_regprocedure(signature),'EXECUTE'),false)
      OR has_function_privilege(caller,to_regprocedure(signature),'EXECUTE WITH GRANT OPTION'))
    AND NOT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
      WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema')
        AND n.nspname !~ '^pg_(toast|temp)(_|$)' AND c.relkind IN('r','p','v','m','f')
        AND (n.nspname<>'hookstride_data'
          OR c.relname~'^(custom_|event_plan_|versioned_)')
      THEN has_table_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
        OR has_any_column_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,REFERENCES')
      ELSE false END)
    AND NOT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
      WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema')
        AND n.nspname !~ '^pg_(toast|temp)(_|$)' AND c.relkind='S'
      THEN has_sequence_privilege(caller,c.oid,'SELECT,USAGE,UPDATE') ELSE false END)
    AND NOT EXISTS(
      SELECT FROM unnest(ARRAY['versioned_replay_worker_receipt','scheduled_replay_projection',
        'recovery_replay_projection','custom_period_grants','custom_funded_events',
        'event_plan_meter_lots','event_plan_meter_receipts','versioned_outbound_acceptance_witness',
        'versioned_inbound_acceptance_witness']) relation(name)
      WHERE has_table_privilege(caller,to_regclass('hookstride_data.'||name),
         'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
      OR has_any_column_privilege(caller,to_regclass('hookstride_data.'||name),
         'SELECT,INSERT,UPDATE,REFERENCES'));
 END IF;
 CASE role_kind
 WHEN 'outbound' THEN
   runtime_table:='hookstride_data.event_plan_outbound_runtime'::regclass;
   signature_names:=ARRAY['hookstride_data.versioned_billing_role_heartbeat(text,uuid,text)',
      'hookstride_data.event_plan_accept_outbound(bytea,text,text,text,jsonb,uuid,boolean)'];
 WHEN 'inbound' THEN
   runtime_table:='hookstride_data.event_plan_inbound_runtime'::regclass;
   signature_names:=ARRAY['hookstride_data.versioned_billing_role_heartbeat(text,uuid,text)',
      'hookstride_data.event_plan_inbound_snapshot(uuid,uuid)',
      'hookstride_data.event_plan_accept_inbound(uuid,uuid,uuid,bytea,text,text,text,text[])'];
 WHEN 'event_scope' THEN
   runtime_table:='hookstride_data.event_plan_scope_publisher_runtime'::regclass;
   signature_names:=ARRAY['hookstride_data.versioned_billing_role_heartbeat(text,uuid,text)',
      'hookstride_data.refresh_event_plan_lot_scope(uuid,uuid,uuid)'];
 WHEN 'custom_scope' THEN
   runtime_table:='hookstride_data.custom_scope_publisher_runtime'::regclass;
   signature_names:=ARRAY['hookstride_data.versioned_billing_role_heartbeat(text,uuid,text)',
      'hookstride_data.refresh_custom_period_scope(uuid,uuid,uuid)'];
 WHEN 'replay_publisher' THEN
   signature_names:=ARRAY['hookstride_data.publish_scheduled_replay(uuid,bigint,jsonb)',
      'hookstride_data.publish_recovery_replay(uuid,bigint,jsonb)'];
 WHEN 'inbound_scope' THEN
   signature_names:=ARRAY['hookstride_data.publish_versioned_inbound_source(uuid,text,uuid,uuid)'];
 WHEN 'mtls_publisher' THEN
   IF NOT hookstride_data.versioned_mtls_pins_private() THEN RETURN false; END IF;
   signature_names:=ARRAY['hookstride_data.publish_versioned_mtls_delivery(uuid,text,uuid,bigint)'];
 WHEN 'mtls_inbound_publisher' THEN
   IF NOT hookstride_data.versioned_mtls_inbound_pins_private() THEN RETURN false; END IF;
   signature_names:=ARRAY['hookstride_data.versioned_mtls_inbound_role_state(text)',
      'hookstride_data.publish_versioned_mtls_inbound(uuid,text,uuid,bigint)'];
 WHEN 'mtls_listener' THEN
   IF NOT hookstride_data.versioned_mtls_inbound_pins_private() THEN RETURN false; END IF;
   signature_names:=ARRAY['hookstride_data.versioned_mtls_inbound_role_state(text)',
      'hookstride_data.lookup_versioned_mtls_binding(bytea,bytea)',
      'hookstride_data.check_versioned_mtls_client_readiness(uuid,uuid,uuid,text,uuid,bigint,text)',
      'hookstride_data.observe_versioned_mtls_client_binding(bytea,bytea,bytea,uuid,uuid,uuid)'];
 WHEN 'mtls_writer' THEN
   IF NOT hookstride_data.versioned_mtls_inbound_pins_private() THEN RETURN false; END IF;
   signature_names:=ARRAY['hookstride_data.versioned_mtls_inbound_role_state(text)',
      'hookstride_data.versioned_mtls_accept_outbound(bytea,bytea,bytea,bytea,uuid,uuid,text,uuid,text,text,text,jsonb,boolean)',
      'hookstride_data.versioned_mtls_request_token(bytea,bytea,bytea,bytea,uuid,uuid,text,uuid)'];
 WHEN 'private_control_listener' THEN
   IF NOT hookstride_data.versioned_private_control_pins_private()
      OR NOT EXISTS(SELECT FROM hookstride_data.versioned_private_control_current_verifier(target,manifest,NULL))
   THEN RETURN false; END IF;
   signature_names:=ARRAY['hookstride_data.versioned_private_control_role_state(text)',
      'hookstride_data.versioned_private_control_read_verifier()',
      'hookstride_data.versioned_private_control_capability(jsonb,text)',
      'hookstride_data.versioned_private_control_observe(jsonb,bytea,text,uuid)',
      'hookstride_data.versioned_private_control_wire_observe(uuid,uuid,text,text,bigint,bigint)'];
 WHEN 'private_control_writer' THEN
   IF NOT hookstride_data.versioned_private_control_pins_private()
      OR NOT EXISTS(SELECT FROM hookstride_data.versioned_private_control_current_verifier(target,manifest,NULL))
   THEN RETURN false; END IF;
   signature_names:=ARRAY['hookstride_data.versioned_private_control_role_state(text)',
      'hookstride_data.versioned_private_control_accept(bytea,text,jsonb,uuid)',
      'hookstride_data.versioned_private_control_wire_record(bytea)'];
 ELSE RETURN false;
 END CASE;
 signature_names:=array_append(signature_names,'hookstride_data.versioned_billing_connection_identity()');
 SELECT ARRAY(SELECT to_regprocedure(signature)::oid FROM unnest(signature_names) signature) INTO allowed;
 IF NOT hookstride_data.versioned_billing_exact_role(caller,allowed) THEN RETURN false; END IF;
 IF runtime_table IS NOT NULL THEN
   EXECUTE format('SELECT EXISTS(SELECT FROM %s r WHERE r.singleton AND r.login_oid=$1
      AND r.target_id=$2 AND r.runtime_manifest_digest=$3 AND r.authority_until>clock_timestamp()
      AND r.authority_until<=least($4,clock_timestamp()+interval ''120 seconds''))',runtime_table)
     INTO fresh USING caller,target,manifest,commission_until;
   RETURN fresh IS TRUE;
 END IF;
 RETURN true;
EXCEPTION WHEN undefined_table OR undefined_function OR lock_not_available OR SQLSTATE 'HSB02' THEN RETURN false;
END;
$role$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_role_readback(text,oid,uuid,text,timestamptz) FROM PUBLIC;
CREATE FUNCTION hookstride_data.versioned_private_control_wire_source()
RETURNS TABLE(target_id uuid,runtime_manifest_digest text,key_id text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $source$
DECLARE caller oid:=session_user::regrole::oid; owner_oid oid; pin record; verifier record;
BEGIN
 SELECT nspowner INTO owner_oid FROM pg_namespace WHERE nspname='hookstride_data';
 IF current_setting('role',true) IS DISTINCT FROM 'none'
   OR caller<>(SELECT relowner FROM pg_class WHERE oid='public.webhooks_account'::regclass)
   OR caller<>(SELECT relowner FROM pg_class WHERE oid='public.destinations_versionedcontrolverifier'::regclass)
   OR (caller<>owner_oid AND NOT EXISTS(SELECT FROM pg_stat_ssl WHERE pid=pg_backend_pid() AND ssl))
   OR (caller<>owner_oid AND has_function_privilege(caller,
      'hookstride_data.versioned_private_control_wire_source()'::regprocedure::oid,'EXECUTE WITH GRANT OPTION'))
   OR NOT hookstride_data.versioned_private_control_pins_private() OR pg_is_in_recovery()
 THEN RETURN; END IF;
 SELECT p.* INTO STRICT pin FROM hookstride_data.versioned_billing_connection_pin p
 JOIN hookstride_data.workspace_escrow_authority a ON a.singleton AND a.id=p.target_id
 JOIN pg_database d ON d.datname=current_database() AND d.oid=p.database_oid
 CROSS JOIN pg_control_system() c
 WHERE p.singleton AND p.commissioning_until>clock_timestamp()
   AND p.server_address=inet_server_addr() AND p.server_port=inet_server_port()
   AND p.system_identifier_sha256=encode(sha256(convert_to(c.system_identifier::text,'UTF8')),'hex')
 FOR SHARE OF p,a NOWAIT;
 SELECT * INTO STRICT verifier FROM hookstride_data.versioned_private_control_current_verifier(
    pin.target_id,pin.runtime_manifest_digest,NULL);
 RETURN QUERY SELECT pin.target_id,pin.runtime_manifest_digest,encode(sha256(verifier.public_key),'hex');
EXCEPTION WHEN no_data_found OR too_many_rows OR lock_not_available OR SQLSTATE 'HSB02' THEN RETURN;
END;
$source$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_private_control_wire_source() FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_private_control_wire_observe(
 source_challenge uuid,requested_target uuid,manifest text,requested_key text,issued bigint,deadline bigint)
RETURNS bytea LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $observe$
DECLARE pin record; verifier record; nonce bytea; moment timestamptz; expires timestamptz;
BEGIN
 SELECT * INTO STRICT pin FROM hookstride_data.versioned_private_control_role_state('private_control_listener');
 IF source_challenge IS NULL OR source_challenge='00000000-0000-0000-0000-000000000000'::uuid
   OR (requested_target,manifest) IS DISTINCT FROM (pin.target_id,pin.runtime_manifest_digest)
   OR requested_key IS NULL OR requested_key!~'^[a-f0-9]{64}$'
   OR issued IS NULL OR deadline IS NULL OR issued>extract(epoch FROM clock_timestamp())+2
   OR deadline>issued+15 OR deadline<=issued OR deadline<=extract(epoch FROM clock_timestamp())
   OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-private-control-wire:'||pin.target_id::text,0))
 THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private wire challenge unavailable'; END IF;
 SELECT * INTO STRICT verifier FROM hookstride_data.versioned_private_control_current_verifier(
    pin.target_id,pin.runtime_manifest_digest,requested_key);
 IF EXISTS(SELECT FROM hookstride_data.versioned_private_control_wire_receipt r WHERE r.challenge_id=source_challenge)
 THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private wire challenge already used'; END IF;
 WITH expired AS (
    SELECT c.proof_digest FROM hookstride_data.versioned_private_control_wire_challenge c
    WHERE c.source_deadline<=clock_timestamp() ORDER BY c.source_deadline LIMIT 100 FOR UPDATE SKIP LOCKED
 ) DELETE FROM hookstride_data.versioned_private_control_wire_challenge c USING expired
 WHERE c.proof_digest=expired.proof_digest;
 IF (SELECT count(*) FROM(SELECT FROM hookstride_data.versioned_private_control_wire_challenge
     WHERE source_deadline>clock_timestamp() LIMIT 16) active)>=16
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private wire listener busy'; END IF;
 nonce:=uuid_send(gen_random_uuid())||uuid_send(gen_random_uuid());
 moment:=clock_timestamp();
 expires:=least(pin.commissioning_until,verifier.expires_at,to_timestamp(deadline),moment+interval '10 seconds');
 IF expires<=moment THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private wire challenge expired'; END IF;
 INSERT INTO hookstride_data.versioned_private_control_wire_challenge VALUES(
   sha256(nonce),source_challenge,pin.target_id,pin.runtime_manifest_digest,requested_key,
   session_user::regrole::oid,moment,expires,to_timestamp(deadline),NULL);
 RETURN nonce;
EXCEPTION WHEN no_data_found OR too_many_rows OR unique_violation OR lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private wire challenge unavailable';
END;
$observe$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_private_control_wire_observe(uuid,uuid,text,text,bigint,bigint) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_private_control_wire_record(nonce bytea)
RETURNS TABLE(challenge_id uuid,target_id uuid,runtime_manifest_digest text,key_id text,observed_at timestamptz)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $record$
DECLARE pin record; proof hookstride_data.versioned_private_control_wire_challenge%ROWTYPE;
        listener record; verifier record; moment timestamptz; expires timestamptz;
BEGIN
 SELECT * INTO STRICT pin FROM hookstride_data.versioned_private_control_role_state('private_control_writer');
 IF nonce IS NULL OR octet_length(nonce)<>32 OR NOT pg_try_advisory_xact_lock(
      hashtextextended('hookstride-private-control-wire:'||pin.target_id::text,0))
 THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private wire proof unavailable'; END IF;
 SELECT * INTO STRICT proof FROM hookstride_data.versioned_private_control_wire_challenge c
 WHERE c.proof_digest=sha256(nonce) AND c.target_id=pin.target_id
   AND c.runtime_manifest_digest=pin.runtime_manifest_digest AND c.expires_at>clock_timestamp()
   AND c.consumed_at IS NULL
 FOR UPDATE NOWAIT;
 SELECT * INTO STRICT listener FROM hookstride_data.versioned_billing_role_commission c
 WHERE c.kind='private_control_listener' AND c.login_oid=proof.listener_oid
   AND c.target_id=pin.target_id AND c.runtime_manifest_digest=pin.runtime_manifest_digest
   AND c.commissioning_until>clock_timestamp() FOR SHARE NOWAIT;
 IF NOT hookstride_data.versioned_billing_role_readback(
     'private_control_listener',listener.login_oid,pin.target_id,pin.runtime_manifest_digest,
     listener.commissioning_until)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private wire listener unavailable'; END IF;
 SELECT * INTO STRICT verifier FROM hookstride_data.versioned_private_control_current_verifier(
   pin.target_id,pin.runtime_manifest_digest,proof.key_id);
 moment:=clock_timestamp();
 expires:=least(pin.commissioning_until,listener.commissioning_until,verifier.expires_at,moment+interval '90 seconds');
 IF expires<=moment OR proof.expires_at<=moment
 THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private wire proof expired'; END IF;
 INSERT INTO hookstride_data.versioned_private_control_wire_receipt VALUES(
   true,proof.challenge_id,pin.target_id,pin.runtime_manifest_digest,proof.key_id,proof.listener_oid,
   session_user::regrole::oid,moment,expires,NULL)
 ON CONFLICT(singleton) DO UPDATE SET
   challenge_id=EXCLUDED.challenge_id,target_id=EXCLUDED.target_id,
   runtime_manifest_digest=EXCLUDED.runtime_manifest_digest,key_id=EXCLUDED.key_id,
   listener_oid=EXCLUDED.listener_oid,writer_oid=EXCLUDED.writer_oid,
   observed_at=EXCLUDED.observed_at,expires_at=EXCLUDED.expires_at,confirmed_at=NULL;
 UPDATE hookstride_data.versioned_private_control_wire_challenge c SET consumed_at=moment
 WHERE c.proof_digest=proof.proof_digest AND c.consumed_at IS NULL;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private wire proof not consumed'; END IF;
 RETURN QUERY SELECT proof.challenge_id,pin.target_id,pin.runtime_manifest_digest,proof.key_id,moment;
EXCEPTION WHEN no_data_found OR too_many_rows OR lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private wire proof unavailable';
END;
$record$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_private_control_wire_record(bytea) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_private_control_wire_confirm(
 requested_challenge uuid,requested_target uuid,manifest text,requested_key text,observed timestamptz)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $confirm$
DECLARE scope record;
BEGIN
 SELECT * INTO STRICT scope FROM hookstride_data.versioned_private_control_wire_source();
 IF (scope.target_id,scope.runtime_manifest_digest,scope.key_id)
    IS DISTINCT FROM (requested_target,manifest,requested_key)
 THEN RETURN false; END IF;
 UPDATE hookstride_data.versioned_private_control_wire_receipt r SET confirmed_at=clock_timestamp()
 WHERE r.singleton AND r.challenge_id=requested_challenge AND r.target_id=requested_target
   AND r.runtime_manifest_digest=manifest AND r.key_id=requested_key AND r.observed_at=observed
   AND r.observed_at>clock_timestamp()-interval '15 seconds' AND r.expires_at>clock_timestamp()
   AND r.confirmed_at IS NULL;
 RETURN FOUND;
EXCEPTION WHEN no_data_found OR too_many_rows OR lock_not_available THEN RETURN false;
END;
$confirm$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_private_control_wire_confirm(uuid,uuid,text,text,timestamptz) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_private_control_wire_current(requested_target uuid,manifest text)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $current$
BEGIN
 RETURN hookstride_data.versioned_private_control_pins_private() AND EXISTS(
   SELECT FROM hookstride_data.versioned_private_control_wire_receipt r
   JOIN hookstride_data.versioned_billing_role_commission l ON l.kind='private_control_listener'
      AND l.login_oid=r.listener_oid AND l.target_id=r.target_id
      AND l.runtime_manifest_digest=r.runtime_manifest_digest
   JOIN hookstride_data.versioned_billing_role_commission w ON w.kind='private_control_writer'
      AND w.login_oid=r.writer_oid AND w.target_id=r.target_id
      AND w.runtime_manifest_digest=r.runtime_manifest_digest
   JOIN LATERAL hookstride_data.versioned_private_control_current_verifier(
      r.target_id,r.runtime_manifest_digest,r.key_id) v ON true
   WHERE r.singleton AND r.target_id=requested_target AND r.runtime_manifest_digest=manifest
     AND r.confirmed_at>=r.observed_at AND r.confirmed_at<=clock_timestamp()
     AND r.observed_at<=clock_timestamp() AND r.expires_at>clock_timestamp()
     AND r.expires_at<=least(l.commissioning_until,w.commissioning_until,v.expires_at)
     AND hookstride_data.versioned_billing_role_readback('private_control_listener',l.login_oid,
        r.target_id,r.runtime_manifest_digest,l.commissioning_until)
     AND hookstride_data.versioned_billing_role_readback('private_control_writer',w.login_oid,
        r.target_id,r.runtime_manifest_digest,w.commissioning_until));
EXCEPTION WHEN lock_not_available OR SQLSTATE 'HSB02' THEN RETURN false;
END;
$current$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_private_control_wire_current(uuid,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_versioned_private_control_wire_challenge()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
DECLARE pin record;
BEGIN
 IF TG_OP='DELETE' THEN
   IF OLD.source_deadline>clock_timestamp() THEN
     RAISE insufficient_privilege USING MESSAGE='private wire replay proof is retained'; END IF;
   PERFORM hookstride_data.versioned_private_control_role_state('private_control_listener');
   RETURN OLD;
 END IF;
 IF TG_OP='UPDATE' THEN
   SELECT * INTO STRICT pin FROM hookstride_data.versioned_private_control_role_state('private_control_writer');
   IF OLD.consumed_at IS NOT NULL OR NEW.consumed_at IS NULL
      OR (to_jsonb(NEW)-'consumed_at') IS DISTINCT FROM (to_jsonb(OLD)-'consumed_at')
      OR NEW.consumed_at>clock_timestamp() OR NEW.consumed_at<clock_timestamp()-interval '5 seconds'
      OR NOT EXISTS(SELECT FROM hookstride_data.versioned_private_control_wire_receipt r
         WHERE r.singleton AND r.challenge_id=OLD.challenge_id AND r.target_id=OLD.target_id
           AND r.runtime_manifest_digest=OLD.runtime_manifest_digest AND r.key_id=OLD.key_id
           AND r.listener_oid=OLD.listener_oid AND r.writer_oid=session_user::regrole::oid
           AND r.confirmed_at IS NULL AND r.observed_at=NEW.consumed_at)
   THEN RAISE insufficient_privilege USING MESSAGE='private wire proof not consumed'; END IF;
   RETURN NEW;
 END IF;
 SELECT * INTO STRICT pin FROM hookstride_data.versioned_private_control_role_state('private_control_listener');
 IF NEW.listener_oid<>session_user::regrole::oid
   OR (NEW.target_id,NEW.runtime_manifest_digest) IS DISTINCT FROM (pin.target_id,pin.runtime_manifest_digest)
   OR NEW.created_at>clock_timestamp() OR NEW.created_at<clock_timestamp()-interval '5 seconds'
   OR NEW.expires_at<=clock_timestamp() OR NEW.expires_at>pin.commissioning_until
   OR NEW.consumed_at IS NOT NULL OR NEW.source_deadline>clock_timestamp()+interval '15 seconds'
   OR NOT EXISTS(SELECT FROM hookstride_data.versioned_private_control_current_verifier(
       pin.target_id,pin.runtime_manifest_digest,NEW.key_id) v WHERE v.expires_at>=NEW.expires_at)
 THEN RAISE insufficient_privilege USING MESSAGE='private wire proof scope unavailable'; END IF;
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_private_control_wire_challenge() FROM PUBLIC;
CREATE TRIGGER guard_versioned_private_control_wire_challenge BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.versioned_private_control_wire_challenge FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_versioned_private_control_wire_challenge();

CREATE FUNCTION hookstride_data.guard_versioned_private_control_wire_receipt()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
DECLARE pin record; scope record;
BEGIN
 IF TG_OP='DELETE' THEN RAISE insufficient_privilege USING MESSAGE='private wire receipt cannot be removed'; END IF;
 IF TG_OP='UPDATE' AND NEW.confirmed_at IS NOT NULL THEN
   SELECT * INTO STRICT scope FROM hookstride_data.versioned_private_control_wire_source();
   IF OLD.confirmed_at IS NOT NULL
      OR (to_jsonb(NEW)-'confirmed_at') IS DISTINCT FROM (to_jsonb(OLD)-'confirmed_at')
      OR (NEW.target_id,NEW.runtime_manifest_digest,NEW.key_id)
            IS DISTINCT FROM (scope.target_id,scope.runtime_manifest_digest,scope.key_id)
      OR NEW.observed_at<clock_timestamp()-interval '15 seconds' OR NEW.expires_at<=clock_timestamp()
      OR NEW.confirmed_at>clock_timestamp() OR NEW.confirmed_at<clock_timestamp()-interval '5 seconds'
   THEN RAISE insufficient_privilege USING MESSAGE='private wire confirmation unavailable'; END IF;
   RETURN NEW;
 END IF;
 SELECT * INTO STRICT pin FROM hookstride_data.versioned_private_control_role_state('private_control_writer');
 IF NEW.writer_oid<>session_user::regrole::oid OR NEW.confirmed_at IS NOT NULL
    OR (NEW.target_id,NEW.runtime_manifest_digest) IS DISTINCT FROM (pin.target_id,pin.runtime_manifest_digest)
    OR NEW.expires_at>pin.commissioning_until OR NEW.observed_at>clock_timestamp()
    OR NEW.observed_at<clock_timestamp()-interval '5 seconds'
    OR (TG_OP='UPDATE' AND NEW.observed_at<=OLD.observed_at)
    OR NOT EXISTS(SELECT FROM hookstride_data.versioned_private_control_wire_challenge c
       WHERE c.challenge_id=NEW.challenge_id AND c.target_id=NEW.target_id
         AND c.runtime_manifest_digest=NEW.runtime_manifest_digest AND c.key_id=NEW.key_id
         AND c.listener_oid=NEW.listener_oid AND c.expires_at>clock_timestamp()
         AND NEW.observed_at>=c.created_at FOR SHARE NOWAIT)
 THEN RAISE insufficient_privilege USING MESSAGE='private wire receipt scope unavailable'; END IF;
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_private_control_wire_receipt() FROM PUBLIC;
CREATE TRIGGER guard_versioned_private_control_wire_receipt BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.versioned_private_control_wire_receipt FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_versioned_private_control_wire_receipt();

CREATE OR REPLACE FUNCTION hookstride_data.versioned_billing_operational_status(requested_target uuid,requested_manifest text)
RETURNS TABLE(component text,available boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $status$
DECLARE pin hookstride_data.versioned_billing_connection_pin%ROWTYPE;
 owner_oid oid; caller oid:=session_user::regrole::oid; row record; role_pin record; seen boolean;
BEGIN
 SELECT nspowner INTO owner_oid FROM pg_namespace WHERE nspname='hookstride_data';
 IF current_setting('role',true) IS DISTINCT FROM 'none'
   OR caller<>(SELECT relowner FROM pg_class WHERE oid='public.webhooks_account'::regclass)
   OR caller<>(SELECT relowner FROM pg_class WHERE oid='public.billing_eventplanpurchase'::regclass)
   OR caller<>(SELECT relowner FROM pg_class WHERE oid='public.billing_customworkspaceperiod'::regclass)
   OR (caller<>owner_oid AND NOT EXISTS(SELECT FROM pg_stat_ssl WHERE pid=pg_backend_pid() AND ssl))
   OR NOT hookstride_data.versioned_billing_connection_pins_private()
 OR pg_is_in_recovery() THEN RETURN; END IF;
 SELECT * INTO pin FROM hookstride_data.versioned_billing_connection_pin p
 WHERE p.singleton AND p.target_id=requested_target
   AND p.runtime_manifest_digest=requested_manifest AND p.commissioning_until>clock_timestamp()
 FOR SHARE NOWAIT;
 IF NOT FOUND OR NOT EXISTS(SELECT FROM pg_database d CROSS JOIN pg_control_system() control
    JOIN hookstride_data.workspace_escrow_authority a ON a.singleton AND a.id=pin.target_id
    WHERE d.datname=current_database() AND d.oid=pin.database_oid
      AND pin.server_address=inet_server_addr() AND pin.server_port=inet_server_port()
      AND pin.system_identifier_sha256=encode(
           sha256(convert_to(control.system_identifier::text,'UTF8')),'hex'))
 THEN RETURN; END IF;
 -- No connection can stand in for another service audience, even when the
 -- same role credential has two mechanically valid pin rows.
 FOR row IN SELECT * FROM hookstride_data.versioned_billing_connection_observations(
   requested_target,requested_manifest) LOOP
   component:=row.kind; available:=false;
   IF row.observed THEN
      SELECT * INTO role_pin FROM (
        SELECT 'base'::text kind,pin.base_login_oid login_oid,pin.commissioning_until
        UNION ALL SELECT 'router',r.login_oid,r.commissioning_until
          FROM hookstride_data.versioned_billing_router_runtime r
          WHERE r.singleton AND r.target_id=requested_target
            AND r.runtime_manifest_digest=requested_manifest
        UNION ALL SELECT r.kind,r.login_oid,r.commissioning_until
          FROM hookstride_data.versioned_billing_role_commission r
          WHERE r.target_id=requested_target AND r.runtime_manifest_digest=requested_manifest
      ) all_roles WHERE all_roles.kind=row.kind;
      IF FOUND THEN
        available:=hookstride_data.versioned_billing_role_readback(
           role_pin.kind,role_pin.login_oid,requested_target,requested_manifest,
           least(pin.commissioning_until,role_pin.commissioning_until));
      END IF;
   END IF;
   RETURN NEXT;
 END LOOP;
 component:='private_control_wire';
 available:=hookstride_data.versioned_private_control_wire_current(requested_target,requested_manifest);
 RETURN NEXT;
 component:='hold_notice';
 available:=false;
 IF to_regprocedure('hookstride_data.versioned_hold_notice_private()') IS NOT NULL THEN
  SELECT hookstride_data.versioned_hold_notice_private() AND EXISTS(
    SELECT FROM public.billing_versionedholdnoticehealth h WHERE h.id=1
      AND h.target_id=requested_target AND h.runtime_manifest_digest=requested_manifest
      AND h.ready_at<=clock_timestamp() AND h.ready_at>clock_timestamp()-interval '180 seconds')
   INTO available;
 END IF;
 RETURN NEXT;
EXCEPTION WHEN undefined_table OR undefined_function OR lock_not_available OR SQLSTATE 'HSB02' THEN
 RETURN;
END;
$status$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_operational_status(uuid,text) FROM PUBLIC;
