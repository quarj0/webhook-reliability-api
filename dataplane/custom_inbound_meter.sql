-- Review-only one debit per distinct authenticated inbound notification.
-- The common restricted inbound verifier must create exact source/receipt
-- and routed event/outbox witnesses in this transaction first. No normal
-- install, role grant, provider key handling, or unverified raw count.
CREATE TABLE hookstride_data.custom_funded_inbound_receipts (
    receipt_id uuid PRIMARY KEY,
    hold_id uuid UNIQUE,
    versioned_acceptance_xid xid8 NOT NULL DEFAULT pg_current_xact_id(),
    period_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    source_id uuid NOT NULL,
    body_fingerprint bytea NOT NULL CHECK(octet_length(body_fingerprint)=32),
    raw_bytes integer NOT NULL CHECK(raw_bytes BETWEEN 1 AND 262144),
    charged_units smallint NOT NULL CHECK(charged_units=greatest(1,(raw_bytes+65535)/65536)),
    routed integer NOT NULL CHECK(routed BETWEEN 0 AND 25),
    consumed_before bigint NOT NULL CHECK(consumed_before>=0),
    consumed_after bigint NOT NULL CHECK(consumed_after=consumed_before+charged_units),
    accepted_at timestamptz NOT NULL,
    retention_days smallint NOT NULL CHECK(retention_days BETWEEN 7 AND 360),
    delivery_capacity_per_second smallint NOT NULL
        CHECK(delivery_capacity_per_second IN(50,75,100,125,150,175,200)),
    UNIQUE(receipt_id,project_id),
    UNIQUE(period_id,consumed_before),
    UNIQUE(period_id,consumed_after),
    FOREIGN KEY(period_id,workspace_id) REFERENCES
        hookstride_data.custom_period_grants(period_id,workspace_id),
    FOREIGN KEY(period_id,project_id) REFERENCES
        hookstride_data.custom_period_project_history(period_id,project_id)
);
CREATE INDEX custom_funded_inbound_period ON hookstride_data.custom_funded_inbound_receipts(period_id,receipt_id);

-- A notification may route zero, one or many deliveries. One receipt is
-- billed; the child mapping keeps accepted retention/rate terms without
-- another debit or storing a second business payload.
CREATE TABLE hookstride_data.custom_inbound_funded_deliveries (
    event_id uuid PRIMARY KEY,
    receipt_id uuid NOT NULL,
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    queue_kind text NOT NULL CHECK(queue_kind IN('http','polling')),
    accepted_at timestamptz NOT NULL,
    FOREIGN KEY(receipt_id,project_id) REFERENCES
        hookstride_data.custom_funded_inbound_receipts(receipt_id,project_id)
);
CREATE INDEX custom_inbound_delivery_receipt ON hookstride_data.custom_inbound_funded_deliveries(receipt_id,event_id);

CREATE VIEW hookstride_data.custom_funded_delivery_terms AS
    SELECT event_id,period_id,workspace_id,project_id,destination_id,accepted_at,
        retention_days,delivery_capacity_per_second,'outbound'::text AS funding_kind,queue_kind
    FROM hookstride_data.custom_funded_events
    UNION ALL
    SELECT m.event_id,r.period_id,r.workspace_id,m.project_id,m.destination_id,r.accepted_at,
        r.retention_days,r.delivery_capacity_per_second,'inbound'::text AS funding_kind,m.queue_kind
    FROM hookstride_data.custom_inbound_funded_deliveries m
    JOIN hookstride_data.custom_funded_inbound_receipts r
      ON r.receipt_id=m.receipt_id AND r.project_id=m.project_id;

