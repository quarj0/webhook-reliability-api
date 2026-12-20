-- Explicit disposable setup after ops_destination_hold_draft.sql.
-- Does not activate the Django Ops route or change customer/project status.
BEGIN;

CREATE TABLE hookstride_data.ops_workspace_hold_projection (
    workspace_id uuid PRIMARY KEY,
    allocation_id uuid NOT NULL,
    allocation_epoch bigint NOT NULL CHECK (allocation_epoch > 0),
    delivery_epoch bigint NOT NULL CHECK (delivery_epoch > 0),
    handoff_epoch uuid NOT NULL,
    projects uuid[] NOT NULL CHECK (cardinality(projects) BETWEEN 1 AND 200),
    held boolean NOT NULL,
    version bigint NOT NULL CHECK (version > 0)
);

CREATE TABLE hookstride_data.ops_workspace_hold_receipts (
    workspace_id uuid NOT NULL,
    request_id uuid NOT NULL,
    version bigint NOT NULL CHECK (version > 0),
    held boolean NOT NULL,
    allocation_id uuid NOT NULL,
    allocation_epoch bigint NOT NULL,
    delivery_epoch bigint NOT NULL,
    handoff_epoch uuid NOT NULL,
    projects uuid[] NOT NULL,
    request_expires_at timestamptz NOT NULL,
    fenced_at timestamptz NOT NULL,
    PRIMARY KEY (workspace_id, request_id),
    UNIQUE (workspace_id, version)
);
REVOKE ALL ON TABLE hookstride_data.ops_workspace_hold_projection,
    hookstride_data.ops_workspace_hold_receipts FROM PUBLIC;

