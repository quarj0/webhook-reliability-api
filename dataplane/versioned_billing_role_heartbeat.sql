-- Owner-pinned exact lease authority for independent Go writers and publishers.
-- No roles, grants or commissioning rows are created here.
CREATE TABLE hookstride_data.versioned_billing_role_commission (
 kind text PRIMARY KEY CHECK(kind IN('outbound','inbound','event_scope','custom_scope')),
 login_oid oid NOT NULL UNIQUE,
 target_id uuid NOT NULL,
 runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest ~ '^[a-f0-9]{64}$'),
 commissioning_until timestamptz NOT NULL CHECK(isfinite(commissioning_until))
);
REVOKE ALL ON TABLE hookstride_data.versioned_billing_role_commission FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_billing_exact_role(caller oid,allowed oid[])
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $role$
BEGIN
 RETURN cardinality(allowed)>0 AND array_position(allowed,NULL) IS NULL
 AND EXISTS(SELECT FROM pg_roles r WHERE r.oid=caller AND rolcanlogin AND NOT rolsuper
   AND NOT rolbypassrls AND NOT rolinherit AND NOT rolcreatedb AND NOT rolcreaterole
   AND NOT rolreplication AND (rolvaliduntil IS NULL OR rolvaliduntil>clock_timestamp()))
 AND NOT pg_has_role(caller,current_user::regrole::oid,'MEMBER')
 AND NOT pg_has_role(caller,'pg_read_all_data'::regrole::oid,'MEMBER')
 AND NOT pg_has_role(caller,'pg_write_all_data'::regrole::oid,'MEMBER')
 AND NOT EXISTS(SELECT FROM pg_auth_members WHERE member=caller OR roleid=caller)
 AND NOT has_database_privilege(caller,current_database(),'CREATE,CONNECT WITH GRANT OPTION,TEMP WITH GRANT OPTION')
 AND NOT EXISTS(SELECT FROM pg_namespace n WHERE n.nspname NOT IN('pg_catalog','information_schema')
    AND n.nspname !~ '^pg_(toast|temp)(_|$)'
    AND has_schema_privilege(caller,n.oid,'CREATE,USAGE WITH GRANT OPTION'))
 AND NOT EXISTS(SELECT FROM unnest(allowed) item(id) JOIN pg_proc f ON f.oid=item.id
    WHERE NOT f.prosecdef OR f.proowner<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
      OR NOT coalesce(f.proconfig @> ARRAY['search_path=pg_catalog'],false)
      OR NOT has_function_privilege(caller,item.id,'EXECUTE')
      OR has_function_privilege(caller,item.id,'EXECUTE WITH GRANT OPTION'))
 AND NOT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
    WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema')
      AND n.nspname !~ '^pg_(toast|temp)(_|$)' AND c.relkind IN('r','p','v','m','f')
      THEN has_table_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
        OR has_any_column_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,REFERENCES') ELSE false END)
 AND NOT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
    WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema')
      AND n.nspname !~ '^pg_(toast|temp)(_|$)' AND c.relkind='S'
      THEN has_sequence_privilege(caller,c.oid,'SELECT,USAGE,UPDATE') ELSE false END)
 AND NOT EXISTS(SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
    WHERE n.nspname NOT IN('pg_catalog','information_schema')
      AND n.nspname !~ '^pg_(toast|temp)(_|$)' AND NOT p.oid=ANY(allowed)
      AND ((p.prosecdef AND has_function_privilege(caller,p.oid,'EXECUTE'))
        OR EXISTS(SELECT FROM aclexplode(p.proacl) a WHERE a.grantee=caller)));
END;
$role$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_exact_role(oid,oid[]) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_billing_role_heartbeat(
 requested_kind text,requested_target uuid,requested_manifest text
) RETURNS timestamptz LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $role$
DECLARE pin hookstride_data.versioned_billing_role_commission%ROWTYPE;
  allowed oid[]; own_oid oid;
  deadline timestamptz; runtime_table regclass;
