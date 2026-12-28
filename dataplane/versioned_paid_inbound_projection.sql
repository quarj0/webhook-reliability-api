-- The canonical projection core is private; the existing restricted
-- publisher and exact same-transaction paid owner witness are distinct paths.
CREATE FUNCTION hookstride_data.publish_versioned_inbound_source_internal(
 requested_target uuid,requested_manifest text,requested_project uuid,requested_source uuid,
 commissioning_deadline timestamptz
) RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $core$
DECLARE owner_id uuid; src record; previous hookstride_data.event_plan_inbound_source_projection%ROWTYPE;
 selected_lot uuid; selected_period uuid; current_financial boolean:=false;
 deadline timestamptz; result hookstride_data.event_plan_inbound_source_projection%ROWTYPE;
BEGIN
 IF current_user::regrole::oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
    OR requested_target IS DISTINCT FROM(
       SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
    OR commissioning_deadline<=clock_timestamp()
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound projection owner unavailable'; END IF;
 SELECT s.account_id INTO owner_id FROM public.webhooks_project s
 WHERE s.id=requested_project AND s.is_active AND s.environment='production';
 IF NOT FOUND THEN RETURN false; END IF;
 IF NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||owner_id::text,0))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound scope publisher busy; retry'; END IF;
 SELECT r.provider,r.updated_at,c.config,c.expires_at config_until,p.config_expires_at project_until,
        own.activation_id,own.expires_at managed_until INTO src
 FROM public.ingress_incomingsource r
 JOIN public.webhooks_project s ON s.id=r.project_id AND s.account_id=owner_id
 JOIN public.webhooks_account a ON a.id=s.account_id
 JOIN hookstride_data.projects p ON p.id=s.id
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=owner_id
 JOIN hookstride_data.managed_inbound_authority own ON own.project_id=p.id AND own.prepared_allocation_id IS NULL
 JOIN hookstride_data.inbound_source_configs c ON c.id=r.id AND c.project_id=r.project_id
 WHERE r.id=requested_source AND r.project_id=requested_project AND r.is_active
   AND hookstride_data.versioned_chargeable_inbound_provider(r.provider)
   AND (r.provider='shopify' OR r.go_managed)
   AND ((r.routing='rules' AND r.reference_path='' AND NOT c.trusted_reference_mode)
     OR (r.routing='reference' AND r.provider='custom' AND r.go_managed
         AND (r.reference_path='' OR (length(r.reference_path)<=160
              AND r.reference_path COLLATE "C" ~ '^[A-Za-z_][A-Za-z0-9_]*([.][A-Za-z_][A-Za-z0-9_]*)*$'))
         AND c.trusted_reference_mode AND c.trusted_reference_published_epoch=own.activation_id))
   AND c.control_revision=r.updated_at
   AND octet_length(c.config)>0 AND c.expires_at>clock_timestamp()
   AND s.is_active AND a.is_active AND s.environment='production'
   AND p.active AND p.environment='production'
   AND p.versioned_billing_target_id=requested_target AND p.versioned_delivery_target_id=requested_target
   AND p.config_expires_at>clock_timestamp() AND own.expires_at>clock_timestamp()
   AND p.delivery_authority_handoff_epoch=s.django_admission_epoch
   AND hookstride_data.versioned_delivery_configuration_fresh(p.id,false)
 FOR SHARE OF r,s,a,p,b,own,c NOWAIT;
 IF NOT FOUND THEN RETURN false; END IF;
 SELECT l.lot_id INTO selected_lot FROM hookstride_data.event_plan_meter_lots l
 JOIN hookstride_data.event_plan_meter_current_projects p ON p.lot_id=l.lot_id AND p.workspace_id=l.workspace_id
 WHERE l.workspace_id=owner_id AND p.project_id=requested_project
   AND l.target_id=requested_target AND l.runtime_manifest_digest=requested_manifest
   AND l.policy IN('event-v1','payload-64kib-v1') AND l.published_at=l.activated_at
   AND l.sealed_at IS NULL AND l.authority_until>clock_timestamp()
   AND l.activated_at<=clock_timestamp()
   AND (l.period_ends_at IS NULL OR l.period_ends_at>clock_timestamp())
   AND hookstride_data.event_plan_meter_source_matches(l)
   AND hookstride_data.event_plan_meter_current_scope_matches(l.lot_id,owner_id,requested_target)
 ORDER BY l.policy='payload-64kib-v1' DESC,l.activated_at,l.lot_id LIMIT 1 FOR SHARE OF l,p NOWAIT;
 IF to_regclass('hookstride_data.custom_period_grants') IS NOT NULL THEN
   EXECUTE 'SELECT g.period_id FROM hookstride_data.custom_period_grants g
      JOIN hookstride_data.custom_period_current_projects p ON p.period_id=g.period_id AND p.workspace_id=g.workspace_id
      WHERE g.workspace_id=$1 AND p.project_id=$2 AND g.target_id=$3 AND g.runtime_manifest_digest=$4
        AND g.published_at=g.starts_at AND g.starts_at<=clock_timestamp() AND g.ends_at>clock_timestamp()
        AND g.sealed_at IS NULL AND g.authority_until>clock_timestamp()
        AND hookstride_data.custom_scope_paid_source(g.period_id,g.workspace_id,g.target_id,g.runtime_manifest_digest)
      FOR SHARE OF g,p NOWAIT'
     INTO selected_period USING owner_id,requested_project,requested_target,requested_manifest;
 END IF;
 IF selected_lot IS NOT NULL AND selected_period IS NOT NULL
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound scope financial authority conflicts'; END IF;
 current_financial:=num_nonnulls(selected_lot,selected_period)=1;
 IF NOT current_financial THEN
   -- Refresh only an exact existing historical source identity. It can
   -- return a signed duplicate, never authorize a new acceptance.
   SELECT * INTO previous FROM hookstride_data.event_plan_inbound_source_projection
   WHERE source_id=requested_source AND project_id=requested_project
     AND workspace_id=owner_id AND target_id=requested_target FOR UPDATE NOWAIT;
   IF NOT FOUND THEN RETURN false; END IF;
   selected_lot:=previous.lot_id;
   selected_period:=previous.custom_period_id;
 END IF;
 deadline:=least(clock_timestamp()+interval '90 seconds',commissioning_deadline,
                src.config_until,src.project_until,src.managed_until);
 IF deadline<=clock_timestamp() THEN RETURN false; END IF;
 INSERT INTO hookstride_data.event_plan_inbound_source_projection(
   source_id,project_id,workspace_id,target_id,lot_id,custom_period_id,activation_id,
   provider,source_revision,snapshot_sha256,expires_at)
 VALUES(requested_source,requested_project,owner_id,requested_target,selected_lot,selected_period,
        src.activation_id,src.provider,src.updated_at,sha256(src.config),deadline)
 ON CONFLICT(source_id) DO UPDATE SET lot_id=EXCLUDED.lot_id,custom_period_id=EXCLUDED.custom_period_id,
   activation_id=EXCLUDED.activation_id,provider=EXCLUDED.provider,source_revision=EXCLUDED.source_revision,
   snapshot_sha256=EXCLUDED.snapshot_sha256,expires_at=EXCLUDED.expires_at
 WHERE event_plan_inbound_source_projection.project_id=EXCLUDED.project_id
   AND event_plan_inbound_source_projection.workspace_id=EXCLUDED.workspace_id
   AND event_plan_inbound_source_projection.target_id=EXCLUDED.target_id
 RETURNING * INTO result;
 IF NOT FOUND OR NOT hookstride_data.versioned_delivery_configuration_fresh(requested_project,false)
    OR hookstride_data.event_plan_inbound_identity_scope(
        requested_source,requested_project,requested_target,requested_manifest) IS DISTINCT FROM result
    OR (current_financial AND hookstride_data.event_plan_inbound_scope(
        requested_source,requested_project,requested_target,requested_manifest) IS DISTINCT FROM result)
    OR deadline<=clock_timestamp()
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound projection changed before commit'; END IF;
 RETURN current_financial;
