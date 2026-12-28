-- Private signed dashboard command proof is a distinct one-use service
-- authority. No product toggle, public APIKey, source token material or
-- service grant is created by this dormant schema.
ALTER TABLE hookstride_data.versioned_billing_role_commission
 DROP CONSTRAINT versioned_billing_role_commission_kind_check;
ALTER TABLE hookstride_data.versioned_billing_role_commission
 ADD CONSTRAINT versioned_billing_role_commission_kind_check CHECK(kind IN(
 'outbound','inbound','event_scope','custom_scope','replay_worker','replay_publisher',
 'polling_runtime','polling_publisher','polling_control','inbound_scope','mtls_publisher',
 'mtls_inbound_publisher','mtls_listener','mtls_writer','hold_worker',
 'private_control_listener','private_control_writer'));
ALTER TABLE hookstride_data.versioned_billing_service_observation
 DROP CONSTRAINT versioned_billing_service_observation_kind_check;
ALTER TABLE hookstride_data.versioned_billing_service_observation
 ADD CONSTRAINT versioned_billing_service_observation_kind_check CHECK(kind IN(
 'base','router','outbound','inbound','event_scope','custom_scope','replay_worker','replay_publisher',
 'polling_runtime','polling_publisher','polling_control','inbound_scope','mtls_publisher',
 'mtls_inbound_publisher','mtls_listener','mtls_writer','hold_worker',
 'private_control_listener','private_control_writer'));

CREATE TABLE hookstride_data.versioned_private_control_verifier(
 singleton boolean PRIMARY KEY CHECK(singleton),
 target_id uuid NOT NULL,runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest~'^[a-f0-9]{64}$'),
 public_key bytea NOT NULL CHECK(octet_length(public_key)=32),
 expires_at timestamptz NOT NULL CHECK(isfinite(expires_at))
);
CREATE TABLE hookstride_data.versioned_private_control_proof(
 proof_digest bytea PRIMARY KEY CHECK(octet_length(proof_digest)=32),
 command_digest bytea NOT NULL CHECK(octet_length(command_digest)=32),
 verifier_key_id text NOT NULL CHECK(verifier_key_id~'^[a-f0-9]{64}$'),
 actor_id uuid NOT NULL,session_id uuid NOT NULL,membership_id uuid NOT NULL,
 member_role text NOT NULL CHECK(member_role IN('owner','admin','developer')),
 deferred_mfa boolean NOT NULL,
 workspace_id uuid NOT NULL,project_id uuid NOT NULL,handoff_epoch uuid NOT NULL,
 target_id uuid NOT NULL,runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest~'^[a-f0-9]{64}$'),
 config_generation bigint NOT NULL CHECK(config_generation>0),
 action text NOT NULL CHECK(action IN('studio','quick','replay','bulk_replay')),
 request_id uuid NOT NULL,destination_id uuid,event_type text,payload_digest bytea,replay_event_id uuid,
 listener_login oid NOT NULL,command_expires bigint NOT NULL,
 expires_at timestamptz NOT NULL CHECK(isfinite(expires_at)),
 created_at timestamptz NOT NULL CHECK(isfinite(created_at) AND expires_at>created_at
                                      AND expires_at<=created_at+interval '10 seconds'),
 CHECK((action IN('studio','quick') AND destination_id IS NOT NULL
          AND event_type IS NOT NULL AND payload_digest IS NOT NULL
          AND event_type COLLATE "C"~'^[ -~]{1,160}$' AND octet_length(payload_digest)=32
          AND replay_event_id IS NULL)
    OR (action IN('replay','bulk_replay') AND destination_id IS NULL AND event_type IS NULL
          AND payload_digest IS NULL AND replay_event_id IS NOT NULL))
);
CREATE INDEX versioned_private_control_proof_project_expiry
 ON hookstride_data.versioned_private_control_proof(project_id,expires_at);
CREATE TABLE hookstride_data.versioned_private_control_marker(
 transaction_id xid8 PRIMARY KEY,
 proof_digest bytea NOT NULL UNIQUE CHECK(octet_length(proof_digest)=32),
 writer_login oid NOT NULL
);
REVOKE ALL ON TABLE hookstride_data.versioned_private_control_verifier,
 hookstride_data.versioned_private_control_proof,hookstride_data.versioned_private_control_marker FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_private_control_pins_private()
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
   'hookstride_data.versioned_private_control_marker'::regclass::oid] LOOP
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

