-- Dormant notification holds share the existing physical hold ledger,
-- scheduler and restricted worker. No extra runtime grant or installer.
ALTER TABLE hookstride_data.inbound_receipts ADD COLUMN versioned_hold_id uuid;
CREATE UNIQUE INDEX versioned_inbound_hold_receipt_identity
 ON hookstride_data.inbound_receipts(versioned_hold_id) WHERE versioned_hold_id IS NOT NULL;

CREATE FUNCTION hookstride_data.guard_versioned_inbound_held_receipt()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
DECLARE h hookstride_data.event_plan_holds%ROWTYPE;
BEGIN
 IF TG_OP='DELETE' THEN
   IF OLD.versioned_hold_id IS NOT NULL THEN
     RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold receipt immutable';
   END IF;
   RETURN OLD;
 END IF;
 IF TG_OP='INSERT' THEN
   IF NEW.versioned_hold_id IS NOT NULL THEN
     RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold receipt must first be reserved';
   END IF;
   RETURN NEW;
 END IF;
 IF OLD.versioned_hold_id IS NULL AND NEW.versioned_hold_id IS NULL THEN
   IF OLD.credit_hold_id IS NULL AND NEW.credit_hold_id IS NULL
      AND OLD.versioned_acceptance_xid IS NOT NULL
      AND (OLD.credit_hold_status,OLD.credit_hold_expires_at)
         IS DISTINCT FROM (NEW.credit_hold_status,NEW.credit_hold_expires_at)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold status requires witness'; END IF;
   RETURN NEW;
 END IF;
 SELECT * INTO h FROM hookstride_data.event_plan_holds WHERE id=NEW.versioned_hold_id
   AND hold_kind='inbound' AND inbound_receipt_id=NEW.id
   AND inbound_source_id=NEW.source_id AND project_id=NEW.project_id
   AND receipt_key=NEW.external_id AND fingerprint=NEW.fingerprint
   AND inbound_routed=NEW.routed FOR SHARE NOWAIT;
 IF NOT FOUND OR NEW.credit_hold_id IS NOT NULL
    OR NEW.credit_hold_expires_at IS DISTINCT FROM h.expires_at
    OR NEW.versioned_acceptance_xid IS DISTINCT FROM h.creation_xid
    OR (NEW.id,NEW.project_id,NEW.source_id,NEW.external_id,NEW.fingerprint,
        NEW.routed,NEW.accepted_at,NEW.versioned_acceptance_xid)
      IS DISTINCT FROM (OLD.id,OLD.project_id,OLD.source_id,OLD.external_id,OLD.fingerprint,
        OLD.routed,OLD.accepted_at,OLD.versioned_acceptance_xid)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold receipt differs'; END IF;
 IF OLD.versioned_hold_id IS NULL THEN
   IF h.state<>'held' OR h.creation_xid IS DISTINCT FROM pg_current_xact_id()
      OR OLD.credit_hold_id IS NOT NULL OR OLD.credit_hold_status IS NOT NULL
      OR NEW.credit_hold_status IS DISTINCT FROM 'held_for_credits'
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold creation unavailable'; END IF;
 ELSE
   IF OLD.versioned_hold_id IS DISTINCT FROM NEW.versioned_hold_id
      OR OLD.credit_hold_status IS DISTINCT FROM 'held_for_credits'
      OR OLD.credit_hold_expires_at IS DISTINCT FROM NEW.credit_hold_expires_at
      OR h.state NOT IN('released','expired') OR h.transition_xid IS DISTINCT FROM pg_current_xact_id()
      OR NEW.credit_hold_status IS DISTINCT FROM (CASE h.state
           WHEN 'released' THEN 'released' ELSE 'expired_for_credits' END)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold receipt transition unavailable'; END IF;
 END IF;
 RETURN NEW;
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_inbound_held_receipt() FROM PUBLIC;
CREATE TRIGGER guard_versioned_inbound_held_receipt BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.inbound_receipts FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_versioned_inbound_held_receipt();

