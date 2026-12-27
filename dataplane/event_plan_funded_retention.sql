-- Dormant exact EventPlan retention evidence. Standard plan terms are fixed
-- 7/30/90 days; no price or rate entitlement is inferred from storage.
DO $install$
BEGIN
 IF EXISTS(SELECT FROM hookstride_data.events e
   JOIN hookstride_data.event_plan_meter_receipts r ON r.project_id=e.project_id AND r.receipt_id=e.id
   WHERE r.versioned_acceptance_xid IS NOT NULL)
 OR EXISTS(SELECT FROM hookstride_data.event_plan_meter_receipts r
   WHERE r.kind='inbound' AND r.versioned_acceptance_xid IS NOT NULL)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='existing funded retention requires reviewed history'; END IF;
END;
$install$;
CREATE TABLE hookstride_data.event_plan_funded_retention(
 event_id uuid PRIMARY KEY,
 workspace_id uuid NOT NULL,
 project_id uuid NOT NULL,
 destination_id uuid NOT NULL,
 target_id uuid NOT NULL,
 meter_receipt_id uuid NOT NULL,
 queue_kind text NOT NULL CHECK(queue_kind IN('http','polling')),
 retention_days smallint NOT NULL CHECK(retention_days IN(7,30,90)),
 funded_at timestamptz NOT NULL CHECK(isfinite(funded_at)),
 acceptance_xid xid8 NOT NULL DEFAULT pg_current_xact_id(),
 FOREIGN KEY(workspace_id,project_id,meter_receipt_id)
  REFERENCES hookstride_data.event_plan_meter_receipts(workspace_id,project_id,receipt_id)
);
REVOKE ALL ON TABLE hookstride_data.event_plan_funded_retention FROM PUBLIC;

CREATE FUNCTION hookstride_data.event_plan_lock_retention_plan(owner_id uuid,target uuid)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $retention$
DECLARE candidate hookstride_data.event_plan_meter_lots%ROWTYPE;
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||owner_id::text,0));
 SELECT * INTO candidate FROM hookstride_data.event_plan_meter_lots l
 WHERE l.workspace_id=owner_id AND l.target_id=target AND l.kind='team'
   AND l.published_at=l.activated_at AND l.sealed_at IS NULL
   AND l.activated_at<=clock_timestamp() AND l.period_ends_at>clock_timestamp()
 FOR SHARE NOWAIT;
 IF FOUND AND NOT hookstride_data.event_plan_meter_source_matches(candidate) THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='current Team retention authority unavailable';
 END IF;
