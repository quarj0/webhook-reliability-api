-- Review-only same-DB versioned polling publisher. Install after the exact
-- source/target project, common connection pin and funded polling authority.
-- No login, grant, commission row or live route installation here.
ALTER TABLE hookstride_data.versioned_billing_role_commission
 DROP CONSTRAINT versioned_billing_role_commission_kind_check;
ALTER TABLE hookstride_data.versioned_billing_role_commission
 ADD CONSTRAINT versioned_billing_role_commission_kind_check
 CHECK(kind IN('outbound','inbound','event_scope','custom_scope','replay_worker','replay_publisher',
               'polling_runtime','polling_publisher','polling_control'));

DO $install$
BEGIN
 IF EXISTS(SELECT FROM hookstride_data.event_plan_polling_projection) THEN
    RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='existing versioned polling projection requires reviewed adoption';
 END IF;
END;
$install$;
-- Compose with either the standard EventPlan-only draft or the already
-- reviewed common Custom extension. Never infer a Custom lot from Team.
ALTER TABLE hookstride_data.event_plan_polling_projection
 ALTER COLUMN lot_id DROP NOT NULL;
ALTER TABLE hookstride_data.event_plan_polling_projection
 ADD COLUMN IF NOT EXISTS custom_period_id uuid;
ALTER TABLE hookstride_data.event_plan_polling_projection
 ADD CONSTRAINT versioned_polling_exact_funding_family
 CHECK(num_nonnulls(lot_id,custom_period_id)=1);
CREATE TABLE hookstride_data.versioned_polling_runtime_evidence(
 login_oid oid PRIMARY KEY,
 target_id uuid NOT NULL,
 runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest~'^[a-f0-9]{64}$'),
 expires_at timestamptz NOT NULL CHECK(isfinite(expires_at))
);
REVOKE ALL ON TABLE hookstride_data.versioned_polling_runtime_evidence FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_polling_role_acl(caller oid,role_kind text)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $role$
DECLARE allowed text[];
BEGIN
 CASE role_kind
 WHEN 'polling_runtime' THEN allowed:=ARRAY[
   'hookstride_data.polling_lease_runtime_ready(uuid)',
   'hookstride_data.poll_runtime_lease_batch(bytea,uuid,uuid,uuid,integer,integer)',
   'hookstride_data.poll_runtime_lease_ack(bytea,uuid,uuid,uuid,uuid,bigint)'];
 WHEN 'polling_publisher' THEN allowed:=ARRAY[
   'hookstride_data.publish_versioned_polling_projection(uuid,text,uuid,bigint)'];
 WHEN 'polling_control' THEN allowed:=ARRAY[
   'hookstride_data.polling_control_ready(uuid)',
   'hookstride_data.polling_project_capability(uuid,uuid,uuid,uuid)',
   'hookstride_data.polling_control_inventory(uuid,uuid)',
   'hookstride_data.polling_control_create_group(uuid,uuid,text,integer)',
   'hookstride_data.polling_control_delete_group(uuid,uuid,uuid,text)',
   'hookstride_data.polling_control_list_credentials(uuid,uuid,uuid,uuid,integer)',
   'hookstride_data.polling_control_issue(uuid,uuid,uuid,bytea,text,boolean,boolean,timestamptz)',
   'hookstride_data.polling_control_rotate(uuid,uuid,uuid,uuid,bytea,text,timestamptz)',
   'hookstride_data.polling_control_revoke(uuid,uuid,uuid,uuid)'];
 ELSE RETURN false;
 END CASE;
 allowed:=array_append(allowed,'hookstride_data.versioned_billing_connection_identity()');
 RETURN hookstride_data.versioned_billing_exact_role(caller,
   ARRAY(SELECT to_regprocedure(signature)::oid FROM unnest(allowed) signature))
   AND has_schema_privilege(caller,'hookstride_data','USAGE')
   AND NOT EXISTS(SELECT FROM pg_proc f CROSS JOIN LATERAL
      aclexplode(coalesce(f.proacl,acldefault('f',f.proowner))) a
     WHERE f.oid=ANY(ARRAY(SELECT to_regprocedure(signature)::oid FROM unnest(allowed) signature))
       AND a.grantee=0 AND a.privilege_type='EXECUTE');
