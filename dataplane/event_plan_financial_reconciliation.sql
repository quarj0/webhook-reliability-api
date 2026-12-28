-- Review-only financial usage projection. Install before the first versioned
-- receipt; never claim historical part coverage from an invented backfill.
DO $install$
BEGIN
 IF EXISTS(SELECT FROM hookstride_data.event_plan_meter_parts)
    OR EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots WHERE sealed_at IS NOT NULL) THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='financial projection requires pristine meter history';
 END IF;
END;
$install$;
ALTER TABLE hookstride_data.event_plan_meter_parts ADD COLUMN reconciliation_xid xid8;
CREATE FUNCTION hookstride_data.stamp_event_plan_part_for_reconciliation()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $usage$
BEGIN
 IF TG_OP='INSERT' THEN NEW.reconciliation_xid:=pg_current_xact_id();
 ELSIF NEW.reconciliation_xid IS DISTINCT FROM OLD.reconciliation_xid THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='financial debit lineage immutable';
 END IF;
 RETURN NEW;
END;
$usage$;
REVOKE ALL ON FUNCTION hookstride_data.stamp_event_plan_part_for_reconciliation() FROM PUBLIC;
CREATE TRIGGER stamp_event_plan_part_for_reconciliation BEFORE INSERT OR UPDATE
 ON hookstride_data.event_plan_meter_parts FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.stamp_event_plan_part_for_reconciliation();

CREATE TABLE hookstride_data.event_plan_lot_project_usage(
 lot_id uuid NOT NULL,
 workspace_id uuid NOT NULL,
 project_id uuid NOT NULL,
 units bigint NOT NULL CHECK(units>0),
 last_receipt uuid NOT NULL,
 last_part_before bigint NOT NULL CHECK(last_part_before>=0),
 last_part_after bigint NOT NULL CHECK(last_part_after>last_part_before),
 PRIMARY KEY(lot_id,project_id),
 FOREIGN KEY(lot_id,project_id) REFERENCES hookstride_data.event_plan_meter_projects(lot_id,project_id),
 FOREIGN KEY(lot_id,workspace_id) REFERENCES hookstride_data.event_plan_meter_lots(lot_id,workspace_id),
 FOREIGN KEY(workspace_id,project_id,last_receipt,lot_id)
    REFERENCES hookstride_data.event_plan_meter_parts(workspace_id,project_id,receipt_id,lot_id)
);
REVOKE ALL ON TABLE hookstride_data.event_plan_lot_project_usage FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_event_plan_lot_project_usage()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $usage$
DECLARE part hookstride_data.event_plan_meter_parts%ROWTYPE;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='financial usage immutable'; END IF;
 SELECT * INTO part FROM hookstride_data.event_plan_meter_parts p
 WHERE p.workspace_id=NEW.workspace_id AND p.project_id=NEW.project_id
   AND p.lot_id=NEW.lot_id AND p.receipt_id=NEW.last_receipt
   AND p.consumed_before=NEW.last_part_before AND p.consumed_after=NEW.last_part_after
   AND p.reconciliation_xid=pg_current_xact_id();
 IF NOT FOUND OR (TG_OP='INSERT' AND NEW.units<>part.units)
    OR (TG_OP='UPDATE' AND (
       (OLD.lot_id,OLD.workspace_id,OLD.project_id) IS DISTINCT FROM
       (NEW.lot_id,NEW.workspace_id,NEW.project_id)
       OR NEW.units<>OLD.units+part.units OR NEW.last_part_before<OLD.last_part_after
    ))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='financial usage lacks adjacent debit'; END IF;
 RETURN NEW;
END;
$usage$;
REVOKE ALL ON FUNCTION hookstride_data.guard_event_plan_lot_project_usage() FROM PUBLIC;
CREATE TRIGGER event_plan_lot_project_usage_guard BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.event_plan_lot_project_usage FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_event_plan_lot_project_usage();

CREATE FUNCTION hookstride_data.apply_event_plan_lot_project_usage()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $usage$
BEGIN
 INSERT INTO hookstride_data.event_plan_lot_project_usage AS u
   (lot_id,workspace_id,project_id,units,last_receipt,last_part_before,last_part_after)
 VALUES(NEW.lot_id,NEW.workspace_id,NEW.project_id,NEW.units,
        NEW.receipt_id,NEW.consumed_before,NEW.consumed_after)
 ON CONFLICT(lot_id,project_id) DO UPDATE SET units=u.units+excluded.units,
   last_receipt=excluded.last_receipt,last_part_before=excluded.last_part_before,last_part_after=excluded.last_part_after;
 RETURN NEW;
