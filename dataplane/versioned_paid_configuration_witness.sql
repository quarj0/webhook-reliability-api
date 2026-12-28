-- Same-transaction source activation/configuration ownership witness.
-- No service role impersonation, grants, or live paid activation.
ALTER TABLE public.billing_eventplanpurchase ADD COLUMN versioned_activation_xid xid8;
ALTER TABLE public.billing_customworkspaceperiod ADD COLUMN versioned_activation_xid xid8;
CREATE FUNCTION hookstride_data.stamp_versioned_paid_activation_xid()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $stamp$
DECLARE first_activation boolean:=false; new_started timestamptz; old_started timestamptz;
BEGIN
 IF TG_TABLE_NAME='billing_eventplanpurchase' THEN
   new_started:=NEW.activated_at;
   IF TG_OP='UPDATE' THEN old_started:=OLD.activated_at; END IF;
 ELSE
   new_started:=NEW.starts_at;
   IF TG_OP='UPDATE' THEN old_started:=OLD.starts_at; END IF;
 END IF;
 IF TG_OP='INSERT' THEN
   IF NEW.versioned_activation_xid IS NOT NULL OR new_started IS NOT NULL
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid configuration requires pending source'; END IF;
   RETURN NEW;
 END IF;
 first_activation:=old_started IS NULL AND new_started IS NOT NULL;
 IF NEW.versioned_activation_xid IS DISTINCT FROM OLD.versioned_activation_xid
    OR (first_activation AND OLD.versioned_activation_xid IS NOT NULL)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid activation transaction stamp immutable'; END IF;
 IF first_activation THEN NEW.versioned_activation_xid:=pg_current_xact_id(); END IF;
 RETURN NEW;
END;
$stamp$;
REVOKE ALL ON FUNCTION hookstride_data.stamp_versioned_paid_activation_xid() FROM PUBLIC;
-- Run after the original reviewed source immutability guards; their incoming
-- NEW row has not yet been assigned the protected internal transaction stamp.
CREATE TRIGGER zz_stamp_versioned_paid_activation_xid BEFORE INSERT OR UPDATE
 ON public.billing_eventplanpurchase FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.stamp_versioned_paid_activation_xid();
CREATE TRIGGER zz_stamp_versioned_paid_activation_xid BEFORE INSERT OR UPDATE
 ON public.billing_customworkspaceperiod FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.stamp_versioned_paid_activation_xid();

CREATE TABLE hookstride_data.versioned_paid_configuration_witness(
 workspace_id uuid PRIMARY KEY,
 family text NOT NULL CHECK(family IN('event_plan','custom')),
 source_id uuid NOT NULL,
 target_id uuid NOT NULL,
 runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest~'^[a-f0-9]{64}$'),
 activation_digest text NOT NULL CHECK(activation_digest~'^[a-f0-9]{64}$'),
 activation_xid xid8 NOT NULL
);
CREATE TABLE hookstride_data.versioned_paid_configuration_receipts(
 family text NOT NULL CHECK(family IN('event_plan','custom')),
 source_id uuid NOT NULL,
 workspace_id uuid NOT NULL,
 target_id uuid NOT NULL,
 runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest~'^[a-f0-9]{64}$'),
 activation_digest text NOT NULL CHECK(activation_digest~'^[a-f0-9]{64}$'),
 activation_xid xid8 NOT NULL,
 completed_at timestamptz NOT NULL CHECK(isfinite(completed_at)),
 PRIMARY KEY(family,source_id)
);
REVOKE ALL ON TABLE hookstride_data.versioned_paid_configuration_witness,
 hookstride_data.versioned_paid_configuration_receipts FROM PUBLIC;

