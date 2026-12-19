-- Disposable-only setup; do not install in application startup.
-- Requires workspace budget, delivery authority and project hold projection.
BEGIN;

CREATE TABLE hookstride_data.ops_destination_hold_projection (
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    delivery_epoch bigint NOT NULL CHECK (delivery_epoch > 0),
    allocation_id uuid NOT NULL,
    allocation_epoch bigint NOT NULL CHECK (allocation_epoch > 0),
    handoff_epoch uuid NOT NULL,
    request_id uuid NOT NULL,
    request_expires_at timestamptz NOT NULL,
    version bigint NOT NULL CHECK (version > 0),
    confirmed_at timestamptz NOT NULL,
    held boolean NOT NULL,
    PRIMARY KEY (project_id, destination_id),
    FOREIGN KEY (project_id, destination_id) REFERENCES hookstride_data.destinations(project_id, id)
);
REVOKE ALL ON TABLE hookstride_data.ops_destination_hold_projection FROM PUBLIC;

-- Retain exactly one immutable receipt per request, independent of the
-- currently projected state. A late retry cannot reopen a released fence.
CREATE TABLE hookstride_data.ops_destination_hold_receipts (
    LIKE hookstride_data.ops_destination_hold_projection INCLUDING CONSTRAINTS,
    PRIMARY KEY (workspace_id, request_id),
    UNIQUE (project_id, destination_id, version)
);
REVOKE ALL ON TABLE hookstride_data.ops_destination_hold_receipts FROM PUBLIC;

