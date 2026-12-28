-- Review-only EventPlan outbound hold lifecycle. No installer, grant, or live worker.
-- Existing legacy holds and the paid meter remain separate.
CREATE TABLE hookstride_data.event_plan_hold_runtime(
 singleton boolean PRIMARY KEY CHECK(singleton),
 target_id uuid NOT NULL,
 worker_login_oid oid NOT NULL,
 runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest ~ '^[a-f0-9]{64}$'),
 worker_until timestamptz NOT NULL CHECK(isfinite(worker_until)),
 commissioning_until timestamptz NOT NULL CHECK(isfinite(commissioning_until)),
 CHECK(worker_until<=commissioning_until)
);
CREATE TABLE hookstride_data.event_plan_holds(
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 workspace_id uuid NOT NULL,
 project_id uuid NOT NULL,
 target_id uuid NOT NULL,
 runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest ~ '^[a-f0-9]{64}$'),
 hold_kind text NOT NULL DEFAULT 'outbound' CHECK(hold_kind IN('outbound','inbound')),
 inbound_receipt_id uuid UNIQUE,
 inbound_source_id uuid,
 inbound_raw_bytes integer,
 inbound_routed smallint,
 inbound_event_type text,
 receipt_scope text NOT NULL,
 receipt_key text NOT NULL CHECK(char_length(receipt_key) BETWEEN 1 AND 255),
 fingerprint bytea NOT NULL CHECK(octet_length(fingerprint)=32),
 items smallint NOT NULL CHECK(items BETWEEN 1 AND 25),
 stored_bytes bigint NOT NULL CHECK(stored_bytes BETWEEN 1 AND 16777216),
 accepted_at timestamptz NOT NULL CHECK(isfinite(accepted_at)),
 expires_at timestamptz NOT NULL CHECK(expires_at=accepted_at+interval '24 hours'),
 state text NOT NULL DEFAULT 'held' CHECK(state IN('held','released','expired')),
 finalized_at timestamptz,
 transition_xid xid8,
 creation_xid xid8 NOT NULL DEFAULT pg_current_xact_id(),
 CHECK((state='held')=(finalized_at IS NULL)),
 CHECK((state='held')=(transition_xid IS NULL)),
 CHECK((hold_kind='outbound' AND inbound_receipt_id IS NULL AND inbound_source_id IS NULL
          AND inbound_raw_bytes IS NULL AND inbound_routed IS NULL AND inbound_event_type IS NULL)
       OR (hold_kind='inbound' AND inbound_receipt_id IS NOT NULL AND inbound_source_id IS NOT NULL
          AND inbound_raw_bytes IS NOT NULL AND inbound_raw_bytes BETWEEN 1 AND 262144
          AND inbound_routed IS NOT NULL AND inbound_routed BETWEEN 0 AND 25
          AND inbound_event_type IS NOT NULL AND inbound_event_type COLLATE "C" ~ '^[ -~]{1,160}$'
          AND items=greatest(1,inbound_routed) AND receipt_scope='inbound:'||inbound_source_id::text)),
 UNIQUE(project_id,receipt_scope,receipt_key)
);
CREATE INDEX event_plan_holds_active_workspace ON hookstride_data.event_plan_holds(workspace_id)
 WHERE state='held';
CREATE INDEX event_plan_holds_active_expiry ON hookstride_data.event_plan_holds(expires_at,id)
 WHERE state='held';
CREATE TABLE hookstride_data.event_plan_hold_schedule(
 hold_id uuid PRIMARY KEY REFERENCES hookstride_data.event_plan_holds(id),
 next_check_at timestamptz NOT NULL CHECK(isfinite(next_check_at))
);
CREATE INDEX event_plan_hold_schedule_due ON hookstride_data.event_plan_hold_schedule(next_check_at,hold_id);
CREATE TABLE hookstride_data.event_plan_hold_items(
 hold_id uuid NOT NULL REFERENCES hookstride_data.event_plan_holds(id) ON DELETE RESTRICT,
 event_id uuid PRIMARY KEY,
 destination_id uuid NOT NULL,
 queue_kind text NOT NULL DEFAULT 'http' CHECK(queue_kind IN('http','polling')),
 raw_bytes integer NOT NULL CHECK(raw_bytes BETWEEN 1 AND 262144),
 body_digest bytea NOT NULL CHECK(octet_length(body_digest)=32),
 UNIQUE(hold_id,destination_id)
);
ALTER TABLE hookstride_data.events ADD COLUMN versioned_hold_id uuid;
REVOKE ALL ON TABLE hookstride_data.event_plan_hold_runtime,hookstride_data.event_plan_holds,
 hookstride_data.event_plan_hold_items,hookstride_data.event_plan_hold_schedule FROM PUBLIC;

