-- Review-only Custom outbound debit primitive. Never loaded by normal init.
-- Only a credential-verified acceptance wrapper may call this owner primitive,
-- after writing the canonical acceptance receipt and event/outbox in its own
-- transaction. The shared adapter will bind the raw measurement; no customer
-- supplied byte count, new route, checkout readiness or EXECUTE grant here.
CREATE TABLE hookstride_data.custom_funded_events (
    event_id uuid PRIMARY KEY,
    versioned_acceptance_xid xid8 NOT NULL DEFAULT pg_current_xact_id(),
    period_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    acceptance_scope text NOT NULL,
    acceptance_kind text NOT NULL DEFAULT 'outbound' CHECK(acceptance_kind IN('outbound','manual_replay')),
    queue_kind text NOT NULL DEFAULT 'http' CHECK(queue_kind IN('http','polling')),
    replayed_from uuid,
    hold_id uuid,
    CHECK((acceptance_kind='outbound' AND replayed_from IS NULL)
        OR (acceptance_kind='manual_replay' AND replayed_from IS NOT NULL AND queue_kind='http')),
    key_digest bytea NOT NULL CHECK(octet_length(key_digest)=32),
    acceptance_fingerprint bytea NOT NULL CHECK(octet_length(acceptance_fingerprint)=32),
    raw_bytes integer NOT NULL CHECK(raw_bytes BETWEEN 1 AND 262144),
    charged_units smallint NOT NULL CHECK(charged_units=greatest(1,(raw_bytes+65535)/65536)),
    consumed_before bigint NOT NULL CHECK(consumed_before>=0),
    consumed_after bigint NOT NULL CHECK(consumed_after=consumed_before+charged_units),
    accepted_at timestamptz NOT NULL,
    retention_days smallint NOT NULL CHECK(retention_days BETWEEN 7 AND 360),
    delivery_capacity_per_second smallint NOT NULL
        CHECK(delivery_capacity_per_second IN(50,75,100,125,150,175,200)),
    UNIQUE(period_id,consumed_before),
    UNIQUE(period_id,consumed_after),
    FOREIGN KEY(period_id,workspace_id) REFERENCES
        hookstride_data.custom_period_grants(period_id,workspace_id),
    FOREIGN KEY(period_id,project_id) REFERENCES
        hookstride_data.custom_period_project_history(period_id,project_id)
);
CREATE INDEX custom_funded_events_period ON hookstride_data.custom_funded_events(period_id,event_id);
CREATE INDEX custom_funded_events_hold ON hookstride_data.custom_funded_events(hold_id) WHERE hold_id IS NOT NULL;

-- The immutable debit witness is independent of the payload row and survives
-- payload retention. No raw payload, idempotency key or provider data kept.
CREATE OR REPLACE FUNCTION hookstride_data.custom_preserve_funded_event()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
BEGIN
    RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom funded receipt is immutable';
END;
$custom$;
CREATE TRIGGER custom_funded_event_immutable BEFORE UPDATE OR DELETE
    ON hookstride_data.custom_funded_events FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.custom_preserve_funded_event();

-- Lock by workspace first, then exact current source/target project rows.
-- NOWAIT on row locks makes contention a retryable refusal rather than
-- accepting using a pre-wait project/authority snapshot.
CREATE OR REPLACE FUNCTION hookstride_data.custom_meter_workspace(requested_project uuid)
RETURNS uuid LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
DECLARE workspace uuid;
BEGIN
    SELECT workspace_id INTO workspace
      FROM hookstride_data.workspace_intake_projects WHERE project_id=requested_project;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom project scope unavailable';
    END IF;
    IF NOT pg_try_advisory_xact_lock(hashtextextended(
        'hookstride-go-escrow:'||workspace::text,0)) THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom workspace meter busy; retry';
    END IF;
    PERFORM 1 FROM public.webhooks_account WHERE id=workspace AND is_active FOR SHARE NOWAIT;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom workspace unavailable';
    END IF;
    PERFORM 1 FROM hookstride_data.workspace_intake_projects b
      JOIN hookstride_data.projects p ON p.id=b.project_id
      JOIN public.webhooks_project sp ON sp.id=p.id
      WHERE b.project_id=requested_project AND b.workspace_id=workspace
        AND p.active AND p.environment='production'
        AND p.config_expires_at>clock_timestamp()
        AND sp.is_active AND sp.environment='production' AND sp.account_id=b.workspace_id
      FOR SHARE OF b,p,sp NOWAIT;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom project scope unavailable';
    END IF;
    RETURN workspace;