BEGIN
 IF current_setting('role',true) IS DISTINCT FROM 'none'
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='billing role unavailable'; END IF;
 SELECT * INTO pin FROM hookstride_data.versioned_billing_role_commission
 WHERE kind=requested_kind AND login_oid=session_user::regrole::oid FOR SHARE NOWAIT;
 IF NOT FOUND OR pin.target_id IS DISTINCT FROM requested_target
    OR pin.runtime_manifest_digest IS DISTINCT FROM requested_manifest
    OR requested_target IS DISTINCT FROM
       (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
    OR pin.commissioning_until<=clock_timestamp()
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='billing role unavailable'; END IF;
 own_oid:='hookstride_data.versioned_billing_role_heartbeat(text,uuid,text)'::regprocedure::oid;
 CASE requested_kind
 WHEN 'outbound' THEN
   runtime_table:='hookstride_data.event_plan_outbound_runtime'::regclass;
   allowed:=ARRAY[
     own_oid,'hookstride_data.event_plan_accept_outbound(bytea,text,text,text,jsonb,uuid,boolean)'::regprocedure::oid
   ];
 WHEN 'inbound' THEN
   runtime_table:='hookstride_data.event_plan_inbound_runtime'::regclass;
   allowed:=ARRAY[
     own_oid,'hookstride_data.event_plan_inbound_snapshot(uuid,uuid)'::regprocedure::oid,
     'hookstride_data.event_plan_accept_inbound(uuid,uuid,uuid,bytea,text,text,text,text[])'::regprocedure::oid
   ];
 WHEN 'event_scope' THEN
   runtime_table:='hookstride_data.event_plan_scope_publisher_runtime'::regclass;
   allowed:=ARRAY[
     own_oid,'hookstride_data.refresh_event_plan_lot_scope(uuid,uuid,uuid)'::regprocedure::oid
   ];
 WHEN 'custom_scope' THEN
   runtime_table:='hookstride_data.custom_scope_publisher_runtime'::regclass;
   allowed:=ARRAY[
     own_oid,'hookstride_data.refresh_custom_period_scope(uuid,uuid,uuid)'::regprocedure::oid
   ];
 ELSE RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='billing role unavailable';
 END CASE;
 IF to_regprocedure('hookstride_data.versioned_billing_connection_identity()') IS NOT NULL THEN
   allowed:=array_append(allowed,to_regprocedure('hookstride_data.versioned_billing_connection_identity()')::oid);
   EXECUTE 'SELECT * FROM hookstride_data.versioned_billing_connection_identity()';
 END IF;
 IF NOT hookstride_data.versioned_billing_exact_role(pin.login_oid,allowed)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='billing role unavailable'; END IF;
 deadline:=least(pin.commissioning_until,clock_timestamp()+interval '90 seconds');
 PERFORM set_config('lock_timeout','2s',true);
 -- All table names are fixed regclass values from the exact case above.
 -- The row is separately pinned and cannot be created by the runtime role.
 EXECUTE format('UPDATE %s SET authority_until=$1 WHERE singleton AND login_oid=$2 AND target_id=$3 AND runtime_manifest_digest=$4 RETURNING authority_until',runtime_table)
   INTO deadline USING deadline,pin.login_oid,pin.target_id,pin.runtime_manifest_digest;
 IF deadline IS NULL OR deadline<=clock_timestamp() THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='billing role runtime differs';
 END IF;
 RETURN deadline;
EXCEPTION WHEN lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='billing runtime busy; retry';
END;
$role$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_role_heartbeat(text,uuid,text) FROM PUBLIC;

DO $acl$
DECLARE owner_oid oid; object_id oid; candidate record;
BEGIN
 SELECT oid INTO owner_oid FROM pg_roles WHERE rolname=current_user;
 IF current_user<>session_user OR (SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')<>owner_oid
   OR EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
       WHERE d.defaclrole=owner_oid AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
         AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_oid)
 THEN RAISE insufficient_privilege USING MESSAGE='billing runtime commission owner unavailable'; END IF;
 object_id:='hookstride_data.versioned_billing_role_commission'::regclass::oid;
 IF (SELECT relowner FROM pg_class WHERE oid=object_id)<>owner_oid
    OR EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
      WHERE c.oid=object_id AND a.grantee<>owner_oid)
    OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
      WHERE c.attrelid=object_id AND a.grantee<>owner_oid)
 THEN RAISE insufficient_privilege USING MESSAGE='billing runtime commission ACL unavailable'; END IF;
 FOREACH object_id IN ARRAY ARRAY[
   'hookstride_data.versioned_billing_exact_role(oid,oid[])'::regprocedure::oid,
   'hookstride_data.versioned_billing_role_heartbeat(text,uuid,text)'::regprocedure::oid
 ] LOOP
   IF (SELECT proowner FROM pg_proc WHERE oid=object_id)<>owner_oid
      OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
        WHERE p.oid=object_id AND a.grantee<>owner_oid)
   THEN RAISE insufficient_privilege USING MESSAGE='billing runtime function ACL unavailable'; END IF;
   FOR candidate IN SELECT oid FROM pg_roles WHERE oid<>owner_oid AND NOT rolsuper
     AND rolname NOT IN('pg_read_all_data','pg_write_all_data') LOOP
     IF has_function_privilege(candidate.oid,object_id,'EXECUTE')
       OR pg_has_role(candidate.oid,owner_oid,'MEMBER')
     THEN RAISE insufficient_privilege USING MESSAGE='billing runtime function role unavailable'; END IF;
   END LOOP;
 END LOOP;
END;
$acl$;