-- An exact retry reads the committed receipt without advancing the version.
-- This is a claim/permit fence receipt, not evidence of a drained worker.
CREATE FUNCTION hookstride_data.destination_ops_hold_change(
    target_id uuid, target_workspace uuid, target_project uuid, target_destination uuid,
    target_epoch bigint, target_allocation uuid, target_grant_epoch bigint, target_handoff uuid,
    expected_version bigint, target_held boolean, target_request uuid, not_after timestamptz
) RETURNS TABLE (hold_version bigint, fenced_at timestamptz)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    prior hookstride_data.ops_destination_hold_projection%ROWTYPE;
    receipt hookstride_data.ops_destination_hold_receipts%ROWTYPE;
    decision_time timestamptz;
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed'
       OR target_epoch IS NULL OR target_epoch <= 0
       OR expected_version IS NULL OR expected_version < 0
       OR target_held IS NULL OR target_request IS NULL OR not_after IS NULL OR NOT isfinite(not_after)
       OR NOT EXISTS (
          SELECT FROM hookstride_data.workspace_escrow_authority a
          WHERE a.singleton AND a.id = target_id FOR SHARE
       )
       OR NOT EXISTS (
          SELECT FROM hookstride_data.projects p
          JOIN hookstride_data.workspace_intake_projects w ON w.project_id = p.id
          WHERE p.id = target_project AND w.workspace_id = target_workspace
            AND p.active AND p.environment = 'production'
            AND p.delivery_authority_epoch = target_epoch
            AND p.delivery_authority_allocation_id = target_allocation
            AND p.delivery_authority_grant_epoch = target_grant_epoch
            AND p.delivery_authority_handoff_epoch = target_handoff
            AND p.delivery_authority_login IS NOT NULL
            AND p.delivery_publisher_login = session_user::regrole::oid
          FOR NO KEY UPDATE OF p FOR SHARE OF w
       )
       OR NOT EXISTS (
          SELECT FROM hookstride_data.destinations d
          WHERE d.project_id = target_project AND d.id = target_destination AND d.transport = 'http'
          FOR KEY SHARE
       )
       OR NOT EXISTS (
          SELECT FROM hookstride_data.workspace_intake_grants g
          JOIN hookstride_data.workspace_intake_grant_projects gp ON gp.allocation_id = g.allocation_id
          WHERE g.workspace_id = target_workspace AND g.allocation_id = target_allocation
            AND g.allocation_epoch = target_grant_epoch AND gp.project_id = target_project
            AND g.sealed_at IS NULL
          FOR SHARE OF g, gp
       ) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Destination Ops hold scope unavailable';
    END IF;
    IF EXISTS (
        SELECT FROM (VALUES
            ('hookstride_data.delivery_outbox'::regclass, 'ops_hold_destination_outbox', 19),
            ('hookstride_data.destination_permits'::regclass, 'ops_hold_destination_permit', 23)
        ) required(relation, name, flags)
        WHERE NOT EXISTS (
            SELECT FROM pg_trigger t
            WHERE t.tgrelid = required.relation AND t.tgname = required.name
              AND t.tgenabled IN ('O', 'A') AND t.tgtype = required.flags
              AND t.tgfoid = to_regprocedure('hookstride_data.guard_ops_destination_hold_acquisition()')
        )
    ) THEN
        RAISE object_not_in_prerequisite_state USING MESSAGE = 'Destination Ops acquisition guards unavailable';
    END IF;
    decision_time := clock_timestamp();
    IF NOT EXISTS (
        SELECT FROM hookstride_data.projects p, hookstride_data.workspace_intake_grants g
        WHERE p.id = target_project AND p.config_expires_at > decision_time
          AND g.allocation_id = target_allocation AND g.expires_at > decision_time
          AND g.month = date_trunc('month', decision_time AT TIME ZONE 'UTC')::date
    ) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Destination Ops hold authority expired';
    END IF;

    SELECT * INTO receipt FROM hookstride_data.ops_destination_hold_receipts r
    WHERE r.workspace_id = target_workspace AND r.request_id = target_request;
    IF FOUND THEN
        IF receipt.project_id <> target_project OR receipt.destination_id <> target_destination
           OR receipt.version - 1 <> expected_version OR receipt.request_expires_at <> not_after
           OR receipt.delivery_epoch <> target_epoch OR receipt.allocation_id <> target_allocation
           OR receipt.allocation_epoch <> target_grant_epoch OR receipt.handoff_epoch <> target_handoff
           OR receipt.held <> target_held THEN
            RAISE invalid_parameter_value USING MESSAGE = 'Destination Ops hold request does not match';
        END IF;
        RETURN QUERY SELECT receipt.version, receipt.confirmed_at;
        RETURN;
    END IF;

    SELECT * INTO prior FROM hookstride_data.ops_destination_hold_projection h
    WHERE h.project_id = target_project AND h.destination_id = target_destination;
    IF FOUND THEN
        IF prior.workspace_id <> target_workspace THEN
            RAISE insufficient_privilege USING MESSAGE = 'Destination Ops hold scope unavailable';
        END IF;
        IF prior.version <> expected_version THEN
            RAISE serialization_failure USING MESSAGE = 'Destination Ops hold version changed';
        END IF;
        IF (prior.delivery_epoch, prior.allocation_id, prior.allocation_epoch, prior.handoff_epoch)
           IS DISTINCT FROM (target_epoch, target_allocation, target_grant_epoch, target_handoff) THEN
            -- Releasing under a successor requires explicit reconciliation.
            -- Normal dashboard commands may never adopt an older hold.
            RAISE object_not_in_prerequisite_state USING MESSAGE = 'Destination Ops hold authority changed';
        END IF;
        IF prior.held = target_held THEN
            RAISE object_not_in_prerequisite_state USING MESSAGE = 'Destination Ops hold already has requested state';
        END IF;
    ELSIF expected_version <> 0 OR NOT target_held THEN
        RAISE serialization_failure USING MESSAGE = 'Initial destination Ops hold requires a pause at version zero';
    END IF;
    IF not_after <= decision_time OR not_after > decision_time + interval '15 minutes' THEN
        RAISE invalid_parameter_value USING MESSAGE = 'Destination Ops hold request expired or invalid';
    END IF;

    INSERT INTO hookstride_data.ops_destination_hold_projection
        (project_id, destination_id, workspace_id, delivery_epoch, allocation_id,
         allocation_epoch, handoff_epoch, request_id, request_expires_at, version, confirmed_at, held)
    VALUES (target_project, target_destination, target_workspace, target_epoch, target_allocation,
            target_grant_epoch, target_handoff, target_request, not_after, expected_version + 1,
            decision_time, target_held)
    ON CONFLICT (project_id, destination_id) DO UPDATE SET
        delivery_epoch = EXCLUDED.delivery_epoch, allocation_id = EXCLUDED.allocation_id,
        allocation_epoch = EXCLUDED.allocation_epoch, handoff_epoch = EXCLUDED.handoff_epoch,
        request_id = EXCLUDED.request_id, request_expires_at = EXCLUDED.request_expires_at,
        version = EXCLUDED.version, confirmed_at = EXCLUDED.confirmed_at, held = EXCLUDED.held;

    INSERT INTO hookstride_data.ops_destination_hold_receipts
        (project_id, destination_id, workspace_id, delivery_epoch, allocation_id,
         allocation_epoch, handoff_epoch, request_id, request_expires_at, version, confirmed_at, held)
    VALUES (target_project, target_destination, target_workspace, target_epoch, target_allocation,
            target_grant_epoch, target_handoff, target_request, not_after, expected_version + 1,
            decision_time, target_held);
    RETURN QUERY SELECT expected_version + 1, decision_time;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.destination_ops_hold_change(
    uuid, uuid, uuid, uuid, bigint, uuid, bigint, uuid, bigint, boolean, uuid, timestamptz
) FROM PUBLIC;

