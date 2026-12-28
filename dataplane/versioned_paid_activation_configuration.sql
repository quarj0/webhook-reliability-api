-- Final paid clock and funded source/target publication must commit with
-- the exact current delivery configuration and every existing transport.
-- No runtime grant or role is installed here.
CREATE FUNCTION hookstride_data.versioned_paid_activation_configuration_ready(
 requested_workspace uuid,requested_target uuid,requested_manifest text)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $ready$
DECLARE source_count integer; checked_count integer:=0; source_row record; scoped record;
BEGIN
 IF current_user::regrole::oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
   OR requested_target IS DISTINCT FROM
       (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
   OR hookstride_data.versioned_billing_workspace_source_compatible(requested_workspace) IS NOT TRUE
   OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||requested_workspace::text,0))
 THEN RETURN false; END IF;
 PERFORM 1 FROM public.webhooks_account a WHERE a.id=requested_workspace AND a.is_active FOR SHARE NOWAIT;
 IF NOT FOUND THEN RETURN false; END IF;
 SELECT count(*) INTO source_count FROM (
   SELECT s.id FROM public.webhooks_project s
   WHERE s.account_id=requested_workspace AND s.environment='production' AND s.is_active
   ORDER BY s.id LIMIT 51 FOR SHARE NOWAIT) expected;
 IF source_count NOT BETWEEN 1 AND 50 THEN RETURN false; END IF;
 FOR source_row IN SELECT s.id,s.django_admission_epoch FROM public.webhooks_project s
   WHERE s.account_id=requested_workspace AND s.environment='production' AND s.is_active
   ORDER BY s.id LIMIT 51 FOR SHARE NOWAIT LOOP
   IF NOT EXISTS(SELECT FROM hookstride_data.projects p
      JOIN hookstride_data.workspace_intake_projects b
        ON b.workspace_id=requested_workspace AND b.project_id=p.id
      JOIN hookstride_data.compatible_delivery_logins role ON role.login_oid=p.delivery_authority_login
      WHERE p.id=source_row.id AND p.active AND p.environment='production'
        AND p.versioned_billing_target_id=requested_target
        AND p.versioned_delivery_target_id=requested_target
        AND p.delivery_authority_handoff_epoch=source_row.django_admission_epoch
        AND p.config_generation>0 AND p.config_expires_at>clock_timestamp()
        AND p.delivery_authority_epoch>0
      FOR SHARE OF p,b NOWAIT)
      OR hookstride_data.versioned_delivery_configuration_fresh(source_row.id,false) IS NOT TRUE
   THEN RETURN false; END IF;
   checked_count:=checked_count+1;
   -- Each existing active source/destination must be usable under the new
   -- scope before a paid clock commits. A future publisher retry is not proof.
   FOR scoped IN SELECT id FROM public.ingress_incomingsource r
     WHERE r.project_id=source_row.id AND r.is_active ORDER BY r.id FOR SHARE NOWAIT LOOP
     IF (hookstride_data.event_plan_inbound_scope(
       scoped.id,source_row.id,requested_target,requested_manifest)).source_id IS NULL
     THEN RETURN false; END IF;
   END LOOP;
   FOR scoped IN SELECT id FROM public.webhooks_endpoint e WHERE e.project_id=source_row.id
     AND e.is_active AND e.transport='polling' ORDER BY e.id FOR SHARE NOWAIT LOOP
     PERFORM hookstride_data.assert_event_plan_polling(
       source_row.id,scoped.id,requested_target,requested_manifest,true);
   END LOOP;
   FOR scoped IN SELECT e.id FROM public.destinations_endpointmtlscredential c
     JOIN public.webhooks_endpoint e ON e.id=c.endpoint_id
     WHERE e.project_id=source_row.id AND e.is_active AND c.required_at IS NOT NULL
     FOR SHARE OF c,e NOWAIT LOOP
     IF hookstride_data.versioned_mtls_delivery_current(source_row.id,scoped.id) IS NOT TRUE
     THEN RETURN false; END IF;
   END LOOP;
   FOR scoped IN SELECT c.external_digest,c.certificate_fingerprint FROM public.destinations_inboundmtlscredential c
     WHERE c.project_id=source_row.id AND c.account_id=requested_workspace
       AND c.environment='production' AND c.revoked_at IS NULL
       AND c.expires_at>clock_timestamp() AND c.certificate_expires_at>clock_timestamp()
     FOR SHARE NOWAIT LOOP
     IF NOT EXISTS(SELECT FROM hookstride_data.versioned_mtls_current_binding(
       decode(scoped.external_digest,'hex'),decode(scoped.certificate_fingerprint,'hex'),
       requested_target,requested_manifest))
     THEN RETURN false; END IF;
   END LOOP;
 END LOOP;
 RETURN checked_count=source_count;
