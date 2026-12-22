-- Existing billing outage protection. These bounds are independent of plans.
-- No alternative spendable balance is introduced. A held event is not queued,
-- and its charge must pass the existing workspace escrow trigger exactly once.
CREATE TABLE IF NOT EXISTS hookstride_data.credit_hold_runtime (
    singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
    worker_until timestamptz,
    admission_contract_version smallint NOT NULL DEFAULT 0 CHECK(admission_contract_version IN (0,1)),
    hold_seconds integer NOT NULL DEFAULT 86400 CHECK(hold_seconds BETWEEN 60 AND 86400),
    workspace_items integer NOT NULL DEFAULT 1000 CHECK(workspace_items BETWEEN 1 AND 1000),
    workspace_bytes bigint NOT NULL DEFAULT 16777216 CHECK(workspace_bytes BETWEEN 1 AND 16777216),
    fleet_items integer NOT NULL DEFAULT 100000 CHECK(fleet_items BETWEEN 1 AND 100000),
    fleet_bytes bigint NOT NULL DEFAULT 1073741824 CHECK(fleet_bytes BETWEEN 1 AND 1073741824),
    active_items bigint NOT NULL DEFAULT 0 CHECK(active_items>=0),
    active_bytes bigint NOT NULL DEFAULT 0 CHECK(active_bytes>=0)
);
INSERT INTO hookstride_data.credit_hold_runtime (singleton) VALUES (true) ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS hookstride_data.credit_holds (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES hookstride_data.projects(id),
    workspace_id uuid NOT NULL,
    source_activation uuid,
    units integer NOT NULL CHECK(units BETWEEN 1 AND 1000),
    items integer NOT NULL CHECK(items BETWEEN 1 AND 1000 AND items>=units),
    routed_items integer NOT NULL CHECK(routed_items BETWEEN 0 AND items),
    stored_bytes bigint NOT NULL CHECK(stored_bytes BETWEEN 0 AND 16777216),
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL CHECK(expires_at>created_at),
    next_check_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    state text NOT NULL DEFAULT 'held' CHECK(state IN ('held','released','expired')),
    finalized_at timestamptz,
    CHECK ((state = 'held') = (finalized_at IS NULL)),
    UNIQUE(project_id,id)
);
CREATE INDEX IF NOT EXISTS credit_holds_workspace_idx ON hookstride_data.credit_holds(workspace_id) WHERE state='held';
CREATE INDEX IF NOT EXISTS credit_holds_due_idx ON hookstride_data.credit_holds(next_check_at,id) WHERE state='held';
CREATE INDEX IF NOT EXISTS credit_holds_expiry_idx ON hookstride_data.credit_holds(expires_at,id) WHERE state='held';
CREATE INDEX IF NOT EXISTS credit_holds_finalized_idx ON hookstride_data.credit_holds(finalized_at,id) WHERE state<>'held';

ALTER TABLE hookstride_data.events ADD COLUMN IF NOT EXISTS credit_hold_id uuid;
ALTER TABLE hookstride_data.events ADD COLUMN IF NOT EXISTS credit_hold_expires_at timestamptz;
ALTER TABLE hookstride_data.acceptance_receipts ADD COLUMN IF NOT EXISTS credit_hold_id uuid;
ALTER TABLE hookstride_data.inbound_receipts ADD COLUMN IF NOT EXISTS credit_hold_id uuid;
-- Receipt status is independent of a subsequently pruned hold or payload.
ALTER TABLE hookstride_data.inbound_receipts ADD COLUMN IF NOT EXISTS credit_hold_status text;
ALTER TABLE hookstride_data.inbound_receipts ADD COLUMN IF NOT EXISTS credit_hold_expires_at timestamptz;
CREATE INDEX IF NOT EXISTS credit_held_events_idx ON hookstride_data.events(project_id,credit_hold_id) WHERE credit_hold_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS expired_credit_hold_events_idx ON hookstride_data.events(credit_hold_expires_at,id) WHERE status='expired_for_credits';
CREATE INDEX IF NOT EXISTS credit_held_acceptance_receipts_idx ON hookstride_data.acceptance_receipts(project_id,credit_hold_id) WHERE credit_hold_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS credit_held_inbound_receipts_idx ON hookstride_data.inbound_receipts(project_id,credit_hold_id) WHERE credit_hold_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS hookstride_data.credit_hold_expiry_notices (
    workspace_id uuid NOT NULL,
    bucket timestamptz NOT NULL,
    expired_units bigint NOT NULL CHECK(expired_units>0),
    expired_routed_items bigint NOT NULL CHECK(expired_routed_items>=0),
    notified_at timestamptz,
    PRIMARY KEY(workspace_id,bucket)
);
CREATE INDEX IF NOT EXISTS credit_hold_notice_due_idx ON hookstride_data.credit_hold_expiry_notices(bucket,workspace_id) WHERE notified_at IS NULL;
CREATE INDEX IF NOT EXISTS credit_hold_notice_cleanup_idx ON hookstride_data.credit_hold_expiry_notices(notified_at,workspace_id,bucket) WHERE notified_at IS NOT NULL;