CREATE FUNCTION hookstride_data.publish_versioned_private_control_verifier(requested_target uuid,manifest text)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $publish$
DECLARE pinned record; source_key bytea;
BEGIN
 IF current_user<>session_user OR current_user::regrole::oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
   OR current_setting('role',true) IS DISTINCT FROM 'none'
   OR NOT hookstride_data.versioned_private_control_pins_private()
 THEN RAISE insufficient_privilege USING MESSAGE='private control verifier source unavailable'; END IF;
 SELECT p.* INTO STRICT pinned FROM hookstride_data.versioned_billing_connection_pin p
 JOIN hookstride_data.workspace_escrow_authority target ON target.singleton AND target.id=p.target_id
 JOIN pg_database d ON d.datname=current_database() AND d.oid=p.database_oid
 CROSS JOIN pg_control_system() system
 WHERE p.singleton AND p.target_id=requested_target AND p.runtime_manifest_digest=manifest
   AND p.commissioning_until>clock_timestamp() AND p.server_address=inet_server_addr()
   AND p.server_port=inet_server_port()
   AND p.system_identifier_sha256=encode(sha256(convert_to(system.system_identifier::text,'UTF8')),'hex')
 FOR SHARE OF p,target NOWAIT;
 SELECT v.public_key INTO source_key FROM public.destinations_versionedcontrolverifier v WHERE v.id=1 FOR SHARE NOWAIT;
 IF source_key IS NULL OR octet_length(source_key)<>32 THEN
   DELETE FROM hookstride_data.versioned_private_control_verifier WHERE singleton;
   RETURN false;
 END IF;
 INSERT INTO hookstride_data.versioned_private_control_verifier VALUES(
  true,requested_target,manifest,source_key,least(pinned.commissioning_until,clock_timestamp()+interval '90 seconds'))
 ON CONFLICT(singleton) DO UPDATE SET target_id=EXCLUDED.target_id,runtime_manifest_digest=EXCLUDED.runtime_manifest_digest,
   public_key=EXCLUDED.public_key,expires_at=EXCLUDED.expires_at;
 RETURN true;
EXCEPTION WHEN no_data_found OR too_many_rows OR lock_not_available THEN RETURN false;
END;
$publish$;
REVOKE ALL ON FUNCTION hookstride_data.publish_versioned_private_control_verifier(uuid,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_versioned_private_control_verifier()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
BEGIN
 IF current_user<>session_user OR current_user::regrole::oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
 THEN RAISE insufficient_privilege USING MESSAGE='private control verifier owner unavailable'; END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 IF NOT EXISTS(SELECT FROM public.destinations_versionedcontrolverifier s
   JOIN hookstride_data.versioned_billing_connection_pin p ON p.singleton
   WHERE s.id=1 AND s.public_key=NEW.public_key AND p.target_id=NEW.target_id
     AND p.runtime_manifest_digest=NEW.runtime_manifest_digest
     AND p.commissioning_until>=NEW.expires_at AND NEW.expires_at>clock_timestamp()
     AND NEW.expires_at<=clock_timestamp()+interval '90 seconds')
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private source verifier pin unavailable'; END IF;
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_private_control_verifier() FROM PUBLIC;
CREATE TRIGGER guard_versioned_private_control_verifier BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.versioned_private_control_verifier FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_versioned_private_control_verifier();

CREATE FUNCTION hookstride_data.versioned_private_control_role_state(requested_kind text)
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
     to_regprocedure('hookstride_data.versioned_private_control_observe(jsonb,bytea,text,uuid)')::oid];
 ELSE
   allowlist:=allowlist||to_regprocedure('hookstride_data.versioned_private_control_accept(bytea,text,jsonb,uuid)')::oid;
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

CREATE FUNCTION hookstride_data.versioned_private_control_current_verifier(
 requested_target uuid,manifest text,expected_key_id text DEFAULT NULL)
RETURNS SETOF hookstride_data.versioned_private_control_verifier LANGUAGE plpgsql SET search_path=pg_catalog AS $read$
BEGIN
 RETURN QUERY SELECT v.* FROM hookstride_data.versioned_private_control_verifier v
 JOIN public.destinations_versionedcontrolverifier s ON s.id=1 AND s.public_key=v.public_key
 WHERE v.singleton AND v.target_id=requested_target AND v.runtime_manifest_digest=manifest
   AND v.expires_at>clock_timestamp()
   AND (expected_key_id IS NULL OR encode(sha256(v.public_key),'hex')=expected_key_id)
 FOR SHARE OF v,s NOWAIT;
