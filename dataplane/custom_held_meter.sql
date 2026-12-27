-- Dormant Custom funding of a previously accepted shared versioned hold.
-- It never restamps the original acceptance xid or reinterprets legacy holds.
-- Install only with the exact shared hold/receipt/queue contract.
CREATE FUNCTION hookstride_data.custom_hold_grant(
 wid uuid,tenant uuid,target uuid,manifest text
) RETURNS hookstride_data.custom_period_grants
LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
DECLARE g hookstride_data.custom_period_grants%ROWTYPE;
BEGIN
 IF NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||wid::text,0))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom hold authority busy'; END IF;
 IF hookstride_data.custom_meter_workspace(tenant) IS DISTINCT FROM wid
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom hold project differs'; END IF;
 SELECT g0.* INTO g FROM hookstride_data.custom_period_grants g0
 JOIN hookstride_data.custom_period_current_projects cp
   ON cp.period_id=g0.period_id AND cp.workspace_id=g0.workspace_id
 WHERE g0.workspace_id=wid AND cp.project_id=tenant AND g0.target_id=target
   AND g0.runtime_manifest_digest=manifest AND g0.published_at=g0.starts_at AND g0.sealed_at IS NULL
 FOR UPDATE OF g0 NOWAIT;
 IF NOT FOUND OR NOT hookstride_data.custom_scope_paid_source(g.period_id,wid,target,manifest)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom hold financial authority unavailable'; END IF;
 PERFORM hookstride_data.custom_check_fresh_grant(wid,tenant,g.period_id,g.target_id,
   clock_timestamp(),g.consumed,g.consumed,g.retention_days,g.delivery_capacity_per_second);
 RETURN g;
END;
$hold$;

CREATE FUNCTION hookstride_data.custom_hold_affordable(
 wid uuid,tenant uuid,target uuid,manifest text,units integer
) RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
DECLARE g hookstride_data.custom_period_grants%ROWTYPE;
BEGIN
 IF units IS NULL OR units NOT BETWEEN 1 AND 100 THEN
  RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='Invalid measured hold units'; END IF;
 g:=hookstride_data.custom_hold_grant(wid,tenant,target,manifest);
 RETURN units<=g.allocated-g.consumed;
END;
$hold$;

-- Current release debit has separate, immutable origin. A direct owner
-- cannot insert a funded row while leaving the held event unqueued or held.
CREATE FUNCTION hookstride_data.custom_assert_held_outbound_origin(
 p_hold_id uuid,p_event_id uuid,p_wid uuid,p_tenant uuid,p_destination uuid,p_target uuid,
 p_scope text,p_key_hash bytea,p_fingerprint bytea,p_raw_bytes integer,p_queue_kind text
) RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
BEGIN
 IF NOT EXISTS(SELECT FROM hookstride_data.event_plan_holds h
   JOIN hookstride_data.event_plan_hold_items i ON i.hold_id=h.id
   JOIN hookstride_data.events e ON e.id=i.event_id AND e.versioned_hold_id=h.id
   JOIN hookstride_data.acceptance_receipts r ON r.project_id=h.project_id
      AND r.scope=h.receipt_scope AND r.idempotency_key=h.receipt_key
   JOIN hookstride_data.destinations d ON d.id=e.destination_id AND d.project_id=e.project_id
   JOIN public.webhooks_endpoint de ON de.id=d.id AND de.project_id=d.project_id
   WHERE h.id=p_hold_id AND h.workspace_id=p_wid AND h.project_id=p_tenant AND h.target_id=p_target
     AND h.hold_kind='outbound' AND h.state='held' AND h.expires_at>clock_timestamp()
     AND h.receipt_scope=p_scope AND sha256(convert_to(h.receipt_key,'UTF8'))=p_key_hash
     AND h.fingerprint=p_fingerprint AND r.fingerprint=h.fingerprint
     AND r.result @> jsonb_build_array(jsonb_build_object('id',p_event_id::text,'status','held_for_credits'))
     AND i.event_id=p_event_id AND i.destination_id=p_destination AND i.raw_bytes=p_raw_bytes
     AND i.queue_kind=p_queue_kind AND i.body_digest=sha256(convert_to(e.payload::text,'UTF8'))
     AND e.project_id=p_tenant AND e.destination_id=p_destination AND e.status='held_for_credits'
     AND e.source_id IS NULL AND e.replayed_from IS NULL AND e.versioned_acceptance_xid=h.creation_xid
     AND d.active AND de.is_active AND d.transport=p_queue_kind AND de.transport=p_queue_kind
     AND NOT EXISTS(SELECT FROM hookstride_data.delivery_outbox o WHERE o.event_id=e.id)
     AND NOT EXISTS(SELECT FROM hookstride_data.polling_items pi WHERE pi.event_id=e.id)
   FOR SHARE OF h,i,e,r,d,de NOWAIT)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom held outbound origin unavailable'; END IF;