CREATE FUNCTION hookstride_data.verify_event_plan_inbound_hold_transition(requested_hold uuid)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
DECLARE h hookstride_data.event_plan_holds%ROWTYPE; expected_status text; receipt_status text; custom_proved boolean:=false;
BEGIN
 SELECT * INTO h FROM hookstride_data.event_plan_holds WHERE id=requested_hold AND hold_kind='inbound';
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold unavailable'; END IF;
 IF to_regprocedure('hookstride_data.custom_hold_transition_verified(uuid)') IS NOT NULL THEN
   EXECUTE 'SELECT hookstride_data.custom_hold_transition_verified($1)' INTO custom_proved USING h.id;
 END IF;
 expected_status:=CASE h.state WHEN 'held' THEN 'held_for_credits'
    WHEN 'released' THEN 'pending' ELSE 'expired_for_credits' END;
 receipt_status:=CASE h.state WHEN 'released' THEN 'released' ELSE expected_status END;
 IF NOT EXISTS(SELECT FROM hookstride_data.inbound_receipts r
    WHERE r.id=h.inbound_receipt_id AND r.project_id=h.project_id
      AND r.source_id=h.inbound_source_id AND r.external_id=h.receipt_key
      AND r.fingerprint=h.fingerprint AND r.routed=h.inbound_routed
      AND r.versioned_hold_id=h.id AND r.versioned_acceptance_xid=h.creation_xid
      AND r.credit_hold_id IS NULL AND r.credit_hold_status=receipt_status
      AND r.credit_hold_expires_at=h.expires_at)
 OR (SELECT count(*) FROM hookstride_data.event_plan_hold_items i WHERE i.hold_id=h.id)<>h.inbound_routed
 OR (SELECT count(*) FROM hookstride_data.events e WHERE e.versioned_hold_id=h.id)<>h.inbound_routed
 OR EXISTS(SELECT FROM hookstride_data.event_plan_hold_items i
   LEFT JOIN hookstride_data.events e ON e.id=i.event_id
   LEFT JOIN hookstride_data.event_plan_funded_retention f ON f.event_id=e.id
   WHERE i.hold_id=h.id AND (
     e.id IS NULL OR e.project_id<>h.project_id OR e.destination_id<>i.destination_id
     OR e.source_id IS DISTINCT FROM h.inbound_source_id
     OR e.event_type IS DISTINCT FROM h.inbound_event_type
     OR e.idempotency_key IS DISTINCT FROM 'inbound:'||h.inbound_receipt_id::text
     OR e.versioned_hold_id IS DISTINCT FROM h.id OR e.status<>expected_status
     OR e.versioned_acceptance_xid IS DISTINCT FROM h.creation_xid
     OR e.credit_hold_expires_at IS DISTINCT FROM h.expires_at
     OR e.credit_hold_id IS NOT NULL OR i.raw_bytes<>h.inbound_raw_bytes
     OR (h.state<>'expired' AND sha256(convert_to(e.payload::text,'UTF8'))<>i.body_digest)
     OR (h.state='expired' AND e.payload IS DISTINCT FROM 'null'::jsonb)
     OR (h.state='released' AND custom_proved AND f.event_id IS NOT NULL)
     OR (h.state='released' AND NOT custom_proved AND (
       NOT hookstride_data.versioned_acceptance_queue_matches(
          i.event_id,h.project_id,i.destination_id,i.queue_kind,h.transition_xid)
       OR f.event_id IS NULL OR f.workspace_id<>h.workspace_id OR f.project_id<>h.project_id
       OR f.target_id<>h.target_id OR f.meter_receipt_id<>h.inbound_receipt_id
       OR f.destination_id<>i.destination_id OR f.queue_kind<>i.queue_kind
       OR f.acceptance_xid IS DISTINCT FROM h.transition_xid))
     OR (h.state<>'released' AND (f.event_id IS NOT NULL
       OR EXISTS(SELECT FROM hookstride_data.delivery_outbox o WHERE o.event_id=i.event_id)
       OR EXISTS(SELECT FROM hookstride_data.polling_items pull WHERE pull.event_id=i.event_id)))))
 OR (h.state='released' AND custom_proved AND EXISTS(SELECT FROM hookstride_data.event_plan_meter_receipts m
       WHERE m.workspace_id=h.workspace_id AND m.project_id=h.project_id AND m.receipt_id=h.inbound_receipt_id))
 OR (h.state='released' AND NOT custom_proved AND NOT EXISTS(
   SELECT FROM hookstride_data.event_plan_meter_receipts m
   WHERE m.workspace_id=h.workspace_id AND m.project_id=h.project_id AND m.target_id=h.target_id
     AND m.receipt_id=h.inbound_receipt_id AND m.kind='inbound'
     AND m.payload_bytes=h.inbound_raw_bytes AND m.fingerprint_sha256=encode(h.fingerprint,'hex')
     AND m.versioned_acceptance_xid=h.transition_xid AND m.accepted_at<h.expires_at))
 OR (h.state<>'released' AND EXISTS(SELECT FROM hookstride_data.event_plan_meter_receipts m
   WHERE m.workspace_id=h.workspace_id AND m.project_id=h.project_id
     AND m.receipt_id=h.inbound_receipt_id))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold transition witness differs'; END IF;
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.verify_event_plan_inbound_hold_transition(uuid) FROM PUBLIC;