-- Ready held work has priority over new traffic when a top-up arrives.
-- This is not an additional spendable ledger or an entitlement. A paused,
-- revoked, stale or expired hold cannot prevent otherwise-funded intake.
CREATE OR REPLACE FUNCTION hookstride_data.credit_hold_priority_units(owner_id uuid)
RETURNS bigint LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT COALESCE(sum(h.units),0)::bigint
    FROM hookstride_data.credit_holds h
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=h.project_id AND b.workspace_id=h.workspace_id
    JOIN hookstride_data.workspace_intake_grants g ON g.workspace_id=h.workspace_id
        AND g.month=date_trunc('month',clock_timestamp() AT TIME ZONE 'UTC')::date
        AND g.sealed_at IS NULL AND g.expires_at>clock_timestamp()
    JOIN hookstride_data.workspace_intake_grant_projects gp
        ON gp.allocation_id=g.allocation_id AND gp.project_id=h.project_id
    JOIN hookstride_data.projects p ON p.id=h.project_id AND p.active AND p.environment='production'
        AND p.config_expires_at>clock_timestamp()
    WHERE h.workspace_id=owner_id AND h.state='held' AND h.expires_at>clock_timestamp()
      AND NOT EXISTS (
        SELECT 1 FROM hookstride_data.events e
        LEFT JOIN hookstride_data.destinations d ON d.project_id=e.project_id AND d.id=e.destination_id
        WHERE e.project_id=h.project_id AND e.credit_hold_id=h.id AND
          (d.id IS NULL OR NOT d.active OR d.transport NOT IN ('http','polling') OR
            (d.transport='polling' AND (p.polling_admission_epoch IS NULL OR NOT EXISTS (
                SELECT 1 FROM hookstride_data.polling_streams stream
                WHERE stream.project_id=e.project_id AND stream.destination_id=e.destination_id
            ))))
      )
      AND (
        h.source_activation IS NULL OR EXISTS (
            SELECT 1 FROM hookstride_data.managed_inbound_authority a WHERE a.project_id=h.project_id
              AND a.activation_id=h.source_activation AND a.prepared_allocation_id IS NULL
              AND a.expires_at>clock_timestamp()
        )
      )
      AND NOT EXISTS (
        SELECT 1 FROM hookstride_data.inbound_receipts r WHERE r.project_id=h.project_id AND r.credit_hold_id=h.id
          AND NOT EXISTS (SELECT 1 FROM hookstride_data.inbound_source_configs s WHERE s.project_id=r.project_id
                           AND s.id=r.source_id AND s.expires_at>clock_timestamp())
      );
$$;
REVOKE ALL ON FUNCTION hookstride_data.credit_hold_priority_units(uuid) FROM PUBLIC;

-- Coordinator never runs on ordinary funded admission. The singleton is
-- acquired before checking workspace usage; competing project IDs do not
-- create separate buffers. Include JSON storage expansion and fan-out copies.
CREATE OR REPLACE FUNCTION hookstride_data.reserve_credit_hold(target uuid, quantity integer, requested_items integer, routed integer, payload_bytes bigint, inbound_activation uuid)
RETURNS TABLE(hold_id uuid, deadline timestamptz)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE
    owner_id uuid;
    capacity hookstride_data.credit_hold_runtime%ROWTYPE;
    totals record;
    now_at timestamptz;
    previous_lock_timeout text;