END;
$hold$;

CREATE FUNCTION hookstride_data.custom_debit_held_outbound(requested_hold uuid,requested_event uuid)
RETURNS smallint LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
DECLARE h hookstride_data.event_plan_holds%ROWTYPE; i hookstride_data.event_plan_hold_items%ROWTYPE;
 g hookstride_data.custom_period_grants%ROWTYPE; units smallint;
BEGIN
 SELECT * INTO h FROM hookstride_data.event_plan_holds WHERE id=requested_hold AND hold_kind='outbound';
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom held receipt unavailable'; END IF;
 g:=hookstride_data.custom_hold_grant(h.workspace_id,h.project_id,h.target_id,h.runtime_manifest_digest);
 SELECT * INTO i FROM hookstride_data.event_plan_hold_items WHERE hold_id=h.id AND event_id=requested_event;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom held event missing'; END IF;
 units:=greatest(1,(i.raw_bytes+65535)/65536)::smallint;
 INSERT INTO hookstride_data.custom_funded_events(
   event_id,period_id,workspace_id,project_id,destination_id,acceptance_scope,
   acceptance_kind,queue_kind,hold_id,key_digest,acceptance_fingerprint,raw_bytes,charged_units,
   consumed_before,consumed_after,accepted_at,retention_days,delivery_capacity_per_second)
 VALUES(i.event_id,g.period_id,h.workspace_id,h.project_id,i.destination_id,h.receipt_scope,
   'outbound',i.queue_kind,h.id,sha256(convert_to(h.receipt_key,'UTF8')),h.fingerprint,i.raw_bytes,units,
   g.consumed,g.consumed+units,clock_timestamp(),g.retention_days,g.delivery_capacity_per_second);
 RETURN units;
END;
$hold$;

CREATE FUNCTION hookstride_data.custom_assert_held_inbound_origin(
 p_hold_id uuid,p_receipt_id uuid,p_wid uuid,p_tenant uuid,p_source_identity uuid,p_target uuid,
 p_fingerprint bytea,p_raw_bytes integer,p_routed integer
) RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
BEGIN
 IF NOT EXISTS(SELECT FROM hookstride_data.event_plan_holds h
 JOIN hookstride_data.inbound_receipts r ON r.id=h.inbound_receipt_id AND r.versioned_hold_id=h.id
 WHERE h.id=p_hold_id AND h.hold_kind='inbound' AND h.state='held'
   AND h.workspace_id=p_wid AND h.project_id=p_tenant AND h.target_id=p_target
   AND h.inbound_receipt_id=p_receipt_id AND h.inbound_source_id=p_source_identity
   AND h.fingerprint=p_fingerprint AND h.inbound_raw_bytes=p_raw_bytes AND h.inbound_routed=p_routed
   AND h.expires_at>clock_timestamp()
   AND r.source_id=p_source_identity AND r.project_id=p_tenant AND r.fingerprint=p_fingerprint
   AND r.routed=p_routed AND r.credit_hold_id IS NULL AND r.credit_hold_status='held_for_credits'
   AND r.versioned_acceptance_xid=h.creation_xid FOR SHARE OF h,r NOWAIT)
 OR NOT hookstride_data.event_plan_inbound_hold_eligible(p_hold_id)
 OR (SELECT count(*) FROM hookstride_data.event_plan_hold_items i
     JOIN hookstride_data.events e ON e.id=i.event_id AND e.versioned_hold_id=i.hold_id
     JOIN hookstride_data.destinations d ON d.id=e.destination_id AND d.project_id=e.project_id
     JOIN public.webhooks_endpoint de ON de.id=d.id AND de.project_id=d.project_id
     WHERE i.hold_id=p_hold_id AND e.project_id=p_tenant AND e.source_id=p_source_identity
       AND e.idempotency_key='inbound:'||p_receipt_id::text AND e.status='held_for_credits'
       AND e.destination_id=i.destination_id AND d.active AND de.is_active
       AND d.transport=i.queue_kind AND de.transport=i.queue_kind
       AND i.raw_bytes=p_raw_bytes AND i.body_digest=sha256(convert_to(e.payload::text,'UTF8'))
       AND NOT EXISTS(SELECT FROM hookstride_data.delivery_outbox o WHERE o.event_id=e.id)
       AND NOT EXISTS(SELECT FROM hookstride_data.polling_items pi WHERE pi.event_id=e.id))<>p_routed
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom held inbound origin unavailable'; END IF;
END;
$hold$;