END;
$retention$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_lock_retention_plan(uuid,uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.event_plan_effective_retention(
 owner_id uuid,project_id uuid,receipt_id uuid,target uuid
) RETURNS smallint LANGUAGE plpgsql SET search_path=pg_catalog AS $retention$
DECLARE candidate hookstride_data.event_plan_meter_lots%ROWTYPE; used_kind text; funded_at timestamptz;
BEGIN
 SELECT r.accepted_at INTO STRICT funded_at FROM hookstride_data.event_plan_meter_receipts r
 WHERE r.workspace_id=owner_id AND r.project_id=event_plan_effective_retention.project_id
   AND r.receipt_id=event_plan_effective_retention.receipt_id AND r.target_id=target
   AND r.versioned_acceptance_xid=pg_current_xact_id() FOR SHARE NOWAIT;
 -- Team retention owns the paid period even if its allowance is exhausted
 -- and a separate eligible Flex pack funds this accepted event.
 SELECT * INTO candidate FROM hookstride_data.event_plan_meter_lots l
 WHERE l.workspace_id=owner_id AND l.target_id=target AND l.kind='team'
   AND l.published_at=l.activated_at AND l.sealed_at IS NULL
   AND l.activated_at<=funded_at AND l.period_ends_at>funded_at
 FOR SHARE NOWAIT;
 IF FOUND AND hookstride_data.event_plan_meter_source_matches(candidate) THEN RETURN 90; END IF;
 SELECT CASE WHEN bool_or(l.kind='team') THEN 'team' WHEN bool_and(l.kind='free') THEN 'free' ELSE 'flex' END INTO used_kind
 FROM hookstride_data.event_plan_meter_parts part
 JOIN hookstride_data.event_plan_meter_lots l ON l.lot_id=part.lot_id AND l.workspace_id=part.workspace_id
 WHERE part.workspace_id=owner_id AND part.project_id=event_plan_effective_retention.project_id
   AND part.receipt_id=event_plan_effective_retention.receipt_id AND l.target_id=target
 HAVING count(*)>0;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='funded retention authority unavailable'; END IF;
 RETURN CASE used_kind WHEN 'team' THEN 90 WHEN 'free' THEN 7 ELSE 30 END;
END;
$retention$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_effective_retention(uuid,uuid,uuid,uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_event_plan_retention_snapshot()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $retention$
DECLARE event_row hookstride_data.events%ROWTYPE;
 meter hookstride_data.event_plan_meter_receipts%ROWTYPE;
 origin_valid boolean:=false;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='funded retention immutable'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||NEW.workspace_id::text,0));
 SELECT * INTO event_row FROM hookstride_data.events e
 WHERE e.id=NEW.event_id AND e.project_id=NEW.project_id AND e.destination_id=NEW.destination_id
 FOR SHARE NOWAIT;
 IF NOT FOUND OR event_row.status<>'pending' THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='funded retention event unavailable';
 END IF;
 SELECT * INTO meter FROM hookstride_data.event_plan_meter_receipts r
 WHERE r.workspace_id=NEW.workspace_id AND r.project_id=NEW.project_id
   AND r.receipt_id=NEW.meter_receipt_id AND r.target_id=NEW.target_id
   AND r.versioned_acceptance_xid=pg_current_xact_id()
 FOR SHARE NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='funded meter unavailable'; END IF;
 IF meter.kind='inbound' AND event_row.versioned_hold_id IS NULL THEN
   -- This statement is reached only when the separately installed inbound
   -- witness is present and the actual current receipt created its events.
   SELECT EXISTS(SELECT FROM hookstride_data.versioned_inbound_acceptance_witness w
     WHERE w.receipt_id=NEW.meter_receipt_id AND w.source_id=event_row.source_id
       AND w.workspace_id=NEW.workspace_id AND w.project_id=NEW.project_id
       AND w.target_id=NEW.target_id AND w.transaction_id=pg_current_xact_id()
       AND event_row.idempotency_key='inbound:'||w.receipt_id::text
       AND event_row.versioned_acceptance_xid=pg_current_xact_id()
       AND event_row.versioned_hold_id IS NULL AND event_row.replayed_from IS NULL
       AND w.routed>0 AND w.fingerprint=decode(meter.fingerprint_sha256,'hex')
       AND w.raw_payload_bytes=meter.payload_bytes) INTO origin_valid;
 ELSIF meter.kind='inbound' THEN
   SELECT EXISTS(SELECT FROM hookstride_data.event_plan_holds h
     JOIN hookstride_data.event_plan_hold_items item ON item.hold_id=h.id AND item.event_id=NEW.event_id
     WHERE h.id=event_row.versioned_hold_id AND h.hold_kind='inbound' AND h.state='released'
       AND h.transition_xid=pg_current_xact_id() AND h.inbound_receipt_id=NEW.meter_receipt_id
       AND h.inbound_source_id=event_row.source_id
       AND h.workspace_id=NEW.workspace_id AND h.project_id=NEW.project_id AND h.target_id=NEW.target_id
       AND item.destination_id=NEW.destination_id AND item.queue_kind=NEW.queue_kind
       AND event_row.idempotency_key='inbound:'||h.inbound_receipt_id::text
       AND event_row.versioned_acceptance_xid=h.creation_xid
       AND h.fingerprint=decode(meter.fingerprint_sha256,'hex')
       AND h.inbound_raw_bytes=meter.payload_bytes) INTO origin_valid;
 ELSIF NEW.event_id=NEW.meter_receipt_id AND meter.kind IN('outbound','manual_replay') THEN
   SELECT (
      (event_row.versioned_hold_id IS NULL AND event_row.versioned_acceptance_xid=pg_current_xact_id()
       AND EXISTS(SELECT FROM hookstride_data.versioned_outbound_acceptance_witness w
          WHERE w.event_id=NEW.event_id AND w.workspace_id=NEW.workspace_id AND w.project_id=NEW.project_id
            AND w.destination_id=NEW.destination_id AND w.target_id=NEW.target_id
            AND w.queue_kind=NEW.queue_kind AND w.transaction_id=pg_current_xact_id()))
       OR (event_row.versioned_hold_id IS NOT NULL AND EXISTS(
          SELECT FROM hookstride_data.event_plan_holds h
          JOIN hookstride_data.event_plan_hold_items i ON i.hold_id=h.id AND i.event_id=NEW.event_id
          WHERE h.id=event_row.versioned_hold_id AND h.workspace_id=NEW.workspace_id
            AND h.project_id=NEW.project_id AND h.target_id=NEW.target_id
            AND h.state='released' AND h.transition_xid=pg_current_xact_id()
            AND i.destination_id=NEW.destination_id AND i.queue_kind=NEW.queue_kind))
   ) INTO origin_valid;
 END IF;
 IF origin_valid IS DISTINCT FROM true OR NEW.acceptance_xid IS DISTINCT FROM pg_current_xact_id()
   OR NEW.funded_at IS DISTINCT FROM meter.accepted_at
   OR NEW.retention_days IS DISTINCT FROM hookstride_data.event_plan_effective_retention(
       NEW.workspace_id,NEW.project_id,NEW.meter_receipt_id,NEW.target_id)
   OR NOT hookstride_data.versioned_acceptance_queue_matches(
       NEW.event_id,NEW.project_id,NEW.destination_id,NEW.queue_kind,NEW.acceptance_xid)

 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='current funded retention witness unavailable'; END IF;
 RETURN NEW;