-- Separate EXECUTE grants: commissioning can enable pause without enabling resume.
CREATE FUNCTION hookstride_data.destination_ops_pause_publish(
    uuid, uuid, uuid, uuid, bigint, uuid, bigint, uuid, bigint, uuid, timestamptz
) RETURNS TABLE (hold_version bigint, fenced_at timestamptz)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT * FROM hookstride_data.destination_ops_hold_change($1,$2,$3,$4,$5,$6,$7,$8,$9,true,$10,$11);
$$;
REVOKE ALL ON FUNCTION hookstride_data.destination_ops_pause_publish(
    uuid, uuid, uuid, uuid, bigint, uuid, bigint, uuid, bigint, uuid, timestamptz
) FROM PUBLIC;

CREATE FUNCTION hookstride_data.destination_ops_resume_publish(
    uuid, uuid, uuid, uuid, bigint, uuid, bigint, uuid, bigint, uuid, timestamptz
) RETURNS TABLE (hold_version bigint, fenced_at timestamptz)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT * FROM hookstride_data.destination_ops_hold_change($1,$2,$3,$4,$5,$6,$7,$8,$9,false,$10,$11);
$$;
REVOKE ALL ON FUNCTION hookstride_data.destination_ops_resume_publish(
    uuid, uuid, uuid, uuid, bigint, uuid, bigint, uuid, bigint, uuid, timestamptz
) FROM PUBLIC;

-- This is a non-locking candidate filter, NOT a substitute for the trigger.
-- Explicit execute grants should go only to delivery logins; no table grants.
CREATE FUNCTION hookstride_data.destination_ops_pause_allows_candidate(target_project uuid, target_destination uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT NOT EXISTS (
        SELECT FROM hookstride_data.ops_destination_hold_projection h
        WHERE h.project_id = target_project AND h.destination_id = target_destination AND h.held
    )
    AND EXISTS (
        SELECT FROM hookstride_data.projects p WHERE p.id = target_project
          AND p.delivery_authority_login = session_user::regrole::oid
          AND current_setting('hookstride.delivery_epoch', true) = p.delivery_authority_epoch::text
    );
$$;
REVOKE ALL ON FUNCTION hookstride_data.destination_ops_pause_allows_candidate(uuid, uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_ops_destination_hold_acquisition()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    p uuid;
    d uuid;
    epoch bigint;
BEGIN
    IF TG_TABLE_NAME = 'delivery_outbox' THEN
        IF (NEW.scope_project, NEW.scope_destination) IS DISTINCT FROM (OLD.scope_project, OLD.scope_destination) THEN
            RAISE insufficient_privilege USING MESSAGE = 'Delivery destination scope is immutable';
        END IF;
        IF NEW.lease_token IS NULL OR NEW.lease_token IS NOT DISTINCT FROM OLD.lease_token THEN
            RETURN NEW;
        END IF;
        p := OLD.scope_project;
        d := OLD.scope_destination;
    ELSE
        IF TG_OP = 'UPDATE' AND NEW.lease_token IS NOT DISTINCT FROM OLD.lease_token THEN
            RETURN NEW;
        END IF;
        p := NEW.project_id;
        d := NEW.destination_id;
    END IF;
    SELECT delivery_authority_epoch INTO STRICT epoch
    FROM hookstride_data.projects WHERE id = p FOR SHARE;

    -- Pause survives an epoch rotation. Never expire or resume silently.
    -- Return no row for THIS acquisition only, including a lost claim race.
    IF EXISTS (
        SELECT FROM hookstride_data.ops_destination_hold_projection h
        WHERE h.project_id = p AND h.destination_id = d AND h.held
    ) THEN
        RETURN NULL;
    END IF;
    IF epoch > 0 AND current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE invalid_transaction_state USING MESSAGE = 'Ops destination fence requires READ COMMITTED';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.guard_ops_destination_hold_acquisition() FROM PUBLIC;
CREATE TRIGGER ops_hold_destination_outbox
BEFORE UPDATE OF lease_token, scope_project, scope_destination ON hookstride_data.delivery_outbox
FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_ops_destination_hold_acquisition();
CREATE TRIGGER ops_hold_destination_permit
BEFORE INSERT OR UPDATE OF lease_token ON hookstride_data.destination_permits
FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_ops_destination_hold_acquisition();
COMMIT;