CREATE FUNCTION hookstride_data.custom_debit_held_inbound(requested_hold uuid)
RETURNS smallint LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
DECLARE h hookstride_data.event_plan_holds%ROWTYPE; g hookstride_data.custom_period_grants%ROWTYPE; units smallint;
BEGIN
 SELECT * INTO h FROM hookstride_data.event_plan_holds WHERE id=requested_hold AND hold_kind='inbound';
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom held inbound missing'; END IF;
 g:=hookstride_data.custom_hold_grant(h.workspace_id,h.project_id,h.target_id,h.runtime_manifest_digest);
 units:=greatest(1,(h.inbound_raw_bytes+65535)/65536)::smallint;
 INSERT INTO hookstride_data.custom_funded_inbound_receipts(
   receipt_id,period_id,workspace_id,project_id,source_id,body_fingerprint,raw_bytes,
   charged_units,routed,consumed_before,consumed_after,accepted_at,
   retention_days,delivery_capacity_per_second,hold_id)
 VALUES(h.inbound_receipt_id,g.period_id,h.workspace_id,h.project_id,h.inbound_source_id,h.fingerprint,
   h.inbound_raw_bytes,units,h.inbound_routed,g.consumed,g.consumed+units,
   clock_timestamp(),g.retention_days,g.delivery_capacity_per_second,h.id);
 RETURN units;
END;
$hold$;

CREATE FUNCTION hookstride_data.custom_verify_held_release()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
DECLARE h hookstride_data.event_plan_holds%ROWTYPE;
BEGIN
 IF NEW.hold_id IS NULL THEN RETURN NULL; END IF;
 SELECT * INTO h FROM hookstride_data.event_plan_holds WHERE id=NEW.hold_id AND workspace_id=NEW.workspace_id
   AND project_id=NEW.project_id AND state='released' AND transition_xid=NEW.versioned_acceptance_xid
   AND finalized_at<expires_at AND clock_timestamp()<expires_at AND NEW.accepted_at>=accepted_at AND NEW.accepted_at<=finalized_at;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom held funding lacks current release'; END IF;
 IF TG_TABLE_NAME='custom_funded_events' THEN
   IF h.hold_kind<>'outbound' OR NOT EXISTS(SELECT FROM hookstride_data.events e
      WHERE e.id=NEW.event_id AND e.versioned_hold_id=h.id AND e.status='pending'
        AND e.project_id=NEW.project_id AND e.destination_id=NEW.destination_id)
      OR NOT hookstride_data.versioned_acceptance_queue_matches(
            NEW.event_id,NEW.project_id,NEW.destination_id,NEW.queue_kind,NEW.versioned_acceptance_xid)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom held outbound queue proof unavailable'; END IF;
 ELSE
   IF h.hold_kind<>'inbound' OR h.inbound_receipt_id<>NEW.receipt_id
      OR NOT EXISTS(SELECT FROM hookstride_data.inbound_receipts r WHERE r.id=NEW.receipt_id
          AND r.versioned_hold_id=h.id AND r.credit_hold_status='released')
      OR (SELECT count(*) FROM hookstride_data.custom_inbound_funded_deliveries m
          JOIN hookstride_data.events e ON e.id=m.event_id AND e.versioned_hold_id=h.id
          WHERE m.receipt_id=NEW.receipt_id AND e.status='pending'
            AND hookstride_data.versioned_acceptance_queue_matches(
                m.event_id,m.project_id,m.destination_id,m.queue_kind,NEW.versioned_acceptance_xid))<>NEW.routed
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom held inbound release proof unavailable'; END IF;
 END IF;
 RETURN NULL;
