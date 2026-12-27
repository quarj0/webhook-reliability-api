-- Dormant permanent target lineage and exact restricted router. No role
-- grants, configuration, source migrations or automatic live installation.
DO $router$
BEGIN
 IF EXISTS(SELECT FROM hookstride_data.event_plan_meter_current_projects)
 OR EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots)
 OR EXISTS(SELECT FROM public.billing_eventplanpurchase WHERE activated_at IS NOT NULL)
 OR EXISTS(SELECT FROM public.billing_eventplanfreeperiod)
 OR EXISTS(SELECT FROM public.billing_customworkspaceperiod WHERE starts_at IS NOT NULL)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned routing requires pristine authority or reviewed historical migration'; END IF;
 IF to_regclass('hookstride_data.custom_period_current_projects') IS NOT NULL THEN
   IF EXISTS(SELECT FROM hookstride_data.custom_period_current_projects)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned routing requires pristine Custom authority'; END IF;
 END IF;
 IF to_regclass('hookstride_data.custom_period_grants') IS NOT NULL THEN
   IF EXISTS(SELECT FROM hookstride_data.custom_period_grants)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned routing requires pristine Custom history'; END IF;
 END IF;
END;
$router$;

ALTER TABLE hookstride_data.projects ADD COLUMN versioned_billing_target_id uuid;
CREATE FUNCTION hookstride_data.guard_versioned_billing_lineage()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $router$
DECLARE exact boolean:=false;
BEGIN
 IF OLD.versioned_billing_target_id IS NOT NULL THEN
   IF NEW.versioned_billing_target_id IS DISTINCT FROM OLD.versioned_billing_target_id
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned billing lineage immutable'; END IF;
   RETURN NEW;
 END IF;
 IF NEW.versioned_billing_target_id IS NULL THEN RETURN NEW; END IF;
 IF NEW.versioned_billing_target_id IS DISTINCT FROM
     (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned billing target unavailable'; END IF;
 SELECT EXISTS(SELECT FROM hookstride_data.event_plan_meter_current_projects scope
   JOIN hookstride_data.event_plan_meter_lots lot ON lot.lot_id=scope.lot_id
       AND lot.workspace_id=scope.workspace_id AND lot.target_id=NEW.versioned_billing_target_id
   JOIN hookstride_data.workspace_intake_projects binding ON binding.project_id=scope.project_id
       AND binding.workspace_id=scope.workspace_id
   JOIN public.webhooks_project source ON source.id=scope.project_id AND source.account_id=scope.workspace_id
       AND source.is_active AND source.environment='production' AND source.django_admission_epoch IS NOT NULL
   WHERE scope.project_id=NEW.id AND lot.sealed_at IS NULL) INTO exact;
 IF NOT exact AND to_regclass('hookstride_data.custom_period_current_projects') IS NOT NULL THEN
   SELECT EXISTS(SELECT FROM hookstride_data.custom_period_current_projects scope
     JOIN hookstride_data.custom_period_grants grant_row ON grant_row.period_id=scope.period_id
       AND grant_row.workspace_id=scope.workspace_id AND grant_row.target_id=NEW.versioned_billing_target_id
     JOIN hookstride_data.workspace_intake_projects binding ON binding.project_id=scope.project_id
       AND binding.workspace_id=scope.workspace_id
     JOIN public.webhooks_project source ON source.id=scope.project_id AND source.account_id=scope.workspace_id
       AND source.is_active AND source.environment='production' AND source.django_admission_epoch IS NOT NULL
     WHERE scope.project_id=NEW.id AND grant_row.sealed_at IS NULL) INTO exact;
 END IF;
 IF exact IS DISTINCT FROM true OR NEW.environment<>'production' OR NOT NEW.active
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned billing lineage scope unavailable'; END IF;
 RETURN NEW;
END;
$router$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_billing_lineage() FROM PUBLIC;
CREATE TRIGGER guard_versioned_billing_lineage BEFORE UPDATE OF versioned_billing_target_id
 ON hookstride_data.projects FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_versioned_billing_lineage();

CREATE FUNCTION hookstride_data.stamp_versioned_billing_lineage()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $router$
DECLARE target uuid;
BEGIN
 IF TG_TABLE_NAME='event_plan_meter_current_projects' THEN
   SELECT l.target_id INTO target FROM hookstride_data.event_plan_meter_lots l
   WHERE l.lot_id=NEW.lot_id AND l.workspace_id=NEW.workspace_id AND l.sealed_at IS NULL;
 ELSIF TG_TABLE_NAME='custom_period_current_projects' THEN
   SELECT g.target_id INTO target FROM hookstride_data.custom_period_grants g
   WHERE g.period_id=NEW.period_id AND g.workspace_id=NEW.workspace_id AND g.sealed_at IS NULL;
 ELSE RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='unknown billing roster'; END IF;
 IF target IS NULL THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned billing target unavailable'; END IF;
 UPDATE hookstride_data.projects p SET versioned_billing_target_id=target
 WHERE p.id=NEW.project_id AND (p.versioned_billing_target_id IS NULL OR p.versioned_billing_target_id=target)
   AND p.active AND p.environment='production'
   AND EXISTS(SELECT FROM hookstride_data.workspace_intake_projects b
     WHERE b.project_id=p.id AND b.workspace_id=NEW.workspace_id);
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned billing project unavailable'; END IF;
 RETURN NEW;
END;
$router$;
REVOKE ALL ON FUNCTION hookstride_data.stamp_versioned_billing_lineage() FROM PUBLIC;
CREATE TRIGGER stamp_versioned_billing_lineage AFTER INSERT
 ON hookstride_data.event_plan_meter_current_projects
 FOR EACH ROW EXECUTE FUNCTION hookstride_data.stamp_versioned_billing_lineage();
DO $custom$
BEGIN
 IF to_regclass('hookstride_data.custom_period_current_projects') IS NOT NULL THEN
   CREATE TRIGGER stamp_versioned_billing_lineage AFTER INSERT
   ON hookstride_data.custom_period_current_projects
   FOR EACH ROW EXECUTE FUNCTION hookstride_data.stamp_versioned_billing_lineage();
 END IF;
END;
$custom$;

CREATE FUNCTION hookstride_data.versioned_billing_history(owner_id uuid)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $router$
DECLARE history boolean;
BEGIN
 SELECT EXISTS(SELECT FROM public.billing_eventplanpurchase p
          WHERE p.workspace_id=owner_id AND p.activated_at IS NOT NULL)
     OR EXISTS(SELECT FROM public.billing_eventplanfreeperiod f WHERE f.workspace_id=owner_id)
     OR EXISTS(SELECT FROM public.billing_customworkspaceperiod p
          WHERE p.workspace_id=owner_id AND p.starts_at IS NOT NULL)
     OR EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots l WHERE l.workspace_id=owner_id)
 INTO history;
 IF NOT history AND to_regclass('hookstride_data.custom_period_grants') IS NOT NULL THEN
   EXECUTE 'SELECT EXISTS(SELECT FROM hookstride_data.custom_period_grants WHERE workspace_id=$1)'
   INTO history USING owner_id;
 END IF;
 RETURN history;
