-- Owner-pinned physical database identity for the versioned normal ingress.
-- No grants, host configuration or identity row are created by this script.
CREATE TABLE hookstride_data.versioned_billing_connection_pin(
 singleton boolean PRIMARY KEY CHECK(singleton),
 base_login_oid oid NOT NULL,
 target_id uuid NOT NULL,
 runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest ~ '^[a-f0-9]{64}$'),
 database_oid oid NOT NULL,
 system_identifier_sha256 text NOT NULL CHECK(system_identifier_sha256 ~ '^[a-f0-9]{64}$'),
 server_address inet NOT NULL,
 server_port integer NOT NULL CHECK(server_port BETWEEN 1 AND 65535),
 commissioning_until timestamptz NOT NULL CHECK(isfinite(commissioning_until))
);
REVOKE ALL ON TABLE hookstride_data.versioned_billing_connection_pin FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_billing_connection_identity()
RETURNS TABLE(database_name text,database_oid oid,server_address text,server_port integer,
              system_identifier_sha256 text,target_id uuid)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $identity$
DECLARE pin hookstride_data.versioned_billing_connection_pin%ROWTYPE;
 caller oid:=session_user::regrole::oid;
 actual_oid oid; actual_system text; actual_target uuid;
BEGIN
 SELECT * INTO pin FROM hookstride_data.versioned_billing_connection_pin WHERE singleton FOR SHARE NOWAIT;
 IF NOT FOUND OR pin.commissioning_until<=clock_timestamp()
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
 RETURN QUERY SELECT current_database()::text,actual_oid,inet_server_addr()::text,
    inet_server_port(),actual_system,actual_target;
EXCEPTION WHEN lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='billing physical database unavailable';
END;
$identity$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_connection_identity() FROM PUBLIC;

DO $acl$
DECLARE owner_oid oid; object_id oid;
BEGIN
 SELECT oid INTO owner_oid FROM pg_roles WHERE rolname=current_user;
 IF current_user<>session_user OR (SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')<>owner_oid
    OR EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
       WHERE d.defaclrole=owner_oid AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
         AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_oid)
 THEN RAISE insufficient_privilege USING MESSAGE='billing identity owner unavailable'; END IF;
 object_id:='hookstride_data.versioned_billing_connection_pin'::regclass::oid;
 IF (SELECT relowner FROM pg_class WHERE oid=object_id)<>owner_oid
    OR EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
      WHERE c.oid=object_id AND a.grantee<>owner_oid)
    OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
      WHERE c.attrelid=object_id AND a.grantee<>owner_oid)
 THEN RAISE insufficient_privilege USING MESSAGE='billing identity ACL unavailable'; END IF;
 object_id:='hookstride_data.versioned_billing_connection_identity()'::regprocedure::oid;
 IF (SELECT proowner FROM pg_proc WHERE oid=object_id)<>owner_oid
      OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
        WHERE p.oid=object_id AND a.grantee<>owner_oid)
 THEN RAISE insufficient_privilege USING MESSAGE='billing identity function ACL unavailable'; END IF;
END;
$acl$;