END;
$hold$;
CREATE CONSTRAINT TRIGGER custom_held_outbound_release_witness AFTER INSERT
    ON hookstride_data.custom_funded_events DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.custom_verify_held_release();
CREATE CONSTRAINT TRIGGER custom_held_inbound_release_witness AFTER INSERT
    ON hookstride_data.custom_funded_inbound_receipts DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.custom_verify_held_release();
REVOKE ALL ON FUNCTION hookstride_data.custom_hold_grant(uuid,uuid,uuid,text),
    hookstride_data.custom_hold_affordable(uuid,uuid,uuid,text,integer),
    hookstride_data.custom_assert_held_outbound_origin(uuid,uuid,uuid,uuid,uuid,uuid,text,bytea,bytea,integer,text),
    hookstride_data.custom_debit_held_outbound(uuid,uuid),
    hookstride_data.custom_assert_held_inbound_origin(uuid,uuid,uuid,uuid,uuid,uuid,bytea,integer,integer),
    hookstride_data.custom_debit_held_inbound(uuid),hookstride_data.custom_verify_held_release() FROM PUBLIC;

-- Shared terminal held witness chooses exactly one meter family. No
-- partial/mixed Custom ledger may be accepted as an EventPlan release.
CREATE FUNCTION hookstride_data.custom_hold_transition_verified(requested_hold uuid)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
DECLARE h hookstride_data.event_plan_holds%ROWTYPE; n bigint; m bigint;
BEGIN
 SELECT * INTO h FROM hookstride_data.event_plan_holds WHERE id=requested_hold;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom hold missing'; END IF;
 SELECT count(*) INTO n FROM hookstride_data.custom_funded_events WHERE hold_id=h.id;
 SELECT count(*) INTO m FROM hookstride_data.custom_funded_inbound_receipts WHERE hold_id=h.id;
 IF n=0 AND m=0 THEN RETURN false; END IF;
 IF h.state<>'released' OR h.transition_xid<>pg_current_xact_id()
    OR h.finalized_at>=h.expires_at OR clock_timestamp()>=h.expires_at THEN
    RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom held funding not finalized'; END IF;
 IF h.hold_kind='outbound' THEN
   IF n<>h.items OR m<>0 OR EXISTS(
      SELECT FROM hookstride_data.event_plan_hold_items i
      LEFT JOIN hookstride_data.custom_funded_events f ON f.event_id=i.event_id
      LEFT JOIN hookstride_data.custom_period_grants g ON g.period_id=f.period_id
      LEFT JOIN hookstride_data.events e ON e.id=i.event_id
      WHERE i.hold_id=h.id AND (
        f.event_id IS NULL OR f.hold_id IS DISTINCT FROM h.id
        OR f.versioned_acceptance_xid IS DISTINCT FROM h.transition_xid
        OR f.workspace_id<>h.workspace_id OR f.project_id<>h.project_id
        OR g.target_id IS DISTINCT FROM h.target_id OR g.runtime_manifest_digest<>h.runtime_manifest_digest
        OR f.destination_id<>i.destination_id OR f.queue_kind<>i.queue_kind
        OR f.acceptance_kind<>'outbound' OR f.replayed_from IS NOT NULL
        OR f.acceptance_scope<>h.receipt_scope OR f.key_digest<>sha256(convert_to(h.receipt_key,'UTF8'))
        OR f.acceptance_fingerprint<>h.fingerprint OR f.raw_bytes<>i.raw_bytes
        OR e.id IS NULL OR e.versioned_hold_id IS DISTINCT FROM h.id OR e.status<>'pending'
        OR e.versioned_acceptance_xid IS DISTINCT FROM h.creation_xid
        OR sha256(convert_to(e.payload::text,'UTF8'))<>i.body_digest
        OR NOT hookstride_data.versioned_acceptance_queue_matches(
            i.event_id,h.project_id,i.destination_id,i.queue_kind,h.transition_xid)))
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom held outbound settlement differs'; END IF;
 ELSE
   IF n<>0 OR m<>1 OR NOT EXISTS(
       SELECT FROM hookstride_data.custom_funded_inbound_receipts f
       JOIN hookstride_data.custom_period_grants g ON g.period_id=f.period_id
       WHERE f.hold_id=h.id AND f.receipt_id=h.inbound_receipt_id AND f.workspace_id=h.workspace_id
         AND f.project_id=h.project_id AND f.source_id=h.inbound_source_id
         AND f.body_fingerprint=h.fingerprint AND f.raw_bytes=h.inbound_raw_bytes AND f.routed=h.inbound_routed
         AND f.versioned_acceptance_xid=h.transition_xid AND g.target_id=h.target_id
         AND g.runtime_manifest_digest=h.runtime_manifest_digest)
      OR (SELECT count(*) FROM hookstride_data.custom_inbound_funded_deliveries f
          JOIN hookstride_data.event_plan_hold_items i ON i.event_id=f.event_id AND i.hold_id=h.id
          JOIN hookstride_data.events e ON e.id=i.event_id
          WHERE f.receipt_id=h.inbound_receipt_id AND f.project_id=h.project_id
            AND f.destination_id=i.destination_id AND f.queue_kind=i.queue_kind
            AND e.versioned_hold_id=h.id AND e.versioned_acceptance_xid=h.creation_xid
            AND e.status='pending' AND sha256(convert_to(e.payload::text,'UTF8'))=i.body_digest
            AND hookstride_data.versioned_acceptance_queue_matches(
                i.event_id,h.project_id,i.destination_id,i.queue_kind,h.transition_xid))<>h.inbound_routed
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom held inbound settlement differs'; END IF;
 END IF;
 RETURN true;
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.custom_hold_transition_verified(uuid) FROM PUBLIC;