-- Shared hold eligibility chooses one current versioned financial family.
CREATE FUNCTION hookstride_data.versioned_hold_uses_custom(owner_id uuid)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
DECLARE custom_live boolean:=false; event_plan_live boolean;
BEGIN
 IF to_regclass('hookstride_data.custom_period_grants') IS NOT NULL THEN
    EXECUTE 'SELECT EXISTS(SELECT FROM hookstride_data.custom_period_grants
         WHERE workspace_id=$1 AND sealed_at IS NULL)' INTO custom_live USING owner_id;
 END IF;
 SELECT EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots WHERE workspace_id=owner_id AND sealed_at IS NULL)
 INTO event_plan_live;
 IF custom_live=event_plan_live THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='hold exclusive current authority unavailable'; END IF;
 RETURN custom_live;
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_hold_uses_custom(uuid) FROM PUBLIC;
CREATE FUNCTION hookstride_data.event_plan_hold_authority(owner_id uuid,tenant uuid,target uuid,manifest text)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
DECLARE pinned hookstride_data.event_plan_meter_lots%ROWTYPE; eligible boolean:=false;
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||owner_id::text,0));
 IF hookstride_data.versioned_hold_uses_custom(owner_id) THEN
    IF to_regprocedure('hookstride_data.custom_hold_grant(uuid,uuid,uuid,text)') IS NULL THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom hold contract unavailable'; END IF;
    EXECUTE 'SELECT hookstride_data.custom_hold_grant($1,$2,$3,$4)' USING owner_id,tenant,target,manifest;
    RETURN;
 END IF;
 IF target IS DISTINCT FROM (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
    OR hookstride_data.event_plan_meter_conflicting_grant(owner_id)
    OR EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots l
        WHERE l.workspace_id=owner_id AND l.sealed_at IS NULL
          AND (l.target_id<>target OR l.runtime_manifest_digest<>manifest)) THEN
  RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='hold authority unavailable';
 END IF;
 PERFORM 1 FROM hookstride_data.workspace_intake_projects b
 JOIN hookstride_data.projects p ON p.id=b.project_id
 JOIN public.webhooks_project s ON s.id=p.id AND s.account_id=b.workspace_id
 JOIN public.webhooks_account a ON a.id=s.account_id
 WHERE b.workspace_id=owner_id AND b.project_id=tenant AND p.active AND s.is_active
   AND a.is_active AND p.environment='production' AND s.environment='production'
   AND p.config_expires_at>clock_timestamp()
 FOR SHARE OF b,p,s,a NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='hold project unavailable'; END IF;
 FOR pinned IN SELECT l.* FROM hookstride_data.event_plan_meter_lots l
 JOIN hookstride_data.event_plan_meter_current_projects p ON p.lot_id=l.lot_id
    AND p.workspace_id=l.workspace_id
 WHERE l.workspace_id=owner_id AND l.target_id=target AND p.project_id=tenant
   AND l.runtime_manifest_digest=manifest AND l.sealed_at IS NULL
   AND l.published_at=l.activated_at AND l.activated_at<=clock_timestamp()
   AND l.authority_until>clock_timestamp()
   AND (l.period_ends_at IS NULL OR l.period_ends_at>clock_timestamp())
 ORDER BY l.lot_id LIMIT 64 FOR SHARE OF l,p NOWAIT
 LOOP
   IF hookstride_data.event_plan_meter_source_matches(pinned)
      AND hookstride_data.event_plan_meter_current_scope_matches(pinned.lot_id,owner_id,target)
   THEN eligible:=true; EXIT; END IF;
 END LOOP;
 IF NOT eligible THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='hold financial authority unavailable'; END IF;
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_hold_authority(uuid,uuid,uuid,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_event_plan_hold_rows()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
BEGIN
 IF TG_TABLE_NAME='event_plan_hold_items' THEN
  IF TG_OP<>'INSERT' OR NOT EXISTS(SELECT FROM hookstride_data.event_plan_holds h
    WHERE h.id=NEW.hold_id AND h.state='held' AND h.creation_xid=pg_current_xact_id()) THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='hold item immutable';
  END IF;
  RETURN NEW;
 END IF;
 IF TG_OP='DELETE' THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='hold lineage immutable'; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.state<>'held' OR NEW.creation_xid<>pg_current_xact_id() THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='hold creation unavailable';
  END IF;
 ELSE
  IF OLD.state<>'held' OR NEW.state NOT IN('released','expired')
    OR NEW.transition_xid IS DISTINCT FROM pg_current_xact_id()
    OR NEW.finalized_at IS NULL
    OR (NEW.id,NEW.workspace_id,NEW.project_id,NEW.target_id,NEW.runtime_manifest_digest,
        NEW.hold_kind,NEW.inbound_receipt_id,NEW.inbound_source_id,NEW.inbound_raw_bytes,
        NEW.inbound_routed,NEW.inbound_event_type,
        NEW.receipt_scope,NEW.receipt_key,NEW.fingerprint,NEW.items,NEW.stored_bytes,
        NEW.accepted_at,NEW.expires_at,NEW.creation_xid) IS DISTINCT FROM
       (OLD.id,OLD.workspace_id,OLD.project_id,OLD.target_id,OLD.runtime_manifest_digest,
        OLD.hold_kind,OLD.inbound_receipt_id,OLD.inbound_source_id,OLD.inbound_raw_bytes,
        OLD.inbound_routed,OLD.inbound_event_type,
        OLD.receipt_scope,OLD.receipt_key,OLD.fingerprint,OLD.items,OLD.stored_bytes,
        OLD.accepted_at,OLD.expires_at,OLD.creation_xid)
    OR (NEW.state='released' AND (NEW.finalized_at>=NEW.expires_at OR clock_timestamp()>=NEW.expires_at))
    OR (NEW.state='expired' AND (NEW.finalized_at<NEW.expires_at OR clock_timestamp()<NEW.expires_at))
  THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='hold transition unavailable'; END IF;
 END IF;
 RETURN NEW;
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.guard_event_plan_hold_rows() FROM PUBLIC;
CREATE TRIGGER event_plan_hold_row_guard BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.event_plan_holds FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_event_plan_hold_rows();
CREATE TRIGGER event_plan_hold_item_guard BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.event_plan_hold_items FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_event_plan_hold_rows();

CREATE FUNCTION hookstride_data.verify_event_plan_hold_transition()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
DECLARE h hookstride_data.event_plan_holds%ROWTYPE; expected_status text; custom_proved boolean:=false;
BEGIN
 SELECT * INTO h FROM hookstride_data.event_plan_holds WHERE id=NEW.id;
 IF FOUND AND h.hold_kind='inbound' THEN
   PERFORM hookstride_data.verify_event_plan_inbound_hold_transition(h.id);
   RETURN NULL;
 END IF;
 IF FOUND AND to_regprocedure('hookstride_data.custom_hold_transition_verified(uuid)') IS NOT NULL THEN
   EXECUTE 'SELECT hookstride_data.custom_hold_transition_verified($1)' INTO custom_proved USING h.id;
 END IF;
 expected_status:=CASE h.state WHEN 'held' THEN 'held_for_credits'
   WHEN 'released' THEN 'pending' ELSE 'expired_for_credits' END;
 IF NOT FOUND OR (SELECT count(*) FROM hookstride_data.event_plan_hold_items i WHERE i.hold_id=h.id)<>h.items
    OR NOT EXISTS(SELECT FROM hookstride_data.acceptance_receipts r
     WHERE (r.project_id,r.scope,r.idempotency_key,r.fingerprint)=
       (h.project_id,h.receipt_scope,h.receipt_key,h.fingerprint)
       AND r.versioned_acceptance_xid=h.creation_xid
       AND jsonb_typeof(r.result)='array' AND jsonb_array_length(r.result)=h.items)
    OR EXISTS(
      SELECT FROM hookstride_data.event_plan_hold_items i
      LEFT JOIN hookstride_data.events e ON e.id=i.event_id
      LEFT JOIN hookstride_data.delivery_outbox o ON o.event_id=e.id
      LEFT JOIN hookstride_data.polling_items pull ON pull.event_id=e.id
      LEFT JOIN hookstride_data.event_plan_funded_retention f ON f.event_id=e.id
      LEFT JOIN hookstride_data.event_plan_meter_receipts m ON m.workspace_id=h.workspace_id
        AND m.project_id=h.project_id AND m.receipt_id=i.event_id
      WHERE i.hold_id=h.id AND (
       e.id IS NULL OR e.project_id<>h.project_id OR e.destination_id<>i.destination_id
       OR e.versioned_hold_id IS DISTINCT FROM h.id OR e.versioned_acceptance_xid IS DISTINCT FROM h.creation_xid
       OR e.status<>expected_status OR e.credit_hold_expires_at IS DISTINCT FROM h.expires_at
       OR (SELECT count(*) FROM hookstride_data.acceptance_receipts r
           CROSS JOIN LATERAL jsonb_array_elements(r.result) item
           WHERE (r.project_id,r.scope,r.idempotency_key)=(h.project_id,h.receipt_scope,h.receipt_key)
             AND item->>'id'=i.event_id::text AND item->>'endpoint'=i.destination_id::text
             AND item->>'event_type'=e.event_type AND item->>'status'=expected_status)<>1
       OR (h.state='held' AND (f.event_id IS NOT NULL OR o.event_id IS NOT NULL OR pull.event_id IS NOT NULL OR m.receipt_id IS NOT NULL
           OR sha256(convert_to(e.payload::text,'UTF8'))<>i.body_digest))
       OR (h.state='expired' AND (f.event_id IS NOT NULL OR o.event_id IS NOT NULL OR pull.event_id IS NOT NULL OR m.receipt_id IS NOT NULL OR e.payload<>'null'::jsonb))
       OR (h.state='released' AND custom_proved AND (m.receipt_id IS NOT NULL OR f.event_id IS NOT NULL))
       OR (h.state='released' AND NOT custom_proved AND (m.receipt_id IS NULL OR f.event_id IS NULL
         OR f.acceptance_xid IS DISTINCT FROM h.transition_xid OR f.project_id IS DISTINCT FROM h.project_id
         OR f.workspace_id IS DISTINCT FROM h.workspace_id OR f.target_id IS DISTINCT FROM h.target_id
         OR f.queue_kind IS DISTINCT FROM i.queue_kind
         OR m.versioned_acceptance_xid IS DISTINCT FROM h.transition_xid
         OR (i.queue_kind='http' AND (o.event_id IS NULL OR pull.event_id IS NOT NULL
              OR o.versioned_acceptance_xid IS DISTINCT FROM h.transition_xid
              OR o.scope_project IS DISTINCT FROM h.project_id
              OR o.scope_destination IS DISTINCT FROM i.destination_id))
         OR (i.queue_kind='polling' AND (pull.event_id IS NULL OR o.event_id IS NOT NULL
              OR pull.versioned_acceptance_xid IS DISTINCT FROM h.transition_xid
              OR pull.project_id IS DISTINCT FROM h.project_id
              OR pull.destination_id IS DISTINCT FROM i.destination_id))
         OR m.target_id IS DISTINCT FROM h.target_id OR m.kind<>'outbound' OR m.payload_bytes<>i.raw_bytes
         OR m.fingerprint_sha256<>encode(sha256(h.fingerprint||convert_to(i.destination_id::text,'UTF8')),'hex')
         OR sha256(convert_to(e.payload::text,'UTF8'))<>i.body_digest))
      )
    )
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='hold lacks exact receipt and transition evidence'; END IF;
 RETURN NULL;
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.verify_event_plan_hold_transition() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER event_plan_hold_transition_witness AFTER INSERT OR UPDATE
 ON hookstride_data.event_plan_holds DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.verify_event_plan_hold_transition();

-- Held event rows cannot be queued, edited or removed outside the exact
-- held transition. Funded rows return to normal delivery lifecycle after commit.
CREATE FUNCTION hookstride_data.guard_event_plan_held_event()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $hold$
DECLARE h hookstride_data.event_plan_holds%ROWTYPE;
BEGIN
 IF TG_OP='INSERT' THEN
  IF NEW.versioned_hold_id IS NOT NULL AND NOT EXISTS(
    SELECT FROM hookstride_data.event_plan_holds q WHERE q.id=NEW.versioned_hold_id
      AND q.project_id=NEW.project_id AND q.state='held' AND q.creation_xid=pg_current_xact_id()
  ) THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='hold event creation unavailable'; END IF;
  RETURN NEW;
 END IF;
 IF OLD.versioned_hold_id IS NULL THEN
  IF TG_OP='UPDATE' AND NEW.versioned_hold_id IS NOT NULL THEN
    RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='hold lineage immutable';
  END IF;
  IF TG_OP='DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
 END IF;
 SELECT * INTO h FROM hookstride_data.event_plan_holds WHERE id=OLD.versioned_hold_id
   AND project_id=OLD.project_id;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='hold lineage unavailable'; END IF;
 IF h.state='held' THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='unfunded hold immutable'; END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 IF NEW.versioned_hold_id IS DISTINCT FROM OLD.versioned_hold_id
    OR (h.state='expired' AND (NEW.payload<>'null'::jsonb OR NEW.status<>'expired_for_credits')) THEN
    RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='hold lineage immutable';
 END IF;
 RETURN NEW;
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.guard_event_plan_held_event() FROM PUBLIC;
CREATE TRIGGER guard_event_plan_held_event BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.events FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_event_plan_held_event();

CREATE FUNCTION hookstride_data.event_plan_hold_worker_role(caller oid)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
DECLARE allowed oid[]:=ARRAY[
 'hookstride_data.process_event_plan_hold(uuid,uuid,boolean)'::regprocedure::oid,
 'hookstride_data.event_plan_hold_heartbeat(uuid,text)'::regprocedure::oid,
 'hookstride_data.event_plan_due_holds(uuid,text,integer,boolean)'::regprocedure::oid,
 'hookstride_data.event_plan_defer_hold(uuid,uuid)'::regprocedure::oid
];
BEGIN
 RETURN EXISTS(SELECT FROM pg_roles r WHERE r.oid=caller AND rolcanlogin AND NOT rolsuper
   AND NOT rolbypassrls AND NOT rolinherit AND NOT rolcreaterole AND NOT rolcreatedb
   AND NOT rolreplication AND (rolvaliduntil IS NULL OR rolvaliduntil>clock_timestamp()))
 AND NOT pg_has_role(caller,current_user::regrole::oid,'MEMBER')
 AND NOT pg_has_role(caller,'pg_read_all_data'::regrole::oid,'MEMBER')
 AND NOT pg_has_role(caller,'pg_write_all_data'::regrole::oid,'MEMBER')
 AND NOT EXISTS(SELECT FROM pg_auth_members WHERE member=caller OR roleid=caller)
 AND NOT has_database_privilege(caller,current_database(),'CREATE,CONNECT WITH GRANT OPTION,TEMP WITH GRANT OPTION')
 AND NOT EXISTS(SELECT FROM pg_namespace n WHERE n.nspname NOT IN('pg_catalog','information_schema')
   AND n.nspname !~ '^pg_(toast|temp)(_|$)'
   AND has_schema_privilege(caller,n.oid,'CREATE,USAGE WITH GRANT OPTION'))
 AND NOT EXISTS(SELECT FROM unnest(allowed) a(id) JOIN pg_proc p ON p.oid=a.id
   WHERE NOT p.prosecdef OR p.proowner<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
      OR NOT coalesce(p.proconfig @> ARRAY['search_path=pg_catalog'],false)
      OR NOT has_function_privilege(caller,a.id,'EXECUTE')
      OR has_function_privilege(caller,a.id,'EXECUTE WITH GRANT OPTION'))
 AND NOT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
   WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname !~ '^pg_(toast|temp)(_|$)' AND c.relkind IN('r','p','v','m','f')
       THEN has_table_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
         OR has_any_column_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,REFERENCES') ELSE false END)
 AND NOT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
   WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname !~ '^pg_(toast|temp)(_|$)' AND c.relkind='S'
       THEN has_sequence_privilege(caller,c.oid,'SELECT,USAGE,UPDATE') ELSE false END)
 AND NOT EXISTS(SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
   WHERE n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname !~ '^pg_(toast|temp)(_|$)'
     AND NOT p.oid=ANY(allowed)
     AND ((p.prosecdef AND has_function_privilege(caller,p.oid,'EXECUTE'))
       OR EXISTS(SELECT FROM aclexplode(p.proacl) a WHERE a.grantee=caller)));
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_hold_worker_role(oid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.event_plan_hold_worker_pin(target uuid,manifest text)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
BEGIN
 PERFORM 1 FROM hookstride_data.event_plan_hold_runtime r
 WHERE r.singleton AND r.target_id=target AND r.runtime_manifest_digest=manifest
   AND hookstride_data.event_plan_hold_worker_role(r.worker_login_oid)
   AND r.commissioning_until>clock_timestamp()
   AND r.worker_until>clock_timestamp() AND r.worker_until<=clock_timestamp()+interval '120 seconds'
 FOR SHARE NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HS429',MESSAGE='versioned hold worker unavailable'; END IF;
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_hold_worker_pin(uuid,text) FROM PUBLIC;

-- Earlier accepted, still-deliverable work reserves priority. Never block
-- already-funded delivery; stale/paused/deactivated holds cannot take priority.
-- Per-workspace physical bound is at most 1000 held destinations.
-- Dormant until the exact inbound hold adapter is installed. A valid
-- inbound hold cannot commit without the independent transition witness.
CREATE FUNCTION hookstride_data.event_plan_inbound_hold_eligible(requested_hold uuid)
RETURNS boolean LANGUAGE sql VOLATILE SET search_path=pg_catalog AS $hold$
 SELECT false
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_inbound_hold_eligible(uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.event_plan_prior_hold_waiting(owner_id uuid,target uuid,manifest text,before_at timestamptz,before_id uuid)
RETURNS boolean LANGUAGE sql VOLATILE SET search_path=pg_catalog AS $hold$
 SELECT EXISTS(
   SELECT FROM hookstride_data.event_plan_holds h
   JOIN public.webhooks_project s ON s.id=h.project_id AND s.account_id=h.workspace_id
   JOIN public.webhooks_account a ON a.id=s.account_id
   JOIN hookstride_data.projects p ON p.id=s.id
   JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=h.workspace_id
   WHERE h.workspace_id=owner_id AND h.target_id=target AND h.runtime_manifest_digest=manifest
     AND h.state='held' AND h.expires_at>clock_timestamp()
     AND (before_at IS NULL OR (h.accepted_at,h.id)<(before_at,before_id))
     AND (h.hold_kind='outbound' OR hookstride_data.event_plan_inbound_hold_eligible(h.id))
     AND a.is_active AND s.is_active AND p.active
     AND s.environment='production' AND p.environment='production' AND p.config_expires_at>clock_timestamp()
     AND NOT EXISTS(SELECT FROM hookstride_data.event_plan_hold_items i
       LEFT JOIN hookstride_data.destinations d ON d.id=i.destination_id AND d.project_id=h.project_id
       LEFT JOIN public.webhooks_endpoint e ON e.id=i.destination_id AND e.project_id=h.project_id
       WHERE i.hold_id=h.id AND (d.id IS NULL OR e.id IS NULL OR NOT d.active OR NOT e.is_active
         OR d.transport<>i.queue_kind OR e.transport<>i.queue_kind
         OR (i.queue_kind='polling' AND NOT EXISTS(
           SELECT FROM hookstride_data.event_plan_polling_projection q
           JOIN hookstride_data.polling_runtime_receipts r ON r.target_id=q.target_id AND r.login_oid=q.runtime_login_oid
           WHERE q.project_id=h.project_id AND q.workspace_id=h.workspace_id AND q.target_id=h.target_id
             AND q.runtime_manifest_digest=h.runtime_manifest_digest AND q.expires_at>clock_timestamp()
             AND q.source_fence_epoch=s.django_admission_epoch AND q.admission_epoch=p.polling_admission_epoch
             AND q.lease_epoch=p.polling_lease_epoch AND q.config_generation=p.config_generation
             AND r.protocol='lease_v1' AND r.expires_at>clock_timestamp()
             AND p.polling_versioned_target_id=q.target_id
             AND hookstride_data.event_plan_polling_login_exact(q.runtime_login_oid)))))
 )
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_prior_hold_waiting(uuid,uuid,text,timestamptz,uuid) FROM PUBLIC;

-- Only called inside the exact restricted acceptance after HS429 rollback.
-- Also proves insufficient current credits independently in a rolled-back
-- subtransaction, so a direct owner call cannot reserve funded work as held.
CREATE FUNCTION hookstride_data.event_plan_older_hold_waiting(owner_id uuid,target uuid,manifest text)
RETURNS boolean LANGUAGE sql VOLATILE SET search_path=pg_catalog AS $hold$
 SELECT hookstride_data.event_plan_prior_hold_waiting(owner_id,target,manifest,NULL,NULL)
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_older_hold_waiting(uuid,uuid,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.event_plan_hold_outbound(
 owner_id uuid,tenant uuid,target uuid,manifest text,scope text,request_key text,
 canonical_json text,raw_payloads jsonb, priority_wait boolean DEFAULT false
) RETURNS TABLE(result jsonb,accepted_at timestamptz)
LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
DECLARE
 input jsonb; item jsonb; raw text; destination uuid; fingerprint bytea; queue_kind text;
 hold_id uuid; now_at timestamptz; deadline timestamptz;
 receipt_key text; event_id uuid; output jsonb:='[]'::jsonb;
 n integer; storage_bytes bigint:=0; totals record; capacity hookstride_data.credit_hold_runtime%ROWTYPE;
 exhausted boolean:=false;
BEGIN
 PERFORM hookstride_data.event_plan_hold_authority(owner_id,tenant,target,manifest);
 PERFORM hookstride_data.event_plan_hold_worker_pin(target,manifest);
 IF canonical_json IS NULL OR octet_length(canonical_json)>25*(262144+1024)
    OR raw_payloads IS NULL OR jsonb_typeof(raw_payloads)<>'object'
    OR scope IS NULL OR request_key IS NULL OR char_length(request_key)>255 OR request_key<>btrim(request_key)
 THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid held event request'; END IF;
 input:=canonical_json::jsonb;
 IF jsonb_typeof(input)<>'array' THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid hold request'; END IF;
 n:=jsonb_array_length(input);
 IF n NOT BETWEEN 1 AND 25 OR (scope='fanout' AND (n<2 OR request_key=''))
    OR (scope<>'fanout' AND (n<>1 OR scope IS DISTINCT FROM input->0->>'endpoint'))
    OR (SELECT count(*) FROM jsonb_object_keys(raw_payloads))<>n
    OR (SELECT count(DISTINCT value->>'endpoint') FROM jsonb_array_elements(input))<>n
 THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid held destination set'; END IF;
 fingerprint:=sha256(convert_to(canonical_json,'UTF8'));
 FOR item IN SELECT value FROM jsonb_array_elements(input) ORDER BY value->>'endpoint' LOOP
   IF jsonb_typeof(item)<>'object' OR item->>'endpoint' IS NULL
      OR item->>'endpoint' !~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
      OR jsonb_typeof(item->'event_type') IS DISTINCT FROM 'string'
      OR (item->>'event_type') COLLATE "C" !~ '^[ -~]{1,160}$'
      OR NOT item ? 'payload' OR (SELECT count(*) FROM jsonb_object_keys(item))<>3
      OR jsonb_typeof(raw_payloads->(item->>'endpoint')) IS DISTINCT FROM 'string'
   THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid held payload'; END IF;
   raw:=raw_payloads->>(item->>'endpoint');
   IF octet_length(raw) NOT BETWEEN 1 AND 262144 OR raw::jsonb IS DISTINCT FROM item->'payload'
   THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid measured held payload'; END IF;
   destination:=(item->>'endpoint')::uuid;
   SELECT d.transport INTO queue_kind FROM hookstride_data.destinations d JOIN public.webhooks_endpoint e
     ON e.id=d.id AND e.project_id=d.project_id
     WHERE d.project_id=tenant AND d.id=destination AND d.active AND e.is_active
       AND d.transport=e.transport FOR SHARE OF d,e NOWAIT;
   IF NOT FOUND OR queue_kind NOT IN('http','polling')
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='held destination unavailable'; END IF;
   IF queue_kind='polling' THEN
     PERFORM hookstride_data.assert_event_plan_polling(tenant,destination,target,manifest,true);
   END IF;
   storage_bytes:=storage_bytes+greatest(octet_length(raw),octet_length(item::text))
     +pg_column_size(item)+512;
 END LOOP;
 IF priority_wait AND hookstride_data.event_plan_older_hold_waiting(owner_id,target,manifest) THEN
   exhausted:=true;
 ELSIF hookstride_data.versioned_hold_uses_custom(owner_id) THEN
   IF to_regprocedure('hookstride_data.custom_hold_affordable(uuid,uuid,uuid,text,integer)') IS NULL
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom hold affordability unavailable'; END IF;
   EXECUTE 'SELECT NOT hookstride_data.custom_hold_affordable($1,$2,$3,$4,$5)'
     INTO exhausted USING owner_id,tenant,target,manifest,
         (SELECT sum(greatest(1,(octet_length(value #>> '{}')+65535)/65536))::integer
          FROM jsonb_each(raw_payloads));
 ELSE
 BEGIN
   FOR item IN SELECT value FROM jsonb_array_elements(input) ORDER BY value->>'endpoint' LOOP
     PERFORM hookstride_data.event_plan_meter_debit(owner_id,target,tenant,gen_random_uuid(),'outbound',
       octet_length(raw_payloads->>(item->>'endpoint')),encode(sha256(fingerprint),'hex'));
   END LOOP;
   RAISE EXCEPTION USING ERRCODE='HSH01',MESSAGE='all held work can be funded';
 EXCEPTION WHEN SQLSTATE 'HS429' THEN exhausted:=true;
 END;
 END IF;
 IF NOT exhausted THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='hold is not exhausted'; END IF;
 -- The common legacy fleet capacity row serialises the physical shared budget.
 SELECT * INTO capacity FROM hookstride_data.credit_hold_runtime WHERE singleton FOR UPDATE NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HS429',MESSAGE='hold capacity unavailable'; END IF;
 SELECT coalesce(sum(items),0) total_items,coalesce(sum(stored_bytes),0) total_bytes INTO totals
 FROM (
   SELECT items,stored_bytes FROM hookstride_data.credit_holds WHERE workspace_id=owner_id AND state='held'
   UNION ALL
   SELECT items,stored_bytes FROM hookstride_data.event_plan_holds WHERE workspace_id=owner_id AND state='held'
 ) active_holds;
 storage_bytes:=storage_bytes+octet_length(request_key)+octet_length(scope);
 IF n>capacity.workspace_items-totals.total_items OR storage_bytes>capacity.workspace_bytes-totals.total_bytes
    OR n>capacity.fleet_items-capacity.active_items OR storage_bytes>capacity.fleet_bytes-capacity.active_bytes
 THEN RAISE EXCEPTION USING ERRCODE='HS430',MESSAGE='versioned hold buffer full'; END IF;
 PERFORM hookstride_data.event_plan_hold_authority(owner_id,tenant,target,manifest);
 PERFORM hookstride_data.event_plan_hold_worker_pin(target,manifest);
 IF priority_wait AND NOT hookstride_data.event_plan_older_hold_waiting(owner_id,target,manifest) THEN
   RAISE EXCEPTION USING ERRCODE='HS429',MESSAGE='older hold changed; retry';
 END IF;
 now_at:=clock_timestamp(); deadline:=now_at+interval '24 hours';
 hold_id:=gen_random_uuid();
 receipt_key:=CASE WHEN request_key='' THEN hold_id::text ELSE request_key END;
 IF request_key='' THEN scope:='versioned-held-outbound'; END IF;
 INSERT INTO hookstride_data.event_plan_holds(id,workspace_id,project_id,target_id,runtime_manifest_digest,
   receipt_scope,receipt_key,fingerprint,items,stored_bytes,accepted_at,expires_at)
 VALUES(hold_id,owner_id,tenant,target,manifest,scope,receipt_key,fingerprint,n,storage_bytes,now_at,deadline);
 INSERT INTO hookstride_data.event_plan_hold_schedule(hold_id,next_check_at) VALUES(hold_id,now_at);
 FOR item IN SELECT value FROM jsonb_array_elements(input) ORDER BY value->>'endpoint' LOOP
   destination:=(item->>'endpoint')::uuid; event_id:=gen_random_uuid();
   INSERT INTO hookstride_data.events(id,project_id,destination_id,event_type,payload,status,
     created_at,idempotency_key,credit_hold_expires_at,versioned_hold_id)
   VALUES(event_id,tenant,destination,item->>'event_type',item->'payload','held_for_credits',
     now_at,nullif(request_key,''),deadline,hold_id);
   SELECT d.transport INTO queue_kind FROM hookstride_data.destinations d WHERE d.project_id=tenant AND d.id=destination;
   INSERT INTO hookstride_data.event_plan_hold_items(hold_id,event_id,destination_id,queue_kind,raw_bytes,body_digest)
   VALUES(hold_id,event_id,destination,queue_kind,octet_length(raw_payloads->>destination::text),
     sha256(convert_to((item->'payload')::text,'UTF8')));
   output:=output||jsonb_build_array(jsonb_build_object('id',event_id,'endpoint',destination,
     'event_type',item->>'event_type','status','held_for_credits','credit_hold_expires_at',deadline));
 END LOOP;
 INSERT INTO hookstride_data.acceptance_receipts(project_id,scope,idempotency_key,fingerprint,result)
 VALUES(tenant,scope,receipt_key,fingerprint,output)
 ON CONFLICT ON CONSTRAINT acceptance_receipts_pkey DO UPDATE SET result=excluded.result
 WHERE acceptance_receipts.versioned_acceptance_xid=pg_current_xact_id()
   AND acceptance_receipts.fingerprint=excluded.fingerprint
   AND acceptance_receipts.result='[]'::jsonb;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HS409',MESSAGE='held receipt differs'; END IF;
 UPDATE hookstride_data.credit_hold_runtime SET active_items=active_items+n,
   active_bytes=active_bytes+storage_bytes WHERE singleton;
 PERFORM hookstride_data.event_plan_hold_authority(owner_id,tenant,target,manifest);
 PERFORM hookstride_data.event_plan_hold_worker_pin(target,manifest);
 RETURN QUERY SELECT output,now_at;
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_hold_outbound(uuid,uuid,uuid,text,text,text,text,jsonb,boolean) FROM PUBLIC;

-- Release never changes the accepted ID or stored measured size. All meter
-- parts, outbox rows, status and receipt transition are one DB transaction.
CREATE FUNCTION hookstride_data.event_plan_finalize_hold(requested_hold uuid,release_funded boolean)
RETURNS text LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
DECLARE h hookstride_data.event_plan_holds%ROWTYPE; item record; now_at timestamptz; final_state text;
 custom_funded boolean:=false;
BEGIN
 SELECT * INTO h FROM hookstride_data.event_plan_holds WHERE id=requested_hold;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='held receipt unavailable'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||h.workspace_id::text,0));
 SELECT * INTO h FROM hookstride_data.event_plan_holds WHERE id=requested_hold FOR UPDATE NOWAIT;
 IF h.state<>'held' THEN RETURN h.state; END IF;
 IF h.hold_kind='inbound' THEN
   RETURN hookstride_data.finalize_event_plan_inbound_hold(requested_hold,release_funded);
 END IF;
 now_at:=clock_timestamp();
 IF now_at>=h.expires_at THEN final_state:='expired';
 ELSIF NOT release_funded THEN RETURN 'held';
 ELSE
   IF hookstride_data.event_plan_prior_hold_waiting(
      h.workspace_id,h.target_id,h.runtime_manifest_digest,h.accepted_at,h.id) THEN
     RAISE EXCEPTION USING ERRCODE='HS429',MESSAGE='older held events have funding priority'; END IF;
   PERFORM hookstride_data.event_plan_hold_authority(h.workspace_id,h.project_id,h.target_id,h.runtime_manifest_digest);
   custom_funded:=hookstride_data.versioned_hold_uses_custom(h.workspace_id);
   PERFORM hookstride_data.event_plan_hold_worker_pin(h.target_id,h.runtime_manifest_digest);
   FOR item IN SELECT i.*,e.event_type,e.payload FROM hookstride_data.event_plan_hold_items i
     JOIN hookstride_data.events e ON e.id=i.event_id AND e.project_id=h.project_id
       AND e.destination_id=i.destination_id AND e.versioned_hold_id=h.id
     JOIN hookstride_data.destinations d ON d.id=e.destination_id AND d.project_id=e.project_id
     JOIN public.webhooks_endpoint p ON p.id=d.id AND p.project_id=d.project_id
     WHERE i.hold_id=h.id AND e.status='held_for_credits' AND d.active AND p.is_active
       AND d.transport=i.queue_kind AND p.transport=i.queue_kind
     ORDER BY i.destination_id FOR SHARE OF d,p NOWAIT FOR UPDATE OF e NOWAIT
   LOOP
     IF sha256(convert_to(item.payload::text,'UTF8'))<>item.body_digest
       THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='held payload differs'; END IF;
     IF item.queue_kind='polling' THEN
       PERFORM hookstride_data.assert_event_plan_polling(
           h.project_id,item.destination_id,h.target_id,h.runtime_manifest_digest,true);
       PERFORM 1 FROM hookstride_data.polling_streams stream
       WHERE stream.project_id=h.project_id AND stream.destination_id=item.destination_id FOR UPDATE NOWAIT;
       IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='held polling stream unavailable'; END IF;
     END IF;
     IF custom_funded THEN
       EXECUTE 'SELECT hookstride_data.custom_debit_held_outbound($1,$2)' USING h.id,item.event_id;
     ELSE
       PERFORM hookstride_data.event_plan_lock_retention_plan(h.workspace_id,h.target_id);
       PERFORM hookstride_data.event_plan_meter_debit(h.workspace_id,h.target_id,h.project_id,item.event_id,
         'outbound',item.raw_bytes,
         encode(sha256(h.fingerprint||convert_to(item.destination_id::text,'UTF8')),'hex'));
     END IF;
   END LOOP;
   PERFORM hookstride_data.event_plan_hold_authority(h.workspace_id,h.project_id,h.target_id,h.runtime_manifest_digest);
   PERFORM hookstride_data.event_plan_hold_worker_pin(h.target_id,h.runtime_manifest_digest);
   IF clock_timestamp()>=h.expires_at THEN
    RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='hold expired during funding';
   END IF;
   final_state:='released';
 END IF;
 UPDATE hookstride_data.event_plan_holds SET state=final_state,finalized_at=clock_timestamp(),
   transition_xid=pg_current_xact_id() WHERE id=h.id;
 UPDATE hookstride_data.events e SET
   status=CASE final_state WHEN 'released' THEN 'pending' ELSE 'expired_for_credits' END,
   payload=CASE final_state WHEN 'released' THEN payload ELSE 'null'::jsonb END
 WHERE e.project_id=h.project_id AND e.versioned_hold_id=h.id AND e.status='held_for_credits';
 IF final_state='released' THEN
   INSERT INTO hookstride_data.delivery_outbox(event_id,scope_project,scope_destination)
   SELECT i.event_id,h.project_id,i.destination_id FROM hookstride_data.event_plan_hold_items i
   WHERE i.hold_id=h.id AND i.queue_kind='http';
   FOR item IN SELECT i.* FROM hookstride_data.event_plan_hold_items i WHERE i.hold_id=h.id
     AND i.queue_kind='polling' ORDER BY i.destination_id
   LOOP
     IF hookstride_data.publish_polling_item(h.project_id,item.destination_id,item.event_id)<=0 THEN
       RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='held polling position unavailable';
     END IF;
     PERFORM hookstride_data.assert_event_plan_polling(
       h.project_id,item.destination_id,h.target_id,h.runtime_manifest_digest,true);
   END LOOP;
   IF NOT custom_funded THEN
       FOR item IN SELECT i.event_id FROM hookstride_data.event_plan_hold_items i WHERE i.hold_id=h.id LOOP
         PERFORM hookstride_data.record_event_plan_funded_retention(item.event_id);
       END LOOP;
   END IF;
 END IF;
 UPDATE hookstride_data.acceptance_receipts r SET result=(
   SELECT jsonb_agg(entries.item||jsonb_build_object('status',CASE final_state WHEN 'released' THEN 'pending'
     ELSE 'expired_for_credits' END) ORDER BY entries.ordinal)
   FROM jsonb_array_elements(r.result) WITH ORDINALITY entries(item,ordinal)
 ) WHERE (r.project_id,r.scope,r.idempotency_key,r.fingerprint)=(h.project_id,h.receipt_scope,h.receipt_key,h.fingerprint);
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='held receipt unavailable'; END IF;
 UPDATE hookstride_data.credit_hold_runtime SET active_items=active_items-h.items,
   active_bytes=active_bytes-h.stored_bytes WHERE singleton
   AND active_items>=h.items AND active_bytes>=h.stored_bytes;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='hold capacity differs'; END IF;
 IF final_state='released' THEN
   IF clock_timestamp()>=h.expires_at THEN
     RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='hold expired before commit';
   END IF;
   PERFORM hookstride_data.event_plan_hold_authority(h.workspace_id,h.project_id,h.target_id,h.runtime_manifest_digest);
   PERFORM hookstride_data.event_plan_hold_worker_pin(h.target_id,h.runtime_manifest_digest);
   FOR item IN SELECT i.destination_id FROM hookstride_data.event_plan_hold_items i
      WHERE i.hold_id=h.id AND i.queue_kind='polling' LOOP
     PERFORM hookstride_data.assert_event_plan_polling(
       h.project_id,item.destination_id,h.target_id,h.runtime_manifest_digest,true);
   END LOOP;
 END IF;
 RETURN final_state;
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_finalize_hold(uuid,boolean) FROM PUBLIC;

-- The dedicated worker receives only one scoped processing function, never
-- owner table access. No GRANT is performed here.
CREATE FUNCTION hookstride_data.process_event_plan_hold(tenant uuid,requested_hold uuid,release_funded boolean)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $hold$
DECLARE r hookstride_data.event_plan_hold_runtime%ROWTYPE; caller oid;
 h hookstride_data.event_plan_holds%ROWTYPE; final_state text;
BEGIN
 SELECT oid INTO caller FROM pg_roles WHERE rolname=session_user;
 SELECT * INTO r FROM hookstride_data.event_plan_hold_runtime
 WHERE singleton AND worker_login_oid=caller FOR SHARE NOWAIT;
 IF NOT FOUND OR current_setting('role',true) IS DISTINCT FROM 'none'
    OR hookstride_data.event_plan_hold_worker_role(caller) IS DISTINCT FROM true
    OR r.commissioning_until<=clock_timestamp()
    OR r.worker_until<=clock_timestamp() OR r.worker_until>clock_timestamp()+interval '120 seconds'
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='hold worker unavailable'; END IF;
 SELECT * INTO h FROM hookstride_data.event_plan_holds
 WHERE id=requested_hold AND project_id=tenant AND target_id=r.target_id
   AND runtime_manifest_digest=r.runtime_manifest_digest;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HS404',MESSAGE='held receipt unavailable'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||h.workspace_id::text,0));
 PERFORM hookstride_data.event_plan_hold_worker_pin(r.target_id,r.runtime_manifest_digest);
 final_state:=hookstride_data.event_plan_finalize_hold(requested_hold,release_funded);
 IF final_state<>'held' THEN
   DELETE FROM hookstride_data.event_plan_hold_schedule WHERE hold_id=requested_hold;
 END IF;
 PERFORM hookstride_data.event_plan_hold_worker_pin(r.target_id,r.runtime_manifest_digest);
 RETURN final_state;
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.process_event_plan_hold(uuid,uuid,boolean) FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_event_plan_held_receipt()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
DECLARE h hookstride_data.event_plan_holds%ROWTYPE;
BEGIN
 SELECT * INTO h FROM hookstride_data.event_plan_holds
 WHERE project_id=OLD.project_id AND receipt_scope=OLD.scope AND receipt_key=OLD.idempotency_key;
 IF FOUND THEN
   IF h.state='held' AND (TG_OP='DELETE' OR h.creation_xid<>pg_current_xact_id()) THEN
     RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='held receipt immutable';
   END IF;
   IF TG_OP='UPDATE' AND (NEW.project_id,NEW.scope,NEW.idempotency_key,NEW.fingerprint)
        IS DISTINCT FROM (OLD.project_id,OLD.scope,OLD.idempotency_key,OLD.fingerprint)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='held receipt lineage immutable'; END IF;
   IF h.state<>'held' AND TG_OP='UPDATE' AND h.transition_xid<>pg_current_xact_id()
      AND NEW.result IS DISTINCT FROM OLD.result
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='final hold receipt immutable'; END IF;
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.guard_event_plan_held_receipt() FROM PUBLIC;
CREATE TRIGGER guard_event_plan_held_receipt BEFORE UPDATE OR DELETE ON hookstride_data.acceptance_receipts
 FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_event_plan_held_receipt();

CREATE FUNCTION hookstride_data.event_plan_hold_heartbeat(target uuid,manifest text)
RETURNS timestamptz LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $hold$
DECLARE r hookstride_data.event_plan_hold_runtime%ROWTYPE; caller oid; refreshed timestamptz;
BEGIN
 SELECT oid INTO caller FROM pg_roles WHERE rolname=session_user;
 SELECT * INTO r FROM hookstride_data.event_plan_hold_runtime
 WHERE singleton AND worker_login_oid=caller FOR UPDATE NOWAIT;
 IF NOT FOUND OR current_setting('role',true) IS DISTINCT FROM 'none'
    OR hookstride_data.event_plan_hold_worker_role(caller) IS DISTINCT FROM true
    OR r.target_id IS DISTINCT FROM target OR r.runtime_manifest_digest IS DISTINCT FROM manifest
    OR target IS DISTINCT FROM (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
    OR r.commissioning_until<=clock_timestamp()
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='hold worker commissioning unavailable'; END IF;
 refreshed:=least(r.commissioning_until,clock_timestamp()+interval '90 seconds');
 UPDATE hookstride_data.event_plan_hold_runtime SET worker_until=refreshed WHERE singleton;
 RETURN refreshed;
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_hold_heartbeat(uuid,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.event_plan_due_holds(target uuid,manifest text,maximum integer,expired boolean)
RETURNS TABLE(hold_id uuid,project_id uuid) LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $hold$
BEGIN
 IF maximum IS NULL OR maximum NOT BETWEEN 1 AND 100 OR expired IS NULL
 THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid held sweep bound'; END IF;
 IF current_setting('role',true) IS DISTINCT FROM 'none'
    OR NOT EXISTS(SELECT FROM hookstride_data.event_plan_hold_runtime r
           WHERE singleton AND worker_login_oid=session_user::regrole::oid)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='hold worker unavailable'; END IF;
 PERFORM hookstride_data.event_plan_hold_worker_pin(target,manifest);
 IF expired THEN
   RETURN QUERY SELECT h.id,h.project_id FROM hookstride_data.event_plan_holds h
   WHERE h.target_id=target AND h.runtime_manifest_digest=manifest AND h.state='held'
     AND h.expires_at<=clock_timestamp() ORDER BY h.expires_at,h.id LIMIT maximum;
 ELSE
   RETURN QUERY SELECT h.id,h.project_id FROM hookstride_data.event_plan_hold_schedule d
   JOIN hookstride_data.event_plan_holds h ON h.id=d.hold_id
   WHERE h.target_id=target AND h.runtime_manifest_digest=manifest AND h.state='held'
     AND h.expires_at>clock_timestamp() AND d.next_check_at<=clock_timestamp()
   ORDER BY d.next_check_at,h.accepted_at,h.id LIMIT maximum;
 END IF;
 PERFORM hookstride_data.event_plan_hold_worker_pin(target,manifest);
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_due_holds(uuid,text,integer,boolean) FROM PUBLIC;

CREATE FUNCTION hookstride_data.event_plan_defer_hold(tenant uuid,requested_hold uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $hold$
DECLARE h hookstride_data.event_plan_holds%ROWTYPE; r hookstride_data.event_plan_hold_runtime%ROWTYPE;
BEGIN
 SELECT * INTO r FROM hookstride_data.event_plan_hold_runtime WHERE singleton
   AND worker_login_oid=session_user::regrole::oid FOR SHARE NOWAIT;
 IF NOT FOUND OR current_setting('role',true) IS DISTINCT FROM 'none'
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='hold worker unavailable'; END IF;
 PERFORM hookstride_data.event_plan_hold_worker_pin(r.target_id,r.runtime_manifest_digest);
 SELECT * INTO h FROM hookstride_data.event_plan_holds WHERE id=requested_hold AND project_id=tenant
   AND target_id=r.target_id AND runtime_manifest_digest=r.runtime_manifest_digest;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HS404',MESSAGE='held receipt unavailable'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||h.workspace_id::text,0));
 PERFORM hookstride_data.event_plan_hold_worker_pin(r.target_id,r.runtime_manifest_digest);
 UPDATE hookstride_data.event_plan_hold_schedule d SET next_check_at=least(
   h.expires_at,clock_timestamp()+interval '60 seconds')
 WHERE d.hold_id=h.id AND EXISTS(SELECT FROM hookstride_data.event_plan_holds locked
      WHERE locked.id=h.id AND locked.state='held');
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_defer_hold(uuid,uuid) FROM PUBLIC;

-- Source top-up/renewal commit invokes this owner-only wake in its exact
-- workspace transaction. No balance changes, retries or provider calls here.
CREATE FUNCTION hookstride_data.wake_event_plan_holds(owner_id uuid,target uuid)
RETURNS integer LANGUAGE plpgsql SET search_path=pg_catalog AS $hold$
DECLARE affected integer;
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||owner_id::text,0));
 IF target IS DISTINCT FROM (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='held schedule target unavailable'; END IF;
 UPDATE hookstride_data.event_plan_hold_schedule d SET next_check_at=clock_timestamp()
 FROM hookstride_data.event_plan_holds h
 WHERE d.hold_id=h.id AND h.workspace_id=owner_id AND h.target_id=target AND h.state='held';
 GET DIAGNOSTICS affected=ROW_COUNT;
 RETURN affected;
END;
$hold$;
REVOKE ALL ON FUNCTION hookstride_data.wake_event_plan_holds(uuid,uuid) FROM PUBLIC;