END;
$custom$;

-- Shared fresh paid entitlement for one accepted delivery or notification.
-- Callers independently prove the exact current origin and raw measurement.
CREATE OR REPLACE FUNCTION hookstride_data.custom_check_fresh_grant(
    requested_workspace uuid, requested_project uuid, requested_period uuid,
    requested_target uuid, accepted_time timestamptz, counter_before bigint,
    counter_after bigint, snapshot_retention smallint, snapshot_rate smallint
) RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
DECLARE
    grant_row hookstride_data.custom_period_grants%ROWTYPE;
    checked_at timestamptz;
BEGIN
    SELECT g.* INTO grant_row FROM hookstride_data.custom_period_grants g
    JOIN hookstride_data.custom_period_current_projects gp ON gp.period_id=g.period_id
      AND gp.workspace_id=g.workspace_id
    WHERE g.period_id=requested_period AND g.workspace_id=requested_workspace
      AND gp.project_id=requested_project AND g.target_id=requested_target
      AND g.published_at=g.starts_at AND g.sealed_at IS NULL
    FOR UPDATE OF g NOWAIT;
    IF NOT FOUND OR counter_before<>grant_row.consumed
       OR snapshot_retention<>grant_row.retention_days
       OR snapshot_rate<>grant_row.delivery_capacity_per_second THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom adjacent grant differs';
    END IF;
    PERFORM 1 FROM hookstride_data.workspace_escrow_authority a
      WHERE a.singleton AND a.id=grant_row.target_id FOR SHARE NOWAIT;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom target identity unavailable';
    END IF;
    -- The exact current source period, settlement, paying project, allocation
    -- and contract are locked before the final clock/authority recheck.
    PERFORM 1 FROM public.billing_customworkspaceperiod p
      JOIN public.billing_customgoperiodallocation allocation ON allocation.period_id=p.id
      JOIN public.billing_customcheckoutquote q ON q.id=p.quote_id
      JOIN public.billing_customcheckoutpolicy policy ON policy.id=q.policy_id
      JOIN public.billing_workspaceenterprisecontract c ON c.id=p.contract_id
      JOIN public.controlplane_billingrecord r ON r.id=p.record_id
      JOIN public.controlplane_projectsubscription sub ON sub.id=r.subscription_id
      JOIN public.webhooks_project pay_project ON pay_project.id=sub.project_id
      WHERE p.id=grant_row.period_id AND p.workspace_id=requested_workspace
        AND p.revoked_at IS NULL AND p.activation_review_at IS NULL
        AND allocation.workspace_id=p.workspace_id
        AND allocation.seal_requested_at IS NULL AND allocation.reconciled_at IS NULL
        AND policy.revoked_at IS NULL
        AND c.workspace_id=p.workspace_id AND c.status='approved'
        AND c.valid_from=grant_row.starts_at AND c.valid_until=grant_row.ends_at
        AND c.reference='self-service-custom:'||p.quote_id::text
        AND r.status='succeeded' AND r.provider_status='success'
        AND r.plan_code='custom' AND r.provider='direct'
        AND r.currency=q.currency AND r.amount_minor=q.amount_minor
        AND q.project_id=pay_project.id AND q.workspace_id=p.workspace_id
        AND pay_project.account_id=p.workspace_id
        AND pay_project.environment='production'
      FOR SHARE OF p,allocation,q,policy,c,r,sub,pay_project NOWAIT;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom source authority unavailable';
    END IF;
    PERFORM public.hookstride_assert_custom_activation_witness(grant_row.period_id,true,false);
    checked_at:=clock_timestamp();
    IF grant_row.starts_at>checked_at OR grant_row.ends_at<=checked_at
       OR accepted_time<grant_row.starts_at OR accepted_time>checked_at
       OR grant_row.authority_until IS NULL OR grant_row.authority_until<=checked_at
       OR NOT EXISTS(SELECT FROM hookstride_data.projects p WHERE p.id=requested_project
                     AND p.config_expires_at>checked_at)
       OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grants legacy_grant
                  WHERE legacy_grant.workspace_id=requested_workspace AND legacy_grant.sealed_at IS NULL)
       OR hookstride_data.custom_conflicting_event_plan_lot(requested_workspace) THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom grant authority unavailable';
    END IF;
    IF counter_after>grant_row.allocated THEN
        RAISE EXCEPTION USING ERRCODE='HS429', MESSAGE='Custom period exhausted';
    END IF;