-- A database receipt is not fleet attestation and does not imply an HTTP drain.
CREATE FUNCTION hookstride_data.workspace_ops_hold_publish(
    target_id uuid, target_workspace uuid, target_projects uuid[],
    target_allocation uuid, target_grant_epoch bigint, target_epoch bigint,
    target_handoff uuid, expected_version bigint, target_held boolean,
    target_request uuid, not_after timestamptz
) RETURNS TABLE (hold_version bigint, fenced_at timestamptz)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    scope uuid[];
    bound uuid[];
    matched integer;
    prior hookstride_data.ops_workspace_hold_projection%ROWTYPE;
    receipt hookstride_data.ops_workspace_hold_receipts%ROWTYPE;
    decision_time timestamptz;
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed'
       OR target_workspace IS NULL OR target_handoff IS NULL OR target_allocation IS NULL
       OR target_id IS NULL OR target_grant_epoch IS NULL OR target_grant_epoch <= 0
       OR target_epoch IS NULL OR target_epoch <= 0
       OR target_projects IS NULL OR cardinality(target_projects) NOT BETWEEN 1 AND 200
       OR expected_version IS NULL OR expected_version < 0 OR target_held IS NULL
       OR target_request IS NULL OR not_after IS NULL OR NOT isfinite(not_after) THEN
        RAISE invalid_parameter_value USING MESSAGE = 'Invalid workspace Ops hold';
    END IF;
    SELECT array_agg(DISTINCT project ORDER BY project) INTO scope FROM unnest(target_projects) AS project
      WHERE project IS NOT NULL;
    IF scope IS NULL OR cardinality(scope) <> cardinality(target_projects) THEN
        RAISE invalid_parameter_value USING MESSAGE = 'Workspace Ops scope must list distinct projects';
    END IF;
    -- Match commissioning's lock order; do not lock outbox/destination rows.
    PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:' || target_workspace::text, 0));

    IF NOT EXISTS (
        SELECT FROM hookstride_data.workspace_escrow_authority a
        WHERE a.singleton AND a.id = target_id FOR SHARE
    ) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Workspace Ops target unavailable';
    END IF;
    SELECT array_agg(p.id ORDER BY p.id) INTO bound
    FROM hookstride_data.workspace_intake_projects w
    JOIN hookstride_data.projects p ON p.id = w.project_id
    WHERE w.workspace_id = target_workspace AND p.active AND p.environment = 'production';
    IF bound IS DISTINCT FROM scope THEN
        RAISE insufficient_privilege USING MESSAGE = 'Workspace Ops scope is not complete';
    END IF;
    PERFORM p.id FROM hookstride_data.projects p
    JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
    WHERE p.id=ANY(scope) AND w.workspace_id=target_workspace
      AND p.active AND p.environment='production'
      AND p.delivery_authority_epoch=target_epoch AND p.delivery_authority_login IS NOT NULL
      AND p.delivery_publisher_login=session_user::regrole::oid
      AND p.delivery_authority_allocation_id=target_allocation
      AND p.delivery_authority_grant_epoch=target_grant_epoch
      AND p.delivery_authority_handoff_epoch=target_handoff
    ORDER BY p.id FOR NO KEY UPDATE OF p FOR SHARE OF w;
    GET DIAGNOSTICS matched = ROW_COUNT;
    IF matched <> cardinality(scope) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Workspace Ops publisher authority unavailable';
    END IF;
    IF NOT EXISTS (
        SELECT FROM hookstride_data.workspace_intake_grants g
        WHERE g.workspace_id=target_workspace AND g.allocation_id=target_allocation
          AND g.allocation_epoch=target_grant_epoch AND g.sealed_at IS NULL FOR SHARE
    ) OR scope IS DISTINCT FROM (
        SELECT array_agg(gp.project_id ORDER BY gp.project_id)
        FROM hookstride_data.workspace_intake_grant_projects gp WHERE gp.allocation_id=target_allocation
    ) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Workspace Ops grant scope unavailable';
    END IF;

    decision_time := clock_timestamp();
    IF EXISTS (
        SELECT FROM hookstride_data.projects p WHERE p.id=ANY(scope)
          AND (p.config_expires_at IS NULL OR p.config_expires_at<=decision_time)
    ) OR NOT EXISTS (
        SELECT FROM hookstride_data.workspace_intake_grants g
        WHERE g.allocation_id=target_allocation AND g.expires_at>decision_time
          AND g.month=date_trunc('month',decision_time AT TIME ZONE 'UTC')::date
    ) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Workspace Ops authority expired';
    END IF;
    IF EXISTS (
        SELECT FROM (VALUES
            ('hookstride_data.events'::regclass, 'ops_workspace_event_admission', 7, ARRAY[]::text[]),
            ('hookstride_data.delivery_outbox'::regclass, 'ops_workspace_outbox_acquisition', 19,
                ARRAY['lease_token']::text[]),
            ('hookstride_data.destination_permits'::regclass, 'ops_workspace_permit_acquisition', 23,
                ARRAY['lease_token']::text[])
        ) required(relation,name,kind,columns)
        WHERE NOT EXISTS (
            SELECT FROM pg_trigger t
            JOIN pg_proc f ON f.oid=t.tgfoid
            WHERE t.tgrelid=required.relation AND t.tgname=required.name
              AND t.tgtype=required.kind AND t.tgenabled IN ('O','A')
              AND NOT t.tgisinternal AND t.tgqual IS NULL AND t.tgnargs=0
              AND COALESCE((
                  SELECT array_agg(a.attname::text ORDER BY a.attname::text)
                  FROM pg_attribute a WHERE a.attrelid=t.tgrelid
                    AND a.attnum=ANY(t.tgattr::smallint[]) AND NOT a.attisdropped
              ), ARRAY[]::text[])=required.columns
              AND f.oid=to_regprocedure('hookstride_data.guard_ops_workspace_hold()')
              AND f.prosecdef
        )
    ) THEN
        RAISE object_not_in_prerequisite_state USING MESSAGE = 'Workspace Ops guards unavailable';
    END IF;

    SELECT * INTO receipt FROM hookstride_data.ops_workspace_hold_receipts r
      WHERE r.workspace_id=target_workspace AND r.request_id=target_request;
    IF FOUND THEN
        IF (receipt.version,receipt.held,receipt.allocation_id,receipt.allocation_epoch,
            receipt.delivery_epoch,receipt.handoff_epoch,receipt.projects,receipt.request_expires_at)
            IS DISTINCT FROM (expected_version+1,target_held,target_allocation,target_grant_epoch,
                              target_epoch,target_handoff,scope,not_after) THEN
            RAISE invalid_parameter_value USING MESSAGE = 'Workspace Ops request does not match';
        END IF;
        RETURN QUERY SELECT receipt.version,receipt.fenced_at;
        RETURN;
    END IF;
    IF not_after<=decision_time OR not_after>decision_time+interval '15 minutes' THEN
        RAISE invalid_parameter_value USING MESSAGE = 'Workspace Ops request expired or invalid';
    END IF;
    SELECT * INTO prior FROM hookstride_data.ops_workspace_hold_projection h
      WHERE h.workspace_id=target_workspace;
    IF FOUND THEN
        IF prior.version<>expected_version OR prior.held=target_held
           OR (prior.allocation_id,prior.allocation_epoch,prior.delivery_epoch,prior.handoff_epoch,prior.projects)
               IS DISTINCT FROM (target_allocation,target_grant_epoch,target_epoch,target_handoff,scope) THEN
            RAISE serialization_failure USING MESSAGE = 'Workspace Ops hold requires reconciliation';
        END IF;
    ELSIF expected_version<>0 OR NOT target_held THEN
        RAISE serialization_failure USING MESSAGE = 'Initial workspace Ops hold requires version zero';
    END IF;
    INSERT INTO hookstride_data.ops_workspace_hold_projection
      (workspace_id,allocation_id,allocation_epoch,delivery_epoch,handoff_epoch,projects,held,version)
    VALUES (target_workspace,target_allocation,target_grant_epoch,target_epoch,target_handoff,scope,
            target_held,expected_version+1)
    ON CONFLICT (workspace_id) DO UPDATE
      SET held=EXCLUDED.held, version=EXCLUDED.version;
    INSERT INTO hookstride_data.ops_workspace_hold_receipts
      (workspace_id,request_id,version,held,allocation_id,allocation_epoch,delivery_epoch,
       handoff_epoch,projects,request_expires_at,fenced_at)
    VALUES (target_workspace,target_request,expected_version+1,target_held,target_allocation,target_grant_epoch,
            target_epoch,target_handoff,scope,not_after,decision_time);
    RETURN QUERY SELECT expected_version+1,decision_time;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.workspace_ops_hold_publish(
    uuid,uuid,uuid[],uuid,bigint,bigint,uuid,bigint,boolean,uuid,timestamptz
) FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_ops_workspace_hold()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    p uuid;
    w uuid;
    mode text;