CREATE OR REPLACE FUNCTION hookstride_data.custom_guard_inbound_funded_insert()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
DECLARE witness record; actual_routed bigint; scoped_routed bigint; current_target uuid;
BEGIN
    IF NEW.versioned_acceptance_xid<>pg_current_xact_id()
       OR hookstride_data.custom_meter_workspace(NEW.project_id)<>NEW.workspace_id THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom inbound scope unavailable';
    END IF;
    IF NEW.hold_id IS NOT NULL THEN
        SELECT target_id INTO current_target FROM hookstride_data.custom_period_grants
          WHERE period_id=NEW.period_id AND workspace_id=NEW.workspace_id;
        PERFORM hookstride_data.custom_assert_held_inbound_origin(
            NEW.hold_id,NEW.receipt_id,NEW.workspace_id,NEW.project_id,NEW.source_id,
            current_target,NEW.body_fingerprint,NEW.raw_bytes,NEW.routed);
        PERFORM hookstride_data.custom_check_fresh_grant(
            NEW.workspace_id,NEW.project_id,NEW.period_id,current_target,NEW.accepted_at,
            NEW.consumed_before,NEW.consumed_after,NEW.retention_days,NEW.delivery_capacity_per_second);
        RETURN NEW;
    END IF;
    SELECT * INTO witness FROM hookstride_data.versioned_inbound_acceptance_witness w
      WHERE w.receipt_id=NEW.receipt_id AND w.source_id=NEW.source_id
        AND w.project_id=NEW.project_id AND w.workspace_id=NEW.workspace_id
        AND w.fingerprint=NEW.body_fingerprint AND w.raw_payload_bytes=NEW.raw_bytes
        AND w.routed=NEW.routed AND w.transaction_id=pg_current_xact_id()
      FOR SHARE NOWAIT;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom current inbound witness unavailable';
    END IF;
    PERFORM 1 FROM hookstride_data.inbound_receipts r
      WHERE r.id=NEW.receipt_id AND r.source_id=NEW.source_id AND r.project_id=NEW.project_id
        AND r.fingerprint=NEW.body_fingerprint AND r.routed=NEW.routed
        AND r.accepted_at=NEW.accepted_at AND r.versioned_acceptance_xid=pg_current_xact_id()
        AND r.credit_hold_id IS NULL
      FOR SHARE NOWAIT;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom current inbound receipt unavailable';
    END IF;
    -- Count all matching actual delivery IDs, not a caller-supplied list.
    -- Current inbound witness contracts use the server receipt ID as the
    -- delivery lineage key, and the initial scope supports HTTP only.
    SELECT count(*),count(*) FILTER(WHERE e.source_id=NEW.source_id AND e.replayed_from IS NULL
           AND e.status='pending' AND e.versioned_acceptance_xid=pg_current_xact_id()
           AND hookstride_data.versioned_acceptance_queue_matches(
               e.id,e.project_id,e.destination_id,d.transport,pg_current_xact_id()))
      INTO actual_routed,scoped_routed
      FROM hookstride_data.events e LEFT JOIN hookstride_data.destinations d
        ON d.id=e.destination_id AND d.project_id=e.project_id
      WHERE e.project_id=NEW.project_id AND e.idempotency_key='inbound:'||NEW.receipt_id::text;
    IF actual_routed<>NEW.routed OR scoped_routed<>NEW.routed THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom routed inbound scope differs';
    END IF;
    PERFORM hookstride_data.custom_check_fresh_grant(
        NEW.workspace_id,NEW.project_id,NEW.period_id,witness.target_id,NEW.accepted_at,
        NEW.consumed_before,NEW.consumed_after,NEW.retention_days,NEW.delivery_capacity_per_second);
    RETURN NEW;
END;
$custom$;
CREATE TRIGGER custom_inbound_funded_insert_guard BEFORE INSERT
    ON hookstride_data.custom_funded_inbound_receipts FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.custom_guard_inbound_funded_insert();
CREATE TRIGGER custom_inbound_funded_immutable BEFORE UPDATE OR DELETE
    ON hookstride_data.custom_funded_inbound_receipts FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.custom_preserve_funded_event();
