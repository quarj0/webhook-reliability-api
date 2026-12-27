-- Dormant distinct scoped publisher. No installation, grants or customer flags.
CREATE TABLE hookstride_data.custom_scope_publisher_runtime(
 singleton boolean PRIMARY KEY CHECK(singleton),
 login_oid oid NOT NULL,
 target_id uuid NOT NULL,
 runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest ~ '^[a-f0-9]{64}$'),
 authority_until timestamptz NOT NULL CHECK(isfinite(authority_until))
);
REVOKE ALL ON TABLE hookstride_data.custom_scope_publisher_runtime FROM PUBLIC;

CREATE FUNCTION hookstride_data.refresh_custom_period_scope(
 requested_workspace uuid,requested_target uuid,requested_period uuid
) RETURNS timestamptz LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $publisher$
DECLARE
 pin hookstride_data.custom_scope_publisher_runtime%ROWTYPE;
 caller oid;
 g hookstride_data.custom_period_grants%ROWTYPE;
 src record;
 roster uuid[];
 refreshed_until timestamptz;
 own_function oid:='hookstride_data.refresh_custom_period_scope(uuid,uuid,uuid)'::regprocedure::oid;
BEGIN
 SELECT oid INTO caller FROM pg_roles
 WHERE rolname=session_user AND rolcanlogin AND NOT rolsuper AND NOT rolbypassrls
   AND NOT rolinherit AND NOT rolcreaterole AND NOT rolcreatedb AND NOT rolreplication
   AND (rolvaliduntil IS NULL OR rolvaliduntil>clock_timestamp());
 SELECT * INTO pin FROM hookstride_data.custom_scope_publisher_runtime
 WHERE singleton AND login_oid=caller FOR SHARE NOWAIT;
 IF NOT FOUND OR caller IS NULL OR current_setting('role',true) IS DISTINCT FROM 'none'
    OR pin.authority_until<=clock_timestamp() OR pin.authority_until>clock_timestamp()+interval '120 seconds'
    OR pin.target_id IS DISTINCT FROM requested_target
    OR requested_target IS DISTINCT FROM (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
    OR pg_has_role(caller,current_user::regrole::oid,'MEMBER')
    OR pg_has_role(caller,'pg_read_all_data'::regrole::oid,'MEMBER')
    OR pg_has_role(caller,'pg_write_all_data'::regrole::oid,'MEMBER')
    OR EXISTS(SELECT FROM pg_auth_members WHERE member=caller OR roleid=caller)
    OR has_database_privilege(caller,current_database(),'CREATE,CONNECT WITH GRANT OPTION,TEMP WITH GRANT OPTION')
    OR EXISTS(SELECT FROM pg_namespace n WHERE n.nspname NOT IN('pg_catalog','information_schema')
         AND n.nspname !~ '^pg_(toast|temp)(_|$)'
         AND has_schema_privilege(caller,n.oid,'CREATE,USAGE WITH GRANT OPTION'))
    OR has_function_privilege(caller,own_function,'EXECUTE WITH GRANT OPTION')
    OR coalesce(has_function_privilege(caller,to_regprocedure('hookstride_data.versioned_billing_connection_identity()')::oid,
           'EXECUTE WITH GRANT OPTION'),false)
       OR coalesce(has_function_privilege(caller,to_regprocedure('hookstride_data.versioned_billing_role_heartbeat(text,uuid,text)')::oid,
       'EXECUTE WITH GRANT OPTION'),false)
    OR EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
       WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema')
         AND n.nspname !~ '^pg_(toast|temp)(_|$)' AND c.relkind IN('r','p','v','m','f')
         THEN has_table_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
              OR has_any_column_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,REFERENCES') ELSE false END)
    OR EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
       WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema')
         AND n.nspname !~ '^pg_(toast|temp)(_|$)' AND c.relkind='S'
         THEN has_sequence_privilege(caller,c.oid,'SELECT,USAGE,UPDATE') ELSE false END)
    OR EXISTS(SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
       WHERE n.nspname NOT IN('pg_catalog','information_schema')
         AND n.nspname !~ '^pg_(toast|temp)(_|$)' AND p.oid<>own_function
         AND p.oid IS DISTINCT FROM to_regprocedure('hookstride_data.versioned_billing_role_heartbeat(text,uuid,text)')::oid
         AND p.oid IS DISTINCT FROM to_regprocedure('hookstride_data.versioned_billing_connection_identity()')::oid
         AND ((p.prosecdef AND has_function_privilege(caller,p.oid,'EXECUTE'))
              OR EXISTS(SELECT FROM aclexplode(p.proacl) a WHERE a.grantee=caller)))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned publisher unavailable'; END IF;
 IF to_regprocedure('hookstride_data.versioned_billing_connection_identity()') IS NOT NULL THEN
   EXECUTE 'SELECT * FROM hookstride_data.versioned_billing_connection_identity()';
 END IF;
 IF NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||requested_workspace::text,0)) THEN
     RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom publisher busy; retry'; END IF;
 SELECT * INTO g FROM hookstride_data.custom_period_grants
 WHERE period_id=requested_period AND workspace_id=requested_workspace AND target_id=requested_target
   AND runtime_manifest_digest=pin.runtime_manifest_digest AND published_at=starts_at
 FOR UPDATE NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom publisher scope unavailable'; END IF;
 SELECT al.*,p.revoked_at INTO src FROM public.billing_customgoperiodallocation al
 JOIN public.billing_customworkspaceperiod p ON p.id=al.period_id AND p.workspace_id=al.workspace_id
 WHERE al.period_id=requested_period AND al.workspace_id=requested_workspace
   AND al.target_id=requested_target AND al.runtime_manifest_digest=pin.runtime_manifest_digest
 FOR UPDATE OF al NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom source scope unavailable'; END IF;
 IF src.seal_requested_at IS NOT NULL OR src.revoked_at IS NOT NULL OR g.ends_at<=clock_timestamp() THEN
    IF src.seal_requested_at IS NULL THEN
        UPDATE public.billing_customgoperiodallocation SET seal_requested_at=clock_timestamp()
        WHERE period_id=requested_period AND workspace_id=requested_workspace AND seal_requested_at IS NULL;
    END IF;
    PERFORM hookstride_data.custom_reconcile_stopped_period(requested_period,requested_workspace);
    RETURN NULL;
 END IF;
 PERFORM 1 FROM public.webhooks_account WHERE id=requested_workspace AND is_active FOR UPDATE NOWAIT;
 IF NOT FOUND OR NOT hookstride_data.custom_scope_paid_source(
    requested_period,requested_workspace,requested_target,pin.runtime_manifest_digest)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom publisher source unavailable'; END IF;
 roster:=hookstride_data.custom_exact_active_roster(requested_workspace,requested_period);
 INSERT INTO hookstride_data.custom_scope_refresh_witness(period_id,workspace_id,target_id,roster)
 VALUES(requested_period,requested_workspace,requested_target,roster);
 INSERT INTO hookstride_data.custom_period_project_history(period_id,workspace_id,project_id)
 SELECT requested_period,requested_workspace,id FROM unnest(roster) ids(id)
 ON CONFLICT(period_id,project_id) DO NOTHING;
 DELETE FROM hookstride_data.custom_period_current_projects c
 WHERE c.period_id=requested_period AND c.workspace_id=requested_workspace AND NOT c.project_id=ANY(roster);
 INSERT INTO hookstride_data.custom_period_current_projects(period_id,workspace_id,project_id)
 SELECT requested_period,requested_workspace,id FROM unnest(roster) ids(id)
 ON CONFLICT(period_id,project_id) DO NOTHING;
 refreshed_until:=least(clock_timestamp()+interval '90 seconds',pin.authority_until,g.ends_at);
 IF refreshed_until<=clock_timestamp() OR NOT hookstride_data.custom_scope_paid_source(
    requested_period,requested_workspace,requested_target,pin.runtime_manifest_digest)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom publisher lease expired'; END IF;
 UPDATE hookstride_data.custom_period_grants SET authority_until=refreshed_until
 WHERE period_id=requested_period AND workspace_id=requested_workspace AND sealed_at IS NULL;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom grant changed'; END IF;
 DELETE FROM hookstride_data.custom_scope_refresh_witness WHERE period_id=requested_period;
 IF NOT FOUND OR refreshed_until<=clock_timestamp() THEN
    RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom published roster expired'; END IF;
 RETURN refreshed_until;