BEGIN
    IF TG_TABLE_NAME = 'events' THEN
        p := NEW.project_id;
    ELSIF TG_TABLE_NAME = 'delivery_outbox' THEN
        IF NEW.lease_token IS NULL OR NEW.lease_token IS NOT DISTINCT FROM OLD.lease_token THEN
            RETURN NEW;
        END IF;
        p := OLD.scope_project;
    ELSE
        IF TG_OP = 'UPDATE' AND NEW.lease_token IS NOT DISTINCT FROM OLD.lease_token THEN
            RETURN NEW;
        END IF;
        p := NEW.project_id;
    END IF;
    SELECT environment INTO STRICT mode FROM hookstride_data.projects WHERE id=p FOR SHARE;
    IF mode <> 'production' THEN
        RETURN NEW;
    END IF;
    SELECT workspace_id INTO w FROM hookstride_data.workspace_intake_projects
      WHERE project_id=p FOR SHARE;
    IF NOT FOUND THEN
        RETURN NEW;
    END IF;
    -- The projection query must see changes committed while waiting on the
    -- project lock. Older transaction snapshots must not admit or dispatch.
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE invalid_transaction_state USING MESSAGE = 'Workspace Ops guard requires READ COMMITTED';
    END IF;
    IF EXISTS (SELECT FROM hookstride_data.ops_workspace_hold_projection h
               WHERE h.workspace_id=w AND h.held) THEN
        IF TG_TABLE_NAME='events' THEN
            -- Aborts the same transaction as the event, receipt and quota reservation.
            RAISE EXCEPTION USING ERRCODE='HSO01', MESSAGE='Workspace admission is suspended';
        END IF;
        RETURN NULL;
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.guard_ops_workspace_hold() FROM PUBLIC;

CREATE TRIGGER ops_workspace_event_admission BEFORE INSERT ON hookstride_data.events
FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_ops_workspace_hold();
CREATE TRIGGER ops_workspace_outbox_acquisition BEFORE UPDATE OF lease_token ON hookstride_data.delivery_outbox
FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_ops_workspace_hold();
CREATE TRIGGER ops_workspace_permit_acquisition BEFORE INSERT OR UPDATE OF lease_token ON hookstride_data.destination_permits
FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_ops_workspace_hold();

-- Reuse the existing opt-in worker eligibility predicate, preserving destination
-- holds. The worker sees a workspace hold without needing grants on either table.
CREATE OR REPLACE FUNCTION hookstride_data.destination_ops_pause_allows_candidate(
    target_project uuid, target_destination uuid
) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT NOT EXISTS (
        SELECT FROM hookstride_data.ops_destination_hold_projection h
        WHERE h.project_id=target_project AND h.destination_id=target_destination AND h.held
    )
    AND NOT EXISTS (
        SELECT FROM hookstride_data.workspace_intake_projects w
        JOIN hookstride_data.ops_workspace_hold_projection h ON h.workspace_id=w.workspace_id
        WHERE w.project_id=target_project AND h.held
    )
    AND EXISTS (
        SELECT FROM hookstride_data.projects p WHERE p.id=target_project
          AND p.delivery_authority_login=session_user::regrole::oid
          AND current_setting('hookstride.delivery_epoch',true)=p.delivery_authority_epoch::text
    );
$$;
REVOKE ALL ON FUNCTION hookstride_data.destination_ops_pause_allows_candidate(uuid,uuid) FROM PUBLIC;
COMMIT;