CREATE TRIGGER custom_inbound_funded_apply AFTER INSERT
    ON hookstride_data.custom_funded_inbound_receipts FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.custom_apply_funded_debit();

CREATE OR REPLACE FUNCTION hookstride_data.custom_guard_inbound_delivery_mapping()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
BEGIN
    IF TG_OP='INSERT' AND EXISTS(
        SELECT FROM hookstride_data.custom_funded_inbound_receipts r
        JOIN hookstride_data.event_plan_holds h ON h.id=r.hold_id
        JOIN hookstride_data.event_plan_hold_items i ON i.hold_id=h.id
        JOIN hookstride_data.events e ON e.id=i.event_id AND e.versioned_hold_id=h.id
        WHERE r.receipt_id=NEW.receipt_id AND r.project_id=NEW.project_id
          AND r.versioned_acceptance_xid=pg_current_xact_id()
          AND h.state='held' AND h.inbound_receipt_id=r.receipt_id AND h.hold_kind='inbound'
          AND e.id=NEW.event_id AND e.project_id=NEW.project_id AND e.destination_id=NEW.destination_id
          AND e.source_id=r.source_id AND e.status='held_for_credits'
          AND i.queue_kind=NEW.queue_kind AND NEW.accepted_at=r.accepted_at
          AND NOT EXISTS(SELECT FROM hookstride_data.custom_funded_events f WHERE f.event_id=e.id)
    ) THEN RETURN NEW; END IF;
    IF TG_OP<>'INSERT' OR EXISTS(
        SELECT FROM hookstride_data.custom_funded_events existing WHERE existing.event_id=NEW.event_id
    ) OR NOT EXISTS(
        SELECT FROM hookstride_data.custom_funded_inbound_receipts r
        JOIN hookstride_data.events e ON e.project_id=r.project_id
          AND e.source_id=r.source_id AND e.idempotency_key='inbound:'||r.receipt_id::text
        JOIN hookstride_data.destinations d ON d.id=e.destination_id AND d.project_id=e.project_id
        WHERE r.receipt_id=NEW.receipt_id AND r.project_id=NEW.project_id
          AND r.versioned_acceptance_xid=pg_current_xact_id()
          AND e.id=NEW.event_id AND e.destination_id=NEW.destination_id
          AND e.created_at=NEW.accepted_at AND e.status='pending' AND e.replayed_from IS NULL
          AND e.versioned_acceptance_xid=r.versioned_acceptance_xid
          AND d.transport=NEW.queue_kind
          AND hookstride_data.versioned_acceptance_queue_matches(
              e.id,e.project_id,e.destination_id,NEW.queue_kind,r.versioned_acceptance_xid)
    ) THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom funded inbound delivery scope unavailable';
    END IF;
    RETURN NEW;
END;
$custom$;
CREATE TRIGGER custom_funded_inbound_delivery_guard BEFORE INSERT OR UPDATE OR DELETE
    ON hookstride_data.custom_inbound_funded_deliveries FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.custom_guard_inbound_delivery_mapping();