END;
$router$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_history(uuid) FROM PUBLIC;

-- Any new event on a versioned target must prove a current transaction debit
-- or the exact shared credit-hold witness. Legacy code never reopens intake
-- even if its process loses the separate router configuration. Retained old
-- events are unaffected: the constraint applies only to new event insertion.
CREATE FUNCTION hookstride_data.guard_versioned_billing_event_commit()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $router$
DECLARE owner_id uuid; source_owner uuid; binding_owner uuid; target uuid; delivery_marker text; event_row hookstride_data.events%ROWTYPE; exact boolean:=false; custom_exact boolean:=false;
BEGIN
 SELECT p.versioned_billing_target_id,source.account_id,b.workspace_id,
   to_jsonb(p)->>'versioned_delivery_target_id' INTO target,source_owner,binding_owner,delivery_marker
 FROM hookstride_data.projects p
 LEFT JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
 LEFT JOIN public.webhooks_project source ON source.id=p.id
 WHERE p.id=NEW.project_id;
 -- A mismatched target mapping must never mask the true source workspace.
 IF source_owner IS NOT NULL AND binding_owner IS NOT NULL
     AND source_owner IS DISTINCT FROM binding_owner
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned billing workspace scope differs'; END IF;
 owner_id:=coalesce(source_owner,binding_owner);
 IF target IS NULL THEN
   IF delivery_marker IS NOT NULL OR (owner_id IS NOT NULL AND hookstride_data.versioned_billing_history(owner_id))
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned billing lineage unavailable'; END IF;
   RETURN NULL;
 END IF;
 IF owner_id IS NULL OR source_owner IS DISTINCT FROM binding_owner
    OR (delivery_marker IS NOT NULL AND delivery_marker<>target::text) OR target IS DISTINCT FROM
   (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned billing scope unavailable'; END IF;
 SELECT * INTO event_row FROM hookstride_data.events e WHERE e.id=NEW.id AND e.project_id=NEW.project_id;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned acceptance row unavailable'; END IF;
 IF event_row.versioned_hold_id IS NOT NULL AND event_row.status='held_for_credits' THEN
   SELECT EXISTS(SELECT FROM hookstride_data.event_plan_holds h
     JOIN hookstride_data.event_plan_hold_items i ON i.hold_id=h.id AND i.event_id=event_row.id
     WHERE h.id=event_row.versioned_hold_id AND h.workspace_id=owner_id AND h.project_id=event_row.project_id
       AND h.target_id=target AND h.state='held' AND h.creation_xid=pg_current_xact_id()
       AND i.destination_id=event_row.destination_id
       AND event_row.versioned_acceptance_xid=pg_current_xact_id()) INTO exact;
 ELSE
   SELECT EXISTS(SELECT FROM hookstride_data.event_plan_funded_retention f
     JOIN hookstride_data.event_plan_meter_receipts m ON m.workspace_id=f.workspace_id
       AND m.project_id=f.project_id AND m.receipt_id=f.meter_receipt_id AND m.target_id=f.target_id
     WHERE f.event_id=event_row.id AND f.workspace_id=owner_id AND f.project_id=event_row.project_id
       AND f.target_id=target AND f.destination_id=event_row.destination_id
       AND f.acceptance_xid=pg_current_xact_id() AND m.versioned_acceptance_xid=f.acceptance_xid
       AND hookstride_data.versioned_acceptance_queue_matches(
         f.event_id,f.project_id,f.destination_id,f.queue_kind,f.acceptance_xid)) INTO exact;
   IF to_regprocedure('hookstride_data.custom_billing_event_witness(uuid,uuid,uuid,uuid,xid8)') IS NOT NULL THEN
     EXECUTE 'SELECT hookstride_data.custom_billing_event_witness($1,$2,$3,$4,$5)'
       INTO custom_exact USING event_row.id,owner_id,event_row.project_id,target,pg_current_xact_id();
   END IF;
   exact:=coalesce(exact,false)<>coalesce(custom_exact,false);
 END IF;
 IF exact IS DISTINCT FROM true THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned event requires current funding or hold witness'; END IF;
 RETURN NULL;
END;
$router$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_billing_event_commit() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER guard_versioned_billing_event_commit AFTER INSERT
 ON hookstride_data.events DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_versioned_billing_event_commit();

-- Zero-destination inbound notifications also require exactly one current
-- receipt debit or durable held receipt, independent of event insertion.
CREATE FUNCTION hookstride_data.guard_versioned_billing_inbound_commit()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $router$
DECLARE owner_id uuid; source_owner uuid; binding_owner uuid; target uuid; delivery_marker text; receipt hookstride_data.inbound_receipts%ROWTYPE; exact boolean:=false; custom_exact boolean:=false;
BEGIN
 SELECT p.versioned_billing_target_id,source.account_id,b.workspace_id,
   to_jsonb(p)->>'versioned_delivery_target_id' INTO target,source_owner,binding_owner,delivery_marker
 FROM hookstride_data.projects p
 LEFT JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
 LEFT JOIN public.webhooks_project source ON source.id=p.id
 WHERE p.id=NEW.project_id;
 -- A mismatched target mapping must never mask the true source workspace.
 IF source_owner IS NOT NULL AND binding_owner IS NOT NULL
     AND source_owner IS DISTINCT FROM binding_owner
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned billing workspace scope differs'; END IF;
 owner_id:=coalesce(source_owner,binding_owner);
 IF target IS NULL THEN
   IF delivery_marker IS NOT NULL OR (owner_id IS NOT NULL AND hookstride_data.versioned_billing_history(owner_id))
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned billing lineage unavailable'; END IF;
   RETURN NULL;
 END IF;
 IF owner_id IS NULL OR source_owner IS DISTINCT FROM binding_owner
    OR (delivery_marker IS NOT NULL AND delivery_marker<>target::text) OR target IS DISTINCT FROM
   (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound billing scope unavailable'; END IF;
 SELECT * INTO receipt FROM hookstride_data.inbound_receipts r
 WHERE r.id=NEW.id AND r.project_id=NEW.project_id AND r.source_id=NEW.source_id
   AND r.external_id=NEW.external_id;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned acceptance row unavailable'; END IF;
 IF receipt.versioned_hold_id IS NOT NULL AND receipt.credit_hold_status='held_for_credits' THEN
   SELECT EXISTS(SELECT FROM hookstride_data.event_plan_holds h
     WHERE h.id=receipt.versioned_hold_id AND h.hold_kind='inbound' AND h.workspace_id=owner_id
       AND h.project_id=receipt.project_id AND h.target_id=target
       AND h.inbound_receipt_id=receipt.id AND h.inbound_source_id=receipt.source_id
       AND h.fingerprint=receipt.fingerprint AND h.inbound_routed=receipt.routed
       AND h.state='held' AND h.creation_xid=pg_current_xact_id()
       AND receipt.versioned_acceptance_xid=h.creation_xid) INTO exact;
 ELSE
   SELECT EXISTS(SELECT FROM hookstride_data.event_plan_meter_receipts m
     WHERE m.workspace_id=owner_id AND m.project_id=receipt.project_id AND m.target_id=target
       AND m.receipt_id=receipt.id AND m.kind='inbound'
       AND m.fingerprint_sha256=encode(receipt.fingerprint,'hex')
       AND m.versioned_acceptance_xid=pg_current_xact_id()
       AND receipt.versioned_acceptance_xid=m.versioned_acceptance_xid) INTO exact;
   IF to_regprocedure('hookstride_data.custom_billing_inbound_witness(uuid,uuid,uuid,uuid,xid8)') IS NOT NULL THEN
     EXECUTE 'SELECT hookstride_data.custom_billing_inbound_witness($1,$2,$3,$4,$5)'
       INTO custom_exact USING receipt.id,owner_id,receipt.project_id,target,pg_current_xact_id();
   END IF;
   exact:=coalesce(exact,false)<>coalesce(custom_exact,false);
 END IF;
 IF exact IS DISTINCT FROM true THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound requires current funding or hold witness'; END IF;
 RETURN NULL;
END;
$router$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_billing_inbound_commit() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER guard_versioned_billing_inbound_commit AFTER INSERT
 ON hookstride_data.inbound_receipts DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_versioned_billing_inbound_commit();

CREATE TABLE hookstride_data.versioned_billing_router_runtime(
 singleton boolean PRIMARY KEY CHECK(singleton),
 login_oid oid NOT NULL,
 target_id uuid NOT NULL,
 runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest ~ '^[a-f0-9]{64}$'),
 commissioning_until timestamptz NOT NULL CHECK(isfinite(commissioning_until)),
 authority_until timestamptz NOT NULL CHECK(isfinite(authority_until)),
 CHECK(authority_until<=commissioning_until)
);
REVOKE ALL ON TABLE hookstride_data.versioned_billing_router_runtime FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_billing_router_role(caller oid)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $router$
DECLARE allowed oid[]:=ARRAY[
 'hookstride_data.versioned_billing_router_heartbeat(uuid,text)'::regprocedure::oid,
 'hookstride_data.versioned_billing_route_key(bytea)'::regprocedure::oid,
 'hookstride_data.versioned_billing_route_project(uuid)'::regprocedure::oid,
 'hookstride_data.versioned_billing_route_source(uuid,uuid)'::regprocedure::oid
];
BEGIN
 IF to_regprocedure('hookstride_data.versioned_billing_connection_identity()') IS NOT NULL THEN
   allowed:=array_append(allowed,to_regprocedure('hookstride_data.versioned_billing_connection_identity()')::oid);
 END IF;
 RETURN EXISTS(SELECT FROM pg_roles r WHERE r.oid=caller AND rolcanlogin AND NOT rolsuper
   AND NOT rolbypassrls AND NOT rolinherit AND NOT rolcreatedb AND NOT rolcreaterole
   AND NOT rolreplication AND (rolvaliduntil IS NULL OR rolvaliduntil>clock_timestamp()))
 AND NOT pg_has_role(caller,current_user::regrole::oid,'MEMBER')
 AND NOT pg_has_role(caller,'pg_read_all_data'::regrole::oid,'MEMBER')
 AND NOT pg_has_role(caller,'pg_write_all_data'::regrole::oid,'MEMBER')
 AND NOT EXISTS(SELECT FROM pg_auth_members WHERE member=caller OR roleid=caller)
 AND NOT has_database_privilege(caller,current_database(),'CREATE,CONNECT WITH GRANT OPTION,TEMP WITH GRANT OPTION')
 AND NOT EXISTS(SELECT FROM pg_namespace n WHERE n.nspname NOT IN('pg_catalog','information_schema')
   AND n.nspname NOT LIKE 'pg\_%' ESCAPE '\'
   AND has_schema_privilege(caller,n.oid,'CREATE,USAGE WITH GRANT OPTION'))
 AND NOT EXISTS(SELECT FROM unnest(allowed) item(id) JOIN pg_proc f ON f.oid=item.id
   WHERE NOT f.prosecdef OR f.proowner<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
     OR NOT coalesce(f.proconfig @> ARRAY['search_path=pg_catalog'],false)
     OR NOT has_function_privilege(caller,item.id,'EXECUTE')
     OR has_function_privilege(caller,item.id,'EXECUTE WITH GRANT OPTION'))
 AND NOT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
   WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema')
       AND n.nspname NOT LIKE 'pg\_%' ESCAPE '\' AND c.relkind IN('r','p','v','m','f')
     THEN has_table_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
       OR has_any_column_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,REFERENCES') ELSE false END)
 AND NOT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
   WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema')
       AND n.nspname NOT LIKE 'pg\_%' ESCAPE '\' AND c.relkind='S'
     THEN has_sequence_privilege(caller,c.oid,'SELECT,USAGE,UPDATE') ELSE false END)
 AND NOT EXISTS(SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
   WHERE n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg\_%' ESCAPE '\'
     AND NOT p.oid=ANY(allowed) AND ((p.prosecdef AND has_function_privilege(caller,p.oid,'EXECUTE'))
       OR EXISTS(SELECT FROM aclexplode(p.proacl) a WHERE a.grantee=caller)));