BEGIN
    IF quantity NOT BETWEEN 1 AND 1000 OR requested_items NOT BETWEEN quantity AND 1000
       OR routed NOT BETWEEN 0 AND requested_items OR payload_bytes NOT BETWEEN 0 AND 16777216 THEN
        RAISE EXCEPTION USING ERRCODE='HS430',MESSAGE='credit hold buffer full';
    END IF;

    -- Only an actual commissioned Production workspace with a fresh, intact
    -- exhausted grant can hold. Testing, missing grants and stale configuration
    -- retain their existing rejection. A local fixture quota is not authority.
    SELECT b.workspace_id INTO owner_id
    FROM hookstride_data.projects p
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
    JOIN hookstride_data.workspace_intake_grants g
      ON g.workspace_id=b.workspace_id
      AND g.month=date_trunc('month',clock_timestamp() AT TIME ZONE 'UTC')::date
    JOIN hookstride_data.workspace_intake_grant_projects gp
      ON gp.allocation_id=g.allocation_id AND gp.project_id=p.id
    WHERE p.id=target AND p.active AND p.environment='production'
      AND p.config_expires_at>clock_timestamp() AND g.sealed_at IS NULL
      AND g.expires_at>clock_timestamp() AND g.allocated-g.consumed-hookstride_data.credit_hold_priority_units(b.workspace_id)<quantity
      AND (inbound_activation IS NULL OR EXISTS (SELECT 1 FROM hookstride_data.managed_inbound_authority a
          WHERE a.project_id=p.id AND a.activation_id=inbound_activation
            AND a.prepared_allocation_id IS NULL AND a.expires_at>clock_timestamp()))
    FOR SHARE OF p,b,g,gp;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HS429',MESSAGE='credit hold requires a current exhausted workspace grant';
    END IF;

    -- An exhausted hold must not queue behind the fleet ledger long enough
    -- to starve shared writers doing funded work. Apply this budget to this
    -- capacity lock alone, never lengthening a stricter caller budget. No
    -- hold or receipt from this request can commit on the exception path.
    previous_lock_timeout:=current_setting('lock_timeout');
    BEGIN
        IF previous_lock_timeout::interval=interval '0' OR
           previous_lock_timeout::interval>interval '15 milliseconds' THEN
            PERFORM set_config('lock_timeout','15ms',true);
        END IF;
        SELECT * INTO capacity FROM hookstride_data.credit_hold_runtime WHERE singleton FOR UPDATE;
        PERFORM set_config('lock_timeout',previous_lock_timeout,true);
    EXCEPTION WHEN lock_not_available THEN
        RAISE EXCEPTION USING ERRCODE='HS432',MESSAGE='credit hold capacity is busy';
    END;
    now_at:=clock_timestamp();
    IF capacity.admission_contract_version<>1 OR capacity.worker_until IS NULL OR capacity.worker_until<=now_at THEN
        RAISE EXCEPTION USING ERRCODE='HS429',MESSAGE='credit hold worker unavailable';
    END IF;
    -- The capacity lock can wait; the already-locked authority must still
    -- have a fresh lease at the actual persistence decision.
    IF NOT EXISTS (
        SELECT 1 FROM hookstride_data.projects p
        JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
        JOIN hookstride_data.workspace_intake_grants g ON g.workspace_id=b.workspace_id
          AND g.month=date_trunc('month',now_at AT TIME ZONE 'UTC')::date
        JOIN hookstride_data.workspace_intake_grant_projects gp
          ON gp.allocation_id=g.allocation_id AND gp.project_id=p.id
        WHERE p.id=target AND b.workspace_id=owner_id AND p.active AND p.environment='production'
          AND p.config_expires_at>now_at AND g.sealed_at IS NULL AND g.expires_at>now_at
          AND g.allocated-g.consumed-hookstride_data.credit_hold_priority_units(owner_id)<quantity
    ) OR (inbound_activation IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM hookstride_data.managed_inbound_authority a WHERE a.project_id=target
          AND a.activation_id=inbound_activation AND a.prepared_allocation_id IS NULL AND a.expires_at>now_at
    )) THEN
        RAISE EXCEPTION USING ERRCODE='HS429',MESSAGE='credit hold authority is no longer current';
    END IF;


    SELECT COALESCE(sum(h.items),0) AS items,COALESCE(sum(h.stored_bytes),0) AS bytes
    INTO totals FROM hookstride_data.credit_holds h WHERE h.workspace_id=owner_id AND h.state='held';
    IF requested_items > capacity.workspace_items - totals.items
       OR payload_bytes > capacity.workspace_bytes - totals.bytes
       OR requested_items > capacity.fleet_items - capacity.active_items
       OR payload_bytes > capacity.fleet_bytes - capacity.active_bytes THEN
        RAISE EXCEPTION USING ERRCODE='HS430',MESSAGE='credit hold buffer full';
    END IF;

    deadline:=now_at+make_interval(secs=>capacity.hold_seconds);
    INSERT INTO hookstride_data.credit_holds(project_id,workspace_id,source_activation,units,items,routed_items,stored_bytes,created_at,expires_at)
    VALUES(target,owner_id,inbound_activation,quantity,requested_items,routed,payload_bytes,now_at,deadline)
    RETURNING id INTO hold_id;
    UPDATE hookstride_data.credit_hold_runtime
    SET active_items=active_items+requested_items,active_bytes=active_bytes+payload_bytes WHERE singleton;
    RETURN NEXT;