-- Actual routing and charging must commit together even if a direct owner
-- bypasses the convenient debit primitive. No unbound routed delivery.
CREATE OR REPLACE FUNCTION hookstride_data.custom_map_inbound_deliveries()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
DECLARE mapped bigint;
BEGIN
    IF NEW.hold_id IS NOT NULL THEN
        INSERT INTO hookstride_data.custom_inbound_funded_deliveries(
            event_id,receipt_id,project_id,destination_id,queue_kind,accepted_at)
        SELECT i.event_id,NEW.receipt_id,NEW.project_id,i.destination_id,i.queue_kind,NEW.accepted_at
        FROM hookstride_data.event_plan_hold_items i WHERE i.hold_id=NEW.hold_id;
        GET DIAGNOSTICS mapped=ROW_COUNT;
        IF mapped<>NEW.routed THEN
            RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom held inbound delivery count differs'; END IF;
        RETURN NULL;
    END IF;
    INSERT INTO hookstride_data.custom_inbound_funded_deliveries(
        event_id,receipt_id,project_id,destination_id,queue_kind,accepted_at)
      SELECT e.id,NEW.receipt_id,e.project_id,e.destination_id,d.transport,e.created_at
      FROM hookstride_data.events e JOIN hookstride_data.destinations d
        ON d.id=e.destination_id AND d.project_id=e.project_id
      WHERE e.project_id=NEW.project_id AND e.source_id=NEW.source_id
        AND e.idempotency_key='inbound:'||NEW.receipt_id::text
        AND e.versioned_acceptance_xid=pg_current_xact_id();
    GET DIAGNOSTICS mapped=ROW_COUNT;
    IF mapped<>NEW.routed THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom funded inbound delivery count differs';
    END IF;
    RETURN NULL;
END;
$custom$;
CREATE TRIGGER custom_inbound_funded_map AFTER INSERT
    ON hookstride_data.custom_funded_inbound_receipts FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.custom_map_inbound_deliveries();

CREATE OR REPLACE FUNCTION hookstride_data.custom_debit_inbound(
    requested_project uuid, accepted_receipt uuid, measured_fingerprint bytea, measured_bytes integer
) RETURNS smallint LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
DECLARE
    workspace uuid;
    source_identity uuid;
    accepted_at timestamptz;
    routed_count integer;
    grant_row hookstride_data.custom_period_grants%ROWTYPE;
    existing hookstride_data.custom_funded_inbound_receipts%ROWTYPE;
    units smallint;
BEGIN
    IF requested_project IS NULL OR accepted_receipt IS NULL
       OR measured_fingerprint IS NULL OR octet_length(measured_fingerprint)<>32
       OR measured_bytes IS NULL OR measured_bytes NOT BETWEEN 1 AND 262144 THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom inbound metering input unavailable';
    END IF;
    workspace:=hookstride_data.custom_meter_workspace(requested_project);
    SELECT r.source_id,r.accepted_at,r.routed INTO source_identity,accepted_at,routed_count
      FROM hookstride_data.inbound_receipts r WHERE r.id=accepted_receipt
        AND r.project_id=requested_project AND r.fingerprint=measured_fingerprint;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom inbound canonical receipt unavailable';
    END IF;
    SELECT * INTO existing FROM hookstride_data.custom_funded_inbound_receipts r
      WHERE r.receipt_id=accepted_receipt;
    IF FOUND THEN
        IF (existing.workspace_id,existing.project_id,existing.source_id,existing.body_fingerprint)
           IS DISTINCT FROM (workspace,requested_project,source_identity,measured_fingerprint) THEN
            RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom inbound receipt identity differs';
        END IF;
        RETURN existing.charged_units;
    END IF;
    SELECT g.* INTO grant_row FROM hookstride_data.custom_period_grants g
      JOIN hookstride_data.custom_period_current_projects gp ON gp.period_id=g.period_id
        AND gp.workspace_id=g.workspace_id
      WHERE g.workspace_id=workspace AND gp.project_id=requested_project
        AND g.published_at=g.starts_at AND g.sealed_at IS NULL;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom grant unavailable';
    END IF;
    units:=greatest(1,(measured_bytes+65535)/65536)::smallint;
    INSERT INTO hookstride_data.custom_funded_inbound_receipts(
        receipt_id,period_id,workspace_id,project_id,source_id,body_fingerprint,raw_bytes,
        charged_units,routed,consumed_before,consumed_after,accepted_at,
        retention_days,delivery_capacity_per_second)
      VALUES(accepted_receipt,grant_row.period_id,workspace,requested_project,source_identity,
        measured_fingerprint,measured_bytes,units,routed_count,grant_row.consumed,
        grant_row.consumed+units,accepted_at,grant_row.retention_days,
        grant_row.delivery_capacity_per_second);
    RETURN units;
