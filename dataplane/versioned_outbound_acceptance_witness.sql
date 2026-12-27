-- The previous review-only table was never deployed. Refuse a rehearsed
-- older shape; any eventual upgrade needs its own reviewed migration.
DO $prior_witness$
BEGIN
    IF to_regclass('hookstride_data.versioned_outbound_acceptance_witness') IS NOT NULL
       AND (SELECT count(*) FROM pg_attribute
            WHERE attrelid=to_regclass('hookstride_data.versioned_outbound_acceptance_witness')
              AND attname IN('acceptance_kind','replayed_from','queue_kind') AND NOT attisdropped)<>3
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='prior outbound witness schema is installed';
    END IF;
END;
$prior_witness$;

-- Dormant shared transaction evidence. Never install through the ordinary
-- schema initializer. Existing historical rows remain NULL, not backfilled.
ALTER TABLE hookstride_data.events ADD COLUMN IF NOT EXISTS versioned_acceptance_xid xid8;
ALTER TABLE hookstride_data.delivery_outbox ADD COLUMN IF NOT EXISTS versioned_acceptance_xid xid8;
ALTER TABLE hookstride_data.acceptance_receipts ADD COLUMN IF NOT EXISTS versioned_acceptance_xid xid8;
ALTER TABLE hookstride_data.polling_items ADD COLUMN IF NOT EXISTS versioned_acceptance_xid xid8;

CREATE OR REPLACE FUNCTION hookstride_data.stamp_versioned_acceptance_xid()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $witness$
BEGIN
    IF TG_OP='INSERT' THEN
        NEW.versioned_acceptance_xid:=pg_current_xact_id();
    ELSIF NEW.versioned_acceptance_xid IS DISTINCT FROM OLD.versioned_acceptance_xid THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='acceptance creation transaction is immutable';
    END IF;
    RETURN NEW;
END;
$witness$;
REVOKE ALL ON FUNCTION hookstride_data.stamp_versioned_acceptance_xid() FROM PUBLIC;
CREATE OR REPLACE TRIGGER versioned_event_creation_xact
    BEFORE INSERT OR UPDATE ON hookstride_data.events FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.stamp_versioned_acceptance_xid();
CREATE OR REPLACE TRIGGER versioned_outbox_creation_xact
    BEFORE INSERT OR UPDATE ON hookstride_data.delivery_outbox FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.stamp_versioned_acceptance_xid();
CREATE OR REPLACE TRIGGER versioned_receipt_creation_xact
    BEFORE INSERT OR UPDATE ON hookstride_data.acceptance_receipts FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.stamp_versioned_acceptance_xid();

CREATE OR REPLACE TRIGGER versioned_polling_creation_xact
    BEFORE INSERT OR UPDATE ON hookstride_data.polling_items FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.stamp_versioned_acceptance_xid();

CREATE TABLE IF NOT EXISTS hookstride_data.versioned_outbound_acceptance_witness (
    event_id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    target_id uuid NOT NULL,
    queue_kind text NOT NULL DEFAULT 'http' CHECK(queue_kind IN('http','polling')),
    acceptance_kind text NOT NULL DEFAULT 'outbound' CHECK(acceptance_kind IN('outbound','manual_replay')),
    replayed_from uuid,
    receipt_scope text NOT NULL,
    receipt_key text NOT NULL CHECK(char_length(receipt_key) BETWEEN 1 AND 255),
    receipt_fingerprint bytea NOT NULL CHECK(octet_length(receipt_fingerprint)=32),
    raw_payload_bytes integer NOT NULL CHECK(raw_payload_bytes BETWEEN 1 AND 262144),
    transaction_id xid8 NOT NULL DEFAULT pg_current_xact_id(),
    CHECK((acceptance_kind='outbound' AND replayed_from IS NULL
           AND (receipt_scope IN('fanout','versioned-outbound') OR receipt_scope=destination_id::text))
       OR (acceptance_kind='manual_replay' AND replayed_from IS NOT NULL
           AND receipt_scope IN('versioned-replay','replay:'||replayed_from::text))),
    CHECK(queue_kind='http' OR acceptance_kind='outbound'),
    CHECK(receipt_scope NOT IN('versioned-outbound','versioned-replay') OR receipt_key=event_id::text)
);
REVOKE ALL ON TABLE hookstride_data.versioned_outbound_acceptance_witness FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.versioned_acceptance_queue_matches(
    event_id uuid, project_id uuid, destination_id uuid, queue_kind text, xact xid8
) RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $queue$
BEGIN
    IF queue_kind='http' THEN
        PERFORM 1 FROM hookstride_data.delivery_outbox o
        WHERE o.event_id=versioned_acceptance_queue_matches.event_id
          AND o.scope_project=project_id AND o.scope_destination=destination_id
          AND o.versioned_acceptance_xid=xact FOR SHARE NOWAIT;
        RETURN FOUND AND NOT EXISTS(SELECT FROM hookstride_data.polling_items i
            WHERE i.event_id=versioned_acceptance_queue_matches.event_id);
    ELSIF queue_kind='polling' THEN
        PERFORM 1 FROM hookstride_data.polling_items i
        WHERE i.event_id=versioned_acceptance_queue_matches.event_id
          AND i.project_id=versioned_acceptance_queue_matches.project_id
          AND i.destination_id=versioned_acceptance_queue_matches.destination_id
          AND i.versioned_acceptance_xid=xact AND i.position>0 FOR SHARE NOWAIT;
        RETURN FOUND AND NOT EXISTS(SELECT FROM hookstride_data.delivery_outbox o
            WHERE o.event_id=versioned_acceptance_queue_matches.event_id);
    END IF;
    RETURN false;