EXCEPTION WHEN lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound scope publisher busy; retry';
END;
$core$;
REVOKE ALL ON FUNCTION hookstride_data.publish_versioned_inbound_source_internal(uuid,text,uuid,uuid,timestamptz) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.publish_versioned_inbound_source(
 requested_target uuid,requested_manifest text,requested_project uuid,requested_source uuid
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $publish$
DECLARE pin hookstride_data.versioned_billing_role_commission%ROWTYPE;
 caller oid:=session_user::regrole::oid;
BEGIN
 SELECT * INTO pin FROM hookstride_data.versioned_billing_role_commission
 WHERE kind='inbound_scope' AND login_oid=caller AND target_id=requested_target
   AND runtime_manifest_digest=requested_manifest AND commissioning_until>clock_timestamp()
 FOR SHARE NOWAIT;
 IF NOT FOUND OR current_setting('role',true) IS DISTINCT FROM 'none'
    OR NOT hookstride_data.versioned_billing_exact_role(caller,ARRAY[
      'hookstride_data.publish_versioned_inbound_source(uuid,text,uuid,uuid)'::regprocedure::oid,
      'hookstride_data.versioned_billing_connection_identity()'::regprocedure::oid])
    OR requested_target IS DISTINCT FROM
      (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound scope publisher unavailable'; END IF;
 PERFORM 1 FROM hookstride_data.versioned_billing_connection_identity();
 RETURN hookstride_data.publish_versioned_inbound_source_internal(
    requested_target,requested_manifest,requested_project,requested_source,pin.commissioning_until);
EXCEPTION WHEN lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound scope publisher busy; retry';
END;
$publish$;
REVOKE ALL ON FUNCTION hookstride_data.publish_versioned_inbound_source(uuid,text,uuid,uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.publish_atomic_paid_inbound_sources(
 requested_workspace uuid,requested_target uuid,requested_manifest text)
RETURNS integer LANGUAGE plpgsql SET search_path=pg_catalog AS $owner$
DECLARE source_row record; pin record; count_published integer:=0;
BEGIN
 IF current_user<>session_user OR current_user::regrole::oid<>
    (SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
   OR NOT hookstride_data.versioned_paid_configuration_private()
   OR NOT EXISTS(SELECT FROM hookstride_data.versioned_paid_configuration_witness w
      WHERE w.workspace_id=requested_workspace AND w.target_id=requested_target
        AND w.runtime_manifest_digest=requested_manifest AND w.activation_xid=pg_current_xact_id())
   OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||requested_workspace::text,0))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid inbound configuration witness unavailable'; END IF;
 FOR source_row IN SELECT r.id,r.project_id FROM public.ingress_incomingsource r
   JOIN public.webhooks_project s ON s.id=r.project_id
   WHERE s.account_id=requested_workspace AND s.environment='production' AND s.is_active AND r.is_active
   ORDER BY r.id FOR SHARE OF r,s NOWAIT LOOP
   IF count_published=0 THEN
     SELECT c.login_oid,c.commissioning_until INTO STRICT pin
     FROM hookstride_data.versioned_billing_role_commission c
     WHERE c.kind='inbound_scope' AND c.target_id=requested_target
       AND c.runtime_manifest_digest=requested_manifest AND c.commissioning_until>clock_timestamp()
     FOR SHARE NOWAIT;
     IF NOT EXISTS(SELECT FROM hookstride_data.versioned_billing_connection_observations(
         requested_target,requested_manifest) o WHERE o.kind='inbound_scope' AND o.observed)
       OR hookstride_data.versioned_billing_role_readback('inbound_scope',pin.login_oid,
          requested_target,requested_manifest,pin.commissioning_until) IS NOT TRUE
     THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='actual inbound publisher not ready'; END IF;
   END IF;
   IF hookstride_data.publish_versioned_inbound_source_internal(
      requested_target,requested_manifest,source_row.project_id,source_row.id,
      pin.commissioning_until) IS NOT TRUE
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid inbound projection unavailable'; END IF;
   count_published:=count_published+1;
 END LOOP;
 RETURN count_published;
EXCEPTION WHEN no_data_found OR too_many_rows OR lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid inbound scope unavailable';
END;
$owner$;
REVOKE ALL ON FUNCTION hookstride_data.publish_atomic_paid_inbound_sources(uuid,uuid,text) FROM PUBLIC;
DO $acl$
DECLARE owner_oid oid; f oid;
BEGIN
 owner_oid:=current_user::regrole::oid;
 IF current_user<>session_user OR owner_oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
 THEN RAISE insufficient_privilege USING MESSAGE='paid inbound owner unavailable'; END IF;
 FOREACH f IN ARRAY ARRAY[
   'hookstride_data.publish_versioned_inbound_source_internal(uuid,text,uuid,uuid,timestamptz)'::regprocedure::oid,
   'hookstride_data.publish_atomic_paid_inbound_sources(uuid,uuid,text)'::regprocedure::oid
 ] LOOP
   IF NOT EXISTS(SELECT FROM pg_proc WHERE oid=f AND proowner=owner_oid)
      OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
          WHERE p.oid=f AND a.grantee<>owner_oid)
      OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
         AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
         AND (pg_has_role(r.oid,owner_oid,'MEMBER') OR has_function_privilege(r.oid,f,'EXECUTE')))
   THEN RAISE insufficient_privilege USING MESSAGE='paid inbound owner ACL unavailable'; END IF;
 END LOOP;
END;
$acl$;
