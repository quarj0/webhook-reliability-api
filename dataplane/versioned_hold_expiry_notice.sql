-- Immutable, nonbillable expiry metadata, separate from event-v1 notices.
-- No notification provider, role grants or live installation.
CREATE TABLE hookstride_data.versioned_hold_expiry_notice (
 hold_id uuid PRIMARY KEY,
 workspace_id uuid NOT NULL,
 target_id uuid NOT NULL,
 bucket timestamptz NOT NULL,
 expired_at timestamptz NOT NULL,
 expired_outbound_events smallint NOT NULL CHECK(expired_outbound_events BETWEEN 0 AND 25),
 expired_inbound_notifications smallint NOT NULL CHECK(expired_inbound_notifications IN(0,1)),
 expired_routed_items smallint NOT NULL CHECK(expired_routed_items BETWEEN 0 AND 25),
 notified_at timestamptz,
 CHECK((expired_outbound_events>0 AND expired_inbound_notifications=0 AND
           expired_routed_items=expired_outbound_events)
        OR (expired_outbound_events=0 AND expired_inbound_notifications=1)),
 CHECK(bucket=date_bin(interval '5 minutes',expired_at,'2000-01-01'::timestamptz)),
 CHECK(notified_at IS NULL OR notified_at>=expired_at)
);
CREATE INDEX versioned_hold_expiry_notice_due ON hookstride_data.versioned_hold_expiry_notice(
 target_id,bucket,workspace_id,hold_id) WHERE notified_at IS NULL;
CREATE INDEX versioned_hold_expiry_notice_cleanup ON hookstride_data.versioned_hold_expiry_notice(
 notified_at,hold_id) WHERE notified_at IS NOT NULL;
REVOKE ALL ON TABLE hookstride_data.versioned_hold_expiry_notice FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_versioned_hold_expiry_notice()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $notice$
BEGIN
 IF TG_OP='INSERT' THEN
   IF NEW.notified_at IS NOT NULL OR NOT EXISTS(
     SELECT FROM hookstride_data.event_plan_holds h
     WHERE h.id=NEW.hold_id AND h.workspace_id=NEW.workspace_id AND h.target_id=NEW.target_id
       AND h.state='expired' AND h.transition_xid=pg_current_xact_id()
       AND h.finalized_at=NEW.expired_at AND h.finalized_at>=h.expires_at
       AND ((h.hold_kind='outbound' AND NEW.expired_outbound_events=h.items
               AND NEW.expired_routed_items=h.items AND NEW.expired_inbound_notifications=0)
         OR (h.hold_kind='inbound' AND NEW.expired_outbound_events=0
               AND NEW.expired_routed_items=h.inbound_routed AND NEW.expired_inbound_notifications=1)))
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned expiry witness unavailable'; END IF;
   RETURN NEW;
 ELSIF TG_OP='UPDATE' THEN
   IF OLD.notified_at IS NOT NULL OR NEW.notified_at IS NULL
      OR NEW.notified_at>clock_timestamp()
      OR (to_jsonb(NEW)-'notified_at') IS DISTINCT FROM (to_jsonb(OLD)-'notified_at')
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned expiry notice immutable'; END IF;
   RETURN NEW;
 ELSIF OLD.notified_at IS NULL OR OLD.notified_at>clock_timestamp()-interval '30 days' THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned expiry notice retained';
 END IF;
 RETURN OLD;
END;
$notice$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_hold_expiry_notice() FROM PUBLIC;
CREATE TRIGGER guard_versioned_hold_expiry_notice BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.versioned_hold_expiry_notice FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_versioned_hold_expiry_notice();