END;
$usage$;
REVOKE ALL ON FUNCTION hookstride_data.apply_event_plan_lot_project_usage() FROM PUBLIC;
CREATE TRIGGER event_plan_lot_project_usage_apply AFTER INSERT
 ON hookstride_data.event_plan_meter_parts FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.apply_event_plan_lot_project_usage();

CREATE FUNCTION hookstride_data.event_plan_financial_snapshot(requested_lot uuid)
RETURNS TABLE(project_usage jsonb,consumed bigint) LANGUAGE plpgsql SET search_path=pg_catalog AS $usage$
DECLARE roster bigint; charged_projects bigint; charged_units bigint;
BEGIN
 -- The current roster is bounded by the effective plan, but historical
 -- membership is append-only across migrations and archived projects.
 -- Read immutable per-project aggregate counters once at terminal seal,
 -- not the historical acceptance parts in the debit hot path.
 SELECT count(*) INTO roster FROM hookstride_data.event_plan_meter_projects WHERE lot_id=requested_lot;
 IF roster<1 THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='financial scope unavailable';
 END IF;
 SELECT count(*),coalesce(sum(u.units),0)::bigint INTO charged_projects,charged_units
 FROM hookstride_data.event_plan_lot_project_usage u
 JOIN hookstride_data.event_plan_meter_projects p ON p.lot_id=u.lot_id
   AND p.project_id=u.project_id AND p.workspace_id=u.workspace_id
 WHERE u.lot_id=requested_lot;
 IF charged_projects>50 THEN
   RETURN QUERY SELECT jsonb_build_object(
     'format','immutable-target-project-usage-v1','lot_id',requested_lot,
     'history_projects',roster,'charged_projects',charged_projects,'units',charged_units),charged_units;
 ELSE
   RETURN QUERY SELECT coalesce(jsonb_object_agg(u.project_id::text,u.units),'{}'::jsonb),
                       charged_units
   FROM hookstride_data.event_plan_lot_project_usage u
   JOIN hookstride_data.event_plan_meter_projects p ON p.lot_id=u.lot_id
     AND p.project_id=u.project_id AND p.workspace_id=u.workspace_id
   WHERE u.lot_id=requested_lot;
 END IF;
END;
$usage$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_financial_snapshot(uuid) FROM PUBLIC;

CREATE TABLE hookstride_data.event_plan_financial_seal_witness(
 lot_id uuid PRIMARY KEY REFERENCES hookstride_data.event_plan_meter_lots(lot_id),
 workspace_id uuid NOT NULL,
 target_id uuid NOT NULL,
 sealed_at timestamptz NOT NULL,
 consumed bigint NOT NULL,
 transaction_id xid8 NOT NULL DEFAULT pg_current_xact_id(),
 FOREIGN KEY(lot_id,workspace_id) REFERENCES hookstride_data.event_plan_meter_lots(lot_id,workspace_id)
);
REVOKE ALL ON TABLE hookstride_data.event_plan_financial_seal_witness FROM PUBLIC;
CREATE FUNCTION hookstride_data.stamp_event_plan_financial_seal()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $usage$
BEGIN
 IF NEW.kind<>'free' AND OLD.sealed_at IS NULL AND NEW.sealed_at IS NOT NULL THEN
   IF NEW.sealed_at>clock_timestamp() THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='financial seal clock invalid'; END IF;
   INSERT INTO hookstride_data.event_plan_financial_seal_witness(lot_id,workspace_id,target_id,sealed_at,consumed)
   VALUES(NEW.lot_id,NEW.workspace_id,NEW.target_id,NEW.sealed_at,NEW.consumed);
 END IF;
 RETURN NEW;
END;
$usage$;
REVOKE ALL ON FUNCTION hookstride_data.stamp_event_plan_financial_seal() FROM PUBLIC;
CREATE TRIGGER stamp_event_plan_financial_seal AFTER UPDATE OF sealed_at
 ON hookstride_data.event_plan_meter_lots FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.stamp_event_plan_financial_seal();

CREATE FUNCTION hookstride_data.guard_event_plan_financial_seal()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $usage$
BEGIN
 IF TG_OP<>'INSERT' OR NEW.transaction_id IS DISTINCT FROM pg_current_xact_id()
    OR NOT EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots l WHERE l.lot_id=NEW.lot_id
       AND (l.workspace_id,l.target_id,l.sealed_at,l.consumed)=
           (NEW.workspace_id,NEW.target_id,NEW.sealed_at,NEW.consumed))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='financial seal witness immutable'; END IF;
 RETURN NEW;