END;
$custom$;
-- The immutable funded row itself must prove the exact current-transaction
-- acceptance origin, even for an owner bypassing the usual internal helper.
CREATE OR REPLACE FUNCTION hookstride_data.custom_guard_funded_insert()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
DECLARE
    witness record;
    current_target uuid;
BEGIN
    IF NEW.versioned_acceptance_xid<>pg_current_xact_id()
       OR hookstride_data.custom_meter_workspace(NEW.project_id)<>NEW.workspace_id THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom project scope unavailable';
    END IF;
    IF NEW.hold_id IS NOT NULL THEN
        IF NEW.acceptance_kind<>'outbound' OR NEW.replayed_from IS NOT NULL THEN
            RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Invalid held Custom funding kind'; END IF;
        SELECT target_id INTO current_target FROM hookstride_data.custom_period_grants
          WHERE period_id=NEW.period_id AND workspace_id=NEW.workspace_id;
        PERFORM hookstride_data.custom_assert_held_outbound_origin(
            NEW.hold_id,NEW.event_id,NEW.workspace_id,NEW.project_id,NEW.destination_id,
            current_target,NEW.acceptance_scope,NEW.key_digest,NEW.acceptance_fingerprint,
            NEW.raw_bytes,NEW.queue_kind);
        PERFORM hookstride_data.custom_check_fresh_grant(
            NEW.workspace_id,NEW.project_id,NEW.period_id,current_target,NEW.accepted_at,
            NEW.consumed_before,NEW.consumed_after,NEW.retention_days,NEW.delivery_capacity_per_second);
        RETURN NEW;
    END IF;
    SELECT * INTO witness FROM hookstride_data.versioned_outbound_acceptance_witness w
      WHERE w.event_id=NEW.event_id AND w.workspace_id=NEW.workspace_id
        AND w.project_id=NEW.project_id AND w.destination_id=NEW.destination_id
        AND w.receipt_scope=NEW.acceptance_scope
        AND sha256(convert_to(w.receipt_key,'UTF8'))=NEW.key_digest
        AND w.receipt_fingerprint=NEW.acceptance_fingerprint
        AND w.raw_payload_bytes=NEW.raw_bytes
        AND w.acceptance_kind=NEW.acceptance_kind AND w.queue_kind=NEW.queue_kind
        AND w.replayed_from IS NOT DISTINCT FROM NEW.replayed_from
        AND w.transaction_id=pg_current_xact_id()
      FOR SHARE NOWAIT;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom current acceptance witness unavailable';
    END IF;
    IF NOT EXISTS(
        SELECT FROM hookstride_data.events e
        JOIN hookstride_data.acceptance_receipts r ON r.project_id=e.project_id
        WHERE e.id=NEW.event_id AND e.project_id=NEW.project_id
          AND e.destination_id=NEW.destination_id AND e.created_at=NEW.accepted_at
          AND e.status='pending' AND e.source_id IS NULL
          AND e.replayed_from IS NOT DISTINCT FROM NEW.replayed_from
          AND r.scope=witness.receipt_scope
          AND r.idempotency_key=witness.receipt_key AND r.fingerprint=witness.receipt_fingerprint
          AND r.result @> jsonb_build_array(jsonb_build_object('id',e.id::text))
          AND ((e.idempotency_key=witness.receipt_key
                AND r.scope IN(e.destination_id::text,'fanout','replay:'||e.replayed_from::text))
               OR (e.idempotency_key IS NULL AND r.scope IN('versioned-outbound','versioned-replay')
                   AND r.idempotency_key=e.id::text))
          AND hookstride_data.versioned_acceptance_queue_matches(
              e.id,e.project_id,e.destination_id,NEW.queue_kind,NEW.versioned_acceptance_xid)
          AND e.versioned_acceptance_xid=pg_current_xact_id()
          AND r.versioned_acceptance_xid=pg_current_xact_id()
    ) THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom current acceptance witness unavailable';
    END IF;
    PERFORM hookstride_data.custom_check_fresh_grant(NEW.workspace_id,NEW.project_id,
        NEW.period_id,witness.target_id,NEW.accepted_at,NEW.consumed_before,
        NEW.consumed_after,NEW.retention_days,NEW.delivery_capacity_per_second);
    RETURN NEW;