END;
$retention$;
REVOKE ALL ON FUNCTION hookstride_data.guard_event_plan_retention_snapshot() FROM PUBLIC;
CREATE TRIGGER event_plan_retention_snapshot_guard BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.event_plan_funded_retention FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_event_plan_retention_snapshot();

CREATE FUNCTION hookstride_data.record_event_plan_funded_retention(requested_event uuid)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $retention$
BEGIN
 INSERT INTO hookstride_data.event_plan_funded_retention(event_id,workspace_id,project_id,
   destination_id,target_id,meter_receipt_id,queue_kind,retention_days,funded_at)
 SELECT e.id,r.workspace_id,e.project_id,e.destination_id,r.target_id,r.receipt_id,d.transport,
   hookstride_data.event_plan_effective_retention(r.workspace_id,r.project_id,r.receipt_id,r.target_id),
   r.accepted_at
 FROM hookstride_data.events e JOIN hookstride_data.event_plan_meter_receipts r
    ON r.receipt_id=e.id AND r.project_id=e.project_id
 JOIN hookstride_data.destinations d ON d.id=e.destination_id AND d.project_id=e.project_id
 WHERE e.id=requested_event AND r.versioned_acceptance_xid=pg_current_xact_id();
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='funded retention receipt unavailable'; END IF;
END;
$retention$;
REVOKE ALL ON FUNCTION hookstride_data.record_event_plan_funded_retention(uuid) FROM PUBLIC;

-- Each notification is charged once, but all of its accepted destination
-- deliveries retain the same exact purchased interval. Zero-routed receipts
-- have no destination payload to retain.
CREATE FUNCTION hookstride_data.record_event_plan_inbound_funded_retention(requested_receipt uuid)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $retention$
DECLARE witness record; recorded integer;
BEGIN
 SELECT * INTO witness FROM hookstride_data.versioned_inbound_acceptance_witness w
 WHERE w.receipt_id=requested_receipt AND w.transaction_id=pg_current_xact_id() FOR SHARE NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound retention witness unavailable'; END IF;
 INSERT INTO hookstride_data.event_plan_funded_retention(event_id,workspace_id,project_id,
   destination_id,target_id,meter_receipt_id,queue_kind,retention_days,funded_at)
 SELECT e.id,r.workspace_id,e.project_id,e.destination_id,r.target_id,r.receipt_id,d.transport,
   hookstride_data.event_plan_effective_retention(r.workspace_id,r.project_id,r.receipt_id,r.target_id),
   r.accepted_at
 FROM hookstride_data.event_plan_meter_receipts r JOIN hookstride_data.events e
   ON e.project_id=r.project_id AND e.source_id=witness.source_id
   AND e.idempotency_key='inbound:'||r.receipt_id::text
 JOIN hookstride_data.destinations d ON d.id=e.destination_id AND d.project_id=e.project_id
 WHERE r.receipt_id=requested_receipt AND r.workspace_id=witness.workspace_id
   AND r.project_id=witness.project_id AND r.target_id=witness.target_id
   AND r.kind='inbound' AND r.versioned_acceptance_xid=pg_current_xact_id();
 GET DIAGNOSTICS recorded=ROW_COUNT;
 IF recorded<>witness.routed THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound funded retention count differs'; END IF;
