-- Exact operational role/lease readback. This deliberately does not enable
-- products or checkout; private command/provider/sandbox and workspace
-- configuration gates are separate. No new role or grant is installed.
CREATE FUNCTION hookstride_data.versioned_billing_role_readback(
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


CREATE FUNCTION hookstride_data.versioned_billing_operational_status(requested_target uuid,requested_manifest text)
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

-- Source configuration compatibility is a separate gate from observed
-- service roles. No raw signature or body can bypass the exact implemented
-- provider roster; legacy unsupported sources are kept on existing terms.
-- One exact shape predicate for preflight and all future source mutations.
CREATE FUNCTION hookstride_data.versioned_billing_source_shape_supported(
 provider text,managed boolean,routing text,reference_path text
) RETURNS boolean LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $source$
 SELECT coalesce(hookstride_data.versioned_chargeable_inbound_provider(provider)
   AND provider NOT IN('telegram','chargebee')
   AND (managed OR provider='shopify')
   AND ((routing='rules' AND reference_path='') OR
        (routing='reference' AND provider='custom' AND managed
          AND (reference_path='' OR (length(reference_path)<=160
               AND reference_path COLLATE "C"~'^[A-Za-z_][A-Za-z0-9_]*([.][A-Za-z_][A-Za-z0-9_]*)*$')))),false)
$source$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_source_shape_supported(text,boolean,text,text) FROM PUBLIC;

-- The public catalog stays conservative until the complete bearer route is
-- commissioned. Source-owner mutations and paid adoption separately prove
-- actual protocol shape, current dedicated role and exact credential row.
CREATE FUNCTION hookstride_data.versioned_billing_bearer_shape_ready(
 provider text,managed boolean,routing text,reference_path text
) RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $source$
DECLARE ready boolean:=false;
BEGIN
 IF provider NOT IN('telegram','chargebee') OR provider IS NULL
    OR managed IS DISTINCT FROM true OR routing IS DISTINCT FROM 'rules'
    OR reference_path IS DISTINCT FROM ''
    OR to_regprocedure('hookstride_data.versioned_bearer_admission_role_commissioned(boolean)') IS NULL
 THEN RETURN false; END IF;
 EXECUTE 'SELECT hookstride_data.versioned_bearer_admission_role_commissioned(true)' INTO ready;
 RETURN coalesce(ready,false);
END;
$source$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_bearer_shape_ready(text,boolean,text,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_billing_source_row_supported(
 source_id uuid,project_id uuid,workspace_id uuid,provider text,managed boolean,routing text,reference_path text
) RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $source$
DECLARE target uuid; valid boolean:=false;
BEGIN
 IF hookstride_data.versioned_billing_source_shape_supported(provider,managed,routing,reference_path)
 THEN RETURN true; END IF;
 IF NOT hookstride_data.versioned_billing_bearer_shape_ready(provider,managed,routing,reference_path)
    OR to_regprocedure('hookstride_data.versioned_bearer_source_profile_current(uuid,uuid,uuid,uuid)') IS NULL
 THEN RETURN false; END IF;
 SELECT id INTO target FROM hookstride_data.workspace_escrow_authority WHERE singleton;
 IF target IS NULL THEN RETURN false; END IF;
 EXECUTE 'SELECT hookstride_data.versioned_bearer_source_profile_current($1,$2,$3,$4)'
   INTO valid USING source_id,project_id,workspace_id,target;
 RETURN coalesce(valid,false);
END;
$source$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_source_row_supported(uuid,uuid,uuid,text,boolean,text,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_workspace_source_admission_fenced(workspace uuid)
RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog AS $source$
 SELECT EXISTS(SELECT FROM public.billing_eventplanfreeperiod f WHERE f.workspace_id=workspace)
 OR EXISTS(SELECT FROM public.billing_eventplanpurchase p WHERE p.workspace_id=workspace
      AND (p.activated_at IS NOT NULL OR p.revoked_at IS NULL))
 OR EXISTS(SELECT FROM public.billing_customworkspaceperiod p WHERE p.workspace_id=workspace
      AND (p.starts_at IS NOT NULL OR p.revoked_at IS NULL))
 OR EXISTS(SELECT FROM public.billing_eventplancheckoutquote q
      JOIN public.billing_billingcheckoutintent i ON i.id=q.intent_id
      JOIN public.controlplane_billingrecord r ON r.id=i.charge_id
      WHERE q.workspace_id=workspace AND r.status IN('pending','unverified'))
 OR EXISTS(SELECT FROM public.billing_customcheckoutquote q
      JOIN public.billing_billingcheckoutintent i ON i.id=q.intent_id
      JOIN public.controlplane_billingrecord r ON r.id=i.charge_id
      WHERE q.workspace_id=workspace AND r.status IN('pending','unverified'))
$source$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_workspace_source_admission_fenced(uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_billing_source_change_allowed(
 requested_project uuid,provider text,managed boolean,routing text,reference_path text
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $source$
DECLARE scope record;
BEGIN
 IF current_setting('role',true) IS DISTINCT FROM 'none'
   OR session_user::regrole::oid<>(SELECT relowner FROM pg_class WHERE oid='public.ingress_incomingsource'::regclass)
   OR session_user::regrole::oid<>(SELECT relowner FROM pg_class WHERE oid='public.webhooks_account'::regclass)
   OR session_user::regrole::oid<>(SELECT relowner FROM pg_class WHERE oid='public.webhooks_project'::regclass)
   OR (session_user::regrole::oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
        AND NOT EXISTS(SELECT FROM pg_stat_ssl WHERE pid=pg_backend_pid() AND ssl))
 THEN RETURN false; END IF;
 SELECT p.account_id,p.environment,p.is_active INTO scope
 FROM public.webhooks_project p WHERE p.id=requested_project;
 IF NOT FOUND THEN RETURN false; END IF;
 -- Never wait in reverse order behind an activation holding the authority
 -- lock. A source write can retry; it cannot race an already-paid transition.
 IF NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||scope.account_id::text,0))
 THEN RETURN false; END IF;
 SELECT p.account_id,p.environment,p.is_active INTO scope
 FROM public.webhooks_project p JOIN public.webhooks_account a ON a.id=p.account_id
 WHERE p.id=requested_project AND p.account_id=scope.account_id AND a.is_active
 FOR SHARE OF p,a NOWAIT;
 IF NOT FOUND THEN RETURN false; END IF;
 IF scope.environment<>'production' OR NOT scope.is_active THEN RETURN true; END IF;
 RETURN NOT hookstride_data.versioned_workspace_source_admission_fenced(scope.account_id)
   OR hookstride_data.versioned_billing_source_shape_supported(provider,managed,routing,reference_path)
   OR hookstride_data.versioned_billing_bearer_shape_ready(provider,managed,routing,reference_path);
EXCEPTION WHEN lock_not_available THEN RETURN false;
END;
$source$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_source_change_allowed(uuid,text,boolean,text,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_versioned_billing_source_change()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $source$
BEGIN
 IF NEW.is_active AND NOT hookstride_data.versioned_billing_source_change_allowed(
   NEW.project_id,NEW.provider,NEW.go_managed,NEW.routing,NEW.reference_path)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='current metered source shape unavailable'; END IF;
 RETURN NEW;
END;
$source$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_billing_source_change() FROM PUBLIC;
CREATE TRIGGER guard_versioned_billing_source_change
 BEFORE INSERT OR UPDATE OF project_id,provider,go_managed,routing,reference_path,is_active
 ON public.ingress_incomingsource FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_versioned_billing_source_change();

CREATE FUNCTION hookstride_data.guard_versioned_billing_project_source_activation()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $source$
BEGIN
 IF NEW.is_active AND NEW.environment='production'
   AND (NEW.is_active,NEW.environment,NEW.account_id) IS DISTINCT FROM
       (OLD.is_active,OLD.environment,OLD.account_id)
 THEN
   IF current_setting('role',true) IS DISTINCT FROM 'none'
      OR session_user::regrole::oid<>(SELECT relowner FROM pg_class WHERE oid='public.webhooks_project'::regclass)
      OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||NEW.account_id::text,0))
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='project source activation unavailable'; END IF;
   PERFORM 1 FROM public.webhooks_account a WHERE a.id=NEW.account_id AND a.is_active FOR SHARE NOWAIT;
   IF NOT FOUND OR (hookstride_data.versioned_workspace_source_admission_fenced(NEW.account_id)
      AND EXISTS(SELECT FROM public.ingress_incomingsource r WHERE r.project_id=NEW.id AND r.is_active
         AND NOT hookstride_data.versioned_billing_source_row_supported(
             r.id,r.project_id,NEW.account_id,r.provider,r.go_managed,r.routing,r.reference_path)))
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='project source activation unavailable'; END IF;
 END IF;
 RETURN NEW;
EXCEPTION WHEN lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='project source activation unavailable';
END;
$source$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_billing_project_source_activation() FROM PUBLIC;
CREATE TRIGGER guard_versioned_billing_project_source_activation
 BEFORE UPDATE OF is_active,environment,account_id ON public.webhooks_project FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_versioned_billing_project_source_activation();

CREATE FUNCTION hookstride_data.versioned_billing_workspace_source_compatible(requested_workspace uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $source$
BEGIN
 IF current_setting('role',true) IS DISTINCT FROM 'none'
   OR session_user::regrole::oid<>(SELECT relowner FROM pg_class WHERE oid='public.webhooks_account'::regclass)
   OR session_user::regrole::oid<>(SELECT relowner FROM pg_class WHERE oid='public.ingress_incomingsource'::regclass)
   OR (session_user::regrole::oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
        AND NOT EXISTS(SELECT FROM pg_stat_ssl WHERE pid=pg_backend_pid() AND ssl))
 THEN RETURN false; END IF;
 RETURN EXISTS(SELECT FROM public.webhooks_account a WHERE a.id=requested_workspace AND a.is_active)
   AND EXISTS(SELECT FROM public.webhooks_project s WHERE s.account_id=requested_workspace
        AND s.is_active AND s.environment='production')
   AND NOT EXISTS(SELECT FROM public.ingress_incomingsource r
       JOIN public.webhooks_project s ON s.id=r.project_id
       WHERE s.account_id=requested_workspace AND s.is_active AND s.environment='production'
         AND r.is_active AND NOT hookstride_data.versioned_billing_source_row_supported(
             r.id,r.project_id,requested_workspace,r.provider,r.go_managed,r.routing,r.reference_path))
   AND NOT EXISTS(SELECT FROM public.webhooks_endpoint e JOIN public.webhooks_project s ON s.id=e.project_id
       WHERE s.account_id=requested_workspace AND s.environment='production' AND s.is_active
         AND e.is_active AND e.transport NOT IN('http','polling'));
END;
$source$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_workspace_source_compatible(uuid) FROM PUBLIC;
DO $acl$
DECLARE owner_oid oid; fn oid;
BEGIN
 owner_oid:=current_user::regrole::oid;
 IF current_user<>session_user OR owner_oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
 THEN RAISE insufficient_privilege USING MESSAGE='billing operational source owner unavailable'; END IF;
 FOREACH fn IN ARRAY ARRAY[
  'hookstride_data.versioned_billing_role_readback(text,oid,uuid,text,timestamptz)'::regprocedure::oid,
  'hookstride_data.versioned_billing_operational_status(uuid,text)'::regprocedure::oid,
  'hookstride_data.versioned_billing_workspace_source_compatible(uuid)'::regprocedure::oid,
  'hookstride_data.versioned_billing_source_shape_supported(text,boolean,text,text)'::regprocedure::oid,
  'hookstride_data.versioned_billing_bearer_shape_ready(text,boolean,text,text)'::regprocedure::oid,
  'hookstride_data.versioned_billing_source_row_supported(uuid,uuid,uuid,text,boolean,text,text)'::regprocedure::oid,
  'hookstride_data.versioned_workspace_source_admission_fenced(uuid)'::regprocedure::oid,
  'hookstride_data.versioned_billing_source_change_allowed(uuid,text,boolean,text,text)'::regprocedure::oid,
  'hookstride_data.guard_versioned_billing_source_change()'::regprocedure::oid,
  'hookstride_data.guard_versioned_billing_project_source_activation()'::regprocedure::oid
 ] LOOP
 IF NOT EXISTS(SELECT FROM pg_proc WHERE oid=fn AND proowner=owner_oid)
   OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
     WHERE p.oid=fn AND a.grantee<>owner_oid)
   OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
     AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
     AND (pg_has_role(r.oid,owner_oid,'MEMBER') OR has_function_privilege(r.oid,fn,'EXECUTE')))
 THEN RAISE insufficient_privilege USING MESSAGE='billing operational source role unavailable'; END IF;
 END LOOP;
END;
$acl$;