END;
$read$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_private_control_current_verifier(uuid,text,text) FROM PUBLIC;
CREATE FUNCTION hookstride_data.versioned_private_control_read_verifier()
RETURNS TABLE(public_key bytea,target_id uuid,runtime_manifest_digest text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $read$
DECLARE pin record;
BEGIN
 SELECT * INTO STRICT pin FROM hookstride_data.versioned_private_control_role_state('private_control_listener');
 RETURN QUERY SELECT v.public_key,v.target_id,v.runtime_manifest_digest
 FROM hookstride_data.versioned_private_control_current_verifier(
   pin.target_id,pin.runtime_manifest_digest,NULL) v;
END;
$read$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_private_control_read_verifier() FROM PUBLIC;

-- Common exact command identity from already authenticated signed bytes.
-- The role boundaries do not claim SQL independently verifies Ed25519.
CREATE FUNCTION hookstride_data.versioned_private_control_command_scope(
 command jsonb,requested_target uuid,manifest text,key_id text)
RETURNS bigint LANGUAGE plpgsql SET search_path=pg_catalog AS $scope$
DECLARE action text; expires bigint; issued bigint; generation bigint; count_fields integer; parsed uuid;
BEGIN
 IF jsonb_typeof(command) IS DISTINCT FROM 'object'
   OR command->>'contract' IS DISTINCT FROM 'hookstride.versioned-control.v1'
   OR command->>'target' IS DISTINCT FROM requested_target::text
   OR command->>'manifest' IS DISTINCT FROM manifest
   OR key_id IS NULL OR key_id!~'^[a-f0-9]{64}$'
   OR NOT EXISTS(SELECT FROM hookstride_data.versioned_private_control_current_verifier(
          requested_target,manifest,key_id))
   OR command->>'mfa_mode' IS NULL OR command->>'mfa_mode' NOT IN('regular','deferred')
   OR command->>'role' IS NULL OR command->>'role' NOT IN('owner','admin','developer')
   OR command->>'request_id' IS NULL OR command->>'request_id' COLLATE "C"!~'^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
   OR command->>'request_id'='00000000-0000-0000-0000-000000000000'
   OR jsonb_typeof(command->'generation') IS DISTINCT FROM 'number'
   OR jsonb_typeof(command->'issued_at') IS DISTINCT FROM 'number'
   OR jsonb_typeof(command->'expires_at') IS DISTINCT FROM 'number'
 THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid private command authority'; END IF;
 action:=command->>'action';
 expires:=(command->>'expires_at')::bigint; issued:=(command->>'issued_at')::bigint;
 generation:=(command->>'generation')::bigint;
 SELECT count(*) INTO count_fields FROM jsonb_object_keys(command);
 IF action IS NULL OR action NOT IN('studio','quick','studio_capability','replay_capability','replay','bulk_replay') OR generation<=0 OR issued>extract(epoch FROM clock_timestamp())+2
   OR expires<=issued OR expires>issued+15 OR expires<=extract(epoch FROM clock_timestamp())
   OR NOT (command ?& ARRAY['actor','session','membership','workspace','project','handoff','role',
       'mfa_mode','request_id','target','manifest','generation','issued_at','expires_at','contract','action'])
   OR (action IN('studio','quick') AND (count_fields<>20 OR NOT(command ?& ARRAY[
        'destination','event_type','payload_json','payload_sha256'])))
   OR (action='studio_capability' AND (count_fields<>17 OR NOT command ? 'destination'))
   OR (action='replay_capability' AND count_fields<>16)
   OR (action='replay' AND (count_fields<>17 OR NOT command ? 'source_event'))
   OR (action='bulk_replay' AND (count_fields<>17 OR jsonb_typeof(command->'source_events') IS DISTINCT FROM 'array'
          OR jsonb_array_length(command->'source_events') NOT BETWEEN 1 AND 25))
 THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid private command scope'; END IF;
 IF EXISTS(SELECT FROM unnest(ARRAY['actor','session','membership','workspace','project','handoff','request_id']) field
    WHERE jsonb_typeof(command->field) IS DISTINCT FROM 'string'
      OR (command->>field) COLLATE "C"!~'^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
      OR command->>field='00000000-0000-0000-0000-000000000000')
 THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid private command identity'; END IF;
 IF action IN('studio','quick','studio_capability') THEN
   parsed:=(command->>'destination')::uuid;
   IF NOT EXISTS(SELECT FROM public.webhooks_endpoint e
       JOIN hookstride_data.destinations d ON d.project_id=e.project_id AND d.id=e.id
       WHERE e.id=parsed AND e.project_id=(command->>'project')::uuid
         AND e.is_active AND e.transport='http' AND d.active AND d.transport='http'
       FOR SHARE OF e,d NOWAIT)
   THEN RAISE EXCEPTION USING ERRCODE='HS404',MESSAGE='private destination unavailable'; END IF;
 END IF;
 RETURN hookstride_data.versioned_private_control_scope(
   (command->>'actor')::uuid,(command->>'session')::uuid,(command->>'membership')::uuid,
   (command->>'workspace')::uuid,(command->>'project')::uuid,(command->>'handoff')::uuid,
   generation,command->>'role',action,expires,command->>'mfa_mode'='deferred');
EXCEPTION WHEN invalid_text_representation OR numeric_value_out_of_range OR lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid private command scope';
END;
$scope$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_private_control_command_scope(jsonb,uuid,text,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_private_control_capability(command jsonb,key_id text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $cap$
DECLARE pin record; generation bigint; selected_plan text;
BEGIN
 SELECT * INTO STRICT pin FROM hookstride_data.versioned_private_control_role_state('private_control_listener');
 generation:=hookstride_data.versioned_private_control_command_scope(
   command,pin.target_id,pin.runtime_manifest_digest,key_id);
 selected_plan:=hookstride_data.versioned_replay_current_plan((command->>'project')::uuid);
 RETURN jsonb_build_object('contract',command->>'contract','project',command->>'project',
  'workspace',command->>'workspace','handoff',command->>'handoff','generation',generation,
  'target',pin.target_id,'manifest',pin.runtime_manifest_digest,'request_id',command->>'request_id',
  'destination',command->>'destination',
  'single',true,'bulk',coalesce(selected_plan IN('flex','team','custom'),false),'max_batch',25);
END;
$cap$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_private_control_capability(jsonb,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_versioned_private_control_proof()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
DECLARE pin record;
BEGIN
 IF TG_OP='UPDATE' THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private control proof immutable';
 END IF;
 IF TG_OP='DELETE' THEN
   IF OLD.expires_at<=clock_timestamp() AND EXISTS(
      SELECT FROM hookstride_data.versioned_billing_role_commission c
      WHERE c.kind='private_control_listener' AND c.login_oid=session_user::regrole::oid)
   THEN
      PERFORM hookstride_data.versioned_private_control_role_state('private_control_listener');
      RETURN OLD;
   END IF;
   PERFORM hookstride_data.versioned_private_control_role_state('private_control_writer');
   IF NOT EXISTS(SELECT FROM hookstride_data.versioned_private_control_marker m
      WHERE m.transaction_id=pg_current_xact_id() AND m.writer_login=session_user::regrole::oid
        AND m.proof_digest=OLD.proof_digest)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private control proof is not consumed'; END IF;
   RETURN OLD;
 END IF;
 SELECT * INTO STRICT pin FROM hookstride_data.versioned_private_control_role_state('private_control_listener');
 IF NEW.listener_login<>session_user::regrole::oid
    OR (NEW.target_id,NEW.runtime_manifest_digest) IS DISTINCT FROM (pin.target_id,pin.runtime_manifest_digest)
    OR NEW.created_at>clock_timestamp() OR NEW.created_at<clock_timestamp()-interval '5 seconds'
    OR NEW.expires_at<=clock_timestamp() OR NEW.expires_at>pin.commissioning_until
    OR NEW.expires_at>to_timestamp(NEW.command_expires)
    OR NOT EXISTS(SELECT FROM hookstride_data.versioned_private_control_current_verifier(
      NEW.target_id,NEW.runtime_manifest_digest,NEW.verifier_key_id) v WHERE v.expires_at>=NEW.expires_at)
    OR hookstride_data.versioned_private_control_scope(NEW.actor_id,NEW.session_id,NEW.membership_id,
      NEW.workspace_id,NEW.project_id,NEW.handoff_epoch,NEW.config_generation,NEW.member_role,
      NEW.action,NEW.command_expires,NEW.deferred_mfa) IS DISTINCT FROM NEW.config_generation
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private control proof source differs'; END IF;
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_private_control_proof() FROM PUBLIC;
CREATE TRIGGER guard_versioned_private_control_proof BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.versioned_private_control_proof FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_versioned_private_control_proof();

CREATE FUNCTION hookstride_data.versioned_private_control_observe(
 command jsonb,command_hash bytea,key_id text,selected_event uuid DEFAULT NULL)
RETURNS bytea LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $observe$
DECLARE pin record; verifier record; nonce bytea; action text; generation bigint;
        destination uuid; event_type text; payload_sha bytea; raw text;
        source_count integer; distinct_count integer; observed timestamptz;
        deadline timestamptz; tenant uuid;
BEGIN
 SELECT * INTO STRICT pin FROM hookstride_data.versioned_private_control_role_state('private_control_listener');
 generation:=hookstride_data.versioned_private_control_command_scope(
    command,pin.target_id,pin.runtime_manifest_digest,key_id);
 SELECT * INTO STRICT verifier FROM hookstride_data.versioned_private_control_current_verifier(
    pin.target_id,pin.runtime_manifest_digest,key_id);
 action:=command->>'action'; tenant:=(command->>'project')::uuid;
 IF command_hash IS NULL OR octet_length(command_hash)<>32
   OR action NOT IN('studio','quick','replay','bulk_replay')
 THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid private control proof'; END IF;
 IF action IN('studio','quick') THEN
   IF selected_event IS NOT NULL OR jsonb_typeof(command->'payload_json') IS DISTINCT FROM 'string'
     OR jsonb_typeof(command->'event_type') IS DISTINCT FROM 'string'
     OR command->>'payload_sha256' COLLATE "C"!~'^[a-f0-9]{64}$'
   THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid private Studio body'; END IF;
   destination:=(command->>'destination')::uuid; event_type:=command->>'event_type';
   raw:=command->>'payload_json'; payload_sha:=decode(command->>'payload_sha256','hex');
   IF octet_length(raw) NOT BETWEEN 1 AND 262144 OR event_type COLLATE "C"!~'^[ -~]{1,160}$'
     OR btrim(event_type)='' OR sha256(convert_to(raw,'UTF8')) IS DISTINCT FROM payload_sha
     OR (action='quick' AND (event_type<>'webhook.test' OR raw<>'{"source":"destination_setup"}'))
   THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid private Studio body'; END IF;
   PERFORM raw::jsonb;
 ELSE
   IF selected_event IS NULL THEN
      RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='missing private replay selection'; END IF;
   IF action='replay' AND (command->>'source_event')::uuid IS DISTINCT FROM selected_event THEN
      RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private replay selection differs'; END IF;
   IF action='bulk_replay' THEN
     SELECT count(*),count(DISTINCT entry.value) INTO source_count,distinct_count
     FROM jsonb_array_elements_text(command->'source_events') entry(value)
     WHERE entry.value COLLATE "C"~'^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
       AND entry.value<>'00000000-0000-0000-0000-000000000000';
     IF source_count<>jsonb_array_length(command->'source_events') OR distinct_count<>source_count
       OR NOT EXISTS(SELECT FROM jsonb_array_elements_text(command->'source_events') entry(value)
          WHERE entry.value=selected_event::text)
     THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private bulk replay selection differs'; END IF;
   END IF;
 END IF;
 -- Bounded cleanup and active receipt inventory; proof rows contain only
 -- identity/scope/digests, never the user payload or actual bearer token.
 WITH expired AS (SELECT proof_digest FROM hookstride_data.versioned_private_control_proof
    WHERE project_id=tenant AND expires_at<=clock_timestamp()
    ORDER BY expires_at LIMIT 100 FOR UPDATE SKIP LOCKED)
 DELETE FROM hookstride_data.versioned_private_control_proof p USING expired
 WHERE p.proof_digest=expired.proof_digest;
 IF (SELECT count(*) FROM(SELECT 1 FROM hookstride_data.versioned_private_control_proof
     WHERE project_id=tenant AND expires_at>clock_timestamp() LIMIT 64) active)>63
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private command listener busy'; END IF;
 observed:=clock_timestamp();
 deadline:=least(pin.commissioning_until,verifier.expires_at,
      to_timestamp((command->>'expires_at')::bigint),observed+interval '10 seconds');
 IF deadline<=observed THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private command expired'; END IF;
 nonce:=uuid_send(gen_random_uuid())||uuid_send(gen_random_uuid());
 INSERT INTO hookstride_data.versioned_private_control_proof VALUES(
   sha256(nonce),command_hash,key_id,(command->>'actor')::uuid,(command->>'session')::uuid,
   (command->>'membership')::uuid,command->>'role',command->>'mfa_mode'='deferred',
   (command->>'workspace')::uuid,tenant,(command->>'handoff')::uuid,pin.target_id,
   pin.runtime_manifest_digest,generation,action,(command->>'request_id')::uuid,destination,
   event_type,payload_sha,selected_event,session_user::regrole::oid,(command->>'expires_at')::bigint,
   deadline,observed);
 RETURN nonce;
EXCEPTION WHEN invalid_text_representation OR numeric_value_out_of_range OR lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid private command proof';
END;
$observe$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_private_control_observe(jsonb,bytea,text,uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_private_control_current_proof(proof_hash bytea)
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
     to_regprocedure('hookstride_data.versioned_private_control_observe(jsonb,bytea,text,uuid)')::oid])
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

CREATE FUNCTION hookstride_data.versioned_private_control_assert_marker(
 proof_hash bytea,expected_project uuid,requested_scope text,requested_key text,
 canonical_json text,raw_payloads jsonb,requested_replay uuid)
RETURNS TABLE(project_id uuid,workspace_id uuid,target_id uuid,runtime_manifest_digest text,
              authority_until timestamptz,action text)
LANGUAGE plpgsql SET search_path=pg_catalog AS $marker$
DECLARE proof hookstride_data.versioned_private_control_proof%ROWTYPE;
        scope text; receipt_key text; item jsonb; raw text;
BEGIN
 IF NOT EXISTS(SELECT FROM hookstride_data.versioned_private_control_marker m
   WHERE m.transaction_id=pg_current_xact_id() AND m.writer_login=session_user::regrole::oid
     AND m.proof_digest=proof_hash)
 THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private control marker unavailable'; END IF;
 SELECT * INTO STRICT proof FROM hookstride_data.versioned_private_control_current_proof(proof_hash);
 IF expected_project IS NOT NULL AND expected_project IS DISTINCT FROM proof.project_id THEN
    RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private control scope differs'; END IF;
 IF proof.action IN('studio','quick') THEN
   scope:=proof.destination_id::text;
   receipt_key:=CASE WHEN proof.action='quick' THEN 'destination-test:' ELSE 'test-studio:' END||proof.request_id::text;
   IF canonical_json IS NULL OR jsonb_typeof(canonical_json::jsonb) IS DISTINCT FROM 'array'
      OR jsonb_array_length(canonical_json::jsonb)<>1 OR jsonb_typeof(raw_payloads) IS DISTINCT FROM 'object'
      OR requested_replay IS NOT NULL OR (SELECT count(*) FROM jsonb_object_keys(raw_payloads))<>1
   THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private Studio receipt differs'; END IF;
   item:=canonical_json::jsonb->0;
   raw:=raw_payloads->>scope;
   IF item->>'endpoint' IS DISTINCT FROM scope OR item->>'event_type' IS DISTINCT FROM proof.event_type
      OR raw IS NULL OR octet_length(raw) NOT BETWEEN 1 AND 262144
      OR sha256(convert_to(raw,'UTF8')) IS DISTINCT FROM proof.payload_digest
      OR raw::jsonb IS DISTINCT FROM item->'payload'
      OR NOT EXISTS(SELECT FROM public.webhooks_endpoint e
        JOIN hookstride_data.destinations d ON d.project_id=e.project_id AND d.id=e.id
        WHERE e.id=proof.destination_id AND e.project_id=proof.project_id
          AND e.is_active AND e.transport='http' AND d.active AND d.transport='http'
        FOR SHARE OF e,d NOWAIT)
   THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private Studio payload differs'; END IF;
 ELSE
   scope:='replay:'||proof.replay_event_id::text; receipt_key:='dashboard:'||proof.request_id::text;
   IF canonical_json IS NOT NULL OR raw_payloads IS NOT NULL OR requested_replay IS DISTINCT FROM proof.replay_event_id
   THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private replay scope differs'; END IF;
 END IF;
 IF requested_scope IS DISTINCT FROM scope OR requested_key IS DISTINCT FROM receipt_key
 THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private receipt scope differs'; END IF;
 RETURN QUERY SELECT proof.project_id,proof.workspace_id,proof.target_id,proof.runtime_manifest_digest,
   proof.expires_at,proof.action;
END;
$marker$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_private_control_assert_marker(
 bytea,uuid,text,text,text,jsonb,uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_versioned_private_control_marker()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
BEGIN
 IF TG_OP='UPDATE' THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private marker immutable'; END IF;
 IF TG_OP='DELETE' THEN
   IF OLD.transaction_id<>pg_current_xact_id() OR OLD.writer_login<>session_user::regrole::oid
     OR EXISTS(SELECT FROM hookstride_data.versioned_private_control_proof p
          WHERE p.proof_digest=OLD.proof_digest)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private proof not consumed'; END IF;
   RETURN OLD;
 END IF;
 IF NEW.transaction_id<>pg_current_xact_id() OR NEW.writer_login<>session_user::regrole::oid
   OR NOT EXISTS(SELECT FROM hookstride_data.versioned_private_control_current_proof(NEW.proof_digest))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private marker scope unavailable'; END IF;
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_private_control_marker() FROM PUBLIC;
CREATE TRIGGER guard_versioned_private_control_marker BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.versioned_private_control_marker FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_versioned_private_control_marker();
CREATE FUNCTION hookstride_data.require_consumed_private_control_marker()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
BEGIN
 IF EXISTS(SELECT FROM hookstride_data.versioned_private_control_marker m WHERE m.transaction_id=NEW.transaction_id)
   OR EXISTS(SELECT FROM hookstride_data.versioned_private_control_proof p WHERE p.proof_digest=NEW.proof_digest)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private command proof not consumed'; END IF;
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.require_consumed_private_control_marker() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER require_consumed_private_control_marker
 AFTER INSERT ON hookstride_data.versioned_private_control_marker DEFERRABLE INITIALLY DEFERRED
 FOR EACH ROW EXECUTE FUNCTION hookstride_data.require_consumed_private_control_marker();

CREATE FUNCTION hookstride_data.versioned_private_control_assert_current(proof_hash bytea,expected_project uuid)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $current$
DECLARE proof hookstride_data.versioned_private_control_proof%ROWTYPE;
BEGIN
 IF NOT EXISTS(SELECT FROM hookstride_data.versioned_private_control_marker m
    WHERE m.transaction_id=pg_current_xact_id() AND m.writer_login=session_user::regrole::oid
      AND m.proof_digest=proof_hash)
 THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private control marker unavailable'; END IF;
 SELECT * INTO STRICT proof FROM hookstride_data.versioned_private_control_current_proof(proof_hash);
 IF proof.project_id IS DISTINCT FROM expected_project
    OR (proof.action IN('studio','quick') AND NOT EXISTS(
         SELECT FROM public.webhooks_endpoint e JOIN hookstride_data.destinations d
         ON d.project_id=e.project_id AND d.id=e.id
         WHERE e.id=proof.destination_id AND e.project_id=proof.project_id
         AND e.is_active AND e.transport='http' AND d.active AND d.transport='http'
         FOR SHARE OF e,d NOWAIT))
 THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private command scope differs'; END IF;
END;
$current$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_private_control_assert_current(bytea,uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_accept_outbound(
    key_digest bytea, request_scope text, request_key text,
    canonical_json text, raw_payloads jsonb, requested_replay uuid, allow_hold boolean DEFAULT false
) RETURNS TABLE(result jsonb, duplicate boolean, accepted_at timestamptz, replay_payload jsonb)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $outbound$
DECLARE
    role_pin hookstride_data.event_plan_outbound_runtime%ROWTYPE;
    mtls_mode boolean:=false;
    mtls_marker record;
    private_mode boolean:=false;
    private_marker record;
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
    private_mode:=EXISTS(SELECT FROM hookstride_data.versioned_private_control_marker marker_row
       WHERE marker_row.transaction_id=pg_current_xact_id() AND marker_row.writer_login=caller);
    IF private_mode AND mtls_mode THEN
       RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='conflicting private event authority'; END IF;
    IF private_mode THEN
        SELECT * INTO STRICT private_marker FROM hookstride_data.versioned_private_control_assert_marker(
            key_digest,NULL,request_scope,request_key,canonical_json,raw_payloads,requested_replay);
        role_pin.singleton:=true;
        role_pin.login_oid:=caller;
        role_pin.target_id:=private_marker.target_id;
        role_pin.runtime_manifest_digest:=private_marker.runtime_manifest_digest;
        role_pin.authority_until:=private_marker.authority_until;
    ELSIF mtls_mode THEN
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
    IF private_mode THEN
        tenant:=private_marker.project_id;
        workspace:=private_marker.workspace_id;
        can_read:=false;
        PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||workspace::text,0));
        PERFORM hookstride_data.versioned_private_control_assert_current(key_digest,tenant);
    ELSIF mtls_mode THEN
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
               OR (NOT mtls_mode AND NOT private_mode AND NOT EXISTS(SELECT FROM hookstride_data.api_keys k
                   WHERE k.digest=key_digest AND k.project_id=tenant AND k.revoked_at IS NULL
                     AND (k.expires_at IS NULL OR k.expires_at>clock_timestamp())))
               OR NOT EXISTS(SELECT FROM hookstride_data.projects p
                   WHERE p.id=tenant AND p.active AND p.config_expires_at>clock_timestamp())
            THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned authority expired';
            END IF;
            IF private_mode THEN
                PERFORM hookstride_data.versioned_private_control_assert_current(key_digest,tenant);
            ELSIF mtls_mode THEN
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
        IF transport<>'http' OR replay_status NOT IN('delivered','failed')
           OR (private_mode AND private_marker.action='bulk_replay' AND replay_status<>'failed') THEN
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
    IF private_mode THEN
        PERFORM hookstride_data.versioned_private_control_assert_current(key_digest,tenant);
    ELSIF mtls_mode THEN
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
       OR (NOT mtls_mode AND NOT private_mode AND NOT EXISTS(SELECT FROM hookstride_data.api_keys k
                     WHERE k.digest=key_digest AND k.project_id=tenant AND k.revoked_at IS NULL
                       AND (k.expires_at IS NULL OR k.expires_at>clock_timestamp())))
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
    IF private_mode THEN
        PERFORM hookstride_data.versioned_private_control_assert_current(key_digest,tenant);
    ELSIF mtls_mode THEN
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

CREATE FUNCTION hookstride_data.versioned_private_control_accept(
 nonce bytea,canonical_json text,raw_payloads jsonb,requested_replay uuid)
RETURNS TABLE(result jsonb,duplicate boolean,accepted_at timestamptz,replay_payload jsonb)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $accept$
DECLARE proof_hash bytea; proof hookstride_data.versioned_private_control_proof%ROWTYPE;
        receipt_scope text; receipt_key text;
BEGIN
 IF nonce IS NULL OR octet_length(nonce)<>32 THEN
   RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private control proof unavailable'; END IF;
 proof_hash:=sha256(nonce);
 SELECT * INTO STRICT proof FROM hookstride_data.versioned_private_control_current_proof(proof_hash);
 IF proof.action IN('studio','quick') THEN
   receipt_scope:=proof.destination_id::text;
   receipt_key:=CASE WHEN proof.action='quick' THEN 'destination-test:' ELSE 'test-studio:' END||proof.request_id::text;
 ELSE
   receipt_scope:='replay:'||proof.replay_event_id::text;
   receipt_key:='dashboard:'||proof.request_id::text;
 END IF;
 INSERT INTO hookstride_data.versioned_private_control_marker VALUES(
    pg_current_xact_id(),proof_hash,session_user::regrole::oid);
 PERFORM hookstride_data.versioned_private_control_assert_marker(proof_hash,proof.project_id,
    receipt_scope,receipt_key,canonical_json,raw_payloads,requested_replay);
 RETURN QUERY SELECT a.result,a.duplicate,a.accepted_at,NULL::jsonb
 FROM hookstride_data.event_plan_accept_outbound(
    proof_hash,receipt_scope,receipt_key,canonical_json,raw_payloads,requested_replay,
    proof.action IN('studio','quick')) a;
 PERFORM hookstride_data.versioned_private_control_assert_current(proof_hash,proof.project_id);
 DELETE FROM hookstride_data.versioned_private_control_proof p WHERE p.proof_digest=proof_hash;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private control proof unavailable'; END IF;
 DELETE FROM hookstride_data.versioned_private_control_marker m WHERE m.transaction_id=pg_current_xact_id();
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private control marker unavailable'; END IF;
EXCEPTION WHEN no_data_found OR too_many_rows OR lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='private control proof unavailable';
END;
$accept$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_private_control_accept(bytea,text,jsonb,uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.versioned_billing_connection_observations(requested_target uuid,manifest text)
RETURNS TABLE(kind text,observed boolean)
LANGUAGE sql STABLE SET search_path=pg_catalog AS $matrix$
 SELECT expected.kind,coalesce((
   SELECT count(*)=1 FROM hookstride_data.versioned_billing_service_observation o
   CROSS JOIN LATERAL hookstride_data.versioned_billing_observation_scope(o.login_oid) actual
   WHERE hookstride_data.versioned_billing_connection_pins_private()
     AND (SELECT count(*) FROM hookstride_data.versioned_billing_observation_scope(o.login_oid))=1
     AND o.kind=expected.kind AND o.kind=actual.kind
     AND o.login_oid=actual.login_oid AND o.target_id=requested_target AND actual.target_id=requested_target
     AND o.runtime_manifest_digest=manifest AND actual.runtime_manifest_digest=manifest
     AND o.observed_at<=statement_timestamp() AND o.expires_at>statement_timestamp()
     AND o.expires_at<=actual.commissioning_until),false)
 FROM unnest(ARRAY['base','router','outbound','inbound','event_scope','custom_scope',
   'replay_worker','replay_publisher','polling_runtime','polling_publisher','polling_control',
   'inbound_scope','mtls_publisher','mtls_inbound_publisher','mtls_listener','mtls_writer','hold_worker','private_control_listener','private_control_writer']) expected(kind);
$matrix$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_connection_observations(uuid,text) FROM PUBLIC;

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
      'hookstride_data.versioned_private_control_observe(jsonb,bytea,text,uuid)'];
 WHEN 'private_control_writer' THEN
   IF NOT hookstride_data.versioned_private_control_pins_private()
      OR NOT EXISTS(SELECT FROM hookstride_data.versioned_private_control_current_verifier(target,manifest,NULL))
   THEN RETURN false; END IF;
   signature_names:=ARRAY['hookstride_data.versioned_private_control_role_state(text)',
      'hookstride_data.versioned_private_control_accept(bytea,text,jsonb,uuid)'];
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

DO $private_acl$
DECLARE owner_oid oid; f record;
BEGIN
 owner_oid:=current_user::regrole::oid;
 IF current_user<>session_user OR NOT hookstride_data.versioned_private_control_pins_private()
 THEN RAISE insufficient_privilege USING MESSAGE='private command installer unavailable'; END IF;
 FOR f IN SELECT p.oid,p.proowner,p.proacl FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
    WHERE n.nspname='hookstride_data'
      AND (p.proname LIKE 'versioned_private_control_%' OR p.proname LIKE 'guard_versioned_private_control_%'
         OR p.proname IN('require_consumed_private_control_marker','publish_versioned_private_control_verifier'))
 LOOP
   IF f.proowner<>owner_oid OR EXISTS(
      SELECT FROM aclexplode(coalesce(f.proacl,acldefault('f',f.proowner))) a WHERE a.grantee<>owner_oid)
      OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
          AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
          AND (pg_has_role(r.oid,owner_oid,'MEMBER') OR has_function_privilege(r.oid,f.oid,'EXECUTE')))
   THEN RAISE insufficient_privilege USING MESSAGE='private command function ACL unavailable'; END IF;
 END LOOP;
END;
$private_acl$;

-- The Django source role may differ from the Go authority schema owner.
-- The source-only readback returns no private keys, payloads or target tables.
CREATE FUNCTION hookstride_data.versioned_private_control_source_descriptor(
 actor uuid,control_session uuid,member uuid,workspace uuid,tenant uuid,handoff uuid,
 member_role text,requested_action text,command_expires bigint,deferred_mfa boolean
) RETURNS TABLE(target_id uuid,generation bigint,runtime_manifest_digest text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $descriptor$
DECLARE caller oid:=session_user::regrole::oid; owner_oid oid; pin record; descriptor record;
BEGIN
 SELECT nspowner INTO owner_oid FROM pg_namespace WHERE nspname='hookstride_data';
 IF current_setting('role',true) IS DISTINCT FROM 'none'
    OR caller<>(SELECT relowner FROM pg_class WHERE oid='public.webhooks_account'::regclass)
    OR caller<>(SELECT relowner FROM pg_class WHERE oid='public.webhooks_project'::regclass)
    OR caller<>(SELECT relowner FROM pg_class WHERE oid='public.controlplane_controltoken'::regclass)
    OR caller<>(SELECT relowner FROM pg_class WHERE oid='public.controlplane_accountmembership'::regclass)
    OR caller<>(SELECT relowner FROM pg_class WHERE oid='public.destinations_versionedcontrolverifier'::regclass)
    OR (caller<>owner_oid AND NOT EXISTS(SELECT FROM pg_stat_ssl WHERE pid=pg_backend_pid() AND ssl))
    OR (caller<>owner_oid AND has_function_privilege(caller,
       'hookstride_data.versioned_private_control_source_descriptor(uuid,uuid,uuid,uuid,uuid,uuid,text,text,bigint,boolean)'::regprocedure::oid,
       'EXECUTE WITH GRANT OPTION'))
    OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
       WHERE p.oid='hookstride_data.versioned_private_control_source_descriptor(uuid,uuid,uuid,uuid,uuid,uuid,text,text,bigint,boolean)'::regprocedure::oid
         AND a.grantee<>owner_oid AND (a.grantee<>caller OR a.is_grantable))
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
 SELECT p.config_generation INTO STRICT descriptor FROM hookstride_data.projects p
 WHERE p.id=tenant AND p.versioned_billing_target_id=pin.target_id
   AND p.versioned_delivery_target_id=pin.target_id AND p.delivery_authority_handoff_epoch=handoff
 FOR SHARE NOWAIT;
 IF hookstride_data.versioned_private_control_scope(actor,control_session,member,workspace,tenant,handoff,
    descriptor.config_generation,member_role,requested_action,command_expires,deferred_mfa)
    IS DISTINCT FROM descriptor.config_generation
 THEN RETURN; END IF;
 RETURN QUERY SELECT pin.target_id,descriptor.config_generation,pin.runtime_manifest_digest;
EXCEPTION WHEN no_data_found OR too_many_rows OR lock_not_available OR SQLSTATE 'HSB02' THEN RETURN;
END;
$descriptor$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_private_control_source_descriptor(
 uuid,uuid,uuid,uuid,uuid,uuid,text,text,bigint,boolean) FROM PUBLIC;
