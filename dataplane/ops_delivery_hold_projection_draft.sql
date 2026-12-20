-- Disposable-only projection contract. Do not apply during application startup.
-- Depends on workspace_budget.sql and delivery_claim_authority_draft.sql.
BEGIN;

CREATE TABLE hookstride_data.ops_delivery_hold_projection (
    project_id uuid PRIMARY KEY REFERENCES hookstride_data.projects(id),
    workspace_id uuid NOT NULL,
    version bigint NOT NULL CHECK (version > 0),
    delivery_epoch bigint NOT NULL CHECK (delivery_epoch > 0),
    held boolean NOT NULL,
    request_id uuid NOT NULL,
    worker_observed_version bigint,
    CONSTRAINT ops_delivery_hold_observation_current
        CHECK (worker_observed_version IS NULL OR worker_observed_version = version)
);
REVOKE ALL ON TABLE hookstride_data.ops_delivery_hold_projection FROM PUBLIC;

-- Explicitly invoked by the configured publisher. Publishing is intent only:
-- it does not claim that any worker has observed or enforced the hold.
CREATE FUNCTION hookstride_data.project_ops_hold_publish(
    target_workspace uuid, target_project uuid, target_epoch bigint,
    expected_version bigint, target_held boolean, target_request uuid
) RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    prior hookstride_data.ops_delivery_hold_projection%ROWTYPE;
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed'
       OR target_epoch IS NULL OR target_epoch <= 0 OR expected_version IS NULL
       OR expected_version < 0 OR target_held IS NULL OR target_request IS NULL
       OR NOT EXISTS (
        SELECT FROM hookstride_data.projects p
        JOIN hookstride_data.workspace_intake_projects b ON b.project_id = p.id
        WHERE p.id = target_project AND b.workspace_id = target_workspace
          AND p.active AND p.environment = 'production'
          AND p.config_expires_at > statement_timestamp()
          AND p.delivery_authority_epoch = target_epoch
          AND p.delivery_authority_login IS NOT NULL
          AND p.delivery_publisher_login = session_user::regrole::oid
        FOR NO KEY UPDATE OF p FOR SHARE OF b
       ) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Ops hold projection scope unavailable';
    END IF;
    SELECT * INTO prior FROM hookstride_data.ops_delivery_hold_projection
        WHERE project_id = target_project FOR UPDATE;
    IF FOUND THEN
        IF prior.workspace_id <> target_workspace THEN
            RAISE insufficient_privilege USING MESSAGE = 'Ops hold projection scope unavailable';
        END IF;
        IF prior.request_id = target_request THEN
            IF prior.version - 1 = expected_version AND prior.held = target_held
               AND prior.delivery_epoch = target_epoch THEN
                RETURN prior.version;
            END IF;
            RAISE invalid_parameter_value USING MESSAGE = 'Ops hold request does not match';
        END IF;
        IF prior.version <> expected_version THEN
            RAISE serialization_failure USING MESSAGE = 'Ops hold version changed';
        END IF;
        -- A handoff must first reaffirm the existing intent at its new epoch.
        IF prior.delivery_epoch <> target_epoch AND prior.held <> target_held THEN
            RAISE invalid_parameter_value USING MESSAGE = 'Reaffirm hold before changing it in a new epoch';
        END IF;
    ELSIF expected_version <> 0 OR NOT target_held THEN
        RAISE serialization_failure USING MESSAGE = 'Initial Ops hold must start at version zero';
    END IF;
    INSERT INTO hookstride_data.ops_delivery_hold_projection
        (project_id, workspace_id, delivery_epoch, version, held, request_id)
    VALUES (target_project, target_workspace, target_epoch, expected_version + 1, target_held, target_request)
    ON CONFLICT (project_id) DO UPDATE SET
        delivery_epoch = EXCLUDED.delivery_epoch, version = EXCLUDED.version,
        held = EXCLUDED.held, request_id = EXCLUDED.request_id, worker_observed_version = NULL;
    RETURN expected_version + 1;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.project_ops_hold_publish(uuid, uuid, bigint, bigint, boolean, uuid)
    FROM PUBLIC;