END;
$$;

-- The charge is consumed ONLY by the existing monthly_usage trigger. This
-- helper is called after project and destination locks. A failed charge aborts
-- its enclosing subtransaction; an expired group is never charged.
CREATE OR REPLACE FUNCTION hookstride_data.fund_credit_hold(target uuid)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE
    h hookstride_data.credit_holds%ROWTYPE;
    allowance bigint;
    candidate_project uuid;
    candidate_workspace uuid;
    endpoint record;
BEGIN
    SELECT project_id,workspace_id INTO candidate_project,candidate_workspace
      FROM hookstride_data.credit_holds WHERE id=target AND state='held';
    IF NOT FOUND THEN RETURN false; END IF;
    SELECT p.monthly_limit INTO allowance FROM hookstride_data.projects p
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
    WHERE p.id=candidate_project AND b.workspace_id=candidate_workspace AND p.active
      AND p.environment='production' AND p.config_expires_at>clock_timestamp() FOR SHARE OF p,b;
    IF NOT FOUND THEN RETURN false; END IF;
    SELECT * INTO h FROM hookstride_data.credit_holds WHERE id=target AND state='held'
      AND project_id=candidate_project AND workspace_id=candidate_workspace FOR UPDATE SKIP LOCKED;
    IF NOT FOUND OR h.expires_at<=clock_timestamp() THEN RETURN false; END IF;
    IF (SELECT count(*) FROM hookstride_data.events e
        WHERE e.project_id=h.project_id AND e.credit_hold_id=h.id AND e.status='held_for_credits') <> h.routed_items
       OR EXISTS (SELECT 1 FROM hookstride_data.events e WHERE e.project_id=h.project_id
            AND e.credit_hold_id=h.id AND e.status<>'held_for_credits') THEN
        RAISE EXCEPTION 'credit hold event cardinality changed';
    END IF;

    -- Destinations must remain valid and active. Release the particular
    -- already-routed/transformed events; never reroute from a changed source.
    FOR endpoint IN
      SELECT d.id,d.transport,d.active,p.polling_admission_epoch
      FROM hookstride_data.destinations d
      JOIN hookstride_data.projects p ON p.id=d.project_id
      WHERE d.project_id=h.project_id AND d.id IN (
          SELECT e.destination_id FROM hookstride_data.events e
          WHERE e.project_id=h.project_id AND e.credit_hold_id=h.id AND e.status='held_for_credits'
      ) ORDER BY d.id FOR SHARE OF d
    LOOP
      IF NOT endpoint.active OR endpoint.transport NOT IN ('http','polling')
         OR (endpoint.transport='polling' AND (endpoint.polling_admission_epoch IS NULL OR NOT EXISTS (
             SELECT 1 FROM hookstride_data.polling_streams s
             WHERE s.project_id=h.project_id AND s.destination_id=endpoint.id
         ))) THEN RETURN false; END IF;
    END LOOP;
    IF h.source_activation IS NOT NULL THEN
        PERFORM 1 FROM hookstride_data.managed_inbound_authority a WHERE a.project_id=h.project_id
          AND a.activation_id=h.source_activation AND a.prepared_allocation_id IS NULL
          AND a.expires_at>clock_timestamp() FOR SHARE;
        IF NOT FOUND THEN RETURN false; END IF;
        PERFORM s.id FROM hookstride_data.inbound_source_configs s
          WHERE s.project_id=h.project_id AND EXISTS (
            SELECT 1 FROM hookstride_data.inbound_receipts r WHERE r.project_id=h.project_id
              AND r.credit_hold_id=h.id AND r.source_id=s.id
          ) ORDER BY s.id FOR SHARE;
    END IF;
    IF EXISTS (
        SELECT 1 FROM hookstride_data.inbound_receipts r
        WHERE r.project_id=h.project_id AND r.credit_hold_id=h.id AND NOT EXISTS (
            SELECT 1 FROM hookstride_data.inbound_source_configs s
            WHERE s.project_id=r.project_id AND s.id=r.source_id AND s.expires_at>clock_timestamp()
        )
    ) THEN RETURN false; END IF;

    -- Same canonical polling lock order as normal fan-out, before metering.
    PERFORM s.destination_id FROM hookstride_data.polling_streams s
      JOIN hookstride_data.destinations d ON d.project_id=s.project_id AND d.id=s.destination_id
      WHERE s.project_id=h.project_id AND d.transport='polling' AND EXISTS (
        SELECT 1 FROM hookstride_data.events e WHERE e.project_id=h.project_id
          AND e.credit_hold_id=h.id AND e.destination_id=s.destination_id
          AND e.status='held_for_credits'
      ) ORDER BY s.destination_id FOR UPDATE OF s;

    BEGIN
      -- Mark the exact internal hold being funded so the normal grant trigger
      -- does not reserve its own units (or other holds) against this charge.
      PERFORM set_config('hookstride.credit_hold_funding',h.id::text,true);
      INSERT INTO hookstride_data.monthly_usage(project_id,month,accepted)
      SELECT h.project_id,date_trunc('month',clock_timestamp() AT TIME ZONE 'UTC')::date,h.units
      WHERE allowance IS NULL OR allowance>=h.units
      ON CONFLICT(project_id,month) DO UPDATE SET accepted=monthly_usage.accepted+excluded.accepted
      WHERE allowance IS NULL OR monthly_usage.accepted<=allowance-excluded.accepted;
      IF NOT FOUND THEN
          PERFORM set_config('hookstride.credit_hold_funding','',true);
          RETURN false;
      END IF;
      PERFORM set_config('hookstride.credit_hold_funding','',true);
      -- Transaction may have waited for the grant lock until after expiry.
      IF h.expires_at<=clock_timestamp() THEN
          RAISE EXCEPTION USING ERRCODE='HS431',MESSAGE='credit hold expired during funding';
      END IF;
      UPDATE hookstride_data.events SET status='pending'
      WHERE project_id=h.project_id AND credit_hold_id=h.id AND status='held_for_credits';
      INSERT INTO hookstride_data.delivery_outbox(event_id,scope_project,scope_destination)
      SELECT e.id,e.project_id,e.destination_id FROM hookstride_data.events e
        JOIN hookstride_data.destinations d ON d.project_id=e.project_id AND d.id=e.destination_id
      WHERE e.project_id=h.project_id AND e.credit_hold_id=h.id AND d.transport='http';
      FOR endpoint IN
        SELECT e.destination_id,e.id FROM hookstride_data.events e
          JOIN hookstride_data.destinations d ON d.project_id=e.project_id AND d.id=e.destination_id
        WHERE e.project_id=h.project_id AND e.credit_hold_id=h.id AND d.transport='polling'
        ORDER BY e.destination_id,e.id
      LOOP
        IF hookstride_data.publish_polling_item(h.project_id,endpoint.destination_id,endpoint.id)<=0 THEN
          RAISE EXCEPTION 'held polling publication failed';
        END IF;
      END LOOP;
      IF h.expires_at<=clock_timestamp() THEN
          RAISE EXCEPTION USING ERRCODE='HS431',MESSAGE='credit hold expired during funding';
      END IF;
      -- Acquire the global capacity row before the final deadline decision.
      -- It may have been held by another exhausted workspace's admission.
      UPDATE hookstride_data.acceptance_receipts r SET result=(
        SELECT jsonb_agg(item || '{"status":"pending"}'::jsonb ORDER BY ordinal)
        FROM jsonb_array_elements(r.result) WITH ORDINALITY AS elements(item,ordinal)
      ) WHERE r.project_id=h.project_id AND r.credit_hold_id=h.id;
      UPDATE hookstride_data.inbound_receipts SET credit_hold_status='released'
        WHERE project_id=h.project_id AND credit_hold_id=h.id;
      UPDATE hookstride_data.credit_hold_runtime
        SET active_items=active_items-h.items,active_bytes=active_bytes-h.stored_bytes WHERE singleton;
      -- A grant or capacity lock can have delayed this transaction.
      -- Recheck current project/source time-bounded authority before the
      -- single final release decision, not just at the start of the sweep.
      IF NOT EXISTS (SELECT 1 FROM hookstride_data.projects p WHERE p.id=h.project_id
            AND p.active AND p.environment='production' AND p.config_expires_at>clock_timestamp())
         OR (h.source_activation IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM hookstride_data.managed_inbound_authority a WHERE a.project_id=h.project_id
              AND a.activation_id=h.source_activation AND a.prepared_allocation_id IS NULL
              AND a.expires_at>clock_timestamp()
         )) OR EXISTS (
            SELECT 1 FROM hookstride_data.inbound_receipts r WHERE r.project_id=h.project_id
              AND r.credit_hold_id=h.id AND NOT EXISTS (
                SELECT 1 FROM hookstride_data.inbound_source_configs s WHERE s.project_id=r.project_id
                  AND s.id=r.source_id AND s.expires_at>clock_timestamp()
              )
         ) THEN
          RAISE EXCEPTION USING ERRCODE='HS431',MESSAGE='credit hold authority expired during funding';
      END IF;
      UPDATE hookstride_data.credit_holds SET state='released',finalized_at=clock_timestamp()
        WHERE id=h.id AND expires_at>clock_timestamp();
      IF NOT FOUND THEN
          RAISE EXCEPTION USING ERRCODE='HS431',MESSAGE='credit hold expired during funding';
      END IF;
    EXCEPTION WHEN SQLSTATE 'HS429' OR SQLSTATE 'HSB02' OR SQLSTATE 'HS431' THEN
      RETURN false;
    END;
    RETURN true;