END;
$custom$;

REVOKE ALL ON TABLE hookstride_data.custom_funded_inbound_receipts,
    hookstride_data.custom_inbound_funded_deliveries,hookstride_data.custom_funded_delivery_terms FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.custom_guard_inbound_funded_insert(),
    hookstride_data.custom_guard_inbound_delivery_mapping(),hookstride_data.custom_map_inbound_deliveries(),
    hookstride_data.custom_debit_inbound(uuid,uuid,bytea,integer) FROM PUBLIC;

DO $custom_inbound_acl$
DECLARE owner_id oid; candidate record; object_oid oid;
BEGIN
    SELECT nspowner INTO owner_id FROM pg_namespace WHERE nspname='hookstride_data';
    IF current_user<>session_user OR owner_id<>current_user::regrole::oid
       OR EXISTS(SELECT FROM pg_default_acl d
           CROSS JOIN LATERAL aclexplode(d.defaclacl) a
           WHERE d.defaclrole=owner_id AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
             AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_id) THEN
        RAISE insufficient_privilege USING MESSAGE='Custom inbound owner scope unavailable';
    END IF;
    FOREACH object_oid IN ARRAY ARRAY[
        'hookstride_data.custom_funded_inbound_receipts'::regclass::oid,
        'hookstride_data.custom_inbound_funded_deliveries'::regclass::oid,
        'hookstride_data.custom_funded_delivery_terms'::regclass::oid
    ] LOOP
        IF (SELECT relowner FROM pg_class WHERE oid=object_oid)<>owner_id
           OR EXISTS(SELECT FROM pg_class c
               CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
               WHERE c.oid=object_oid AND a.grantee<>owner_id)
           OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
               WHERE c.attrelid=object_oid AND a.grantee<>owner_id) THEN
            RAISE insufficient_privilege USING MESSAGE='Custom inbound ledger ACL differs';
        END IF;
        FOR candidate IN SELECT oid FROM pg_roles WHERE oid<>owner_id AND NOT rolsuper
          AND rolname NOT IN('pg_read_all_data','pg_write_all_data') LOOP
            IF pg_has_role(candidate.oid,owner_id,'MEMBER')
               OR pg_has_role(candidate.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
               OR pg_has_role(candidate.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
               OR has_table_privilege(candidate.oid,object_oid,
                    'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
               OR has_any_column_privilege(candidate.oid,object_oid,'SELECT,INSERT,UPDATE,REFERENCES') THEN
                RAISE insufficient_privilege USING MESSAGE='Custom inbound ledger non-owner authority';
            END IF;
        END LOOP;
    END LOOP;
    FOREACH object_oid IN ARRAY ARRAY[
        'hookstride_data.custom_guard_inbound_funded_insert()'::regprocedure::oid,
        'hookstride_data.custom_guard_inbound_delivery_mapping()'::regprocedure::oid,
        'hookstride_data.custom_map_inbound_deliveries()'::regprocedure::oid,
        'hookstride_data.custom_debit_inbound(uuid,uuid,bytea,integer)'::regprocedure::oid
    ] LOOP
        IF (SELECT proowner FROM pg_proc WHERE oid=object_oid)<>owner_id
           OR EXISTS(SELECT FROM pg_proc p
               CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
               WHERE p.oid=object_oid AND a.grantee<>owner_id) THEN
            RAISE insufficient_privilege USING MESSAGE='Custom inbound function ACL differs';
        END IF;
        FOR candidate IN SELECT oid FROM pg_roles WHERE oid<>owner_id AND NOT rolsuper LOOP
            IF has_function_privilege(candidate.oid,object_oid,'EXECUTE') THEN
                RAISE insufficient_privilege USING MESSAGE='Custom inbound function non-owner access';
            END IF;
        END LOOP;
    END LOOP;
END;
$custom_inbound_acl$;