CREATE FUNCTION hookstride_data.record_versioned_hold_expiry_notice()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $notice$
BEGIN
 IF OLD.state='held' AND NEW.state='expired' THEN
   INSERT INTO hookstride_data.versioned_hold_expiry_notice(
      hold_id,workspace_id,target_id,bucket,expired_at,expired_outbound_events,
      expired_inbound_notifications,expired_routed_items)
   VALUES(NEW.id,NEW.workspace_id,NEW.target_id,
      date_bin(interval '5 minutes',NEW.finalized_at,'2000-01-01'::timestamptz),
      NEW.finalized_at,CASE WHEN NEW.hold_kind='outbound' THEN NEW.items ELSE 0 END,
      CASE WHEN NEW.hold_kind='inbound' THEN 1 ELSE 0 END,
      CASE WHEN NEW.hold_kind='inbound' THEN NEW.inbound_routed ELSE NEW.items END);
 END IF;
 RETURN NEW;
END;
$notice$;
REVOKE ALL ON FUNCTION hookstride_data.record_versioned_hold_expiry_notice() FROM PUBLIC;
CREATE TRIGGER record_versioned_hold_expiry_notice AFTER UPDATE OF state
 ON hookstride_data.event_plan_holds FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.record_versioned_hold_expiry_notice();

-- New holds require a recent exact same-DB notification worker receipt.
-- Already accepted holds continue release/expiry regardless of notification
-- readiness; this trigger cannot delay payload scrub or funded delivery.
CREATE FUNCTION hookstride_data.require_versioned_hold_notice_readiness()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $notice$
BEGIN
 PERFORM 1 FROM public.billing_versionedholdnoticehealth h
 WHERE h.id=1 AND h.target_id=NEW.target_id
   AND h.runtime_manifest_digest=NEW.runtime_manifest_digest
   AND h.ready_at<=clock_timestamp() AND h.ready_at>clock_timestamp()-interval '180 seconds'
 FOR SHARE NOWAIT;
 IF NOT FOUND THEN
   RAISE EXCEPTION USING ERRCODE='HS430',MESSAGE='versioned hold notification readiness unavailable';
 END IF;
 RETURN NEW;
EXCEPTION WHEN lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HS430',MESSAGE='versioned hold notification readiness unavailable';
END;
$notice$;
REVOKE ALL ON FUNCTION hookstride_data.require_versioned_hold_notice_readiness() FROM PUBLIC;
CREATE TRIGGER require_versioned_hold_notice_readiness BEFORE INSERT
 ON hookstride_data.event_plan_holds FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.require_versioned_hold_notice_readiness();

DO $acl$
DECLARE owner_oid oid; object_id oid; candidate record;
BEGIN
 SELECT oid INTO owner_oid FROM pg_roles WHERE rolname=current_user;
 IF current_user<>session_user OR (SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')<>owner_oid
    OR EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
       WHERE d.defaclrole=owner_oid AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
         AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_oid)
 THEN RAISE insufficient_privilege USING MESSAGE='versioned notice owner unavailable'; END IF;
 object_id:='hookstride_data.versioned_hold_expiry_notice'::regclass::oid;
 IF (SELECT relowner FROM pg_class WHERE oid=object_id)<>owner_oid
    OR EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
      WHERE c.oid=object_id AND a.grantee<>owner_oid)
    OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
      WHERE c.attrelid=object_id AND a.grantee<>owner_oid)
 THEN RAISE insufficient_privilege USING MESSAGE='versioned notice ACL unavailable'; END IF;
 FOREACH object_id IN ARRAY ARRAY[
   'hookstride_data.guard_versioned_hold_expiry_notice()'::regprocedure::oid,
   'hookstride_data.record_versioned_hold_expiry_notice()'::regprocedure::oid,
   'hookstride_data.require_versioned_hold_notice_readiness()'::regprocedure::oid
 ] LOOP
   IF (SELECT proowner FROM pg_proc WHERE oid=object_id)<>owner_oid
      OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
        WHERE p.oid=object_id AND a.grantee<>owner_oid)
   THEN RAISE insufficient_privilege USING MESSAGE='versioned notice function ACL unavailable'; END IF;
 END LOOP;
END;
$acl$;