END;
$custom$;
CREATE TRIGGER custom_funded_event_insert_guard BEFORE INSERT
    ON hookstride_data.custom_funded_events FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.custom_guard_funded_insert();

-- Immutable adjacent receipt and grant counter move together. The index
-- lookup is bounded; no complete ledger scan on the acceptance hot path.
CREATE OR REPLACE FUNCTION hookstride_data.custom_guard_consumed_counter()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
DECLARE outbound_proof boolean; inbound_proof boolean:=false;
BEGIN
    IF NEW.consumed=OLD.consumed THEN
        RETURN NEW;
    END IF;
    SELECT EXISTS(SELECT FROM hookstride_data.custom_funded_events e
          WHERE e.period_id=NEW.period_id AND e.workspace_id=NEW.workspace_id
            AND e.consumed_before=OLD.consumed AND e.consumed_after=NEW.consumed
            AND e.versioned_acceptance_xid=pg_current_xact_id()) INTO outbound_proof;
    IF to_regclass('hookstride_data.custom_funded_inbound_receipts') IS NOT NULL THEN
        EXECUTE 'SELECT EXISTS(SELECT FROM hookstride_data.custom_funded_inbound_receipts r
          WHERE r.period_id=$1 AND r.workspace_id=$2 AND r.consumed_before=$3
            AND r.consumed_after=$4 AND r.versioned_acceptance_xid=pg_current_xact_id())'
          INTO inbound_proof USING NEW.period_id,NEW.workspace_id,OLD.consumed,NEW.consumed;
    END IF;
    IF outbound_proof=inbound_proof THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom debit lacks exclusive adjacent receipt';
    END IF;
    RETURN NEW;
END;
$custom$;
CREATE TRIGGER custom_funded_counter_guard BEFORE UPDATE OF consumed
    ON hookstride_data.custom_period_grants FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.custom_guard_consumed_counter();

CREATE OR REPLACE FUNCTION hookstride_data.custom_apply_funded_debit()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
BEGIN
    UPDATE hookstride_data.custom_period_grants g SET consumed=NEW.consumed_after
      WHERE g.period_id=NEW.period_id AND g.workspace_id=NEW.workspace_id
        AND g.consumed=NEW.consumed_before AND NEW.consumed_after<=g.allocated
        AND g.sealed_at IS NULL AND g.authority_until>clock_timestamp()
        AND g.ends_at>clock_timestamp();
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom adjacent debit unavailable';
    END IF;
    RETURN NULL;
END;
$custom$;
CREATE TRIGGER custom_funded_event_apply AFTER INSERT ON hookstride_data.custom_funded_events
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.custom_apply_funded_debit();

CREATE OR REPLACE FUNCTION hookstride_data.custom_debit_outbound(
    requested_project uuid, accepted_event uuid, receipt_scope text,
    receipt_key text, receipt_fingerprint bytea, measured_bytes integer
) RETURNS smallint LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
DECLARE
    requested_workspace uuid;
    destination uuid;
    accepted_at timestamptz;
    grant_row hookstride_data.custom_period_grants%ROWTYPE;
    existing hookstride_data.custom_funded_events%ROWTYPE;
    witness record;
    replay_parent uuid;
    units smallint;