END;
$$;

CREATE OR REPLACE FUNCTION hookstride_data.expire_credit_hold(target uuid)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE
    h hookstride_data.credit_holds%ROWTYPE;
    now_at timestamptz;
    routed bigint;
    candidate_project uuid;
BEGIN
    SELECT project_id INTO candidate_project FROM hookstride_data.credit_holds
     WHERE id=target AND state='held';
    IF NOT FOUND THEN RETURN false; END IF;
    PERFORM 1 FROM hookstride_data.projects WHERE id=candidate_project FOR SHARE;
    IF NOT FOUND THEN RETURN false; END IF;
    SELECT * INTO h FROM hookstride_data.credit_holds
      WHERE id=target AND project_id=candidate_project AND state='held' FOR UPDATE SKIP LOCKED;
    now_at:=clock_timestamp();
    IF NOT FOUND OR h.expires_at>now_at THEN RETURN false; END IF;
    -- No outbox exists for held events. Scrub payload and retain only metadata
    -- and idempotent receipts. This status is never replayable.
    UPDATE hookstride_data.events SET status='expired_for_credits',payload='null'::jsonb
      WHERE project_id=h.project_id AND credit_hold_id=h.id AND status='held_for_credits';
    GET DIAGNOSTICS routed=ROW_COUNT;
    UPDATE hookstride_data.acceptance_receipts r SET result=(
      SELECT jsonb_agg(item || '{"status":"expired_for_credits"}'::jsonb ORDER BY ordinal)
      FROM jsonb_array_elements(r.result) WITH ORDINALITY AS elements(item,ordinal)
    ) WHERE r.project_id=h.project_id AND r.credit_hold_id=h.id;
    UPDATE hookstride_data.inbound_receipts SET credit_hold_status='expired_for_credits'
      WHERE project_id=h.project_id AND credit_hold_id=h.id;
    UPDATE hookstride_data.credit_holds SET state='expired',finalized_at=now_at WHERE id=h.id;
    UPDATE hookstride_data.credit_hold_runtime
      SET active_items=active_items-h.items,active_bytes=active_bytes-h.stored_bytes WHERE singleton;
    INSERT INTO hookstride_data.credit_hold_expiry_notices AS n(workspace_id,bucket,expired_units,expired_routed_items)
      VALUES(h.workspace_id,date_bin(interval '5 minutes',clock_timestamp(),'2000-01-01'::timestamptz),h.units,routed)
      ON CONFLICT(workspace_id,bucket) DO UPDATE
        SET expired_units=n.expired_units+excluded.expired_units,
            expired_routed_items=n.expired_routed_items+excluded.expired_routed_items
        WHERE n.notified_at IS NULL;
    IF NOT FOUND THEN RAISE EXCEPTION 'credit hold notice bucket already published'; END IF;
    RETURN true;