END;
$role$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_polling_role_acl(oid,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_polling_pins_private()
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $private$
DECLARE owner_oid oid; candidate oid;
BEGIN
 SELECT nspowner INTO owner_oid FROM pg_namespace WHERE nspname='hookstride_data';
 IF EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
   WHERE d.defaclrole=owner_oid AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
     AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_oid) THEN RETURN false; END IF;
 FOREACH candidate IN ARRAY ARRAY[
   'hookstride_data.versioned_polling_runtime_evidence'::regclass::oid,
   'hookstride_data.event_plan_polling_projection'::regclass::oid,
   'hookstride_data.polling_runtime_receipts'::regclass::oid
 ] LOOP
   IF NOT EXISTS(SELECT FROM pg_class c WHERE c.oid=candidate AND c.relowner=owner_oid AND c.relkind='r')
     OR EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
       WHERE c.oid=candidate AND a.grantee<>owner_oid)
     OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
       WHERE c.attrelid=candidate AND a.grantee<>owner_oid)
     OR EXISTS(SELECT FROM pg_roles role_row WHERE role_row.oid<>owner_oid AND NOT role_row.rolsuper
       AND role_row.rolname NOT IN('pg_read_all_data','pg_write_all_data')
       AND (pg_has_role(role_row.oid,owner_oid,'MEMBER')
         OR pg_has_role(role_row.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
         OR pg_has_role(role_row.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
         OR has_table_privilege(role_row.oid,candidate,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
         OR has_any_column_privilege(role_row.oid,candidate,'SELECT,INSERT,UPDATE,REFERENCES')))
   THEN RETURN false; END IF;
 END LOOP;
 RETURN true;
END;
$private$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_polling_pins_private() FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_polling_role_pin(role_kind text,expected_target uuid,manifest text)
RETURNS timestamptz LANGUAGE plpgsql SET search_path=pg_catalog AS $role$
DECLARE pin hookstride_data.versioned_billing_role_commission%ROWTYPE; actual_target uuid;
BEGIN
 SELECT * INTO pin FROM hookstride_data.versioned_billing_role_commission c
 WHERE c.kind=role_kind AND c.login_oid=session_user::regrole::oid
   AND c.target_id=expected_target AND c.runtime_manifest_digest=manifest
   AND c.commissioning_until>clock_timestamp() FOR SHARE NOWAIT;
 IF NOT FOUND OR current_setting('role',true) IS DISTINCT FROM 'none'
   OR NOT hookstride_data.versioned_polling_role_acl(pin.login_oid,role_kind)
   OR NOT hookstride_data.versioned_polling_pins_private()
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling role unavailable'; END IF;
 SELECT identity.target_id INTO actual_target FROM hookstride_data.versioned_billing_connection_identity() identity;
 IF actual_target IS DISTINCT FROM expected_target THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling target differs'; END IF;
 RETURN pin.commissioning_until;
END;
$role$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_polling_role_pin(text,uuid,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_versioned_polling_runtime_evidence()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $evidence$
DECLARE deadline timestamptz;
BEGIN
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 deadline:=hookstride_data.versioned_polling_role_pin('polling_runtime',NEW.target_id,NEW.runtime_manifest_digest);
 IF NEW.login_oid<>session_user::regrole::oid OR NEW.expires_at<=clock_timestamp()
   OR NEW.expires_at>least(deadline,clock_timestamp()+interval '90 seconds')
   OR (TG_OP='UPDATE' AND (NEW.login_oid,NEW.target_id,NEW.runtime_manifest_digest)
      IS DISTINCT FROM (OLD.login_oid,OLD.target_id,OLD.runtime_manifest_digest))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling runtime evidence differs'; END IF;
 RETURN NEW;
END;
$evidence$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_polling_runtime_evidence() FROM PUBLIC;
CREATE TRIGGER versioned_polling_runtime_evidence_guard BEFORE INSERT OR UPDATE
 ON hookstride_data.versioned_polling_runtime_evidence FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_versioned_polling_runtime_evidence();

-- Existing genuine legacy polling runtime readiness unchanged. A separately
-- commissioned versioned login additionally proves actual verify-full TLS
-- physical identity and cannot use its legacy fallback grants.
CREATE OR REPLACE FUNCTION hookstride_data.polling_lease_runtime_ready(expected_target uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $ready$
DECLARE manifest text; deadline timestamptz;
BEGIN
 SELECT c.runtime_manifest_digest INTO manifest FROM hookstride_data.versioned_billing_role_commission c
 WHERE c.kind='polling_runtime' AND c.login_oid=session_user::regrole::oid;
 IF FOUND THEN
   deadline:=least(hookstride_data.versioned_polling_role_pin('polling_runtime',expected_target,manifest),
                    clock_timestamp()+interval '90 seconds');
   INSERT INTO hookstride_data.versioned_polling_runtime_evidence
   VALUES(session_user::regrole::oid,expected_target,manifest,deadline)
   ON CONFLICT(login_oid) DO UPDATE SET expires_at=EXCLUDED.expires_at;
 ELSE
   PERFORM hookstride_data.assert_polling_role_functions(ARRAY[
     'hookstride_data.polling_lease_runtime_ready(uuid)',
     'hookstride_data.poll_runtime_lease_batch(bytea,uuid,uuid,uuid,integer,integer)',
     'hookstride_data.poll_runtime_lease_ack(bytea,uuid,uuid,uuid,uuid,bigint)']);
   deadline:=clock_timestamp()+interval '90 seconds';
 END IF;
 IF expected_target IS NULL OR expected_target IS DISTINCT FROM
   (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton) THEN RETURN false; END IF;
 INSERT INTO hookstride_data.polling_runtime_receipts(target_id,login_oid,expires_at,protocol)
 VALUES(expected_target,session_user::regrole::oid,deadline,'lease_v1')
 ON CONFLICT(target_id,login_oid) DO UPDATE SET expires_at=EXCLUDED.expires_at,protocol=EXCLUDED.protocol;
 RETURN true;
END;
$ready$;
REVOKE ALL ON FUNCTION hookstride_data.polling_lease_runtime_ready(uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_polling_runtime_fresh(caller oid,target uuid,manifest text)
RETURNS boolean LANGUAGE sql SET search_path=pg_catalog AS $ready$
 SELECT EXISTS(SELECT FROM hookstride_data.versioned_polling_runtime_evidence e
   JOIN hookstride_data.versioned_billing_role_commission c ON c.kind='polling_runtime'
     AND c.login_oid=e.login_oid AND c.target_id=e.target_id AND c.runtime_manifest_digest=e.runtime_manifest_digest
   JOIN hookstride_data.polling_runtime_receipts r ON r.login_oid=e.login_oid AND r.target_id=e.target_id
   WHERE e.login_oid=caller AND e.target_id=target AND e.runtime_manifest_digest=manifest
     AND target=(SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
     AND e.expires_at>clock_timestamp() AND c.commissioning_until>clock_timestamp()
     AND r.expires_at=e.expires_at AND r.protocol='lease_v1'
     AND hookstride_data.versioned_polling_role_acl(caller,'polling_runtime')
     AND hookstride_data.versioned_polling_pins_private())
$ready$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_polling_runtime_fresh(oid,uuid,text) FROM PUBLIC;

-- The original exact runtime-role helper is kept for earlier genuine legacy
-- roles. A normal versioned runtime has only one additional identity wrapper.
ALTER FUNCTION hookstride_data.event_plan_polling_login_exact(oid)
 RENAME TO legacy_event_plan_polling_login_exact;
CREATE FUNCTION hookstride_data.event_plan_polling_login_exact(caller oid)
RETURNS boolean LANGUAGE sql SET search_path=pg_catalog AS $role$
 SELECT CASE WHEN EXISTS(SELECT FROM hookstride_data.versioned_billing_role_commission
   WHERE kind='polling_runtime' AND login_oid=caller)
   THEN hookstride_data.versioned_polling_role_acl(caller,'polling_runtime')
   ELSE hookstride_data.legacy_event_plan_polling_login_exact(caller) END
$role$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_polling_login_exact(oid) FROM PUBLIC;

-- Owner-verified current funding choice. No caller-supplied plan/limit/lot.
CREATE FUNCTION hookstride_data.versioned_polling_current_funding(tenant uuid,target uuid,manifest text)
RETURNS TABLE(lot_id uuid,custom_period_id uuid,group_limit smallint)
LANGUAGE plpgsql SET search_path=pg_catalog AS $funding$
DECLARE owner_id uuid; c_open boolean:=false; c_id uuid; selected uuid; capacity smallint;
BEGIN
 SELECT b.workspace_id INTO owner_id FROM hookstride_data.projects p
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
 JOIN public.webhooks_project s ON s.id=p.id AND s.account_id=b.workspace_id
 JOIN public.webhooks_account a ON a.id=s.account_id
 WHERE p.id=tenant AND p.active AND s.is_active AND a.is_active
   AND s.environment='production' AND p.environment='production'
   AND p.versioned_billing_target_id=target AND p.versioned_delivery_target_id=target
   AND s.django_admission_epoch=p.delivery_authority_handoff_epoch
 FOR SHARE OF p,b,s,a NOWAIT;
 IF NOT FOUND OR NOT hookstride_data.versioned_delivery_configuration_fresh(tenant,false)
   OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grants
      WHERE workspace_id=owner_id AND sealed_at IS NULL) THEN RETURN; END IF;
 IF to_regclass('hookstride_data.custom_period_grants') IS NOT NULL THEN
   EXECUTE 'SELECT EXISTS(SELECT FROM hookstride_data.custom_period_grants
     WHERE workspace_id=$1 AND sealed_at IS NULL)' INTO c_open USING owner_id;
 END IF;
 IF c_open THEN
   IF EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots WHERE workspace_id=owner_id AND sealed_at IS NULL)
   THEN RETURN; END IF;
   EXECUTE 'SELECT g.period_id FROM hookstride_data.custom_period_grants g
     JOIN hookstride_data.custom_period_current_projects cp ON cp.period_id=g.period_id AND cp.workspace_id=g.workspace_id
     WHERE g.workspace_id=$1 AND g.target_id=$2 AND g.runtime_manifest_digest=$3 AND cp.project_id=$4
       AND g.published_at=g.starts_at AND g.sealed_at IS NULL AND g.starts_at<=clock_timestamp()
       AND g.ends_at>clock_timestamp() AND g.authority_until>clock_timestamp()
       AND hookstride_data.custom_scope_paid_source(g.period_id,g.workspace_id,g.target_id,g.runtime_manifest_digest)
     FOR SHARE OF g,cp NOWAIT' INTO c_id USING owner_id,target,manifest,tenant;
   IF c_id IS NOT NULL THEN RETURN QUERY SELECT NULL::uuid,c_id,10::smallint; END IF;
   RETURN;
 END IF;
 IF EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots l WHERE l.workspace_id=owner_id
    AND l.sealed_at IS NULL AND (l.target_id<>target OR l.runtime_manifest_digest<>manifest))
 THEN RETURN; END IF;
 SELECT l.lot_id,(CASE l.kind WHEN 'team' THEN 10 WHEN 'flex' THEN 3 ELSE 1 END)::smallint
 INTO selected,capacity FROM hookstride_data.event_plan_meter_lots l
 JOIN hookstride_data.event_plan_meter_current_projects cp ON cp.lot_id=l.lot_id
   AND cp.workspace_id=l.workspace_id AND cp.project_id=tenant
 WHERE l.workspace_id=owner_id AND l.target_id=target AND l.runtime_manifest_digest=manifest
   AND l.policy IN('event-v1','payload-64kib-v1') AND l.published_at=l.activated_at AND l.sealed_at IS NULL
   AND l.activated_at<=clock_timestamp() AND l.authority_until>clock_timestamp()
   AND (l.period_ends_at IS NULL OR l.period_ends_at>clock_timestamp())
   AND (l.kind IN('free','team') OR l.consumed<l.allocated)
   AND hookstride_data.event_plan_meter_source_matches(l)
   AND hookstride_data.event_plan_meter_current_scope_matches(l.lot_id,owner_id,target)
   AND NOT hookstride_data.event_plan_meter_conflicting_grant(owner_id)
 ORDER BY CASE l.kind WHEN 'team' THEN 3 WHEN 'flex' THEN 2 ELSE 1 END DESC,l.activated_at,l.lot_id
 LIMIT 1 FOR SHARE OF l,cp NOWAIT;
 IF FOUND AND capacity=hookstride_data.event_plan_effective_project_limit(owner_id,target)
 THEN RETURN QUERY SELECT selected,NULL::uuid,capacity; END IF;
END;
$funding$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_polling_current_funding(uuid,uuid,text) FROM PUBLIC;

-- Existing accepted positions may remain readable after the exact published
-- period/lot stops. The immutable historical membership and target pin are
-- still required; this is NOT authority to create new positions or groups.
CREATE FUNCTION hookstride_data.versioned_polling_historical_funding(q hookstride_data.event_plan_polling_projection)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $history$
DECLARE found_history boolean;
BEGIN
 IF q.lot_id IS NOT NULL THEN
   RETURN EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots l
      JOIN hookstride_data.event_plan_meter_projects h ON h.lot_id=l.lot_id AND h.workspace_id=l.workspace_id
      WHERE l.lot_id=q.lot_id AND l.workspace_id=q.workspace_id AND l.target_id=q.target_id
        AND l.runtime_manifest_digest=q.runtime_manifest_digest AND h.project_id=q.project_id
        AND l.published_at=l.activated_at AND l.activated_at<=clock_timestamp()
        AND q.group_limit=(CASE l.kind WHEN 'team' THEN 10 WHEN 'flex' THEN 3 ELSE 1 END));
 END IF;
 IF q.custom_period_id IS NULL OR q.group_limit<>10 OR to_regclass('hookstride_data.custom_period_grants') IS NULL
 THEN RETURN false; END IF;
 EXECUTE 'SELECT EXISTS(SELECT FROM hookstride_data.custom_period_grants g
   JOIN hookstride_data.custom_period_project_history h ON h.period_id=g.period_id AND h.workspace_id=g.workspace_id
   WHERE g.period_id=$1 AND g.workspace_id=$2 AND g.target_id=$3 AND g.runtime_manifest_digest=$4
     AND h.project_id=$5 AND g.published_at=g.starts_at AND g.starts_at<=clock_timestamp())'
 INTO found_history USING q.custom_period_id,q.workspace_id,q.target_id,q.runtime_manifest_digest,q.project_id;
 RETURN found_history;
END;
$history$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_polling_historical_funding(hookstride_data.event_plan_polling_projection) FROM PUBLIC;

CREATE FUNCTION hookstride_data.publish_versioned_polling_projection(
 expected_target uuid,manifest text,tenant uuid,expected_generation bigint)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $publish$
DECLARE p hookstride_data.projects%ROWTYPE; prior hookstride_data.event_plan_polling_projection%ROWTYPE;
 owner_id uuid; runtime_oid oid; worker_expiry timestamptz; deadline timestamptz; funding record; item record;
 selected_lot uuid; selected_custom uuid; capacity smallint; has_current boolean; preserved boolean;
 desired uuid[]; prior_desired uuid[]; next_epoch uuid;
BEGIN
 deadline:=hookstride_data.versioned_polling_role_pin('polling_publisher',expected_target,manifest);
 IF EXISTS(SELECT FROM pg_constraint WHERE conrelid='hookstride_data.destinations'::regclass
      AND conname='go_destination_http_transport_only')
    OR NOT EXISTS(SELECT FROM pg_constraint WHERE conrelid='hookstride_data.destinations'::regclass
      AND conname='go_destination_transport_valid' AND convalidated)
 THEN RETURN false; END IF;
 SELECT b.workspace_id INTO owner_id FROM hookstride_data.workspace_intake_projects b WHERE b.project_id=tenant;
 IF owner_id IS NULL OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||owner_id::text,0))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling scope busy'; END IF;
 SELECT * INTO p FROM hookstride_data.projects WHERE id=tenant AND active AND environment='production'
   AND versioned_billing_target_id=expected_target AND versioned_delivery_target_id=expected_target
   AND config_generation=expected_generation AND config_expires_at>clock_timestamp()
 FOR UPDATE NOWAIT;
 IF NOT FOUND OR NOT hookstride_data.versioned_delivery_configuration_fresh(tenant,false)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling source configuration unavailable'; END IF;
 SELECT e.login_oid,e.expires_at INTO runtime_oid,worker_expiry
 FROM hookstride_data.versioned_polling_runtime_evidence e
 WHERE e.target_id=expected_target AND e.runtime_manifest_digest=manifest
   AND hookstride_data.versioned_polling_runtime_fresh(e.login_oid,expected_target,manifest)
 FOR SHARE NOWAIT;
 IF NOT FOUND THEN RETURN false; END IF;
 SELECT * INTO prior FROM hookstride_data.event_plan_polling_projection WHERE project_id=tenant FOR UPDATE NOWAIT;
 SELECT * INTO funding FROM hookstride_data.versioned_polling_current_funding(tenant,expected_target,manifest);
 has_current:=FOUND;
 IF has_current THEN
   selected_lot:=funding.lot_id; selected_custom:=funding.custom_period_id; capacity:=funding.group_limit;
 ELSE
   IF prior.project_id IS NULL OR prior.workspace_id<>owner_id OR prior.target_id<>expected_target
     OR prior.runtime_manifest_digest<>manifest OR prior.source_fence_epoch<>p.delivery_authority_handoff_epoch
     OR NOT hookstride_data.versioned_polling_historical_funding(prior) THEN RETURN false; END IF;
   selected_lot:=prior.lot_id; selected_custom:=prior.custom_period_id; capacity:=prior.group_limit;
 END IF;
 SELECT coalesce(array_agg(e.id ORDER BY e.id),'{}') INTO desired
 FROM public.webhooks_endpoint e WHERE e.project_id=tenant AND e.is_active AND e.transport='polling'
   AND (has_current OR EXISTS(SELECT FROM hookstride_data.polling_streams s WHERE s.project_id=tenant
         AND s.destination_id=e.id));
 IF cardinality(desired)>256 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='polling destination bound exceeded'; END IF;
 SELECT coalesce(array_agg(d.id ORDER BY d.id),'{}') INTO prior_desired FROM hookstride_data.destinations d
 WHERE d.project_id=tenant AND d.transport='polling' AND d.active;
 preserved:=prior.project_id IS NOT NULL AND prior.source_fence_epoch=p.delivery_authority_handoff_epoch
   AND prior.workspace_id=owner_id AND prior.target_id=expected_target AND prior.runtime_manifest_digest=manifest
   AND prior.runtime_login_oid=runtime_oid
   AND desired=prior_desired AND p.polling_lease_epoch=prior.lease_epoch;
 next_epoch:=CASE WHEN preserved THEN prior.lease_epoch ELSE gen_random_uuid() END;
 FOR item IN SELECT e.id,e.name FROM public.webhooks_endpoint e WHERE e.project_id=tenant
    AND e.id=ANY(desired) ORDER BY e.id
 LOOP
   IF NOT has_current AND NOT EXISTS(SELECT FROM hookstride_data.polling_streams s
        WHERE s.project_id=tenant AND s.destination_id=item.id) THEN
     RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='historical polling cannot create stream'; END IF;
   INSERT INTO hookstride_data.destinations(project_id,id,name,active,transport)
   VALUES(tenant,item.id,item.name,true,'polling')
   ON CONFLICT(project_id,id) DO UPDATE SET name=EXCLUDED.name,active=true
     WHERE destinations.transport='polling';
   IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='polling transport differs'; END IF;
   IF has_current THEN
     IF NOT EXISTS(SELECT FROM hookstride_data.polling_streams s WHERE s.project_id=tenant AND s.destination_id=item.id) THEN
       PERFORM hookstride_data.sync_polling_stream(tenant,item.id,capacity);
       PERFORM hookstride_data.create_polling_consumer(tenant,item.id,'default');
     ELSE
       PERFORM hookstride_data.sync_polling_stream(tenant,item.id,capacity);
     END IF;
   END IF;
 END LOOP;
 UPDATE hookstride_data.destinations d SET active=false WHERE d.project_id=tenant AND d.transport='polling'
   AND d.active AND NOT(d.id=ANY(desired));
 -- Keep old lease epoch through an unchanged projection. A renewal/downgrade
 -- changes group ceilings, never resets stream positions or credentials.
 UPDATE hookstride_data.projects SET polling_admission_epoch=p.delivery_authority_handoff_epoch,
   polling_lease_epoch=next_epoch WHERE id=tenant;
 deadline:=least(deadline,worker_expiry,p.config_expires_at,clock_timestamp()+interval '90 seconds');
 IF deadline<=clock_timestamp() THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='polling authority expired'; END IF;
 IF prior.project_id IS NULL THEN
   INSERT INTO hookstride_data.event_plan_polling_projection(project_id,workspace_id,target_id,lot_id,custom_period_id,
     runtime_manifest_digest,config_generation,source_fence_epoch,admission_epoch,lease_epoch,runtime_login_oid,group_limit,expires_at)
   VALUES(tenant,owner_id,expected_target,selected_lot,selected_custom,manifest,expected_generation,
     p.delivery_authority_handoff_epoch,p.delivery_authority_handoff_epoch,next_epoch,runtime_oid,capacity,deadline);
 ELSE
   -- The existing exact row was locked above. Explicit UPDATE avoids the
   -- BEFORE INSERT trigger on an UPSERT misclassifying a historical refresh
   -- as initial admission while current paid funding has stopped.
   UPDATE hookstride_data.event_plan_polling_projection q SET lot_id=selected_lot,custom_period_id=selected_custom,
     config_generation=expected_generation,admission_epoch=p.delivery_authority_handoff_epoch,lease_epoch=next_epoch,
     runtime_login_oid=runtime_oid,group_limit=capacity,expires_at=deadline
   WHERE q.project_id=tenant AND q.workspace_id=owner_id AND q.target_id=expected_target
     AND q.runtime_manifest_digest=manifest AND q.source_fence_epoch=p.delivery_authority_handoff_epoch;
 END IF;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='polling projection lineage differs'; END IF;
 RETURN true;