-- This acknowledges only a successful scoped read by the pinned worker
-- authority. It is not evidence that every replica has stopped or drained.
CREATE FUNCTION hookstride_data.project_ops_hold_observe(
    target_workspace uuid, target_project uuid, target_epoch bigint
) RETURNS TABLE (version bigint, held boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed'
       OR target_epoch IS NULL OR target_epoch <= 0
       OR current_setting('hookstride.delivery_epoch', true) IS DISTINCT FROM target_epoch::text
       OR NOT EXISTS (
        SELECT FROM hookstride_data.projects p
        JOIN hookstride_data.workspace_intake_projects b ON b.project_id = p.id
        WHERE p.id = target_project AND b.workspace_id = target_workspace
          AND p.active AND p.environment = 'production'
          AND p.config_expires_at > statement_timestamp()
          AND p.delivery_authority_epoch = target_epoch
          AND p.delivery_authority_login = session_user::regrole::oid
        FOR SHARE OF p, b
       ) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Ops hold observation scope unavailable';
    END IF;
    RETURN QUERY UPDATE hookstride_data.ops_delivery_hold_projection h
        SET worker_observed_version = h.version
        WHERE h.project_id = target_project AND h.workspace_id = target_workspace
          AND h.delivery_epoch = target_epoch
        RETURNING h.version, h.held;
    IF NOT FOUND THEN
        RAISE object_not_in_prerequisite_state USING MESSAGE = 'No Ops hold projection for this epoch';
    END IF;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.project_ops_hold_observe(uuid, uuid, bigint) FROM PUBLIC;
-- The held projection is serialized against both fresh claims and final
-- dispatch permits. The normal authority trigger runs first. Clear/delete
-- paths must remain available for results that were already authorized.
CREATE FUNCTION hookstride_data.guard_ops_hold_delivery_acquisition()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    target_project uuid;
    target_epoch bigint;
    held boolean;
    hold_epoch bigint;
BEGIN
    IF TG_TABLE_NAME = 'delivery_outbox' THEN
        IF NEW.lease_token IS NULL OR NEW.lease_token IS NOT DISTINCT FROM OLD.lease_token THEN
            RETURN NEW;
        END IF;
        target_project := OLD.scope_project;
    ELSE
        IF TG_OP = 'UPDATE' AND NEW.lease_token IS NOT DISTINCT FROM OLD.lease_token THEN
            RETURN NEW;
        END IF;
        target_project := NEW.project_id;
    END IF;

    -- Take the project lock before reading the separate projection row.
    -- A waiting READ COMMITTED statement takes a fresh snapshot for the
    -- second query after the publisher commits. Reject stale snapshot modes.
    SELECT delivery_authority_epoch INTO STRICT target_epoch
    FROM hookstride_data.projects WHERE id = target_project FOR SHARE;
    IF target_epoch = 0 THEN
        RETURN NEW;
    END IF;
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE invalid_transaction_state USING MESSAGE = 'Ops dispatch fence requires READ COMMITTED';
    END IF;
    SELECT h.held, h.delivery_epoch INTO held, hold_epoch
    FROM hookstride_data.ops_delivery_hold_projection h WHERE h.project_id = target_project;
    IF FOUND AND (held OR hold_epoch <> target_epoch) THEN
        -- Keep existing outbox lease, retry and attempt state untouched.
        -- A worker that already acquired a permit can finish normally.
        RAISE object_not_in_prerequisite_state USING MESSAGE = 'Ops hold prevents delivery acquisition';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.guard_ops_hold_delivery_acquisition() FROM PUBLIC;

CREATE TRIGGER ops_hold_outbox_acquisition
BEFORE UPDATE OF lease_token ON hookstride_data.delivery_outbox
FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_ops_hold_delivery_acquisition();
CREATE TRIGGER ops_hold_permit_acquisition
BEFORE INSERT OR UPDATE OF lease_token ON hookstride_data.destination_permits
FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_ops_hold_delivery_acquisition();
COMMIT;