END;
$$;

-- All three functions are internal. Schema owner/sync role owns lifecycle;
-- the intake role needs only reserve permission plus its existing writes.
REVOKE ALL ON FUNCTION hookstride_data.reserve_credit_hold(uuid,integer,integer,integer,bigint,uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.fund_credit_hold(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.expire_credit_hold(uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.guard_credit_hold_dispatch()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM hookstride_data.events e WHERE e.id=NEW.event_id
               AND e.status IN ('held_for_credits','expired_for_credits')) THEN
        RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='credit hold is not funded';
    END IF;
    RETURN NEW;
END;
$$;
CREATE OR REPLACE TRIGGER credit_hold_outbox_guard BEFORE INSERT ON hookstride_data.delivery_outbox
FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_credit_hold_dispatch();
CREATE OR REPLACE TRIGGER credit_hold_polling_guard BEFORE INSERT ON hookstride_data.polling_items
FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_credit_hold_dispatch();

CREATE OR REPLACE FUNCTION hookstride_data.release_deleted_credit_hold_capacity()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    IF OLD.state='held' THEN
        IF EXISTS (SELECT 1 FROM hookstride_data.projects p WHERE p.id=OLD.project_id AND p.active) THEN
            RAISE EXCEPTION USING ERRCODE='23514',
                MESSAGE='active acknowledged credit hold cannot be deleted';
        END IF;
        UPDATE hookstride_data.credit_hold_runtime SET active_items=active_items-OLD.items,
            active_bytes=active_bytes-OLD.stored_bytes WHERE singleton;
    END IF;
    RETURN OLD;
END;
$$;
CREATE OR REPLACE TRIGGER credit_hold_erasure_capacity BEFORE DELETE ON hookstride_data.credit_holds
FOR EACH ROW EXECUTE FUNCTION hookstride_data.release_deleted_credit_hold_capacity();

DO $migration$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='hookstride_data.events'::regclass
                    AND conname='events_credit_hold_scope') THEN
        ALTER TABLE hookstride_data.events ADD CONSTRAINT events_credit_hold_scope
            FOREIGN KEY(project_id,credit_hold_id) REFERENCES hookstride_data.credit_holds(project_id,id)
            ON DELETE SET NULL(credit_hold_id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='hookstride_data.acceptance_receipts'::regclass
                    AND conname='acceptance_receipt_credit_hold_scope') THEN
        ALTER TABLE hookstride_data.acceptance_receipts ADD CONSTRAINT acceptance_receipt_credit_hold_scope
            FOREIGN KEY(project_id,credit_hold_id) REFERENCES hookstride_data.credit_holds(project_id,id)
            ON DELETE SET NULL(credit_hold_id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='hookstride_data.inbound_receipts'::regclass
                    AND conname='inbound_receipt_credit_hold_scope') THEN
        ALTER TABLE hookstride_data.inbound_receipts ADD CONSTRAINT inbound_receipt_credit_hold_scope
            FOREIGN KEY(project_id,credit_hold_id) REFERENCES hookstride_data.credit_holds(project_id,id)
            ON DELETE SET NULL(credit_hold_id);
    END IF;
END;
$migration$;
REVOKE ALL ON FUNCTION hookstride_data.guard_credit_hold_dispatch() FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.release_deleted_credit_hold_capacity() FROM PUBLIC;