END;
$publisher$;
REVOKE ALL ON FUNCTION hookstride_data.refresh_custom_period_scope(uuid,uuid,uuid) FROM PUBLIC;
DO $acl$
DECLARE owner_id oid; object_id oid; candidate record;
BEGIN
 SELECT oid INTO owner_id FROM pg_roles WHERE rolname=current_user;
 object_id:='hookstride_data.custom_scope_publisher_runtime'::regclass::oid;
 IF current_user<>session_user OR (SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')<>owner_id
   OR (SELECT relowner FROM pg_class WHERE oid=object_id)<>owner_id
   OR EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
       WHERE c.oid=object_id AND a.grantee<>owner_id)
   OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
       WHERE c.attrelid=object_id AND a.grantee<>owner_id)
   OR EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
       WHERE d.defaclrole=owner_id AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
         AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_id)
 THEN RAISE insufficient_privilege USING MESSAGE='scope publisher ownership unavailable'; END IF;
 FOR candidate IN SELECT oid FROM pg_roles WHERE oid<>owner_id AND NOT rolsuper
     AND rolname NOT IN('pg_read_all_data','pg_write_all_data') LOOP
   IF has_table_privilege(candidate.oid,object_id,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
      OR has_any_column_privilege(candidate.oid,object_id,'SELECT,INSERT,UPDATE,REFERENCES')
      OR pg_has_role(candidate.oid,owner_id,'MEMBER')
      OR pg_has_role(candidate.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
      OR pg_has_role(candidate.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
   THEN RAISE insufficient_privilege USING MESSAGE='scope publisher role access unavailable'; END IF;
 END LOOP;
 object_id:='hookstride_data.refresh_custom_period_scope(uuid,uuid,uuid)'::regprocedure::oid;
 IF (SELECT proowner FROM pg_proc WHERE oid=object_id)<>owner_id
   OR NOT (SELECT prosecdef FROM pg_proc WHERE oid=object_id)
   OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
      WHERE p.oid=object_id AND a.grantee<>owner_id)
 THEN RAISE insufficient_privilege USING MESSAGE='scope publisher function unavailable'; END IF;
END;
$acl$;