EXCEPTION WHEN lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling scope busy';
END;
$publish$;
REVOKE ALL ON FUNCTION hookstride_data.publish_versioned_polling_projection(uuid,text,uuid,bigint) FROM PUBLIC;

-- No direct owner assertion or stale preexisting runtime receipt can replace
-- the independently bound versioned worker. Existing accepted reads remain
-- valid under exact historical funding; new intake requires current funding.
ALTER FUNCTION hookstride_data.assert_event_plan_polling(uuid,uuid,uuid,text,boolean)
 RENAME TO assert_event_plan_polling_meter_scope;
CREATE FUNCTION hookstride_data.assert_event_plan_polling(tenant uuid,destination uuid,target uuid,manifest text,new_intake boolean)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $scope$
DECLARE q hookstride_data.event_plan_polling_projection%ROWTYPE; funding record;
BEGIN
 SELECT * INTO q FROM hookstride_data.event_plan_polling_projection WHERE project_id=tenant
   AND target_id=target AND runtime_manifest_digest=manifest FOR SHARE NOWAIT;
 IF NOT FOUND OR NOT hookstride_data.versioned_polling_runtime_fresh(q.runtime_login_oid,target,manifest)
   OR NOT hookstride_data.versioned_delivery_configuration_fresh(tenant,false)
   OR NOT hookstride_data.versioned_polling_historical_funding(q)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling publication unavailable'; END IF;
 IF new_intake THEN
   SELECT * INTO funding FROM hookstride_data.versioned_polling_current_funding(tenant,target,manifest);
   IF NOT FOUND OR (funding.lot_id,funding.custom_period_id,funding.group_limit)
      IS DISTINCT FROM (q.lot_id,q.custom_period_id,q.group_limit)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling funding unavailable'; END IF;
 ELSE
   PERFORM hookstride_data.versioned_polling_role_pin('polling_runtime',target,manifest);
 END IF;
 PERFORM hookstride_data.assert_event_plan_polling_meter_scope(tenant,destination,target,manifest,new_intake);