BEGIN
    IF requested_project IS NULL OR accepted_event IS NULL
       OR receipt_scope IS NULL OR receipt_key IS NULL OR receipt_key=''
       OR receipt_fingerprint IS NULL OR octet_length(receipt_fingerprint)<>32
       OR measured_bytes IS NULL OR measured_bytes NOT BETWEEN 1 AND 262144 THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom meter input unavailable';
    END IF;
    requested_workspace:=hookstride_data.custom_meter_workspace(requested_project);

    -- A canonical accepted event must really belong to the exact scoped
    -- receipt, not a preallocated caller-provided ID. Only ordinary outbound
    -- events are allowed here; manual replay and inbound have separate proof.
    SELECT e.destination_id,e.created_at,e.replayed_from
      INTO destination,accepted_at,replay_parent
      FROM hookstride_data.events e
      JOIN hookstride_data.acceptance_receipts r ON r.project_id=e.project_id
      WHERE e.id=accepted_event AND e.project_id=requested_project
        AND e.source_id IS NULL
        AND r.scope=receipt_scope AND r.idempotency_key=receipt_key
        AND r.fingerprint=receipt_fingerprint
        AND jsonb_typeof(r.result)='array'
        AND r.result @> jsonb_build_array(jsonb_build_object('id',accepted_event::text))
        AND ((e.idempotency_key=receipt_key AND r.scope IN(e.destination_id::text,'fanout','replay:'||e.replayed_from::text))
             OR (e.idempotency_key IS NULL AND r.scope IN('versioned-outbound','versioned-replay')
                 AND receipt_key=accepted_event::text));
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom canonical receipt unavailable';
    END IF;
    SELECT * INTO existing FROM hookstride_data.custom_funded_events WHERE event_id=accepted_event;
    IF FOUND THEN
        IF (existing.workspace_id,existing.project_id,existing.destination_id,
            existing.acceptance_scope,existing.key_digest,existing.acceptance_fingerprint)
           IS DISTINCT FROM (requested_workspace,requested_project,destination,receipt_scope,
            sha256(convert_to(receipt_key,'UTF8')),receipt_fingerprint) THEN
            RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom receipt identity differs';
        END IF;
        -- A duplicate may have a different JSON wire formatting. The original
        -- accepted measurement is authoritative; never debit twice.
        RETURN existing.charged_units;
    END IF;
    SELECT * INTO witness FROM hookstride_data.versioned_outbound_acceptance_witness
      WHERE event_id=accepted_event AND project_id=requested_project
        AND workspace_id=requested_workspace AND transaction_id=pg_current_xact_id();
    IF NOT FOUND OR witness.replayed_from IS DISTINCT FROM replay_parent THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom current replay or outbound origin missing'; END IF;
    SELECT g.* INTO grant_row FROM hookstride_data.custom_period_grants g
    JOIN hookstride_data.custom_period_current_projects gp ON gp.period_id=g.period_id
      AND gp.workspace_id=g.workspace_id
    WHERE g.workspace_id=requested_workspace AND gp.project_id=requested_project
      AND g.published_at=g.starts_at AND g.sealed_at IS NULL;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom grant unavailable';
    END IF;
    units:=greatest(1,(measured_bytes+65535)/65536)::smallint;
    INSERT INTO hookstride_data.custom_funded_events(
        event_id,period_id,workspace_id,project_id,destination_id,acceptance_scope,
        acceptance_kind,queue_kind,replayed_from,key_digest,acceptance_fingerprint,raw_bytes,charged_units,consumed_before,consumed_after,
        accepted_at,
        retention_days,delivery_capacity_per_second
    ) VALUES(
        accepted_event,grant_row.period_id,requested_workspace,requested_project,destination,
        receipt_scope,witness.acceptance_kind,witness.queue_kind,witness.replayed_from,
        sha256(convert_to(receipt_key,'UTF8')),receipt_fingerprint,
        measured_bytes,units,grant_row.consumed,grant_row.consumed+units,accepted_at,
        grant_row.retention_days,grant_row.delivery_capacity_per_second
    );
    RETURN units;
END;
$custom$;