-- Source remains currently authorized and each original destination still has
-- its eligible basic route. A later route change never adds delivery targets.
CREATE OR REPLACE FUNCTION hookstride_data.event_plan_inbound_hold_eligible(requested_hold uuid)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
DECLARE h hookstride_data.event_plan_holds%ROWTYPE;
 source_scope hookstride_data.event_plan_inbound_source_projection%ROWTYPE;
 bearer_origin boolean:=false;
BEGIN
 SELECT * INTO h FROM hookstride_data.event_plan_holds WHERE id=requested_hold
   AND hold_kind='inbound' AND state='held' AND expires_at>clock_timestamp();
 IF NOT FOUND THEN RETURN false; END IF;
 source_scope:=hookstride_data.event_plan_inbound_scope(
   h.inbound_source_id,h.project_id,h.target_id,h.runtime_manifest_digest);
 IF source_scope.source_id IS NULL OR source_scope.workspace_id<>h.workspace_id THEN RETURN false; END IF;
 IF to_regprocedure('hookstride_data.versioned_bearer_held_origin_matches(uuid,text,uuid,bytea)') IS NOT NULL THEN
   EXECUTE 'SELECT hookstride_data.versioned_bearer_held_origin_matches($1,$2,$3,$4)'
     INTO bearer_origin USING h.id,source_scope.provider,source_scope.activation_id,source_scope.snapshot_sha256;
   IF NOT bearer_origin THEN RETURN false; END IF;
 ELSIF source_scope.provider IN('telegram','chargebee') THEN RETURN false;
 END IF;
 IF hookstride_data.versioned_inbound_reference_mode(source_scope) THEN
   RETURN NOT EXISTS(SELECT FROM hookstride_data.event_plan_hold_items i
     LEFT JOIN hookstride_data.events e ON e.id=i.event_id AND e.project_id=h.project_id
     WHERE i.hold_id=h.id AND (e.id IS NULL OR i.queue_kind<>'http'
       OR hookstride_data.versioned_inbound_reference_destination(source_scope,e.payload)
          IS DISTINCT FROM i.destination_id));
 END IF;
 PERFORM 1 FROM public.ingress_eventroute r
 JOIN public.webhooks_endpoint e ON e.id=r.endpoint_id
 WHERE r.source_id=h.inbound_source_id AND r.is_active FOR SHARE OF r,e NOWAIT;
 RETURN NOT EXISTS(SELECT FROM hookstride_data.event_plan_hold_items i
   LEFT JOIN hookstride_data.events event ON event.id=i.event_id AND event.project_id=h.project_id
   WHERE i.hold_id=h.id AND (event.id IS NULL OR NOT EXISTS(
     SELECT FROM public.ingress_eventroute r JOIN public.webhooks_endpoint e
       ON e.id=r.endpoint_id AND e.project_id=h.project_id AND e.is_active
     JOIN hookstride_data.destinations d ON d.id=e.id AND d.project_id=e.project_id
       AND d.active AND d.transport=e.transport AND d.transport=i.queue_kind
     WHERE r.source_id=h.inbound_source_id AND r.endpoint_id=i.destination_id AND r.is_active
       AND hookstride_data.versioned_inbound_route_matches(r,event.payload,h.inbound_event_type,
           hookstride_data.versioned_inbound_paid_route(source_scope)))));
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_inbound_hold_eligible(uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.event_plan_hold_inbound(
 requested_source uuid,tenant uuid,target uuid,manifest text,receipt uuid,
 fingerprint bytea,raw_json text,external_key text,verified_type text,
 requested_destinations uuid[],priority_wait boolean
) RETURNS jsonb LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
DECLARE scope_row hookstride_data.event_plan_inbound_source_projection%ROWTYPE;
 original jsonb; raw_bytes integer; n integer; physical_items integer; storage_bytes bigint;
 h_id uuid; event_id uuid; destination uuid; queue_kind text; now_at timestamptz; deadline timestamptz;
 capacity hookstride_data.credit_hold_runtime%ROWTYPE; totals record; exhausted boolean:=false;
 expected_destinations uuid[]; checked record; reference_destination uuid;
BEGIN
 scope_row:=hookstride_data.event_plan_inbound_scope(requested_source,tenant,target,manifest);
 IF scope_row.source_id IS NULL THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold scope unavailable'; END IF;
 PERFORM hookstride_data.event_plan_hold_authority(scope_row.workspace_id,tenant,target,manifest);
 PERFORM hookstride_data.event_plan_hold_worker_pin(target,manifest);
 IF raw_json IS NULL OR octet_length(raw_json) NOT BETWEEN 1 AND 262144
    OR requested_destinations IS NULL OR cardinality(requested_destinations)>25
    OR cardinality(requested_destinations)<>(SELECT count(DISTINCT id) FROM unnest(requested_destinations) ids(id))
    OR verified_type IS NULL OR verified_type COLLATE "C" !~ '^[ -~]{1,160}$'
    OR external_key IS NULL OR char_length(external_key) NOT BETWEEN 1 AND 255
 THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid measured inbound hold'; END IF;
 original:=raw_json::jsonb;
 IF jsonb_typeof(original) IS DISTINCT FROM 'object' THEN
    RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid inbound hold body'; END IF;
 SELECT * INTO checked FROM hookstride_data.versioned_inbound_notification_identity(
    scope_row.provider,raw_json,external_key);
 IF checked.fingerprint IS DISTINCT FROM fingerprint OR checked.event_key IS DISTINCT FROM external_key
    OR checked.event_type IS DISTINCT FROM verified_type
 THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='inbound hold identity differs'; END IF;
 raw_bytes:=octet_length(raw_json); n:=cardinality(requested_destinations);
 physical_items:=greatest(1,n);
 IF NOT EXISTS(SELECT FROM hookstride_data.inbound_receipts r
   WHERE r.id=receipt AND r.project_id=tenant AND r.source_id=requested_source
     AND r.external_id=external_key AND r.fingerprint=event_plan_hold_inbound.fingerprint
     AND r.routed=n AND r.versioned_acceptance_xid=pg_current_xact_id()
     AND r.versioned_hold_id IS NULL AND r.credit_hold_id IS NULL AND r.credit_hold_status IS NULL
   FOR SHARE NOWAIT)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold receipt unavailable'; END IF;
 IF hookstride_data.versioned_inbound_reference_mode(scope_row) THEN
   reference_destination:=hookstride_data.versioned_inbound_reference_destination(scope_row,original);
   expected_destinations:=CASE WHEN reference_destination IS NULL THEN '{}'::uuid[]
                           ELSE ARRAY[reference_destination] END;
 ELSE
 PERFORM 1 FROM public.ingress_eventroute r JOIN public.webhooks_endpoint e ON e.id=r.endpoint_id
 WHERE r.source_id=requested_source AND r.is_active FOR SHARE OF r,e NOWAIT;
 IF EXISTS(SELECT FROM public.ingress_eventroute r JOIN public.webhooks_endpoint e ON e.id=r.endpoint_id
   WHERE r.source_id=requested_source AND r.is_active
     AND e.project_id<>tenant)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold route unavailable'; END IF;
 SELECT coalesce(array_agg(DISTINCT r.endpoint_id ORDER BY r.endpoint_id),'{}'::uuid[])
 INTO expected_destinations FROM public.ingress_eventroute r
 JOIN public.webhooks_endpoint e ON e.id=r.endpoint_id AND e.project_id=tenant AND e.is_active
 WHERE r.source_id=requested_source AND r.is_active
   AND hookstride_data.versioned_inbound_route_matches(r,original,verified_type,
       hookstride_data.versioned_inbound_paid_route(scope_row));
 END IF;
 IF expected_destinations IS DISTINCT FROM ARRAY(SELECT id FROM unnest(requested_destinations) item(id) ORDER BY id)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound held route set differs'; END IF;
 FOREACH destination IN ARRAY requested_destinations LOOP
   SELECT d.transport INTO queue_kind FROM hookstride_data.destinations d
   JOIN public.webhooks_endpoint e ON e.id=d.id AND e.project_id=d.project_id
   WHERE d.project_id=tenant AND d.id=destination AND d.active AND e.is_active
     AND d.transport=e.transport AND d.transport IN('http','polling') FOR SHARE OF d,e NOWAIT;
   IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound held destination unavailable'; END IF;
   IF queue_kind='polling' THEN
     PERFORM hookstride_data.assert_event_plan_polling(tenant,destination,target,manifest,true);
   END IF;
 END LOOP;
 IF priority_wait AND hookstride_data.event_plan_older_hold_waiting(scope_row.workspace_id,target,manifest) THEN
   exhausted:=true;
 ELSIF hookstride_data.versioned_hold_uses_custom(scope_row.workspace_id) THEN
   EXECUTE 'SELECT NOT hookstride_data.custom_hold_affordable($1,$2,$3,$4,$5)'
     INTO exhausted USING scope_row.workspace_id,tenant,target,manifest,greatest(1,(raw_bytes+65535)/65536)::integer;
 ELSE
   BEGIN
     PERFORM hookstride_data.event_plan_meter_debit(scope_row.workspace_id,target,tenant,gen_random_uuid(),
       'inbound',raw_bytes,encode(fingerprint,'hex'));
     RAISE EXCEPTION USING ERRCODE='HSH01',MESSAGE='inbound held work can be funded';
   EXCEPTION WHEN SQLSTATE 'HS429' THEN exhausted:=true;
   END;
 END IF;
 IF NOT exhausted THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold is not exhausted'; END IF;
 SELECT * INTO capacity FROM hookstride_data.credit_hold_runtime WHERE singleton FOR UPDATE NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HS429',MESSAGE='hold capacity unavailable'; END IF;
 SELECT coalesce(sum(items),0) total_items,coalesce(sum(stored_bytes),0) total_bytes INTO totals
 FROM (
   SELECT items,stored_bytes FROM hookstride_data.credit_holds
    WHERE workspace_id=scope_row.workspace_id AND state='held'
   UNION ALL
   SELECT items,stored_bytes FROM hookstride_data.event_plan_holds
    WHERE workspace_id=scope_row.workspace_id AND state='held'
 ) active_holds;
 -- Conservative physical storage, including canonical payload copies and
 -- receipt overhead. A zero-destination notification consumes one slot.
 storage_bytes:=physical_items*(greatest(raw_bytes,octet_length(original::text))
                 +pg_column_size(original)+512)+octet_length(external_key)+128;
 IF storage_bytes>16777216 OR physical_items>capacity.workspace_items-totals.total_items
    OR storage_bytes>capacity.workspace_bytes-totals.total_bytes
    OR physical_items>capacity.fleet_items-capacity.active_items
    OR storage_bytes>capacity.fleet_bytes-capacity.active_bytes
 THEN RAISE EXCEPTION USING ERRCODE='HS430',MESSAGE='versioned hold buffer full'; END IF;
 PERFORM hookstride_data.event_plan_hold_authority(scope_row.workspace_id,tenant,target,manifest);
 PERFORM hookstride_data.event_plan_hold_worker_pin(target,manifest);
 IF priority_wait AND NOT hookstride_data.event_plan_older_hold_waiting(scope_row.workspace_id,target,manifest)
 THEN RAISE EXCEPTION USING ERRCODE='HS429',MESSAGE='older hold changed; retry'; END IF;
 now_at:=clock_timestamp(); deadline:=now_at+interval '24 hours'; h_id:=gen_random_uuid();
 INSERT INTO hookstride_data.event_plan_holds(
   id,workspace_id,project_id,target_id,runtime_manifest_digest,hold_kind,
   inbound_receipt_id,inbound_source_id,inbound_raw_bytes,inbound_routed,inbound_event_type,
   receipt_scope,receipt_key,fingerprint,items,stored_bytes,accepted_at,expires_at)
 VALUES(h_id,scope_row.workspace_id,tenant,target,manifest,'inbound',receipt,requested_source,
   raw_bytes,n,verified_type,'inbound:'||requested_source::text,external_key,fingerprint,
   physical_items,storage_bytes,now_at,deadline);
 INSERT INTO hookstride_data.event_plan_hold_schedule(hold_id,next_check_at) VALUES(h_id,now_at);
 FOREACH destination IN ARRAY requested_destinations LOOP
   event_id:=gen_random_uuid();
   INSERT INTO hookstride_data.events(id,project_id,destination_id,event_type,payload,status,
     created_at,idempotency_key,source_id,credit_hold_expires_at,versioned_hold_id)
   VALUES(event_id,tenant,destination,verified_type,original,'held_for_credits',
     now_at,'inbound:'||receipt::text,requested_source,deadline,h_id);
   SELECT d.transport INTO queue_kind FROM hookstride_data.destinations d
   WHERE d.project_id=tenant AND d.id=destination;
   INSERT INTO hookstride_data.event_plan_hold_items(hold_id,event_id,destination_id,queue_kind,raw_bytes,body_digest)
   VALUES(h_id,event_id,destination,queue_kind,raw_bytes,sha256(convert_to(original::text,'UTF8')));
 END LOOP;
 UPDATE hookstride_data.inbound_receipts r SET versioned_hold_id=h_id,
   credit_hold_status='held_for_credits',credit_hold_expires_at=deadline
 WHERE r.id=receipt AND r.project_id=tenant AND r.source_id=requested_source
   AND r.versioned_acceptance_xid=pg_current_xact_id() AND r.versioned_hold_id IS NULL;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold receipt unavailable'; END IF;
 UPDATE hookstride_data.credit_hold_runtime SET active_items=active_items+physical_items,
   active_bytes=active_bytes+storage_bytes WHERE singleton;
 IF NOT hookstride_data.event_plan_inbound_hold_eligible(h_id)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold source changed'; END IF;
 PERFORM hookstride_data.event_plan_hold_worker_pin(target,manifest);
 RETURN jsonb_build_object('id',receipt,'event_type',verified_type,'routed',n,'duplicate',false,
   'status','held_for_credits','credit_hold_expires_at',deadline);
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_hold_inbound(uuid,uuid,uuid,text,uuid,bytea,text,text,text,uuid[],boolean)
 FROM PUBLIC;

CREATE FUNCTION hookstride_data.finalize_event_plan_inbound_hold(requested_hold uuid,release_funded boolean)
RETURNS text LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
DECLARE h hookstride_data.event_plan_holds%ROWTYPE; item record; final_state text;
 charged record; locked_count integer:=0; custom_funded boolean:=false;
BEGIN
 SELECT * INTO h FROM hookstride_data.event_plan_holds WHERE id=requested_hold AND hold_kind='inbound';
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold unavailable'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||h.workspace_id::text,0));
 SELECT * INTO h FROM hookstride_data.event_plan_holds WHERE id=requested_hold FOR UPDATE NOWAIT;
 IF h.state<>'held' THEN RETURN h.state; END IF;
 PERFORM hookstride_data.event_plan_hold_worker_pin(h.target_id,h.runtime_manifest_digest);
 IF clock_timestamp()>=h.expires_at THEN final_state:='expired';
 ELSIF NOT release_funded THEN RETURN 'held';
 ELSE
   IF hookstride_data.event_plan_prior_hold_waiting(
      h.workspace_id,h.target_id,h.runtime_manifest_digest,h.accepted_at,h.id) THEN
     RAISE EXCEPTION USING ERRCODE='HS429',MESSAGE='older held events have funding priority'; END IF;
   IF NOT hookstride_data.event_plan_inbound_hold_eligible(h.id)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold source unavailable'; END IF;
   PERFORM hookstride_data.event_plan_hold_authority(h.workspace_id,h.project_id,h.target_id,h.runtime_manifest_digest);
   custom_funded:=hookstride_data.versioned_hold_uses_custom(h.workspace_id);
   FOR item IN SELECT i.*,e.payload FROM hookstride_data.event_plan_hold_items i
     JOIN hookstride_data.events e ON e.id=i.event_id AND e.project_id=h.project_id
       AND e.destination_id=i.destination_id AND e.versioned_hold_id=h.id
     JOIN hookstride_data.destinations d ON d.id=e.destination_id AND d.project_id=e.project_id
     JOIN public.webhooks_endpoint p ON p.id=d.id AND p.project_id=d.project_id
     WHERE i.hold_id=h.id AND e.status='held_for_credits' AND e.source_id=h.inbound_source_id
       AND d.active AND p.is_active AND d.transport=i.queue_kind AND p.transport=i.queue_kind
     ORDER BY i.destination_id FOR SHARE OF d,p NOWAIT FOR UPDATE OF e NOWAIT
   LOOP
     locked_count:=locked_count+1;
     IF sha256(convert_to(item.payload::text,'UTF8'))<>item.body_digest
     THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound held payload differs'; END IF;
     IF item.queue_kind='polling' THEN
       PERFORM hookstride_data.assert_event_plan_polling(
         h.project_id,item.destination_id,h.target_id,h.runtime_manifest_digest,true);
       PERFORM 1 FROM hookstride_data.polling_streams
       WHERE project_id=h.project_id AND destination_id=item.destination_id FOR UPDATE NOWAIT;
       IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound held polling stream unavailable'; END IF;
     END IF;
   END LOOP;
   IF locked_count<>h.inbound_routed THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound held destination count differs'; END IF;
   IF custom_funded THEN
     EXECUTE 'SELECT hookstride_data.custom_debit_held_inbound($1)' USING h.id;
   ELSE
     PERFORM hookstride_data.event_plan_lock_retention_plan(h.workspace_id,h.target_id);
     SELECT * INTO charged FROM hookstride_data.event_plan_meter_debit(
       h.workspace_id,h.target_id,h.project_id,h.inbound_receipt_id,'inbound',
       h.inbound_raw_bytes,encode(h.fingerprint,'hex'));
     IF NOT FOUND OR charged.duplicate THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold debit unavailable'; END IF;
   END IF;
   IF clock_timestamp()>=h.expires_at OR NOT hookstride_data.event_plan_inbound_hold_eligible(h.id)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold source changed during funding'; END IF;
   final_state:='released';
 END IF;
 UPDATE hookstride_data.event_plan_holds SET state=final_state,finalized_at=clock_timestamp(),
   transition_xid=pg_current_xact_id() WHERE id=h.id;
 UPDATE hookstride_data.events SET status=CASE final_state WHEN 'released' THEN 'pending' ELSE 'expired_for_credits' END,
   payload=CASE final_state WHEN 'released' THEN payload ELSE 'null'::jsonb END
 WHERE project_id=h.project_id AND versioned_hold_id=h.id AND status='held_for_credits';
 GET DIAGNOSTICS locked_count=ROW_COUNT;
 IF locked_count<>h.inbound_routed THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold event transition differs'; END IF;
 IF final_state='released' THEN
   INSERT INTO hookstride_data.delivery_outbox(event_id,scope_project,scope_destination)
   SELECT i.event_id,h.project_id,i.destination_id FROM hookstride_data.event_plan_hold_items i
   WHERE i.hold_id=h.id AND i.queue_kind='http';
   FOR item IN SELECT i.* FROM hookstride_data.event_plan_hold_items i WHERE i.hold_id=h.id
       AND i.queue_kind='polling' ORDER BY i.destination_id LOOP
     IF hookstride_data.publish_polling_item(h.project_id,item.destination_id,item.event_id)<=0
     THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound held polling position unavailable'; END IF;
     PERFORM hookstride_data.assert_event_plan_polling(
       h.project_id,item.destination_id,h.target_id,h.runtime_manifest_digest,true);
   END LOOP;
   IF NOT custom_funded THEN PERFORM hookstride_data.record_event_plan_inbound_held_retention(h.id); END IF;
 END IF;
 UPDATE hookstride_data.inbound_receipts SET credit_hold_status=CASE final_state
    WHEN 'released' THEN 'released' ELSE 'expired_for_credits' END
 WHERE project_id=h.project_id AND source_id=h.inbound_source_id AND id=h.inbound_receipt_id
   AND versioned_hold_id=h.id AND credit_hold_status='held_for_credits';
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold receipt transition unavailable'; END IF;
 UPDATE hookstride_data.credit_hold_runtime SET active_items=active_items-h.items,
   active_bytes=active_bytes-h.stored_bytes WHERE singleton
   AND active_items>=h.items AND active_bytes>=h.stored_bytes;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold capacity differs'; END IF;
 IF final_state='released' THEN
   IF clock_timestamp()>=h.expires_at THEN
     RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold expired before commit'; END IF;
   IF (hookstride_data.event_plan_inbound_scope(
       h.inbound_source_id,h.project_id,h.target_id,h.runtime_manifest_digest)).source_id IS NULL
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold source changed before commit'; END IF;
   PERFORM hookstride_data.event_plan_hold_authority(h.workspace_id,h.project_id,h.target_id,h.runtime_manifest_digest);
   FOR item IN SELECT i.destination_id FROM hookstride_data.event_plan_hold_items i
      WHERE i.hold_id=h.id AND i.queue_kind='polling' LOOP
     PERFORM hookstride_data.assert_event_plan_polling(
       h.project_id,item.destination_id,h.target_id,h.runtime_manifest_digest,true);
   END LOOP;
 END IF;
 PERFORM hookstride_data.event_plan_hold_worker_pin(h.target_id,h.runtime_manifest_digest);
 RETURN final_state;
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.finalize_event_plan_inbound_hold(uuid,boolean) FROM PUBLIC;

DO $acl$
DECLARE owner_id oid; object_id oid; candidate record;
BEGIN
 SELECT oid INTO owner_id FROM pg_roles WHERE rolname=current_user;
 IF current_user<>session_user OR (SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')<>owner_id
    OR EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
       WHERE d.defaclrole=owner_id AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
         AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_id)
 THEN RAISE insufficient_privilege USING MESSAGE='inbound hold ownership unavailable'; END IF;
 FOREACH object_id IN ARRAY ARRAY[
   'hookstride_data.guard_versioned_inbound_held_receipt()'::regprocedure::oid,
   'hookstride_data.verify_event_plan_inbound_hold_transition(uuid)'::regprocedure::oid,
   'hookstride_data.event_plan_inbound_hold_eligible(uuid)'::regprocedure::oid,
   'hookstride_data.event_plan_hold_inbound(uuid,uuid,uuid,text,uuid,bytea,text,text,text,uuid[],boolean)'::regprocedure::oid,
   'hookstride_data.finalize_event_plan_inbound_hold(uuid,boolean)'::regprocedure::oid
 ] LOOP
   IF (SELECT proowner FROM pg_proc WHERE oid=object_id)<>owner_id
      OR (SELECT prosecdef FROM pg_proc WHERE oid=object_id)
      OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
        WHERE p.oid=object_id AND a.grantee<>owner_id)
   THEN RAISE insufficient_privilege USING MESSAGE='inbound hold function authority unavailable'; END IF;
   FOR candidate IN SELECT oid FROM pg_roles WHERE oid<>owner_id AND NOT rolsuper
     AND rolname NOT IN('pg_read_all_data','pg_write_all_data') LOOP
     IF has_function_privilege(candidate.oid,object_id,'EXECUTE')
       OR pg_has_role(candidate.oid,owner_id,'MEMBER')
     THEN RAISE insufficient_privilege USING MESSAGE='inbound hold role access unavailable'; END IF;
   END LOOP;
 END LOOP;
END;
$acl$;