END;
$scope$;
REVOKE ALL ON FUNCTION hookstride_data.assert_event_plan_polling(uuid,uuid,uuid,text,boolean) FROM PUBLIC;

-- Current capability cannot use a historical read receipt. The control role
-- can still inventory/revoke retained scoped credentials after a stop.
CREATE FUNCTION hookstride_data.versioned_polling_control_capacity(tenant uuid,workspace uuid,target uuid,handoff uuid)
RETURNS integer LANGUAGE plpgsql SET search_path=pg_catalog AS $capacity$
DECLARE q hookstride_data.event_plan_polling_projection%ROWTYPE; funding record;
BEGIN
 SELECT r.* INTO q FROM hookstride_data.event_plan_polling_projection r
 JOIN hookstride_data.projects p ON p.id=r.project_id AND p.versioned_billing_target_id=r.target_id
   AND p.config_generation=r.config_generation AND p.delivery_authority_handoff_epoch=r.source_fence_epoch
   AND p.polling_admission_epoch=r.admission_epoch AND p.polling_lease_epoch=r.lease_epoch
 WHERE r.project_id=tenant AND r.workspace_id=workspace AND r.target_id=target AND r.source_fence_epoch=handoff
   AND r.expires_at>clock_timestamp() AND p.config_expires_at>clock_timestamp() FOR SHARE OF r,p NOWAIT;
 IF NOT FOUND OR NOT hookstride_data.versioned_polling_runtime_fresh(q.runtime_login_oid,target,q.runtime_manifest_digest)
 THEN RETURN 0; END IF;
 PERFORM hookstride_data.versioned_polling_role_pin('polling_control',target,q.runtime_manifest_digest);
 SELECT * INTO funding FROM hookstride_data.versioned_polling_current_funding(tenant,target,q.runtime_manifest_digest);
 IF NOT FOUND OR (funding.lot_id,funding.custom_period_id,funding.group_limit)
    IS DISTINCT FROM (q.lot_id,q.custom_period_id,q.group_limit) THEN RETURN 0; END IF;
 RETURN q.group_limit;