CREATE FUNCTION hookstride_data.current_paid_configuration_scope(requested_workspace uuid,requested_target uuid,requested_manifest text)
RETURNS TABLE(family text,source_id uuid,activation_digest text,activation_xid xid8)
LANGUAGE plpgsql SET search_path=pg_catalog AS $scope$
BEGIN
 IF current_user::regrole::oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
   OR requested_target IS DISTINCT FROM(
      SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
   OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||requested_workspace::text,0))
 THEN RETURN; END IF;
 RETURN QUERY SELECT 'event_plan'::text,p.id,p.activation_digest::text,p.versioned_activation_xid
   FROM public.billing_eventplanpurchase p JOIN hookstride_data.event_plan_meter_lots l
      ON l.purchase_id=p.id AND l.workspace_id=p.workspace_id AND l.policy='payload-64kib-v1'
   WHERE p.workspace_id=requested_workspace AND p.versioned_activation_xid=pg_current_xact_id()
      AND p.activated_at IS NOT NULL AND p.revoked_at IS NULL AND p.activation_review_at IS NULL
      AND p.seal_requested_at IS NULL
      AND l.target_id=requested_target AND l.runtime_manifest_digest=requested_manifest
      AND l.activation_digest=p.activation_digest AND l.published_at=p.activated_at
      AND l.sealed_at IS NULL AND l.authority_until>clock_timestamp()
      AND hookstride_data.event_plan_meter_source_matches(l)
   FOR SHARE OF p,l NOWAIT;
 IF to_regclass('hookstride_data.custom_period_grants') IS NOT NULL THEN
   RETURN QUERY SELECT 'custom'::text,p.id,p.activation_digest::text,p.versioned_activation_xid
   FROM public.billing_customworkspaceperiod p JOIN hookstride_data.custom_period_grants g
      ON g.period_id=p.id AND g.workspace_id=p.workspace_id
   WHERE p.workspace_id=requested_workspace AND p.versioned_activation_xid=pg_current_xact_id()
      AND p.starts_at IS NOT NULL AND p.revoked_at IS NULL AND p.activation_review_at IS NULL
      AND g.target_id=requested_target AND g.runtime_manifest_digest=requested_manifest
      AND g.activation_digest=p.activation_digest AND g.published_at=p.starts_at
      AND g.sealed_at IS NULL AND g.authority_until>clock_timestamp()
      AND hookstride_data.custom_scope_paid_source(
        g.period_id,g.workspace_id,g.target_id,g.runtime_manifest_digest)
   FOR SHARE OF p,g NOWAIT;
 END IF;
END;
$scope$;
REVOKE ALL ON FUNCTION hookstride_data.current_paid_configuration_scope(uuid,uuid,text) FROM PUBLIC;
CREATE FUNCTION hookstride_data.guard_paid_configuration_witness()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
DECLARE expected record;
BEGIN
 IF TG_OP='UPDATE' THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid configuration witness immutable';
 END IF;
 IF TG_OP='DELETE' THEN
   IF OLD.activation_xid<>pg_current_xact_id() OR NOT EXISTS(
       SELECT FROM hookstride_data.versioned_paid_configuration_receipts c
       WHERE (c.family,c.source_id,c.workspace_id,c.target_id,c.runtime_manifest_digest,
              c.activation_digest,c.activation_xid) IS NOT DISTINCT FROM
             (OLD.family,OLD.source_id,OLD.workspace_id,OLD.target_id,OLD.runtime_manifest_digest,
              OLD.activation_digest,OLD.activation_xid))
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid configuration completion unavailable'; END IF;
   RETURN OLD;
 END IF;
 SELECT * INTO STRICT expected FROM hookstride_data.current_paid_configuration_scope(
    NEW.workspace_id,NEW.target_id,NEW.runtime_manifest_digest);
 IF (NEW.family,NEW.source_id,NEW.activation_digest,NEW.activation_xid) IS DISTINCT FROM
    (expected.family,expected.source_id,expected.activation_digest,expected.activation_xid)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid configuration source differs'; END IF;
 RETURN NEW;
EXCEPTION WHEN no_data_found OR too_many_rows THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid configuration current activation unavailable';
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.guard_paid_configuration_witness() FROM PUBLIC;
CREATE TRIGGER guard_paid_configuration_witness BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.versioned_paid_configuration_witness FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_paid_configuration_witness();
CREATE FUNCTION hookstride_data.require_consumed_paid_configuration_witness()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
BEGIN
 IF EXISTS(SELECT FROM hookstride_data.versioned_paid_configuration_witness
       WHERE workspace_id=NEW.workspace_id)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid configuration witness not completed'; END IF;
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.require_consumed_paid_configuration_witness() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER require_consumed_paid_configuration_witness
 AFTER INSERT ON hookstride_data.versioned_paid_configuration_witness DEFERRABLE INITIALLY DEFERRED
 FOR EACH ROW EXECUTE FUNCTION hookstride_data.require_consumed_paid_configuration_witness();
CREATE FUNCTION hookstride_data.guard_paid_configuration_receipt()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
BEGIN
 IF TG_OP<>'INSERT' THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid configuration receipt immutable';
 END IF;
 IF NEW.activation_xid<>pg_current_xact_id()
    OR NEW.completed_at>clock_timestamp() OR NEW.completed_at<clock_timestamp()-interval '5 seconds'
    OR NOT EXISTS(SELECT FROM hookstride_data.versioned_paid_configuration_witness w
       WHERE (w.family,w.source_id,w.workspace_id,w.target_id,w.runtime_manifest_digest,
              w.activation_digest,w.activation_xid) IS NOT DISTINCT FROM
             (NEW.family,NEW.source_id,NEW.workspace_id,NEW.target_id,NEW.runtime_manifest_digest,
              NEW.activation_digest,NEW.activation_xid))
    OR hookstride_data.versioned_paid_activation_configuration_ready(
         NEW.workspace_id,NEW.target_id,NEW.runtime_manifest_digest) IS NOT TRUE
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid configuration receipt unavailable'; END IF;
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.guard_paid_configuration_receipt() FROM PUBLIC;
CREATE TRIGGER guard_paid_configuration_receipt BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.versioned_paid_configuration_receipts FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_paid_configuration_receipt();