END;
$router$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_router_role(oid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_billing_router_pin()
RETURNS hookstride_data.versioned_billing_router_runtime LANGUAGE plpgsql SET search_path=pg_catalog AS $router$
DECLARE pin hookstride_data.versioned_billing_router_runtime%ROWTYPE;
BEGIN
 SELECT * INTO pin FROM hookstride_data.versioned_billing_router_runtime r
 WHERE singleton AND login_oid=session_user::regrole::oid FOR SHARE NOWAIT;
 IF NOT FOUND OR current_setting('role',true) IS DISTINCT FROM 'none'
    OR NOT hookstride_data.versioned_billing_router_role(pin.login_oid)
    OR pin.commissioning_until<=clock_timestamp() OR pin.authority_until<=clock_timestamp()
    OR pin.authority_until>clock_timestamp()+interval '120 seconds'
    OR pin.target_id IS DISTINCT FROM (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned billing router unavailable'; END IF;
 IF to_regprocedure('hookstride_data.versioned_billing_connection_identity()') IS NOT NULL THEN
   EXECUTE 'SELECT * FROM hookstride_data.versioned_billing_connection_identity()';
 END IF;
 RETURN pin;
END;
$router$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_router_pin() FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_billing_router_heartbeat(target uuid,manifest text)
RETURNS timestamptz LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $router$
DECLARE pin hookstride_data.versioned_billing_router_runtime%ROWTYPE; deadline timestamptz;
BEGIN
 SELECT * INTO pin FROM hookstride_data.versioned_billing_router_runtime
 WHERE singleton AND login_oid=session_user::regrole::oid FOR UPDATE NOWAIT;
 IF NOT FOUND OR current_setting('role',true) IS DISTINCT FROM 'none'
    OR NOT hookstride_data.versioned_billing_router_role(pin.login_oid)
    OR pin.commissioning_until<=clock_timestamp() OR pin.target_id IS DISTINCT FROM target
    OR pin.runtime_manifest_digest IS DISTINCT FROM manifest
    OR target IS DISTINCT FROM (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned billing router unavailable'; END IF;
 IF to_regprocedure('hookstride_data.versioned_billing_connection_identity()') IS NOT NULL THEN
   EXECUTE 'SELECT * FROM hookstride_data.versioned_billing_connection_identity()';
 END IF;
 deadline:=least(pin.commissioning_until,clock_timestamp()+interval '90 seconds');
 UPDATE hookstride_data.versioned_billing_router_runtime SET authority_until=deadline WHERE singleton;
 RETURN deadline;
END;
$router$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_router_heartbeat(uuid,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_billing_route_mode(tenant uuid,target uuid)
RETURNS text LANGUAGE plpgsql SET search_path=pg_catalog AS $router$
DECLARE owner_id uuid; lineage uuid; history boolean; delivery_marker text;
BEGIN
 SELECT s.account_id,p.versioned_billing_target_id,to_jsonb(p)->>'versioned_delivery_target_id'
 INTO owner_id,lineage,delivery_marker
 FROM public.webhooks_project s JOIN public.webhooks_account a ON a.id=s.account_id
 JOIN hookstride_data.projects p ON p.id=s.id
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=s.account_id
 WHERE s.id=tenant AND s.is_active AND a.is_active AND p.active
   AND s.environment='production' AND p.environment='production' AND p.config_expires_at>clock_timestamp()
 FOR SHARE OF s,a,p,b NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='billing project scope unavailable'; END IF;
 IF lineage IS NOT NULL THEN
   IF lineage IS DISTINCT FROM target OR (delivery_marker IS NOT NULL AND delivery_marker<>target::text) THEN
     RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='billing target differs'; END IF;
   RETURN 'versioned';
 END IF;
 -- Missing project lineage with any activated authority is a commissioning
 -- failure, not permission to reopen old intake. Pending checkout alone is
 -- deliberately excluded so an abandoned new payment cannot freeze Free.
 history:=hookstride_data.versioned_billing_history(owner_id);
 IF delivery_marker IS NOT NULL OR history IS DISTINCT FROM false THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned billing lineage unavailable'; END IF;
 RETURN 'legacy';
END;
$router$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_route_mode(uuid,uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_billing_route_project(tenant uuid)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $router$
DECLARE pin hookstride_data.versioned_billing_router_runtime%ROWTYPE; mode text;
BEGIN
 pin:=hookstride_data.versioned_billing_router_pin();
 mode:=hookstride_data.versioned_billing_route_mode(tenant,pin.target_id);
 IF hookstride_data.versioned_billing_router_pin() IS DISTINCT FROM pin
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned billing router expired'; END IF;
 RETURN mode;
END;
$router$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_route_project(uuid) FROM PUBLIC;

-- Exact source credential, not merely its short target projection lease.
CREATE FUNCTION hookstride_data.versioned_billing_assert_source_key(
 key_digest bytea,tenant uuid,required_scope text
) RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $source_key$
DECLARE matched uuid;
BEGIN
 IF key_digest IS NULL OR octet_length(key_digest)<>32 OR tenant IS NULL
 THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid API credential'; END IF;
 SELECT source_key.id INTO STRICT matched
 FROM public.webhooks_apikey source_key
 JOIN public.webhooks_project s ON s.id=source_key.project_id
 JOIN public.webhooks_account a ON a.id=s.account_id
 JOIN hookstride_data.projects p ON p.id=s.id
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=a.id
 JOIN hookstride_data.api_keys k ON k.project_id=p.id AND k.digest=key_digest
 WHERE s.id=tenant AND s.is_active AND a.is_active AND s.environment='production'
   AND p.active AND p.environment='production' AND p.config_expires_at>clock_timestamp()
   AND source_key.is_active AND source_key.revoked_at IS NULL
   AND (source_key.expires_at IS NULL OR source_key.expires_at>clock_timestamp())
   AND k.revoked_at IS NULL
   AND ((source_key.scopes IS NULL AND k.expires_at IS NOT DISTINCT FROM source_key.expires_at)
     OR (source_key.scopes IS NOT NULL AND source_key.expires_at IS NOT NULL
         AND isfinite(source_key.expires_at) AND k.expires_at IS NOT NULL
         AND isfinite(k.expires_at) AND k.expires_at>clock_timestamp()
         AND k.expires_at<=source_key.expires_at
         AND k.expires_at<=clock_timestamp()+interval '2 minutes'))
   AND to_jsonb(k.scopes) IS NOT DISTINCT FROM source_key.scopes
   AND CASE WHEN source_key.key_hash ~ '^[0-9a-f]{64}$' THEN
       CASE WHEN source_key.scopes IS NULL THEN decode(source_key.key_hash,'hex')
       ELSE sha256(convert_to('hookstride:scoped-event-key:v1','UTF8')||
                    decode('00','hex')||decode(source_key.key_hash,'hex')) END
       ELSE NULL END=k.digest
   AND (required_scope IS NULL OR hookstride_data.key_scope_allowed(k.scopes,required_scope))
 FOR SHARE OF source_key,s,a,p,b,k NOWAIT;
 -- Check the actual clock again after acquiring all source and target locks.
 IF NOT EXISTS(SELECT FROM public.webhooks_apikey k
    JOIN hookstride_data.projects p ON p.id=k.project_id
    JOIN hookstride_data.api_keys g ON g.project_id=p.id AND g.digest=key_digest
    WHERE k.id=matched AND k.is_active AND k.revoked_at IS NULL AND g.revoked_at IS NULL
      AND (k.expires_at IS NULL OR k.expires_at>clock_timestamp())
      AND (g.expires_at IS NULL OR g.expires_at>clock_timestamp())
      AND ((k.scopes IS NULL AND g.expires_at IS NOT DISTINCT FROM k.expires_at)
        OR (k.scopes IS NOT NULL AND k.expires_at IS NOT NULL
            AND isfinite(k.expires_at) AND g.expires_at IS NOT NULL
            AND isfinite(g.expires_at) AND g.expires_at<=k.expires_at
            AND g.expires_at<=clock_timestamp()+interval '2 minutes'))
      AND p.config_expires_at>clock_timestamp())
 THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid API credential'; END IF;
EXCEPTION WHEN no_data_found OR too_many_rows THEN
 RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid API credential';
 WHEN lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned credential scope busy; retry';
END;
$source_key$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_assert_source_key(bytea,uuid,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_billing_route_key(key_digest bytea)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $router$
DECLARE pin hookstride_data.versioned_billing_router_runtime%ROWTYPE; tenant uuid; mode text;
BEGIN
 pin:=hookstride_data.versioned_billing_router_pin();
 IF key_digest IS NULL OR octet_length(key_digest)<>32
 THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid API credential'; END IF;
 SELECT k.project_id INTO tenant FROM hookstride_data.api_keys k
 WHERE k.digest=key_digest AND k.revoked_at IS NULL
   AND (k.expires_at IS NULL OR k.expires_at>clock_timestamp()) FOR SHARE NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid API credential'; END IF;
 mode:=hookstride_data.versioned_billing_route_mode(tenant,pin.target_id);
 IF mode='versioned' THEN
   PERFORM hookstride_data.versioned_billing_assert_source_key(key_digest,tenant,NULL);
 END IF;
 IF hookstride_data.versioned_billing_router_pin() IS DISTINCT FROM pin
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned billing router expired'; END IF;
 RETURN mode;
END;
$router$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_route_key(bytea) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_billing_route_source(source uuid,expected_project uuid)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $router$
DECLARE pin hookstride_data.versioned_billing_router_runtime%ROWTYPE; tenant uuid; mode text;
BEGIN
 pin:=hookstride_data.versioned_billing_router_pin();
 SELECT s.project_id INTO tenant FROM public.ingress_incomingsource s
 JOIN hookstride_data.inbound_source_configs c ON c.id=s.id AND c.project_id=s.project_id
 WHERE s.id=source AND s.is_active AND (expected_project IS NULL OR s.project_id=expected_project)
   AND c.expires_at>clock_timestamp() FOR SHARE OF s,c NOWAIT;
 IF NOT FOUND THEN RETURN NULL; END IF;
 mode:=hookstride_data.versioned_billing_route_mode(tenant,pin.target_id);
 IF hookstride_data.versioned_billing_router_pin() IS DISTINCT FROM pin
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned billing router expired'; END IF;
 RETURN mode;
END;
$router$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_billing_route_source(uuid,uuid) FROM PUBLIC;

DO $acl$
DECLARE owner_id oid; object_id oid; candidate record;
BEGIN
 SELECT oid INTO owner_id FROM pg_roles WHERE rolname=current_user;
 IF current_user<>session_user OR (SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')<>owner_id
    OR EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
       WHERE d.defaclrole=owner_id AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
         AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_id)
 THEN RAISE insufficient_privilege USING MESSAGE='versioned billing router owner unavailable'; END IF;
 object_id:='hookstride_data.versioned_billing_router_runtime'::regclass::oid;
 IF (SELECT relowner FROM pg_class WHERE oid=object_id)<>owner_id
    OR EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
      WHERE c.oid=object_id AND a.grantee<>owner_id)
    OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
      WHERE c.attrelid=object_id AND a.grantee<>owner_id)
 THEN RAISE insufficient_privilege USING MESSAGE='versioned billing router ACL unavailable'; END IF;
 FOREACH object_id IN ARRAY ARRAY[
   'hookstride_data.versioned_billing_history(uuid)'::regprocedure::oid,
   'hookstride_data.guard_versioned_billing_lineage()'::regprocedure::oid,
   'hookstride_data.stamp_versioned_billing_lineage()'::regprocedure::oid,
   'hookstride_data.guard_versioned_billing_event_commit()'::regprocedure::oid,
   'hookstride_data.guard_versioned_billing_inbound_commit()'::regprocedure::oid,
   'hookstride_data.versioned_billing_router_role(oid)'::regprocedure::oid,
   'hookstride_data.versioned_billing_router_pin()'::regprocedure::oid,
   'hookstride_data.versioned_billing_router_heartbeat(uuid,text)'::regprocedure::oid,
   'hookstride_data.versioned_billing_route_mode(uuid,uuid)'::regprocedure::oid,
   'hookstride_data.versioned_billing_route_project(uuid)'::regprocedure::oid,
   'hookstride_data.versioned_billing_assert_source_key(bytea,uuid,text)'::regprocedure::oid,
   'hookstride_data.versioned_billing_route_key(bytea)'::regprocedure::oid,
   'hookstride_data.versioned_billing_route_source(uuid,uuid)'::regprocedure::oid
 ] LOOP
   IF (SELECT proowner FROM pg_proc WHERE oid=object_id)<>owner_id
      OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
        WHERE p.oid=object_id AND a.grantee<>owner_id)
   THEN RAISE insufficient_privilege USING MESSAGE='versioned billing router function ACL unavailable'; END IF;
   FOR candidate IN SELECT oid FROM pg_roles WHERE oid<>owner_id AND NOT rolsuper
     AND rolname NOT IN('pg_read_all_data','pg_write_all_data') LOOP
     IF has_function_privilege(candidate.oid,object_id,'EXECUTE')
       OR pg_has_role(candidate.oid,owner_id,'MEMBER')
     THEN RAISE insufficient_privilege USING MESSAGE='versioned billing router function role unavailable'; END IF;
   END LOOP;
 END LOOP;
END;
$acl$;
