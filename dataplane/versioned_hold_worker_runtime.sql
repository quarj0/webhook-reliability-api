-- Install after all current role-kind extensions and physical identity.
-- Normal hold processing is a separate execute-only TLS database audience,
-- not a plan/workspace feature toggle. No role, grant or pin row is installed.
ALTER TABLE hookstride_data.versioned_billing_role_commission
 DROP CONSTRAINT versioned_billing_role_commission_kind_check;
ALTER TABLE hookstride_data.versioned_billing_role_commission
 ADD CONSTRAINT versioned_billing_role_commission_kind_check
 CHECK(kind IN('outbound','inbound','event_scope','custom_scope','replay_worker','replay_publisher',
  'polling_runtime','polling_publisher','polling_control','inbound_scope','mtls_publisher',
  'mtls_inbound_publisher','mtls_listener','mtls_writer','hold_worker'));

CREATE FUNCTION hookstride_data.versioned_hold_worker_normal_contract()
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $normal$
DECLARE owner_oid oid; receipt_oid oid;
BEGIN
 SELECT nspowner INTO owner_oid FROM pg_namespace WHERE nspname='hookstride_data';
 receipt_oid:=to_regclass('hookstride_data.event_plan_hold_runtime')::oid;
 RETURN owner_oid IS NOT NULL AND receipt_oid IS NOT NULL
   AND hookstride_data.versioned_billing_connection_pins_private()
   AND EXISTS(SELECT FROM pg_class WHERE oid=receipt_oid AND relowner=owner_oid AND relkind='r')
   AND NOT EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL
       aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
       WHERE c.oid=receipt_oid AND a.grantee<>owner_oid)
   AND NOT EXISTS(SELECT FROM pg_attribute t CROSS JOIN LATERAL aclexplode(t.attacl) a
       WHERE t.attrelid=receipt_oid AND a.grantee<>owner_oid)
   AND NOT EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
        AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data') AND (
          pg_has_role(r.oid,owner_oid,'MEMBER')
          OR pg_has_role(r.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
          OR pg_has_role(r.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
          OR has_table_privilege(r.oid,receipt_oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
          OR has_any_column_privilege(r.oid,receipt_oid,'SELECT,INSERT,UPDATE,REFERENCES')));
END;
$normal$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_hold_worker_normal_contract() FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_hold_worker_role(caller oid)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
DECLARE allowed oid[]:=ARRAY[
 'hookstride_data.process_event_plan_hold(uuid,uuid,boolean)'::regprocedure::oid,
 'hookstride_data.event_plan_hold_heartbeat(uuid,text)'::regprocedure::oid,
 'hookstride_data.event_plan_due_holds(uuid,text,integer,boolean)'::regprocedure::oid,
 'hookstride_data.event_plan_defer_hold(uuid,uuid)'::regprocedure::oid,
 'hookstride_data.versioned_billing_connection_identity()'::regprocedure::oid
];
BEGIN
 RETURN hookstride_data.versioned_hold_worker_normal_contract()
 AND EXISTS(SELECT FROM hookstride_data.event_plan_hold_runtime r
     JOIN hookstride_data.versioned_billing_role_commission c ON c.kind='hold_worker'
       AND c.login_oid=r.worker_login_oid AND c.target_id=r.target_id
       AND c.runtime_manifest_digest=r.runtime_manifest_digest
     WHERE r.singleton AND r.worker_login_oid=caller
       AND r.commissioning_until>clock_timestamp()
       AND c.commissioning_until>=r.commissioning_until)
 AND EXISTS(SELECT FROM pg_roles r WHERE r.oid=caller AND rolcanlogin AND NOT rolsuper
   AND NOT rolbypassrls AND NOT rolinherit AND NOT rolcreaterole AND NOT rolcreatedb
   AND NOT rolreplication AND (rolvaliduntil IS NULL OR rolvaliduntil>clock_timestamp()))
 AND NOT pg_has_role(caller,current_user::regrole::oid,'MEMBER')
 AND NOT pg_has_role(caller,'pg_read_all_data'::regrole::oid,'MEMBER')
 AND NOT pg_has_role(caller,'pg_write_all_data'::regrole::oid,'MEMBER')
 AND NOT EXISTS(SELECT FROM pg_auth_members WHERE member=caller OR roleid=caller)
 AND NOT has_database_privilege(caller,current_database(),'CREATE,CONNECT WITH GRANT OPTION,TEMP WITH GRANT OPTION')
 AND NOT EXISTS(SELECT FROM pg_namespace n WHERE n.nspname NOT IN('pg_catalog','information_schema')
   AND n.nspname !~ '^pg_(toast|temp)(_|$)'
   AND has_schema_privilege(caller,n.oid,'CREATE,USAGE WITH GRANT OPTION'))
 AND NOT EXISTS(SELECT FROM unnest(allowed) a(id) JOIN pg_proc p ON p.oid=a.id
   WHERE NOT p.prosecdef OR p.proowner<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
      OR NOT coalesce(p.proconfig @> ARRAY['search_path=pg_catalog'],false)
      OR NOT has_function_privilege(caller,a.id,'EXECUTE')
      OR has_function_privilege(caller,a.id,'EXECUTE WITH GRANT OPTION'))
 AND NOT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
   WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname !~ '^pg_(toast|temp)(_|$)' AND c.relkind IN('r','p','v','m','f')
       THEN has_table_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
         OR has_any_column_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,REFERENCES') ELSE false END)
 AND NOT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
   WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname !~ '^pg_(toast|temp)(_|$)' AND c.relkind='S'
       THEN has_sequence_privilege(caller,c.oid,'SELECT,USAGE,UPDATE') ELSE false END)
 AND NOT EXISTS(SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
   WHERE n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname !~ '^pg_(toast|temp)(_|$)'
     AND NOT p.oid=ANY(allowed)
     AND ((p.prosecdef AND has_function_privilege(caller,p.oid,'EXECUTE'))
       OR EXISTS(SELECT FROM aclexplode(p.proacl) a WHERE a.grantee=caller)));
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_hold_worker_role(oid) FROM PUBLIC;

DO $acl$
DECLARE owner_oid oid; normal_oid oid:='hookstride_data.versioned_hold_worker_normal_contract()'::regprocedure;
BEGIN
 SELECT nspowner INTO owner_oid FROM pg_namespace WHERE nspname='hookstride_data';
 IF current_user<>session_user OR owner_oid<>session_user::regrole::oid
    OR NOT hookstride_data.versioned_hold_worker_normal_contract()
    OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL
        aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
        WHERE p.oid=normal_oid AND (p.proowner<>owner_oid OR a.grantee<>owner_oid))
    OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
       AND has_function_privilege(r.oid,normal_oid,'EXECUTE'))
 THEN RAISE insufficient_privilege USING MESSAGE='normal hold worker owner scope unavailable'; END IF;
END;
$acl$;