REVOKE ALL ON TABLE hookstride_data.custom_funded_events FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.custom_preserve_funded_event(),
    hookstride_data.custom_meter_workspace(uuid), hookstride_data.custom_guard_funded_insert(),
    hookstride_data.custom_check_fresh_grant(uuid,uuid,uuid,uuid,timestamptz,bigint,bigint,smallint,smallint),
    hookstride_data.custom_guard_consumed_counter(), hookstride_data.custom_apply_funded_debit(),
    hookstride_data.custom_debit_outbound(uuid,uuid,text,text,bytea,integer) FROM PUBLIC;

-- The destination/source owner is the only installed caller. Any future
-- restricted wrapper must independently verify current credential+scope
-- before invoking this function in the same actual acceptance transaction.
DO $custom_meter_acl$
DECLARE owner_id oid; candidate record; object_oid oid;
BEGIN
    SELECT nspowner INTO owner_id FROM pg_namespace WHERE nspname='hookstride_data';
    IF current_user<>session_user OR owner_id<>current_user::regrole::oid
       OR (SELECT relowner FROM pg_class
             WHERE oid='hookstride_data.custom_funded_events'::regclass)<>owner_id
       OR EXISTS(SELECT FROM pg_class c
           CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
           WHERE c.oid='hookstride_data.custom_funded_events'::regclass AND a.grantee<>owner_id)
       OR EXISTS(SELECT FROM pg_attribute c
           CROSS JOIN LATERAL aclexplode(c.attacl) a
           WHERE c.attrelid='hookstride_data.custom_funded_events'::regclass
             AND a.grantee<>owner_id)
       OR EXISTS(SELECT FROM pg_default_acl a
           CROSS JOIN LATERAL aclexplode(a.defaclacl) grant_row
           WHERE a.defaclrole=owner_id AND a.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
             AND a.defaclobjtype IN('r','f') AND grant_row.grantee<>owner_id) THEN
        RAISE insufficient_privilege USING MESSAGE='Custom meter requires exact owner-only ACL';
    END IF;
    FOR candidate IN SELECT oid FROM pg_roles WHERE oid<>owner_id AND NOT rolsuper
       AND rolname NOT IN('pg_read_all_data','pg_write_all_data') LOOP
        IF pg_has_role(candidate.oid,owner_id,'MEMBER')
           OR pg_has_role(candidate.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
           OR pg_has_role(candidate.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
           OR has_table_privilege(candidate.oid,'hookstride_data.custom_funded_events',
                                  'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
           OR has_any_column_privilege(candidate.oid,'hookstride_data.custom_funded_events',
                                      'SELECT,INSERT,UPDATE,REFERENCES') THEN
            RAISE insufficient_privilege USING MESSAGE='Custom meter non-owner authority';
        END IF;
    END LOOP;
    FOREACH object_oid IN ARRAY ARRAY[
        'hookstride_data.custom_preserve_funded_event()'::regprocedure::oid,
        'hookstride_data.custom_meter_workspace(uuid)'::regprocedure::oid,
        'hookstride_data.custom_guard_funded_insert()'::regprocedure::oid,
        'hookstride_data.custom_check_fresh_grant(uuid,uuid,uuid,uuid,timestamptz,bigint,bigint,smallint,smallint)'::regprocedure::oid,
        'hookstride_data.custom_guard_consumed_counter()'::regprocedure::oid,
        'hookstride_data.custom_apply_funded_debit()'::regprocedure::oid,
        'hookstride_data.custom_debit_outbound(uuid,uuid,text,text,bytea,integer)'::regprocedure::oid
    ] LOOP
        IF (SELECT proowner FROM pg_proc WHERE oid=object_oid)<>owner_id
           OR EXISTS(SELECT FROM pg_proc p
               CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
               WHERE p.oid=object_oid AND a.grantee<>owner_id) THEN
            RAISE insufficient_privilege USING MESSAGE='Custom meter function ACL differs';
        END IF;
        FOR candidate IN SELECT oid FROM pg_roles WHERE oid<>owner_id AND NOT rolsuper LOOP
            IF has_function_privilege(candidate.oid,object_oid,'EXECUTE') THEN
                RAISE insufficient_privilege USING MESSAGE='Custom meter non-owner function access';
            END IF;
        END LOOP;
    END LOOP;
END;
$custom_meter_acl$;
