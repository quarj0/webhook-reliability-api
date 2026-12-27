-- Immutable, nonbillable expiry metadata, separate from event-v1 notices.
-- No notification provider, role grants or live installation.
DO $notice$
BEGIN
 IF EXISTS(SELECT FROM public.billing_versionedcreditholdexpirynotice)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned notice history requires reviewed installation'; END IF;
END;
$notice$;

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
 batch_digest text,
 disposition text,
 CHECK((notified_at IS NULL)=(batch_digest IS NULL)),
 CHECK((notified_at IS NULL)=(disposition IS NULL)),
 CHECK(batch_digest IS NULL OR batch_digest ~ '^[a-f0-9]{64}$'),
 CHECK(disposition IS NULL OR disposition IN('outbox','no_active_account')),
 CHECK((expired_outbound_events>0 AND expired_inbound_notifications=0 AND
           expired_routed_items=expired_outbound_events)
        OR (expired_outbound_events=0 AND expired_inbound_notifications=1)),
 CHECK(bucket=date_bin(interval '5 minutes',expired_at,'2000-01-01'::timestamptz)),
 CHECK(notified_at IS NULL OR notified_at>=expired_at)
);
CREATE INDEX versioned_hold_expiry_notice_due ON hookstride_data.versioned_hold_expiry_notice(
 target_id,bucket,workspace_id,hold_id) WHERE notified_at IS NULL;
CREATE INDEX versioned_hold_expiry_notice_batch ON hookstride_data.versioned_hold_expiry_notice(
 target_id,workspace_id,batch_digest) WHERE batch_digest IS NOT NULL;
CREATE INDEX versioned_hold_expiry_notice_cleanup ON hookstride_data.versioned_hold_expiry_notice(
 notified_at,hold_id) WHERE notified_at IS NOT NULL;
REVOKE ALL ON TABLE hookstride_data.versioned_hold_expiry_notice FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_versioned_hold_expiry_notice()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $notice$
BEGIN
 IF TG_OP='INSERT' THEN
   IF NEW.notified_at IS NOT NULL OR NEW.batch_digest IS NOT NULL OR NEW.disposition IS NOT NULL OR NOT EXISTS(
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
      OR NEW.batch_digest IS NULL OR NEW.disposition IS NULL
      OR NEW.notified_at>clock_timestamp()
      OR (to_jsonb(NEW)-ARRAY['notified_at','batch_digest','disposition'])
         IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['notified_at','batch_digest','disposition'])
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

-- A closed bucket is only an advisory delay, not a claim that no late
-- transaction can commit. Each bounded immutable batch has an exact digest of
-- sorted receipt IDs and typed counters; later commits get a new batch.
-- Physical source insertion stamp, not a caller-supplied batch authority.
ALTER TABLE public.billing_versionedcreditholdexpirynotice
 ADD COLUMN versioned_notice_creation_xid xid8 NOT NULL DEFAULT pg_current_xact_id();

CREATE FUNCTION hookstride_data.verify_versioned_notice_batch()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $notice$
DECLARE proof record;
BEGIN
 SELECT count(*) receipts,coalesce(sum(expired_outbound_events),0) outbound,
        coalesce(sum(expired_inbound_notifications),0) inbound,
        coalesce(sum(expired_routed_items),0) routed,
        encode(sha256(convert_to(string_agg(format('%s:%s:%s:%s',hold_id,
          expired_outbound_events,expired_inbound_notifications,expired_routed_items),
          ',' ORDER BY hold_id),'UTF8')),'hex') digest
 INTO proof FROM hookstride_data.versioned_hold_expiry_notice n
 WHERE n.target_id=NEW.target_id AND n.workspace_id=NEW.workspace_id
   AND n.bucket=NEW.bucket AND n.batch_digest=NEW.batch_digest AND n.disposition='outbox'
   AND n.notified_at IS NOT NULL;
 IF proof.receipts IS DISTINCT FROM NEW.receipt_count::bigint
    OR proof.outbound IS DISTINCT FROM NEW.expired_outbound_events
    OR proof.inbound IS DISTINCT FROM NEW.expired_inbound_notifications
    OR proof.routed IS DISTINCT FROM NEW.expired_routed_items
    OR proof.digest IS DISTINCT FROM NEW.batch_digest
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned notice batch witness differs'; END IF;
 RETURN NULL;
END;
$notice$;
REVOKE ALL ON FUNCTION hookstride_data.verify_versioned_notice_batch() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER verify_versioned_notice_batch AFTER INSERT
 ON public.billing_versionedcreditholdexpirynotice DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.verify_versioned_notice_batch();

CREATE FUNCTION hookstride_data.guard_versioned_notice_outbox()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $notice$
BEGIN
 IF TG_OP='INSERT' THEN
   IF NEW.versioned_notice_creation_xid IS DISTINCT FROM pg_current_xact_id()
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned notice creation differs'; END IF;
   RETURN NEW;
 ELSIF TG_OP='DELETE' THEN
   IF (OLD.sent_at IS NULL AND OLD.abandoned_at IS NULL)
      OR greatest(OLD.sent_at,OLD.abandoned_at)>clock_timestamp()-interval '90 days'
      OR EXISTS(SELECT FROM hookstride_data.versioned_hold_expiry_notice r
         WHERE r.target_id=OLD.target_id AND r.workspace_id=OLD.workspace_id
           AND r.batch_digest=OLD.batch_digest AND r.disposition='outbox')
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned notice outbox retained'; END IF;
   RETURN OLD;
 END IF;
 IF (to_jsonb(NEW)-ARRAY['recipient_digest','attempts','next_attempt_at','claim_token','sent_at','abandoned_at'])
      IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['recipient_digest','attempts','next_attempt_at','claim_token','sent_at','abandoned_at'])
    OR (OLD.recipient_digest<>'' AND NEW.recipient_digest<>OLD.recipient_digest)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned notice outbox immutable'; END IF;
 RETURN NEW;