END;
$queue$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_acceptance_queue_matches(uuid,uuid,uuid,text,xid8)
    FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.guard_versioned_outbound_witness()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $witness$
DECLARE proved boolean := false; custom_proved boolean := false;
BEGIN
    IF TG_OP='UPDATE' THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='acceptance witness is immutable';
    ELSIF TG_OP='DELETE' THEN
        IF NOT pg_try_advisory_xact_lock(hashtextextended(
              'hookstride-go-escrow:'||OLD.workspace_id::text,0)) THEN
            RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='acceptance workspace busy; retry';
        END IF;
        IF OLD.transaction_id IS DISTINCT FROM pg_current_xact_id() THEN
            RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='foreign acceptance transaction';
        END IF;
        -- A marker can disappear only after a matching fresh debit receipt.
        -- Optional sibling tables are never inferred from a missing relation.
        IF EXISTS(SELECT FROM pg_attribute
                  WHERE attrelid=to_regclass('hookstride_data.event_plan_meter_receipts')
                    AND attname='versioned_acceptance_xid' AND NOT attisdropped) THEN
            EXECUTE 'SELECT EXISTS(SELECT FROM hookstride_data.event_plan_meter_receipts r
                     WHERE r.workspace_id=$1 AND r.project_id=$2 AND r.receipt_id=$3
                       AND r.target_id=$4 AND r.payload_bytes=$5 AND r.kind=$8
                       AND r.versioned_acceptance_xid=$6 AND r.fingerprint_sha256=$7
                       AND EXISTS(SELECT FROM hookstride_data.event_plan_funded_retention f
                           WHERE f.event_id=r.receipt_id AND f.workspace_id=r.workspace_id
                             AND f.project_id=r.project_id AND f.target_id=r.target_id
                             AND f.acceptance_xid=r.versioned_acceptance_xid))'
            INTO proved USING OLD.workspace_id,OLD.project_id,OLD.event_id,OLD.target_id,
                OLD.raw_payload_bytes,OLD.transaction_id,
                encode(sha256(OLD.receipt_fingerprint||convert_to(OLD.destination_id::text,'UTF8')),'hex'),
                OLD.acceptance_kind;
        END IF;
        IF EXISTS(SELECT FROM pg_attribute
                  WHERE attrelid=to_regclass('hookstride_data.custom_funded_events')
                    AND attname='acceptance_kind' AND NOT attisdropped) THEN
            EXECUTE 'SELECT EXISTS(SELECT FROM hookstride_data.custom_funded_events e
                     JOIN hookstride_data.custom_period_grants g ON g.period_id=e.period_id
                     WHERE e.workspace_id=$1 AND e.project_id=$2 AND e.event_id=$3
                       AND g.target_id=$4 AND e.raw_bytes=$5 AND e.versioned_acceptance_xid=$6
                       AND e.destination_id=$7 AND e.acceptance_scope=$8
                       AND e.key_digest=$9 AND e.acceptance_fingerprint=$10\n                       AND e.acceptance_kind=$11 AND e.queue_kind=$12\n                       AND e.replayed_from IS NOT DISTINCT FROM $13)'
            INTO custom_proved USING OLD.workspace_id,OLD.project_id,OLD.event_id,OLD.target_id,
                OLD.raw_payload_bytes,OLD.transaction_id,OLD.destination_id,OLD.receipt_scope,
                sha256(convert_to(OLD.receipt_key,'UTF8')),OLD.receipt_fingerprint,
                OLD.acceptance_kind,OLD.queue_kind,OLD.replayed_from;
        END IF;
        IF NOT proved AND NOT custom_proved THEN
            RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='acceptance witness has no fresh debit';
        ELSIF proved AND custom_proved THEN
            RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='acceptance witness has conflicting fresh debits';
        END IF;
        RETURN OLD;
    END IF;
    IF NOT pg_try_advisory_xact_lock(hashtextextended(
          'hookstride-go-escrow:'||NEW.workspace_id::text,0)) THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='acceptance workspace busy; retry';
    END IF;
    IF NEW.transaction_id IS DISTINCT FROM pg_current_xact_id()
       OR NEW.target_id IS DISTINCT FROM (
           SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
       OR NOT hookstride_data.versioned_acceptance_queue_matches(
           NEW.event_id,NEW.project_id,NEW.destination_id,NEW.queue_kind,NEW.transaction_id)
       OR NOT EXISTS(
           SELECT FROM hookstride_data.events e
           JOIN hookstride_data.acceptance_receipts r ON r.project_id=e.project_id
           JOIN hookstride_data.workspace_intake_projects b ON b.project_id=e.project_id
           WHERE e.id=NEW.event_id AND e.project_id=NEW.project_id
             AND e.destination_id=NEW.destination_id AND e.status='pending'
             AND e.replayed_from IS NOT DISTINCT FROM NEW.replayed_from
             AND b.workspace_id=NEW.workspace_id
             AND e.versioned_acceptance_xid=NEW.transaction_id
             AND r.versioned_acceptance_xid=NEW.transaction_id
             AND r.scope=NEW.receipt_scope AND r.idempotency_key=NEW.receipt_key
             AND r.fingerprint=NEW.receipt_fingerprint
             AND ((r.scope IN('versioned-outbound','versioned-replay')
                    AND r.idempotency_key=e.id::text AND e.idempotency_key IS NULL)
                  OR (r.scope NOT IN('versioned-outbound','versioned-replay')
                      AND e.idempotency_key=r.idempotency_key))
             AND jsonb_typeof(r.result)='array'
             AND (SELECT count(*) FROM jsonb_array_elements(r.result) item
                  WHERE item->>'id'=e.id::text AND item->>'endpoint'=e.destination_id::text
                    AND item->>'event_type'=e.event_type AND item->>'status'='pending')=1
           FOR SHARE OF e,r,b NOWAIT
       )
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='acceptance is not from this transaction';
    END IF;
    RETURN NEW;
EXCEPTION WHEN lock_not_available THEN
    RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='acceptance transaction busy; retry';
END;
$witness$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_outbound_witness() FROM PUBLIC;
CREATE OR REPLACE TRIGGER versioned_outbound_witness_guard
    BEFORE INSERT OR UPDATE OR DELETE ON hookstride_data.versioned_outbound_acceptance_witness
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_versioned_outbound_witness();

CREATE OR REPLACE FUNCTION hookstride_data.require_consumed_versioned_outbound_witness()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $witness$
BEGIN
    IF EXISTS(SELECT FROM hookstride_data.versioned_outbound_acceptance_witness
              WHERE event_id=NEW.event_id) THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='unconsumed acceptance transaction witness';
    END IF;
    RETURN NULL;
END;
$witness$;
REVOKE ALL ON FUNCTION hookstride_data.require_consumed_versioned_outbound_witness() FROM PUBLIC;
DROP TRIGGER IF EXISTS versioned_outbound_witness_consumed
    ON hookstride_data.versioned_outbound_acceptance_witness;
CREATE CONSTRAINT TRIGGER versioned_outbound_witness_consumed
    AFTER INSERT ON hookstride_data.versioned_outbound_acceptance_witness
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.require_consumed_versioned_outbound_witness();

-- Only the trusted owner function may create the transient proof. No
-- runtime tables, role memberships, default privileges or grants are added.
DO $authority$
DECLARE owner_id oid; object_id oid; role_row record;
BEGIN
    SELECT oid INTO owner_id FROM pg_roles WHERE rolname=current_user;
    object_id:='hookstride_data.versioned_outbound_acceptance_witness'::regclass::oid;
    IF current_user<>session_user
       OR (SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')<>owner_id
       OR (SELECT relowner FROM pg_class WHERE oid=object_id)<>owner_id
       OR EXISTS(SELECT FROM pg_class c
                 CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
                 WHERE c.oid=object_id AND a.grantee<>owner_id)
       OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
                 WHERE c.attrelid=object_id AND a.grantee<>owner_id)
       OR EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
                 WHERE d.defaclrole=owner_id
                   AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
                   AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_id)
    THEN RAISE insufficient_privilege USING MESSAGE='acceptance witness ownership unavailable';
    END IF;
    FOR role_row IN SELECT oid,rolname FROM pg_roles WHERE oid<>owner_id AND NOT rolsuper
        AND rolname NOT IN('pg_read_all_data','pg_write_all_data') LOOP
        IF has_table_privilege(role_row.oid,object_id,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER')
           OR has_any_column_privilege(role_row.oid,object_id,'SELECT,INSERT,UPDATE,REFERENCES')
           OR pg_has_role(role_row.oid,owner_id,'MEMBER')
           OR pg_has_role(role_row.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
           OR pg_has_role(role_row.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
        THEN RAISE insufficient_privilege USING MESSAGE='acceptance witness role access unavailable';
        END IF;
    END LOOP;
    FOREACH object_id IN ARRAY ARRAY[
        'hookstride_data.stamp_versioned_acceptance_xid()'::regprocedure::oid,
        'hookstride_data.guard_versioned_outbound_witness()'::regprocedure::oid,
        'hookstride_data.require_consumed_versioned_outbound_witness()'::regprocedure::oid
    ] LOOP
        IF (SELECT proowner FROM pg_proc WHERE oid=object_id)<>owner_id
           OR (SELECT prosecdef FROM pg_proc WHERE oid=object_id)
           OR EXISTS(SELECT FROM pg_proc p
                     CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
                     WHERE p.oid=object_id AND a.grantee<>owner_id)
        THEN RAISE insufficient_privilege USING MESSAGE='acceptance witness function access unavailable';
        END IF;
    END LOOP;
END;
$authority$;

