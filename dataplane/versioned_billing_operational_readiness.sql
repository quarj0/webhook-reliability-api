-- Dormant operational evidence recorded only by successful actual pinned
-- restricted TLS sessions. No roles, grants, credentials or feature activation.
CREATE TABLE hookstride_data.versioned_billing_service_observation (
 kind text PRIMARY KEY CHECK(kind IN(
   'base','router','outbound','inbound','event_scope','custom_scope',
   'replay_worker','replay_publisher','polling_runtime','polling_publisher','polling_control',
   'inbound_scope','mtls_publisher','mtls_inbound_publisher','mtls_listener','mtls_writer','hold_worker')),
 login_oid oid NOT NULL,
 target_id uuid NOT NULL,
 runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest ~ '^[a-f0-9]{64}$'),
 observed_at timestamptz NOT NULL CHECK(isfinite(observed_at)),
 expires_at timestamptz NOT NULL CHECK(isfinite(expires_at) AND expires_at>observed_at
                                      AND expires_at<=observed_at+interval '90 seconds')
);
REVOKE ALL ON TABLE hookstride_data.versioned_billing_service_observation FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_billing_observation_scope(caller oid)
RETURNS TABLE(kind text,login_oid oid,target_id uuid,runtime_manifest_digest text,commissioning_until timestamptz)
LANGUAGE sql STABLE SET search_path=pg_catalog AS $scope$
 SELECT 'base',p.base_login_oid,p.target_id,p.runtime_manifest_digest,p.commissioning_until
 FROM hookstride_data.versioned_billing_connection_pin p WHERE p.singleton AND p.base_login_oid=caller
 UNION ALL
 SELECT 'router',r.login_oid,r.target_id,r.runtime_manifest_digest,least(r.commissioning_until,p.commissioning_until)
 FROM hookstride_data.versioned_billing_router_runtime r
 JOIN hookstride_data.versioned_billing_connection_pin p ON p.singleton
   AND p.target_id=r.target_id AND p.runtime_manifest_digest=r.runtime_manifest_digest
 WHERE r.singleton AND r.login_oid=caller
 UNION ALL
 SELECT r.kind,r.login_oid,r.target_id,r.runtime_manifest_digest,least(r.commissioning_until,p.commissioning_until)
 FROM hookstride_data.versioned_billing_role_commission r
 JOIN hookstride_data.versioned_billing_connection_pin p ON p.singleton
   AND p.target_id=r.target_id AND p.runtime_manifest_digest=r.runtime_manifest_digest
 WHERE r.login_oid=caller;