END;
$usage$;
REVOKE ALL ON FUNCTION hookstride_data.guard_event_plan_financial_seal() FROM PUBLIC;
CREATE TRIGGER financial_seal_immutable BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.event_plan_financial_seal_witness FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_event_plan_financial_seal();

CREATE FUNCTION hookstride_data.require_event_plan_financial_receipt()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $usage$
BEGIN
 IF NOT EXISTS(SELECT FROM public.billing_eventplanlotreconciliation r WHERE r.lot_id=NEW.lot_id
      AND (r.workspace_id,r.target_id,r.sealed_at,r.consumed)=
          (NEW.workspace_id,NEW.target_id,NEW.sealed_at,NEW.consumed))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='sealed event plan requires same-transaction source settlement'; END IF;
 RETURN NULL;
END;
$usage$;
REVOKE ALL ON FUNCTION hookstride_data.require_event_plan_financial_receipt() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER financial_seal_needs_source AFTER INSERT
 ON hookstride_data.event_plan_financial_seal_witness
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.require_event_plan_financial_receipt();

-- No active unused Flex pack or unexpired Team period can be silently sealed.
-- The source trigger verifies exact immutable paid evidence on the new record.
CREATE FUNCTION hookstride_data.reconcile_event_plan_lot(
 requested_workspace uuid,requested_target uuid,requested_lot uuid
) RETURNS text LANGUAGE plpgsql SET search_path=pg_catalog AS $usage$
DECLARE lot hookstride_data.event_plan_meter_lots%ROWTYPE;
 source_purchase public.billing_eventplanpurchase%ROWTYPE;
 source_legacy public.billing_eventplanlegacyreservation%ROWTYPE;
 snapshot record; reason text; now_at timestamptz; prior public.billing_eventplanlotreconciliation%ROWTYPE;
 evidence jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||requested_workspace::text,0));
 IF requested_target IS DISTINCT FROM (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='financial target unavailable'; END IF;
 PERFORM 1 FROM public.webhooks_account WHERE id=requested_workspace FOR UPDATE NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='financial workspace unavailable'; END IF;
 SELECT * INTO lot FROM hookstride_data.event_plan_meter_lots l WHERE l.lot_id=requested_lot
   AND l.workspace_id=requested_workspace AND l.target_id=requested_target FOR UPDATE NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='financial lot unavailable'; END IF;
 SELECT * INTO prior FROM public.billing_eventplanlotreconciliation r WHERE r.lot_id=requested_lot;
 IF FOUND THEN
   IF (prior.workspace_id,prior.target_id,prior.allocated,prior.consumed,prior.sealed_at) IS DISTINCT FROM
      (lot.workspace_id,lot.target_id,lot.allocated,lot.consumed,lot.sealed_at)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='financial receipt differs'; END IF;
   RETURN prior.reason;
 END IF;
 IF lot.purchase_id IS NOT NULL THEN
   SELECT * INTO source_purchase FROM public.billing_eventplanpurchase p
   WHERE p.id=lot.purchase_id AND p.workspace_id=lot.workspace_id FOR UPDATE NOWAIT;
   IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='financial purchase unavailable'; END IF;
   IF source_purchase.revoked_at<=clock_timestamp() AND source_purchase.seal_requested_at<=source_purchase.revoked_at THEN
      reason:='revoked';
   ELSIF lot.kind='team' AND lot.period_ends_at<=clock_timestamp() THEN reason:='expired';
   ELSIF lot.kind='flex' AND lot.consumed=lot.allocated THEN reason:='consumed';
   ELSE RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='active purchased period or credits retained'; END IF;
 ELSE
   SELECT * INTO source_legacy FROM public.billing_eventplanlegacyreservation r
   WHERE r.id=lot.source_reservation_id AND r.workspace_id=lot.workspace_id FOR UPDATE NOWAIT;
   IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='financial reservation unavailable'; END IF;
   IF source_legacy.revoked_at<=clock_timestamp() THEN reason:='revoked';
   ELSIF lot.consumed=lot.allocated THEN reason:='consumed';
   ELSE RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='active legacy residual credits retained'; END IF;
 END IF;
 SELECT * INTO snapshot FROM hookstride_data.event_plan_financial_snapshot(lot.lot_id);
 IF snapshot.consumed<>lot.consumed THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='financial per-project counter differs';
 END IF;
 now_at:=clock_timestamp();
 IF lot.sealed_at IS NOT NULL THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='historical seal lacks source receipt';
 END IF;
 UPDATE hookstride_data.event_plan_meter_lots SET sealed_at=now_at WHERE lot_id=lot.lot_id
 RETURNING * INTO lot;
 evidence:=jsonb_build_object('lot',lot.lot_id,'workspace',lot.workspace_id,'target',lot.target_id,
   'purchase',lot.purchase_id,'reservation',lot.source_reservation_id,'policy',lot.policy,
   'reason',reason,'allocated',lot.allocated,'consumed',lot.consumed,'usage',snapshot.project_usage,
   'sealed_at',lot.sealed_at,'terms',lot.terms_sha256,'activation',lot.activation_digest);
 INSERT INTO public.billing_eventplanlotreconciliation(
   lot_id,workspace_id,target_id,purchase_id,legacy_reservation_id,policy,reason,
   allocated,consumed,project_usage,sealed_at,reconciled_at,evidence_sha256
 ) VALUES(lot.lot_id,lot.workspace_id,lot.target_id,lot.purchase_id,lot.source_reservation_id,lot.policy,reason,
    lot.allocated,lot.consumed,snapshot.project_usage,lot.sealed_at,clock_timestamp(),
    encode(sha256(convert_to(evidence::text,'UTF8')),'hex'));
 RETURN reason;
END;
$usage$;
REVOKE ALL ON FUNCTION hookstride_data.reconcile_event_plan_lot(uuid,uuid,uuid) FROM PUBLIC;

DO $acl$
DECLARE owner_id oid; role_row record; object_id oid;
BEGIN
 SELECT oid INTO owner_id FROM pg_roles WHERE rolname=current_user;
 IF current_user<>session_user OR (SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')<>owner_id
   OR EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
       WHERE d.defaclrole=owner_id AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
         AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_id)
 THEN RAISE insufficient_privilege USING MESSAGE='financial owner defaults unavailable'; END IF;
 FOREACH object_id IN ARRAY ARRAY[
   'hookstride_data.event_plan_lot_project_usage'::regclass::oid,
   'hookstride_data.event_plan_financial_seal_witness'::regclass::oid
 ] LOOP
  IF (SELECT relowner FROM pg_class WHERE oid=object_id)<>owner_id
    OR EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
       WHERE c.oid=object_id AND a.grantee<>owner_id)
    OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
       WHERE c.attrelid=object_id AND a.grantee<>owner_id)
  THEN RAISE insufficient_privilege USING MESSAGE='financial table ownership unavailable'; END IF;
  FOR role_row IN SELECT oid FROM pg_roles WHERE oid<>owner_id AND NOT rolsuper
        AND rolname NOT IN('pg_read_all_data','pg_write_all_data') LOOP
    IF has_table_privilege(role_row.oid,object_id,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
      OR has_any_column_privilege(role_row.oid,object_id,'SELECT,INSERT,UPDATE,REFERENCES')
      OR pg_has_role(role_row.oid,owner_id,'MEMBER')
      OR pg_has_role(role_row.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
      OR pg_has_role(role_row.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
    THEN RAISE insufficient_privilege USING MESSAGE='financial table role access unavailable'; END IF;
  END LOOP;
 END LOOP;
 FOREACH object_id IN ARRAY ARRAY[
   'hookstride_data.stamp_event_plan_part_for_reconciliation()'::regprocedure::oid,
   'hookstride_data.guard_event_plan_lot_project_usage()'::regprocedure::oid,
   'hookstride_data.apply_event_plan_lot_project_usage()'::regprocedure::oid,
   'hookstride_data.event_plan_financial_snapshot(uuid)'::regprocedure::oid,
   'hookstride_data.stamp_event_plan_financial_seal()'::regprocedure::oid,
   'hookstride_data.guard_event_plan_financial_seal()'::regprocedure::oid,
   'hookstride_data.require_event_plan_financial_receipt()'::regprocedure::oid,
   'hookstride_data.reconcile_event_plan_lot(uuid,uuid,uuid)'::regprocedure::oid
 ] LOOP
  IF (SELECT proowner FROM pg_proc WHERE oid=object_id)<>owner_id
    OR (SELECT prosecdef FROM pg_proc WHERE oid=object_id)
    OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
       WHERE p.oid=object_id AND a.grantee<>owner_id)
  THEN RAISE insufficient_privilege USING MESSAGE='financial function ownership unavailable'; END IF;
 END LOOP;
END;
$acl$;