DO $acl$
DECLARE owner_id oid; object_id oid; candidate record;
BEGIN
 SELECT nspowner INTO owner_id FROM pg_namespace WHERE nspname='hookstride_data';
 IF current_user<>session_user OR owner_id<>current_user::regrole::oid
    OR EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
       WHERE d.defaclrole=owner_id AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
         AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_id)
 THEN RAISE insufficient_privilege USING MESSAGE='Custom held owner ACL unavailable'; END IF;
 FOR object_id IN SELECT p.oid FROM pg_proc p WHERE p.pronamespace='hookstride_data'::regnamespace
     AND p.proname IN ('custom_hold_grant','custom_hold_affordable','custom_assert_held_outbound_origin',
       'custom_debit_held_outbound','custom_assert_held_inbound_origin','custom_debit_held_inbound',
       'custom_verify_held_release','custom_hold_transition_verified') LOOP
    IF (SELECT proowner FROM pg_proc WHERE oid=object_id)<>owner_id
       OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
          WHERE p.oid=object_id AND a.grantee<>owner_id)
    THEN RAISE insufficient_privilege USING MESSAGE='Custom held function ACL differs'; END IF;
    FOR candidate IN SELECT oid FROM pg_roles WHERE oid<>owner_id AND NOT rolsuper LOOP
       IF pg_has_role(candidate.oid,owner_id,'MEMBER')
          OR has_function_privilege(candidate.oid,object_id,'EXECUTE')
       THEN RAISE insufficient_privilege USING MESSAGE='Custom held non-owner authority'; END IF;
    END LOOP;
 END LOOP;
END
$acl$;