EXCEPTION WHEN lock_not_available OR SQLSTATE 'HSB02' THEN RETURN 0;
END;
$capacity$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_polling_control_capacity(uuid,uuid,uuid,uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.assert_event_plan_polling_meter_scope(
 tenant uuid,destination uuid,target uuid,manifest text,new_intake boolean
) RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $poll$
DECLARE q hookstride_data.event_plan_polling_projection%ROWTYPE;
 lot hookstride_data.event_plan_meter_lots%ROWTYPE;
 custom_valid boolean:=false;
BEGIN
 SELECT proj.* INTO q FROM hookstride_data.event_plan_polling_projection proj
 JOIN hookstride_data.projects p ON p.id=proj.project_id
 JOIN public.webhooks_project s ON s.id=p.id AND s.account_id=proj.workspace_id
 JOIN public.webhooks_account a ON a.id=s.account_id
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=proj.workspace_id
 JOIN hookstride_data.destinations d ON d.project_id=p.id AND d.id=destination
 JOIN public.webhooks_endpoint e ON e.project_id=d.project_id AND e.id=d.id
 JOIN hookstride_data.polling_streams stream ON stream.project_id=p.id AND stream.destination_id=d.id
 JOIN hookstride_data.polling_runtime_receipts r ON r.target_id=proj.target_id AND r.login_oid=proj.runtime_login_oid
 WHERE proj.project_id=tenant AND proj.target_id=target AND proj.runtime_manifest_digest=manifest
   AND proj.expires_at>clock_timestamp() AND proj.expires_at<=clock_timestamp()+interval '120 seconds'
   AND target=(SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
   AND p.active AND s.is_active AND a.is_active AND p.environment='production' AND s.environment='production'
   AND p.config_expires_at>clock_timestamp() AND p.config_generation=proj.config_generation
   AND p.polling_versioned_target_id=proj.target_id
   AND s.django_admission_epoch=proj.source_fence_epoch
   AND p.polling_admission_epoch=proj.admission_epoch AND p.polling_lease_epoch=proj.lease_epoch
   AND d.active AND e.is_active AND d.transport='polling' AND e.transport='polling'
   AND stream.consumer_group_limit=proj.group_limit
   AND r.protocol='lease_v1' AND r.expires_at>clock_timestamp()
   AND hookstride_data.event_plan_polling_login_exact(proj.runtime_login_oid)
   AND (new_intake OR (proj.runtime_login_oid=session_user::regrole::oid
          AND current_setting('role',true)='none'))
 FOR SHARE OF proj,p,s,a,b,d,e,stream,r NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling authority unavailable'; END IF;
 IF new_intake AND q.custom_period_id IS NOT NULL THEN
    IF to_regclass('hookstride_data.custom_period_current_projects') IS NULL OR q.group_limit<>10
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom polling scope unavailable'; END IF;
    EXECUTE 'SELECT EXISTS(SELECT FROM hookstride_data.custom_period_grants g
        JOIN hookstride_data.custom_period_current_projects cp ON cp.period_id=g.period_id
          AND cp.workspace_id=g.workspace_id
        WHERE g.period_id=$1 AND g.workspace_id=$2 AND g.target_id=$3 AND g.runtime_manifest_digest=$4
          AND cp.project_id=$5 AND g.published_at=g.starts_at AND g.sealed_at IS NULL
          AND g.starts_at<=clock_timestamp() AND g.ends_at>clock_timestamp() AND g.authority_until>clock_timestamp()
          AND hookstride_data.custom_scope_paid_source(g.period_id,g.workspace_id,g.target_id,g.runtime_manifest_digest)
        FOR SHARE OF g,cp NOWAIT)'
    INTO custom_valid USING q.custom_period_id,q.workspace_id,q.target_id,q.runtime_manifest_digest,tenant;
    IF NOT custom_valid THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom polling funding unavailable'; END IF;
 ELSIF new_intake THEN
    SELECT l.* INTO lot FROM hookstride_data.event_plan_meter_lots l
    JOIN hookstride_data.event_plan_meter_current_projects b ON b.lot_id=l.lot_id AND b.workspace_id=l.workspace_id
    WHERE l.lot_id=q.lot_id AND l.workspace_id=q.workspace_id AND l.target_id=q.target_id
      AND l.runtime_manifest_digest=q.runtime_manifest_digest AND b.project_id=tenant
      AND l.policy IN('event-v1','payload-64kib-v1') AND l.published_at=l.activated_at AND l.activated_at<=clock_timestamp()
      AND l.sealed_at IS NULL AND l.authority_until>clock_timestamp()
      AND (l.period_ends_at IS NULL OR l.period_ends_at>clock_timestamp())
      AND q.group_limit=hookstride_data.event_plan_effective_project_limit(q.workspace_id,q.target_id)
    FOR SHARE OF l,b NOWAIT;
    IF NOT FOUND OR NOT hookstride_data.event_plan_meter_source_matches(lot)
      OR NOT hookstride_data.event_plan_meter_current_scope_matches(lot.lot_id,q.workspace_id,q.target_id)
      OR hookstride_data.event_plan_meter_conflicting_grant(q.workspace_id)
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling funding unavailable'; END IF;
 END IF;
 -- Reading an already funded retained position does not consume a second
 -- credit or require unspent balance; exact scope/lease readiness remains.
END;
$poll$;
REVOKE ALL ON FUNCTION hookstride_data.assert_event_plan_polling_meter_scope(uuid,uuid,uuid,text,boolean) FROM PUBLIC;


CREATE OR REPLACE FUNCTION hookstride_data.polling_control_ready(expected_target uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
DECLARE manifest text;
BEGIN
    SELECT c.runtime_manifest_digest INTO manifest FROM hookstride_data.versioned_billing_role_commission c
    WHERE c.kind='polling_control' AND c.login_oid=session_user::regrole::oid;
    IF FOUND THEN
        PERFORM hookstride_data.versioned_polling_role_pin('polling_control',expected_target,manifest);
        RETURN true;
    END IF;
    PERFORM hookstride_data.assert_polling_role_functions(ARRAY[
        'hookstride_data.polling_control_ready(uuid)',
        'hookstride_data.polling_project_capability(uuid,uuid,uuid,uuid)',
        'hookstride_data.polling_control_inventory(uuid,uuid)',
        'hookstride_data.polling_control_create_group(uuid,uuid,text,integer)',
        'hookstride_data.polling_control_delete_group(uuid,uuid,uuid,text)',
        'hookstride_data.polling_control_list_credentials(uuid,uuid,uuid,uuid,integer)',
        'hookstride_data.polling_control_issue(uuid,uuid,uuid,bytea,text,boolean,boolean,timestamptz)',
        'hookstride_data.polling_control_rotate(uuid,uuid,uuid,uuid,bytea,text,timestamptz)',
        'hookstride_data.polling_control_revoke(uuid,uuid,uuid,uuid)'
    ]);
    RETURN expected_target IS NOT NULL AND EXISTS (
        SELECT 1 FROM hookstride_data.workspace_escrow_authority
        WHERE singleton AND id=expected_target
    );
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.polling_control_ready(uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.polling_project_capability(
    expected_target uuid,target_workspace uuid,target_project uuid,target_handoff uuid
) RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
DECLARE result integer;
BEGIN
    IF EXISTS(SELECT FROM hookstride_data.projects p WHERE p.id=target_project
       AND p.versioned_billing_target_id IS NOT NULL) THEN
        IF NOT hookstride_data.polling_control_ready(expected_target)
           OR EXISTS(SELECT FROM pg_constraint WHERE conrelid='hookstride_data.destinations'::regclass
               AND conname='go_destination_http_transport_only')
           OR NOT EXISTS(SELECT FROM pg_constraint WHERE conrelid='hookstride_data.destinations'::regclass
               AND conname='go_destination_transport_valid' AND convalidated)
        THEN RETURN 0; END IF;
        RETURN hookstride_data.versioned_polling_control_capacity(target_project,target_workspace,expected_target,target_handoff);
    END IF;
    IF NOT hookstride_data.polling_control_ready(expected_target)
      OR EXISTS(SELECT FROM pg_constraint WHERE conrelid='hookstride_data.destinations'::regclass
          AND conname='go_destination_http_transport_only')
      OR NOT EXISTS(SELECT FROM pg_constraint WHERE conrelid='hookstride_data.destinations'::regclass
          AND conname='go_destination_transport_valid' AND convalidated)
    THEN
        RETURN 0;
    END IF;
    SELECT r.group_limit INTO result
    FROM hookstride_data.polling_project_projection_receipts r
    JOIN hookstride_data.projects p ON p.id=r.project_id
    JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
    JOIN hookstride_data.workspace_intake_grants g
       ON (g.workspace_id,g.allocation_id,g.allocation_epoch)=
          (w.workspace_id,p.delivery_authority_allocation_id,p.delivery_authority_grant_epoch)
    JOIN hookstride_data.workspace_intake_grant_projects gp
       ON (gp.allocation_id,gp.project_id)=(g.allocation_id,p.id)
    WHERE r.project_id=target_project AND r.workspace_id=target_workspace
      AND w.workspace_id=target_workspace AND r.target_id=expected_target
      AND r.handoff_epoch=target_handoff AND p.delivery_authority_handoff_epoch=target_handoff
      AND p.config_generation=r.config_generation AND p.config_expires_at>clock_timestamp()
      AND p.active AND p.environment='production'
      AND g.allocation_id=r.allocation_id AND g.allocation_epoch=r.grant_epoch
      AND g.sealed_at IS NULL AND g.expires_at>clock_timestamp()
      AND EXISTS(SELECT FROM hookstride_data.polling_runtime_receipts
          WHERE target_id=expected_target AND login_oid=to_regrole('hookstride_go_polling_runtime')::oid
            AND expires_at>clock_timestamp() AND protocol='lease_v1');
    RETURN COALESCE(result,0);
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.polling_project_capability(uuid,uuid,uuid,uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.assert_polling_control_authority(
    target_project uuid, target_destination uuid, need_active boolean
) RETURNS void LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
DECLARE
    login_oid oid;
    authority record;
BEGIN
    SELECT oid INTO login_oid FROM pg_roles
    WHERE rolname=session_user AND rolcanlogin AND NOT rolsuper AND NOT rolcreaterole
        AND NOT rolcreatedb AND NOT rolreplication AND NOT rolbypassrls;
    -- The web DB connection must not accidentally use the schema owner,
    -- privileged sync login, or an inherited application-read role.
    IF login_oid IS NULL OR pg_has_role(session_user,current_user,'MEMBER')
        OR EXISTS (SELECT 1 FROM pg_auth_members WHERE member=login_oid)
        OR EXISTS (
            SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='hookstride_data' AND c.relkind IN ('r','p','v','m','f')
                AND (has_table_privilege(login_oid,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                    OR has_any_column_privilege(login_oid,c.oid,'SELECT,INSERT,UPDATE,REFERENCES'))
        )
        OR has_schema_privilege(login_oid,'hookstride_data','CREATE') THEN
        RAISE insufficient_privilege USING MESSAGE='Polling management authority unavailable';
    END IF;
    SELECT data.versioned_billing_target_id AS target,b.workspace_id,data.delivery_authority_handoff_epoch AS handoff,
       c.runtime_manifest_digest AS manifest INTO authority
    FROM hookstride_data.projects data
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=data.id
    JOIN public.webhooks_project source ON source.id=data.id AND source.account_id=b.workspace_id
    JOIN public.webhooks_account account ON account.id=source.account_id
    JOIN hookstride_data.versioned_billing_connection_pin c ON c.singleton AND c.target_id=data.versioned_billing_target_id
    WHERE data.id=target_project AND source.is_active AND account.is_active AND source.environment='production'
      AND source.django_admission_epoch=data.delivery_authority_handoff_epoch
    FOR SHARE OF data,b,source,account,c NOWAIT;
    IF FOUND THEN
        PERFORM hookstride_data.versioned_polling_role_pin('polling_control',authority.target,authority.manifest);
        PERFORM 1 FROM public.webhooks_endpoint source_endpoint WHERE source_endpoint.id=target_destination
          AND source_endpoint.project_id=target_project AND source_endpoint.transport='polling'
          AND (NOT need_active OR source_endpoint.is_active) FOR SHARE NOWAIT;
        IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling endpoint scope unavailable'; END IF;
        IF need_active AND hookstride_data.versioned_polling_control_capacity(target_project,authority.workspace_id,authority.target,authority.handoff)=0 THEN
            RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling control funding unavailable';
        END IF;
    ELSIF EXISTS(SELECT FROM hookstride_data.projects data WHERE data.id=target_project
       AND data.versioned_billing_target_id IS NOT NULL) THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling control scope unavailable';
    END IF;
    PERFORM 1 FROM hookstride_data.projects p
    JOIN hookstride_data.destinations d ON d.project_id=p.id
    WHERE p.id=target_project AND p.active AND p.environment='production'
        -- Revocation, inventory and confirmed deletion must still work on a
        -- paused stream; new consumer/credential issuance never can.
        AND (NOT need_active OR p.polling_admission_epoch IS NOT NULL)
        AND p.config_expires_at > clock_timestamp()
        AND d.id=target_destination AND d.transport='polling'
        AND (NOT need_active OR d.active)
    FOR SHARE OF p,d;
    IF NOT FOUND THEN
        RAISE no_data_found USING MESSAGE='Polling destination unavailable';
    END IF;
    PERFORM 1 FROM hookstride_data.polling_streams
    WHERE project_id=target_project AND destination_id=target_destination;
    IF NOT FOUND THEN
        RAISE no_data_found USING MESSAGE='Polling stream unavailable';
    END IF;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.assert_polling_control_authority(uuid,uuid,boolean) FROM PUBLIC;



CREATE FUNCTION hookstride_data.guard_versioned_polling_publication()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
DECLARE funding record; deadline timestamptz;
BEGIN
 deadline:=hookstride_data.versioned_polling_role_pin('polling_publisher',NEW.target_id,NEW.runtime_manifest_digest);
 IF NEW.expires_at<=clock_timestamp() OR NEW.expires_at>least(deadline,clock_timestamp()+interval '90 seconds')
   OR NOT hookstride_data.versioned_polling_runtime_fresh(NEW.runtime_login_oid,NEW.target_id,NEW.runtime_manifest_digest)
   OR NOT EXISTS(SELECT FROM hookstride_data.versioned_polling_runtime_evidence e
      WHERE e.login_oid=NEW.runtime_login_oid AND e.target_id=NEW.target_id
        AND e.runtime_manifest_digest=NEW.runtime_manifest_digest AND NEW.expires_at<=e.expires_at)
   OR NOT hookstride_data.versioned_delivery_configuration_fresh(NEW.project_id,false)
   OR NOT hookstride_data.versioned_polling_historical_funding(NEW)
   OR NOT EXISTS(SELECT FROM hookstride_data.projects p
      JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=NEW.workspace_id
      WHERE p.id=NEW.project_id AND p.versioned_billing_target_id=NEW.target_id
        AND p.polling_versioned_target_id=NEW.target_id AND p.config_generation=NEW.config_generation
        AND p.delivery_authority_handoff_epoch=NEW.source_fence_epoch
        AND p.polling_admission_epoch=NEW.admission_epoch AND p.polling_lease_epoch=NEW.lease_epoch)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling publication evidence differs'; END IF;
 IF TG_OP='INSERT' OR (NEW.lot_id,NEW.custom_period_id,NEW.group_limit)
      IS DISTINCT FROM (OLD.lot_id,OLD.custom_period_id,OLD.group_limit) THEN
   SELECT * INTO funding FROM hookstride_data.versioned_polling_current_funding(NEW.project_id,NEW.target_id,NEW.runtime_manifest_digest);
   IF NOT FOUND OR (funding.lot_id,funding.custom_period_id,funding.group_limit)
      IS DISTINCT FROM (NEW.lot_id,NEW.custom_period_id,NEW.group_limit)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling current funding differs'; END IF;
 END IF;
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_polling_publication() FROM PUBLIC;
CREATE TRIGGER versioned_polling_publication_guard BEFORE INSERT OR UPDATE
 ON hookstride_data.event_plan_polling_projection FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_versioned_polling_publication();

-- A funded-period stop may race an existing control request. Recheck the
-- actual inserted row after any uniqueness/consumer lock waits; newly created
-- group/credential authority cannot commit under stale commercial evidence.
CREATE FUNCTION hookstride_data.guard_versioned_polling_control_insert()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $guard$
DECLARE p record;
BEGIN
 SELECT data.versioned_billing_target_id AS target,b.workspace_id,data.delivery_authority_handoff_epoch AS handoff,
        pin.runtime_manifest_digest AS manifest INTO p
 FROM hookstride_data.projects data
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=data.id
 JOIN hookstride_data.versioned_billing_connection_pin pin ON pin.singleton AND pin.target_id=data.versioned_billing_target_id
 WHERE data.id=NEW.project_id FOR SHARE OF data,b,pin NOWAIT;
 IF NOT FOUND THEN
   IF EXISTS(SELECT FROM hookstride_data.projects WHERE id=NEW.project_id AND versioned_billing_target_id IS NOT NULL)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling control target unavailable'; END IF;
   RETURN NEW;
 END IF;
 IF TG_TABLE_NAME='polling_consumers'
     AND EXISTS(SELECT FROM hookstride_data.versioned_billing_role_commission c
       WHERE c.kind='polling_publisher' AND c.login_oid=session_user::regrole::oid) THEN
   -- Only the actual publisher may create the exact default group when
   -- opening the stream; it must hold current paid/Free funding, never history.
   PERFORM hookstride_data.versioned_polling_role_pin('polling_publisher',p.target,p.manifest);
   IF NEW.name<>'default' OR NOT EXISTS(SELECT FROM hookstride_data.versioned_polling_current_funding(NEW.project_id,p.target,p.manifest))
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling default group unavailable'; END IF;
 ELSE
   PERFORM hookstride_data.assert_polling_control_authority(NEW.project_id,NEW.destination_id,true);
 END IF;
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_polling_control_insert() FROM PUBLIC;
CREATE TRIGGER versioned_polling_group_control_guard AFTER INSERT
 ON hookstride_data.polling_consumers FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_versioned_polling_control_insert();
CREATE TRIGGER versioned_polling_credential_control_guard AFTER INSERT
 ON hookstride_data.polling_credentials FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_versioned_polling_control_insert();

-- A permanent billing lineage must never fall back to the legacy polling reader
-- while the separately verified versioned projection is absent.
CREATE OR REPLACE FUNCTION hookstride_data.assert_commissioned_polling_runtime(
 key_digest bytea,target_project uuid,target_destination uuid,target_consumer uuid,operation text
) RETURNS void LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
DECLARE q hookstride_data.event_plan_polling_projection%ROWTYPE;
BEGIN
 PERFORM hookstride_data.assert_polling_runtime_login();
 PERFORM hookstride_data.authorize_polling_consumer(
   key_digest,target_project,target_destination,target_consumer,operation);
 SELECT * INTO q FROM hookstride_data.event_plan_polling_projection WHERE project_id=target_project;
 IF FOUND THEN
   PERFORM hookstride_data.assert_event_plan_polling(
       target_project,target_destination,q.target_id,q.runtime_manifest_digest,false);
   RETURN;
 END IF;
 IF EXISTS(SELECT FROM hookstride_data.projects WHERE id=target_project AND (polling_versioned_target_id IS NOT NULL OR versioned_billing_target_id IS NOT NULL))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling projection unavailable'; END IF;
 PERFORM 1 FROM hookstride_data.projects p JOIN hookstride_data.destinations d ON d.project_id=p.id
 WHERE p.id=target_project AND p.active AND p.environment='production'
   AND p.polling_admission_epoch IS NOT NULL AND p.config_expires_at>clock_timestamp()
   AND d.id=target_destination AND d.active AND d.transport='polling'
 FOR SHARE OF p,d;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSP03',MESSAGE='invalid polling credential'; END IF;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.assert_commissioned_polling_runtime(bytea,uuid,uuid,uuid,text) FROM PUBLIC;