END;
$notice$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_notice_outbox() FROM PUBLIC;
CREATE TRIGGER guard_versioned_notice_outbox BEFORE INSERT OR UPDATE OR DELETE
 ON public.billing_versionedcreditholdexpirynotice FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_versioned_notice_outbox();

CREATE FUNCTION hookstride_data.verify_versioned_notice_receipt_transfer()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $notice$
BEGIN
 IF NEW.notified_at IS NULL THEN RETURN NULL; END IF;
 IF NEW.disposition='outbox' THEN
   IF NOT EXISTS(SELECT FROM public.billing_versionedcreditholdexpirynotice n
      WHERE n.target_id=NEW.target_id AND n.workspace_id=NEW.workspace_id
      AND n.bucket=NEW.bucket AND n.batch_digest=NEW.batch_digest
      AND n.versioned_notice_creation_xid=pg_current_xact_id())
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned notice fresh source outbox absent'; END IF;
 ELSIF EXISTS(SELECT FROM public.webhooks_account a
             WHERE a.id=NEW.workspace_id AND a.is_active) THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='active workspace notice cannot be abandoned';
 END IF;
 RETURN NULL;
END;
$notice$;
REVOKE ALL ON FUNCTION hookstride_data.verify_versioned_notice_receipt_transfer() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER verify_versioned_notice_receipt_transfer AFTER UPDATE
 ON hookstride_data.versioned_hold_expiry_notice DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.verify_versioned_notice_receipt_transfer();

-- Source/target metadata must not be readable or mutable via effective owner
-- membership, a default grant, or a broad predefined role. Existing expiry
-- scrub does not rely on current notification worker health.
CREATE FUNCTION hookstride_data.versioned_hold_notice_private()
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $notice$
DECLARE owner_oid oid; rel oid;
BEGIN
 SELECT nspowner INTO owner_oid FROM pg_namespace WHERE nspname='hookstride_data';
 FOREACH rel IN ARRAY ARRAY[
   'hookstride_data.versioned_hold_expiry_notice'::regclass::oid,
   'public.billing_versionedcreditholdexpirynotice'::regclass::oid,
   'public.billing_versionedholdnoticehealth'::regclass::oid
 ] LOOP
   IF NOT EXISTS(SELECT FROM pg_class c WHERE c.oid=rel AND c.relowner=owner_oid AND c.relkind='r')
      OR EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
                WHERE c.oid=rel AND a.grantee<>owner_oid)
      OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
                WHERE c.attrelid=rel AND a.grantee<>owner_oid)
      OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
          AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
          AND (
            pg_has_role(r.oid,owner_oid,'MEMBER')
            OR pg_has_role(r.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
            OR pg_has_role(r.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
            OR has_table_privilege(r.oid,rel,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
            OR has_any_column_privilege(r.oid,rel,'SELECT,INSERT,UPDATE,REFERENCES')))
   THEN RETURN false; END IF;
 END LOOP;
 RETURN true;
END;
$notice$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_hold_notice_private() FROM PUBLIC;

-- New holds require a recent exact same-DB notification worker receipt.
-- Already accepted holds continue release/expiry regardless of notification
-- readiness; this trigger cannot delay payload scrub or funded delivery.
CREATE FUNCTION hookstride_data.require_versioned_hold_notice_readiness()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $notice$
BEGIN
 IF NOT hookstride_data.versioned_hold_notice_private() THEN
   RAISE EXCEPTION USING ERRCODE='HS430',MESSAGE='versioned notice authority unavailable'; END IF;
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
DECLARE owner_oid oid; object_id oid;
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
 IF NOT hookstride_data.versioned_hold_notice_private() THEN
   RAISE insufficient_privilege USING MESSAGE='versioned notice effective ACL unavailable'; END IF;
 FOREACH object_id IN ARRAY ARRAY[
   'hookstride_data.guard_versioned_hold_expiry_notice()'::regprocedure::oid,
   'hookstride_data.record_versioned_hold_expiry_notice()'::regprocedure::oid,
   'hookstride_data.require_versioned_hold_notice_readiness()'::regprocedure::oid,
   'hookstride_data.verify_versioned_notice_batch()'::regprocedure::oid,
   'hookstride_data.guard_versioned_notice_outbox()'::regprocedure::oid,
   'hookstride_data.verify_versioned_notice_receipt_transfer()'::regprocedure::oid,
   'hookstride_data.versioned_hold_notice_private()'::regprocedure::oid
 ] LOOP
   IF (SELECT proowner FROM pg_proc WHERE oid=object_id)<>owner_oid
      OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
        WHERE p.oid=object_id AND a.grantee<>owner_oid)
   THEN RAISE insufficient_privilege USING MESSAGE='versioned notice function ACL unavailable'; END IF;
 IF EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
    AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
    AND (has_function_privilege(r.oid,object_id,'EXECUTE') OR pg_has_role(r.oid,owner_oid,'MEMBER')))
 THEN RAISE insufficient_privilege USING MESSAGE='versioned notice function role unavailable'; END IF;
 END LOOP;
END;
$acl$;