$scope$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_observation_scope(oid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_versioned_billing_service_observation()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
DECLARE expected record;
BEGIN
 IF TG_OP='DELETE' THEN RAISE insufficient_privilege USING MESSAGE='billing observation cannot be removed'; END IF;
 SELECT * INTO STRICT expected FROM hookstride_data.versioned_billing_observation_scope(session_user::regrole::oid);
 IF current_user::regrole::oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
    OR current_setting('role',true) IS DISTINCT FROM 'none'
    OR NOT EXISTS(SELECT FROM pg_stat_ssl WHERE pid=pg_backend_pid() AND ssl)
    OR (NEW.kind,NEW.login_oid,NEW.target_id,NEW.runtime_manifest_digest)
        IS DISTINCT FROM (expected.kind,expected.login_oid,expected.target_id,expected.runtime_manifest_digest)
    OR NEW.observed_at>clock_timestamp()
    OR NEW.observed_at<clock_timestamp()-interval '5 seconds'
    OR NEW.expires_at<=clock_timestamp()
    OR NEW.expires_at>expected.commissioning_until
    OR (TG_OP='UPDATE' AND (NEW.kind<>OLD.kind OR NEW.observed_at<=OLD.observed_at))
 THEN RAISE insufficient_privilege USING MESSAGE='billing observation scope unavailable'; END IF;
 RETURN NEW;
EXCEPTION WHEN no_data_found OR too_many_rows THEN
 RAISE insufficient_privilege USING MESSAGE='billing observation scope unavailable';
END;
$guard$;
CREATE TRIGGER guard_versioned_billing_service_observation
BEFORE INSERT OR UPDATE OR DELETE ON hookstride_data.versioned_billing_service_observation
FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_versioned_billing_service_observation();
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_billing_service_observation() FROM PUBLIC;

CREATE FUNCTION hookstride_data.observe_versioned_billing_connection(caller oid,requested_target uuid,manifest text)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $observe$
DECLARE expected record; observed timestamptz; deadline timestamptz;
BEGIN
 IF caller<>session_user::regrole::oid THEN RETURN; END IF;
 SELECT * INTO STRICT expected FROM hookstride_data.versioned_billing_observation_scope(caller);
 observed:=clock_timestamp();
 deadline:=least(expected.commissioning_until,observed+interval '90 seconds');
 IF (expected.target_id,expected.runtime_manifest_digest) IS DISTINCT FROM (requested_target,manifest)
    OR deadline<=observed THEN RETURN; END IF;
 -- Best-effort bounded evidence only: do not serialise the acceptance hot
 -- path on one per-role row. Failed or missing evidence never enables sale.
 IF EXISTS(SELECT FROM hookstride_data.versioned_billing_service_observation x
    WHERE x.kind=expected.kind AND x.login_oid=caller AND x.target_id=requested_target
      AND x.runtime_manifest_digest=manifest AND x.observed_at>observed-interval '30 seconds'
      AND x.expires_at<=expected.commissioning_until AND x.expires_at>observed+interval '15 seconds')
 OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-billing-observation:'||expected.kind,0))
 THEN RETURN; END IF;
 INSERT INTO hookstride_data.versioned_billing_service_observation(kind,login_oid,target_id,runtime_manifest_digest,observed_at,expires_at)
 VALUES(expected.kind,caller,requested_target,manifest,observed,deadline)
 ON CONFLICT(kind) DO UPDATE SET login_oid=EXCLUDED.login_oid,target_id=EXCLUDED.target_id,
 runtime_manifest_digest=EXCLUDED.runtime_manifest_digest,observed_at=EXCLUDED.observed_at,expires_at=EXCLUDED.expires_at
 WHERE versioned_billing_service_observation.observed_at<EXCLUDED.observed_at;
EXCEPTION WHEN no_data_found OR too_many_rows OR lock_not_available THEN
 RETURN;
END;
$observe$;
REVOKE ALL ON FUNCTION hookstride_data.observe_versioned_billing_connection(oid,uuid,text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.versioned_billing_connection_pins_private()
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $acl$
DECLARE owner_oid oid; rel oid; name text; helper_oid oid; identity_oid oid; permitted oid[]; private_helpers oid[];
BEGIN
 SELECT nspowner INTO owner_oid FROM pg_namespace WHERE nspname='hookstride_data';
 IF owner_oid IS NULL THEN RETURN false; END IF;
 FOREACH name IN ARRAY ARRAY[
   'versioned_billing_connection_pin','versioned_billing_router_runtime',
   'versioned_billing_role_commission','event_plan_outbound_runtime',
   'event_plan_inbound_runtime','event_plan_scope_publisher_runtime',
   'custom_scope_publisher_runtime','versioned_billing_service_observation'
 ] LOOP
   rel:=to_regclass('hookstride_data.'||name)::oid;
   IF rel IS NULL THEN
     IF name IN('event_plan_scope_publisher_runtime','custom_scope_publisher_runtime') THEN CONTINUE; END IF;
     RETURN false;
   END IF;
   IF NOT EXISTS(SELECT FROM pg_class c WHERE c.oid=rel AND c.relowner=owner_oid AND c.relkind='r')
      OR EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
                WHERE c.oid=rel AND a.grantee<>owner_oid)
      OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
                WHERE c.attrelid=rel AND a.grantee<>owner_oid)
      OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
          AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
          AND (
            pg_has_role(r.oid,owner_oid,'MEMBER')
            OR pg_has_role(r.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
            OR pg_has_role(r.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
            OR has_table_privilege(r.oid,rel,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
            OR has_any_column_privilege(r.oid,rel,'SELECT,INSERT,UPDATE,REFERENCES')))
   THEN RETURN false; END IF;
 END LOOP;
 helper_oid:='hookstride_data.versioned_billing_connection_pins_private()'::regprocedure::oid;
 identity_oid:=to_regprocedure('hookstride_data.versioned_billing_connection_identity()')::oid;
 IF identity_oid IS NULL OR NOT EXISTS(SELECT FROM pg_proc WHERE oid=helper_oid AND proowner=owner_oid)
    OR NOT EXISTS(SELECT FROM pg_proc WHERE oid=identity_oid AND proowner=owner_oid AND prosecdef)
 THEN RETURN false; END IF;
 private_helpers:=ARRAY[helper_oid,
   'hookstride_data.versioned_billing_observation_scope(oid)'::regprocedure::oid,
   'hookstride_data.guard_versioned_billing_service_observation()'::regprocedure::oid,
   'hookstride_data.observe_versioned_billing_connection(oid,uuid,text)'::regprocedure::oid,
   to_regprocedure('hookstride_data.versioned_billing_connection_observations(uuid,text)')::oid];
 IF array_position(private_helpers,NULL) IS NOT NULL OR
   EXISTS(SELECT FROM pg_proc p WHERE p.oid=ANY(private_helpers) AND p.proowner<>owner_oid)
 THEN RETURN false; END IF;
 SELECT coalesce(array_agg(DISTINCT login),'{}'::oid[]) INTO permitted FROM (
   SELECT base_login_oid login FROM hookstride_data.versioned_billing_connection_pin
   UNION ALL SELECT login_oid FROM hookstride_data.versioned_billing_router_runtime
   UNION ALL SELECT login_oid FROM hookstride_data.versioned_billing_role_commission
 ) roles;
 IF EXISTS(SELECT FROM pg_proc f CROSS JOIN LATERAL aclexplode(coalesce(f.proacl,acldefault('f',f.proowner))) a
   WHERE (f.oid=ANY(private_helpers) AND a.grantee<>owner_oid)
     OR (f.oid=identity_oid AND a.grantee<>owner_oid
          AND (NOT a.grantee=ANY(permitted) OR a.is_grantable)))
 OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
   AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
   AND (EXISTS(SELECT FROM unnest(private_helpers) f WHERE has_function_privilege(r.oid,f,'EXECUTE'))
        OR (has_function_privilege(r.oid,identity_oid,'EXECUTE')
             AND NOT r.oid=ANY(permitted))
        OR has_function_privilege(r.oid,identity_oid,'EXECUTE WITH GRANT OPTION')))
 THEN RETURN false; END IF;
 RETURN true;
END;
$acl$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_connection_pins_private() FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.versioned_billing_connection_identity()
RETURNS TABLE(database_name text,database_oid oid,server_address text,server_port integer,
              system_identifier_sha256 text,target_id uuid)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $identity$
DECLARE pin hookstride_data.versioned_billing_connection_pin%ROWTYPE;
 caller oid:=session_user::regrole::oid;
 actual_oid oid; actual_system text; actual_target uuid;
BEGIN
 SELECT * INTO pin FROM hookstride_data.versioned_billing_connection_pin WHERE singleton FOR SHARE NOWAIT;
 IF NOT FOUND OR NOT hookstride_data.versioned_billing_connection_pins_private()
    OR pin.commissioning_until<=clock_timestamp()
    OR current_setting('role',true) IS DISTINCT FROM 'none'
    OR pg_is_in_recovery()
    OR NOT EXISTS(SELECT FROM pg_roles WHERE oid=caller AND rolcanlogin
        AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole
        AND NOT rolcreatedb AND NOT rolreplication
        AND (rolvaliduntil IS NULL OR rolvaliduntil>clock_timestamp()))
    OR NOT EXISTS(SELECT FROM pg_stat_ssl WHERE pid=pg_backend_pid() AND ssl)
    OR NOT (
      caller=pin.base_login_oid
      OR EXISTS(SELECT FROM hookstride_data.versioned_billing_router_runtime r
         WHERE r.singleton AND r.login_oid=caller AND r.target_id=pin.target_id
           AND r.runtime_manifest_digest=pin.runtime_manifest_digest
           AND r.commissioning_until>clock_timestamp())
      OR EXISTS(SELECT FROM hookstride_data.versioned_billing_role_commission r
         WHERE r.login_oid=caller AND r.target_id=pin.target_id
           AND r.runtime_manifest_digest=pin.runtime_manifest_digest
           AND r.commissioning_until>clock_timestamp())
    )
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='billing physical database unavailable'; END IF;
 SELECT d.oid INTO actual_oid FROM pg_database d WHERE d.datname=current_database();
 SELECT encode(sha256(convert_to(c.system_identifier::text,'UTF8')),'hex')
 INTO actual_system FROM pg_control_system() c;
 SELECT a.id INTO actual_target FROM hookstride_data.workspace_escrow_authority a WHERE a.singleton;
 IF actual_oid IS DISTINCT FROM pin.database_oid
    OR actual_system IS DISTINCT FROM pin.system_identifier_sha256
    OR actual_target IS DISTINCT FROM pin.target_id
    OR inet_server_addr() IS DISTINCT FROM pin.server_address
    OR inet_server_port() IS DISTINCT FROM pin.server_port
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='billing physical database differs'; END IF;
 -- This is evidence of an actual authenticated TLS acquisition, not an
 -- availability assertion for the worker's full contract. A read-only
 -- transaction remains usable and an unobserved service never counts ready.
 IF current_setting('transaction_read_only',true)='off' THEN
   PERFORM hookstride_data.observe_versioned_billing_connection(caller,pin.target_id,pin.runtime_manifest_digest);
 END IF;
 RETURN QUERY SELECT current_database()::text,actual_oid,inet_server_addr()::text,
    inet_server_port(),actual_system,actual_target;
EXCEPTION WHEN lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='billing physical database unavailable';
END;
$identity$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_connection_identity() FROM PUBLIC;

-- Source owner may inspect this bounded role matrix, never credentials.
-- A true connection result is NOT checkout readiness: exact role-specific
-- permissions, active worker/publisher receipts, source scopes and commercial
-- policy still require independent proof.
CREATE FUNCTION hookstride_data.versioned_billing_connection_observations(requested_target uuid,manifest text)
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
   'inbound_scope','mtls_publisher','mtls_inbound_publisher','mtls_listener','mtls_writer','hold_worker']) expected(kind);
$matrix$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_connection_observations(uuid,text) FROM PUBLIC;
DO $owner$
BEGIN
 IF current_user<>session_user OR current_user::regrole::oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
     OR NOT hookstride_data.versioned_billing_connection_pins_private()
 THEN RAISE insufficient_privilege USING MESSAGE='billing observation owner unavailable'; END IF;
END;
$owner$;