END;
$retention$;
REVOKE ALL ON FUNCTION hookstride_data.record_event_plan_inbound_funded_retention(uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.record_event_plan_inbound_held_retention(requested_hold uuid)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $retention$
DECLARE h hookstride_data.event_plan_holds%ROWTYPE; recorded integer;
BEGIN
 SELECT * INTO h FROM hookstride_data.event_plan_holds
 WHERE id=requested_hold AND hold_kind='inbound' AND state='released'
   AND transition_xid=pg_current_xact_id() FOR SHARE NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound held retention unavailable'; END IF;
 INSERT INTO hookstride_data.event_plan_funded_retention(event_id,workspace_id,project_id,
   destination_id,target_id,meter_receipt_id,queue_kind,retention_days,funded_at)
 SELECT item.event_id,r.workspace_id,r.project_id,item.destination_id,r.target_id,r.receipt_id,item.queue_kind,
   hookstride_data.event_plan_effective_retention(r.workspace_id,r.project_id,r.receipt_id,r.target_id),
   r.accepted_at
 FROM hookstride_data.event_plan_meter_receipts r JOIN hookstride_data.event_plan_hold_items item
   ON item.hold_id=h.id
 WHERE r.receipt_id=h.inbound_receipt_id AND r.workspace_id=h.workspace_id
   AND r.project_id=h.project_id AND r.target_id=h.target_id
   AND r.kind='inbound' AND r.versioned_acceptance_xid=pg_current_xact_id();
 GET DIAGNOSTICS recorded=ROW_COUNT;
 IF recorded<>h.inbound_routed THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound held retention count differs'; END IF;
END;
$retention$;
REVOKE ALL ON FUNCTION hookstride_data.record_event_plan_inbound_held_retention(uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.event_plan_retention_elapsed(
 funded_at timestamptz,last_activity timestamptz,days integer,observed_at timestamptz
) RETURNS boolean LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $retention$
 SELECT days>0 AND funded_at<observed_at-make_interval(secs=>days::double precision*86400)
   AND last_activity<observed_at-make_interval(secs=>days::double precision*86400)
$retention$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_retention_elapsed(timestamptz,timestamptz,integer,timestamptz) FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_event_plan_funded_retention()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $retention$
DECLARE funded hookstride_data.event_plan_funded_retention%ROWTYPE; identity uuid;
 observed_at timestamptz:=statement_timestamp();
BEGIN
 IF TG_TABLE_NAME='events' THEN identity:=OLD.id; ELSE identity:=OLD.event_id; END IF;
 SELECT * INTO funded FROM hookstride_data.event_plan_funded_retention f WHERE f.event_id=identity;
 IF NOT FOUND THEN
   IF TG_OP='UPDATE' THEN RETURN NEW; ELSE RETURN OLD; END IF;
 END IF;
 IF TG_OP='UPDATE' THEN
   IF NEW.payload IS DISTINCT FROM OLD.payload THEN
     RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='funded event payload immutable';
   END IF;
   RETURN NEW;
 END IF;
 IF NOT hookstride_data.event_plan_retention_elapsed(
      funded.funded_at,funded.funded_at,funded.retention_days,observed_at)
    OR NOT EXISTS(SELECT FROM hookstride_data.events e WHERE e.id=identity
      AND e.project_id=funded.project_id AND e.destination_id=funded.destination_id
      AND (funded.queue_kind='polling' OR e.status IN('delivered','failed')))
    OR EXISTS(SELECT FROM hookstride_data.delivery_outbox o WHERE o.event_id=identity)
    OR EXISTS(SELECT FROM hookstride_data.polling_items i WHERE i.event_id=identity)
    OR EXISTS(SELECT FROM hookstride_data.delivery_attempts a WHERE a.event_id=identity
         AND (a.finished_at IS NULL OR NOT hookstride_data.event_plan_retention_elapsed(
              funded.funded_at,a.finished_at,funded.retention_days,observed_at)))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='purchased event retention active'; END IF;
 RETURN OLD;
END;
$retention$;
REVOKE ALL ON FUNCTION hookstride_data.guard_event_plan_funded_retention() FROM PUBLIC;
CREATE TRIGGER event_plan_funded_event_retention_guard BEFORE UPDATE OF payload OR DELETE
 ON hookstride_data.events FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_event_plan_funded_retention();
CREATE TRIGGER event_plan_funded_attempt_retention_guard BEFORE DELETE
 ON hookstride_data.delivery_attempts FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_event_plan_funded_retention();

DO $acl$
DECLARE owner_id oid; object_id oid; candidate record;
BEGIN
 SELECT oid INTO owner_id FROM pg_roles WHERE rolname=current_user;
 object_id:='hookstride_data.event_plan_funded_retention'::regclass::oid;
 IF current_user<>session_user OR (SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')<>owner_id
   OR (SELECT relowner FROM pg_class WHERE oid=object_id)<>owner_id
   OR EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
      WHERE c.oid=object_id AND a.grantee<>owner_id)
   OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
      WHERE c.attrelid=object_id AND a.grantee<>owner_id)
   OR EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
      WHERE d.defaclrole=owner_id AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
        AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_id)
 THEN RAISE insufficient_privilege USING MESSAGE='funded retention ownership unavailable'; END IF;
 FOR candidate IN SELECT oid FROM pg_roles WHERE oid<>owner_id AND NOT rolsuper
     AND rolname NOT IN('pg_read_all_data','pg_write_all_data') LOOP
   IF has_table_privilege(candidate.oid,object_id,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
     OR has_any_column_privilege(candidate.oid,object_id,'SELECT,INSERT,UPDATE,REFERENCES')
     OR pg_has_role(candidate.oid,owner_id,'MEMBER')
     OR pg_has_role(candidate.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
     OR pg_has_role(candidate.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
   THEN RAISE insufficient_privilege USING MESSAGE='funded retention role access unavailable'; END IF;
 END LOOP;
 FOREACH object_id IN ARRAY ARRAY[
   'hookstride_data.event_plan_lock_retention_plan(uuid,uuid)'::regprocedure::oid,
   'hookstride_data.event_plan_effective_retention(uuid,uuid,uuid,uuid)'::regprocedure::oid,
   'hookstride_data.guard_event_plan_retention_snapshot()'::regprocedure::oid,
   'hookstride_data.record_event_plan_funded_retention(uuid)'::regprocedure::oid,
   'hookstride_data.record_event_plan_inbound_funded_retention(uuid)'::regprocedure::oid,
   'hookstride_data.record_event_plan_inbound_held_retention(uuid)'::regprocedure::oid,
   'hookstride_data.event_plan_retention_elapsed(timestamptz,timestamptz,integer,timestamptz)'::regprocedure::oid,
   'hookstride_data.guard_event_plan_funded_retention()'::regprocedure::oid
 ] LOOP
   IF (SELECT proowner FROM pg_proc WHERE oid=object_id)<>owner_id
      OR (SELECT prosecdef FROM pg_proc WHERE oid=object_id) IS DISTINCT FROM
          (object_id='hookstride_data.guard_event_plan_funded_retention()'::regprocedure::oid)
      OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
         WHERE p.oid=object_id AND a.grantee<>owner_id)
   THEN RAISE insufficient_privilege USING MESSAGE='funded retention function authority unavailable'; END IF;
 END LOOP;
END;
$acl$;