CREATE FUNCTION hookstride_data.begin_paid_configuration(
 requested_workspace uuid,requested_target uuid,requested_manifest text)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $begin$
DECLARE expected record;
BEGIN
 IF NOT hookstride_data.versioned_paid_configuration_private()
 THEN RAISE insufficient_privilege USING MESSAGE='paid configuration witness ACL unavailable'; END IF;
 SELECT * INTO STRICT expected FROM hookstride_data.current_paid_configuration_scope(
    requested_workspace,requested_target,requested_manifest);
 INSERT INTO hookstride_data.versioned_paid_configuration_witness
 VALUES(requested_workspace,expected.family,expected.source_id,requested_target,requested_manifest,
        expected.activation_digest,expected.activation_xid);
EXCEPTION WHEN no_data_found OR too_many_rows THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid configuration current activation unavailable';
END;
$begin$;
REVOKE ALL ON FUNCTION hookstride_data.begin_paid_configuration(uuid,uuid,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.finish_paid_configuration(
 requested_workspace uuid,requested_target uuid,requested_manifest text)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $finish$
DECLARE w hookstride_data.versioned_paid_configuration_witness%ROWTYPE;
BEGIN
 IF NOT hookstride_data.versioned_paid_configuration_private()
 THEN RAISE insufficient_privilege USING MESSAGE='paid configuration witness ACL unavailable'; END IF;
 SELECT * INTO STRICT w FROM hookstride_data.versioned_paid_configuration_witness
 WHERE workspace_id=requested_workspace AND target_id=requested_target
   AND runtime_manifest_digest=requested_manifest AND activation_xid=pg_current_xact_id()
 FOR UPDATE;
 INSERT INTO hookstride_data.versioned_paid_configuration_receipts VALUES(
   w.family,w.source_id,w.workspace_id,w.target_id,w.runtime_manifest_digest,w.activation_digest,
   w.activation_xid,clock_timestamp());
 DELETE FROM hookstride_data.versioned_paid_configuration_witness WHERE workspace_id=w.workspace_id;
EXCEPTION WHEN no_data_found OR too_many_rows THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid configuration current witness unavailable';
END;
$finish$;
REVOKE ALL ON FUNCTION hookstride_data.finish_paid_configuration(uuid,uuid,text) FROM PUBLIC;
CREATE OR REPLACE FUNCTION hookstride_data.require_paid_event_plan_configuration()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $guard$
DECLARE target uuid; manifest text;
BEGIN
 IF NEW.activated_at IS NULL OR (TG_OP='UPDATE' AND OLD.activated_at IS NOT NULL)
 THEN RETURN NEW; END IF;
 SELECT l.target_id,l.runtime_manifest_digest INTO STRICT target,manifest
 FROM hookstride_data.event_plan_meter_lots l WHERE l.purchase_id=NEW.id
   AND l.workspace_id=NEW.workspace_id AND l.policy='payload-64kib-v1'
   AND l.published_at=NEW.activated_at AND l.activation_digest=NEW.activation_digest
   AND l.sealed_at IS NULL AND l.authority_until>clock_timestamp()
   AND hookstride_data.event_plan_meter_source_matches(l);
 IF NEW.versioned_activation_xid IS NULL OR NOT EXISTS(
    SELECT FROM hookstride_data.versioned_paid_configuration_receipts c
    WHERE c.family='event_plan' AND c.source_id=NEW.id AND c.workspace_id=NEW.workspace_id
      AND c.target_id=target AND c.runtime_manifest_digest=manifest
      AND c.activation_digest=NEW.activation_digest AND c.activation_xid=NEW.versioned_activation_xid
      AND c.activation_xid=pg_current_xact_id())
    OR hookstride_data.versioned_paid_activation_configuration_ready(NEW.workspace_id,target,manifest) IS NOT TRUE
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid activation delivery configuration unavailable'; END IF;
 RETURN NEW;
EXCEPTION WHEN no_data_found OR too_many_rows THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid activation target configuration unavailable';
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.require_paid_event_plan_configuration() FROM PUBLIC;
CREATE OR REPLACE FUNCTION hookstride_data.require_paid_custom_configuration()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $guard$
DECLARE target uuid; manifest text;
BEGIN
 IF NEW.starts_at IS NULL OR (TG_OP='UPDATE' AND OLD.starts_at IS NOT NULL)
 THEN RETURN NEW; END IF;
 SELECT g.target_id,g.runtime_manifest_digest INTO STRICT target,manifest
 FROM hookstride_data.custom_period_grants g WHERE g.period_id=NEW.id AND g.workspace_id=NEW.workspace_id
   AND g.published_at=NEW.starts_at AND g.activation_digest=NEW.activation_digest
   AND g.sealed_at IS NULL AND g.authority_until>clock_timestamp()
   AND hookstride_data.custom_scope_paid_source(g.period_id,g.workspace_id,g.target_id,g.runtime_manifest_digest);
 IF NEW.versioned_activation_xid IS NULL OR NOT EXISTS(
    SELECT FROM hookstride_data.versioned_paid_configuration_receipts c
    WHERE c.family='custom' AND c.source_id=NEW.id AND c.workspace_id=NEW.workspace_id
      AND c.target_id=target AND c.runtime_manifest_digest=manifest
      AND c.activation_digest=NEW.activation_digest AND c.activation_xid=NEW.versioned_activation_xid
      AND c.activation_xid=pg_current_xact_id())
    OR hookstride_data.versioned_paid_activation_configuration_ready(NEW.workspace_id,target,manifest) IS NOT TRUE
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid Custom delivery configuration unavailable'; END IF;
 RETURN NEW;
EXCEPTION WHEN no_data_found OR too_many_rows THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid Custom target configuration unavailable';
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.require_paid_custom_configuration() FROM PUBLIC;
CREATE FUNCTION hookstride_data.versioned_paid_configuration_private()
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $acl$
DECLARE owner_oid oid; rel oid; f oid;
BEGIN
 SELECT nspowner INTO owner_oid FROM pg_namespace WHERE nspname='hookstride_data';
 FOREACH rel IN ARRAY ARRAY[
   'hookstride_data.versioned_paid_configuration_witness'::regclass::oid,
   'hookstride_data.versioned_paid_configuration_receipts'::regclass::oid
 ] LOOP
   IF NOT EXISTS(SELECT FROM pg_class c WHERE c.oid=rel AND c.relowner=owner_oid AND c.relkind='r')
      OR EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
         WHERE c.oid=rel AND a.grantee<>owner_oid)
      OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
         WHERE c.attrelid=rel AND a.grantee<>owner_oid)
      OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
        AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
        AND (pg_has_role(r.oid,owner_oid,'MEMBER')
          OR pg_has_role(r.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
          OR pg_has_role(r.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
          OR has_table_privilege(r.oid,rel,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
          OR has_any_column_privilege(r.oid,rel,'SELECT,INSERT,UPDATE,REFERENCES')))
   THEN RETURN false; END IF;
 END LOOP;
 FOREACH f IN ARRAY ARRAY[
   'hookstride_data.stamp_versioned_paid_activation_xid()'::regprocedure::oid,
   'hookstride_data.current_paid_configuration_scope(uuid,uuid,text)'::regprocedure::oid,
   'hookstride_data.guard_paid_configuration_witness()'::regprocedure::oid,
   'hookstride_data.require_consumed_paid_configuration_witness()'::regprocedure::oid,
   'hookstride_data.guard_paid_configuration_receipt()'::regprocedure::oid,
   'hookstride_data.begin_paid_configuration(uuid,uuid,text)'::regprocedure::oid,
   'hookstride_data.finish_paid_configuration(uuid,uuid,text)'::regprocedure::oid,
   'hookstride_data.require_paid_event_plan_configuration()'::regprocedure::oid,
   'hookstride_data.require_paid_custom_configuration()'::regprocedure::oid,
   'hookstride_data.versioned_paid_configuration_private()'::regprocedure::oid
 ] LOOP
  IF NOT EXISTS(SELECT FROM pg_proc WHERE oid=f AND proowner=owner_oid)
   OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
      WHERE p.oid=f AND a.grantee<>owner_oid)
   OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
      AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
      AND has_function_privilege(r.oid,f,'EXECUTE'))
  THEN RETURN false; END IF;
 END LOOP;
 RETURN true;
END;
$acl$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_paid_configuration_private() FROM PUBLIC;
DO $install$
BEGIN
 IF current_user<>session_user OR current_user::regrole::oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
   OR NOT hookstride_data.versioned_paid_configuration_private()
   OR EXISTS(SELECT FROM public.billing_eventplanpurchase WHERE activated_at IS NOT NULL)
   OR EXISTS(SELECT FROM public.billing_customworkspaceperiod WHERE starts_at IS NOT NULL)
 THEN RAISE insufficient_privilege USING MESSAGE='paid activation witness owner unavailable'; END IF;
END;
$install$;