EXCEPTION WHEN lock_not_available OR undefined_function OR undefined_table OR SQLSTATE 'HSB02' THEN
 RETURN false;
END;
$ready$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_paid_activation_configuration_ready(uuid,uuid,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.require_paid_event_plan_configuration()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $guard$
DECLARE target uuid; manifest text;
BEGIN
 IF NEW.activated_at IS NULL OR (TG_OP='UPDATE' AND OLD.activated_at IS NOT NULL)
 THEN RETURN NEW; END IF;
 SELECT l.target_id,l.runtime_manifest_digest INTO STRICT target,manifest
 FROM hookstride_data.event_plan_meter_lots l WHERE l.purchase_id=NEW.id
   AND l.workspace_id=NEW.workspace_id AND l.policy='payload-64kib-v1'
   AND l.published_at=NEW.activated_at AND l.activation_digest=NEW.activation_digest;
 IF hookstride_data.versioned_paid_activation_configuration_ready(NEW.workspace_id,target,manifest) IS NOT TRUE
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid activation delivery configuration unavailable'; END IF;
 RETURN NEW;
EXCEPTION WHEN no_data_found OR too_many_rows THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid activation target configuration unavailable';
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.require_paid_event_plan_configuration() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER require_paid_event_plan_configuration
 AFTER INSERT OR UPDATE ON public.billing_eventplanpurchase DEFERRABLE INITIALLY DEFERRED
 FOR EACH ROW EXECUTE FUNCTION hookstride_data.require_paid_event_plan_configuration();

CREATE FUNCTION hookstride_data.require_paid_custom_configuration()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $guard$
DECLARE target uuid; manifest text;
BEGIN
 IF NEW.starts_at IS NULL OR (TG_OP='UPDATE' AND OLD.starts_at IS NOT NULL)
 THEN RETURN NEW; END IF;
 SELECT g.target_id,g.runtime_manifest_digest INTO STRICT target,manifest
 FROM hookstride_data.custom_period_grants g WHERE g.period_id=NEW.id AND g.workspace_id=NEW.workspace_id
   AND g.published_at=NEW.starts_at AND g.activation_digest=NEW.activation_digest;
 IF hookstride_data.versioned_paid_activation_configuration_ready(NEW.workspace_id,target,manifest) IS NOT TRUE
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid Custom delivery configuration unavailable'; END IF;
 RETURN NEW;
EXCEPTION WHEN no_data_found OR too_many_rows THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid Custom target configuration unavailable';
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.require_paid_custom_configuration() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER require_paid_custom_configuration
 AFTER INSERT OR UPDATE ON public.billing_customworkspaceperiod DEFERRABLE INITIALLY DEFERRED
 FOR EACH ROW EXECUTE FUNCTION hookstride_data.require_paid_custom_configuration();

DO $install$
DECLARE owner_oid oid; fn oid;
BEGIN
 owner_oid:=current_user::regrole::oid;
 IF current_user<>session_user OR owner_oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
   OR owner_oid<>(SELECT relowner FROM pg_class WHERE oid='public.billing_eventplanpurchase'::regclass)
   OR owner_oid<>(SELECT relowner FROM pg_class WHERE oid='public.billing_customworkspaceperiod'::regclass)
   OR EXISTS(SELECT FROM public.billing_eventplanpurchase WHERE activated_at IS NOT NULL)
   OR EXISTS(SELECT FROM public.billing_customworkspaceperiod WHERE starts_at IS NOT NULL)
 THEN RAISE insufficient_privilege USING MESSAGE='paid activation configuration requires pristine exact source authority'; END IF;
 FOREACH fn IN ARRAY ARRAY[
  'hookstride_data.versioned_paid_activation_configuration_ready(uuid,uuid,text)'::regprocedure::oid,
  'hookstride_data.require_paid_event_plan_configuration()'::regprocedure::oid,
  'hookstride_data.require_paid_custom_configuration()'::regprocedure::oid
 ] LOOP
   IF NOT EXISTS(SELECT FROM pg_proc WHERE oid=fn AND proowner=owner_oid)
      OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
         WHERE p.oid=fn AND a.grantee<>owner_oid)
      OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
        AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
        AND (pg_has_role(r.oid,owner_oid,'MEMBER') OR has_function_privilege(r.oid,fn,'EXECUTE')))
   THEN RAISE insufficient_privilege USING MESSAGE='paid activation configuration role unavailable'; END IF;
 END LOOP;
END;
$install$;
