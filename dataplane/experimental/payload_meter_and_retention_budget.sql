-- Review-only transactional candidate. NOT embedded in schema.go, installed
-- by a live rollout or granted to an API/worker role. The database owner
-- may install it in a disposable fixture. All tables are intentionally empty.

CREATE TABLE hookstride_data.candidate_payload_lots (
    workspace_id uuid NOT NULL,
    lot_id uuid NOT NULL,
    approved_offer_id uuid NOT NULL,
    unit_policy text NOT NULL CHECK (unit_policy IN ('event-v1','payload-64kib-v1')),
    allocated_units bigint NOT NULL CHECK (allocated_units BETWEEN 1 AND 1000000000000),
    consumed_units bigint NOT NULL DEFAULT 0 CHECK (consumed_units>=0 AND consumed_units<=allocated_units),
    expires_at timestamptz NOT NULL CHECK (isfinite(expires_at)),
    PRIMARY KEY(workspace_id,lot_id)
);
CREATE TABLE hookstride_data.candidate_payload_meter_receipts (
    project_id uuid NOT NULL REFERENCES hookstride_data.projects(id),
    scope text NOT NULL CHECK (octet_length(scope) BETWEEN 1 AND 1024),
    acceptance_key text NOT NULL CHECK (octet_length(acceptance_key) BETWEEN 1 AND 1024),
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint)=32),
    workspace_id uuid NOT NULL,
    lot_id uuid NOT NULL,
    payload_bytes integer NOT NULL CHECK (payload_bytes BETWEEN 0 AND 262144),
    event_count smallint NOT NULL CHECK (event_count=1),
    charged_units smallint NOT NULL CHECK (charged_units BETWEEN 1 AND 4),
    accepted_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
    FOREIGN KEY(workspace_id,lot_id) REFERENCES hookstride_data.candidate_payload_lots(workspace_id,lot_id),
    PRIMARY KEY(project_id,scope,acceptance_key)
);
CREATE TABLE hookstride_data.candidate_payload_monthly_usage (
    project_id uuid NOT NULL REFERENCES hookstride_data.projects(id),
    month date NOT NULL CHECK (extract(day FROM month)=1),
    event_count bigint NOT NULL CHECK (event_count>=0),
    credit_units bigint NOT NULL CHECK (credit_units>=event_count),
    PRIMARY KEY(project_id,month)
);

CREATE FUNCTION hookstride_data.candidate_payload_lot_terms_immutable()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $function$
BEGIN
    IF (NEW.workspace_id,NEW.lot_id,NEW.approved_offer_id,NEW.unit_policy,NEW.allocated_units,NEW.expires_at)
       IS DISTINCT FROM
       (OLD.workspace_id,OLD.lot_id,OLD.approved_offer_id,OLD.unit_policy,OLD.allocated_units,OLD.expires_at)
       OR NEW.consumed_units<OLD.consumed_units THEN
        RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='immutable payload lot terms';
    END IF;
    RETURN NEW;
END;
$function$;
CREATE TRIGGER candidate_payload_lot_terms_immutable
BEFORE UPDATE ON hookstride_data.candidate_payload_lots
FOR EACH ROW EXECUTE FUNCTION hookstride_data.candidate_payload_lot_terms_immutable();

CREATE FUNCTION hookstride_data.candidate_payload_receipt_immutable()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $function$
BEGIN
    RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='immutable payload meter receipt';
END;
$function$;
CREATE TRIGGER candidate_payload_receipt_immutable
BEFORE UPDATE ON hookstride_data.candidate_payload_meter_receipts
FOR EACH ROW EXECUTE FUNCTION hookstride_data.candidate_payload_receipt_immutable();

-- The caller must already hold the authoritative acceptance transaction,
-- authenticated receipt identity, and selected purchased lot. This fixture
-- primitive does not choose a lot, authorize public keys or debit live usage.
-- A repeat confirms the existing immutable receipt before using a new lot.
CREATE FUNCTION hookstride_data.candidate_meter_payload(
    target_workspace uuid,target_project uuid,target_lot uuid,receipt_scope text,
    receipt_key text,receipt_hash bytea,uncompressed_bytes integer
) RETURNS TABLE(accepted_events integer,credit_units integer,duplicate boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $function$
DECLARE
    prior hookstride_data.candidate_payload_meter_receipts%ROWTYPE;
    terms hookstride_data.candidate_payload_lots%ROWTYPE;
    units integer;
BEGIN
    PERFORM 1 FROM hookstride_data.projects p
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
    WHERE p.id=target_project AND p.active AND p.environment='production'
      AND b.workspace_id=target_workspace FOR SHARE OF p,b;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='payload meter scope unavailable';
    END IF;
    IF receipt_scope IS NULL OR receipt_key IS NULL
       OR octet_length(receipt_scope) NOT BETWEEN 1 AND 1024
       OR octet_length(receipt_key) NOT BETWEEN 1 AND 1024
       OR receipt_hash IS NULL OR octet_length(receipt_hash)<>32 THEN
        RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='payload meter receipt invalid';
    END IF;

    SELECT r.* INTO prior FROM hookstride_data.candidate_payload_meter_receipts r
        WHERE r.project_id=target_project AND r.scope=receipt_scope AND r.acceptance_key=receipt_key;
    IF FOUND THEN
        IF prior.workspace_id<>target_workspace OR prior.fingerprint<>receipt_hash THEN
            RAISE EXCEPTION USING ERRCODE='HSL09',MESSAGE='payload meter receipt conflict';
        END IF;
        RETURN QUERY SELECT prior.event_count::integer,prior.charged_units::integer,true;
        RETURN;
    END IF;

    IF uncompressed_bytes IS NULL OR uncompressed_bytes NOT BETWEEN 0 AND 262144 THEN
        RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='payload meter size invalid';
    END IF;
    SELECT l.* INTO terms FROM hookstride_data.candidate_payload_lots l
        WHERE l.workspace_id=target_workspace AND l.lot_id=target_lot
        AND l.expires_at>clock_timestamp() FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='payload meter lot unavailable';
    END IF;
    units := CASE WHEN terms.unit_policy='event-v1' THEN 1
                  ELSE GREATEST(1,(uncompressed_bytes+65535)/65536) END;
    INSERT INTO hookstride_data.candidate_payload_meter_receipts(
        project_id,scope,acceptance_key,fingerprint,workspace_id,lot_id,
        payload_bytes,event_count,charged_units
    ) VALUES(target_project,receipt_scope,receipt_key,receipt_hash,target_workspace,target_lot,
        uncompressed_bytes,1,units)
    ON CONFLICT DO NOTHING;
    IF NOT FOUND THEN
        -- A concurrent writer may have acquired a different purchased lot.
        -- The unique receipt is the only acceptance identity, not lot choice.
        SELECT r.* INTO STRICT prior FROM hookstride_data.candidate_payload_meter_receipts r
        WHERE r.project_id=target_project AND r.scope=receipt_scope AND r.acceptance_key=receipt_key;
        IF prior.workspace_id<>target_workspace OR prior.fingerprint<>receipt_hash THEN
            RAISE EXCEPTION USING ERRCODE='HSL09',MESSAGE='payload meter receipt conflict';
        END IF;
        RETURN QUERY SELECT prior.event_count::integer,prior.charged_units::integer,true;
        RETURN;
    END IF;
    UPDATE hookstride_data.candidate_payload_lots l SET consumed_units=l.consumed_units+units
    WHERE l.workspace_id=target_workspace AND l.lot_id=target_lot
        AND l.expires_at>clock_timestamp() AND units<=l.allocated_units-l.consumed_units;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HS429',MESSAGE='payload meter lot exhausted';
    END IF;
    INSERT INTO hookstride_data.candidate_payload_monthly_usage AS u(
        project_id,month,event_count,credit_units
    ) VALUES(target_project,date_trunc('month',transaction_timestamp() AT TIME ZONE 'UTC')::date,1,units)
    ON CONFLICT(project_id,month) DO UPDATE
        SET event_count=u.event_count+excluded.event_count,credit_units=u.credit_units+excluded.credit_units;
    RETURN QUERY SELECT 1,units,false;
END;
$function$;

-- A separately reserved retained-byte allocation (not a billable lot).
-- Include materialized copies, not input credit units or compressed size.
-- Legacy projects cannot be commissioned until their existing footprint is
-- reconciled; this initial candidate supports only exact empty starts.
CREATE TABLE hookstride_data.candidate_retained_budgets (
    workspace_id uuid PRIMARY KEY,
    budget_id uuid NOT NULL UNIQUE,
    approved_capacity_id uuid NOT NULL,
    max_payload_bytes bigint NOT NULL CHECK (max_payload_bytes BETWEEN 1 AND 1000000000000000),
    used_payload_bytes bigint NOT NULL DEFAULT 0 CHECK (
        used_payload_bytes>=0 AND used_payload_bytes<=max_payload_bytes
    ),
    UNIQUE(workspace_id,budget_id)
);
CREATE TABLE hookstride_data.candidate_retained_project_baseline (
    project_id uuid PRIMARY KEY REFERENCES hookstride_data.projects(id),
    workspace_id uuid NOT NULL,
    budget_id uuid NOT NULL,
    FOREIGN KEY(workspace_id,budget_id) REFERENCES hookstride_data.candidate_retained_budgets(workspace_id,budget_id)
);
CREATE TABLE hookstride_data.candidate_retained_payload_rows (
    event_id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES hookstride_data.candidate_retained_project_baseline(project_id),
    workspace_id uuid NOT NULL,
    budget_id uuid NOT NULL,
    payload_bytes integer NOT NULL CHECK (payload_bytes BETWEEN 1 AND 1048576),
    FOREIGN KEY(workspace_id,budget_id) REFERENCES hookstride_data.candidate_retained_budgets(workspace_id,budget_id)
);

-- A workspace cap must begin with every mapped project reconciled.
-- A nonempty workspace is deliberately refused: no unmeasured historical
-- payload is assumed to be zero. This owner-only fixture has no importer.
CREATE FUNCTION hookstride_data.candidate_create_empty_retention_budget(
    target_workspace uuid,target_budget uuid,approved_capacity uuid,capacity_bytes bigint
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $function$
BEGIN
    LOCK TABLE hookstride_data.workspace_intake_projects IN SHARE ROW EXCLUSIVE MODE;
    PERFORM p.id FROM hookstride_data.projects p JOIN hookstride_data.workspace_intake_projects b
        ON b.project_id=p.id WHERE b.workspace_id=target_workspace
        ORDER BY p.id FOR UPDATE OF p,b;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB11',MESSAGE='retained budget workspace unavailable';
    END IF;
    LOCK TABLE hookstride_data.events IN SHARE ROW EXCLUSIVE MODE;
    IF EXISTS (
        SELECT 1 FROM hookstride_data.workspace_intake_projects b
        JOIN hookstride_data.projects p ON p.id=b.project_id
        WHERE b.workspace_id=target_workspace AND p.environment<>'production'
    ) OR EXISTS (
        SELECT 1 FROM hookstride_data.events e JOIN hookstride_data.workspace_intake_projects b
            ON b.project_id=e.project_id WHERE b.workspace_id=target_workspace
    ) THEN
        RAISE EXCEPTION USING ERRCODE='HSB11',MESSAGE='retained budget baseline requires reconciliation';
    END IF;
    INSERT INTO hookstride_data.candidate_retained_budgets(
        workspace_id,budget_id,approved_capacity_id,max_payload_bytes
    ) VALUES(target_workspace,target_budget,approved_capacity,capacity_bytes);
    INSERT INTO hookstride_data.candidate_retained_project_baseline(project_id,workspace_id,budget_id)
    SELECT b.project_id,target_workspace,target_budget FROM hookstride_data.workspace_intake_projects b
    WHERE b.workspace_id=target_workspace;
END;
$function$;

CREATE FUNCTION hookstride_data.candidate_attach_empty_retention_project(
    target_workspace uuid,target_project uuid,target_budget uuid
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $function$
BEGIN
    -- The real acceptance paths lock the project before inserting. Lock it
    -- exclusively to prevent a concurrent accepted but uncounted old row.
    PERFORM 1 FROM hookstride_data.projects p
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
    WHERE p.id=target_project AND p.active AND p.environment='production'
        AND b.workspace_id=target_workspace FOR UPDATE OF p,b;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='retained budget project unavailable';
    END IF;
    PERFORM 1 FROM hookstride_data.candidate_retained_budgets b
    WHERE b.workspace_id=target_workspace AND b.budget_id=target_budget FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='retained budget unavailable';
    END IF;
    IF EXISTS (SELECT 1 FROM hookstride_data.events e WHERE e.project_id=target_project) THEN
        RAISE EXCEPTION USING ERRCODE='HSB11',MESSAGE='retained budget baseline requires reconciliation';
    END IF;
    INSERT INTO hookstride_data.candidate_retained_project_baseline(project_id,workspace_id,budget_id)
    VALUES(target_project,target_workspace,target_budget);
END;
$function$;

CREATE FUNCTION hookstride_data.candidate_account_retained_payload()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $function$
DECLARE
    prior hookstride_data.candidate_retained_payload_rows%ROWTYPE;
    owner_id uuid;
    current_budget uuid;
    bytes integer;
    delta bigint;
BEGIN
    IF TG_OP='DELETE' THEN
        DELETE FROM hookstride_data.candidate_retained_payload_rows r
        WHERE r.event_id=OLD.id AND r.project_id=OLD.project_id RETURNING r.* INTO prior;
        IF FOUND THEN
            BEGIN
                PERFORM 1 FROM hookstride_data.candidate_retained_budgets b
                WHERE b.workspace_id=prior.workspace_id AND b.budget_id=prior.budget_id
                FOR UPDATE NOWAIT;
            EXCEPTION WHEN lock_not_available THEN
                RAISE EXCEPTION USING ERRCODE='HSB12',MESSAGE='retained payload capacity busy';
            END;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE='HSB11',MESSAGE='retained payload budget missing';
            END IF;
            UPDATE hookstride_data.candidate_retained_budgets b
            SET used_payload_bytes=b.used_payload_bytes-prior.payload_bytes
            WHERE b.workspace_id=prior.workspace_id AND b.budget_id=prior.budget_id
                AND b.used_payload_bytes>=prior.payload_bytes;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE='HSB11',MESSAGE='retained budget accounting drift';
            END IF;
        END IF;
        RETURN OLD;
    END IF;
    IF TG_OP='UPDATE' AND (OLD.id,OLD.project_id) IS DISTINCT FROM (NEW.id,NEW.project_id) THEN
        RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='retained event identity is immutable';
    END IF;

    SELECT b.workspace_id INTO owner_id FROM hookstride_data.workspace_intake_projects b
    WHERE b.project_id=NEW.project_id FOR SHARE;
    -- Do not permit a tracked row to escape via remapping.
    IF TG_OP='UPDATE' THEN
        SELECT r.* INTO prior FROM hookstride_data.candidate_retained_payload_rows r
        WHERE r.event_id=NEW.id AND r.project_id=NEW.project_id FOR UPDATE;
        IF FOUND AND prior.workspace_id IS DISTINCT FROM owner_id THEN
            RAISE EXCEPTION USING ERRCODE='HSB11',MESSAGE='retained payload scope changed';
        END IF;
    END IF;
    -- Never introduce a blocking cap-row edge into the existing grant,
    -- hold, polling, receipt or workspace lock graph. Any conflicting
    -- storage reservation is rolled back and retried as temporary pressure.
    BEGIN
        SELECT b.budget_id INTO current_budget FROM hookstride_data.candidate_retained_budgets b
        WHERE b.workspace_id=owner_id FOR UPDATE NOWAIT;
    EXCEPTION WHEN lock_not_available THEN
        RAISE EXCEPTION USING ERRCODE='HSB12',MESSAGE='retained payload capacity busy';
    END;
    IF NOT FOUND THEN
        IF prior.event_id IS NOT NULL THEN
            RAISE EXCEPTION USING ERRCODE='HSB11',MESSAGE='retained payload budget missing';
        END IF;
        RETURN NEW;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM hookstride_data.candidate_retained_project_baseline p
        WHERE p.project_id=NEW.project_id AND p.workspace_id=owner_id AND p.budget_id=current_budget)
       OR (prior.event_id IS NOT NULL AND prior.budget_id<>current_budget)
       OR (TG_OP='UPDATE' AND prior.event_id IS NULL) THEN
        RAISE EXCEPTION USING ERRCODE='HSB11',MESSAGE='retained budget baseline unavailable';
    END IF;
    -- Use the predecessor's bounded JSONB materialization helper, never
    -- compressibility, raw complete container serialization or a live scan.
    bytes := hookstride_data.bounded_payload_text_size(NEW.payload,1048576);
    IF bytes IS NULL THEN
        RAISE EXCEPTION USING ERRCODE='HSB11',MESSAGE='retained payload size unavailable';
    END IF;
    delta := bytes-COALESCE(prior.payload_bytes,0);
    UPDATE hookstride_data.candidate_retained_budgets b
    SET used_payload_bytes=b.used_payload_bytes+delta
    WHERE b.workspace_id=owner_id AND b.budget_id=current_budget
      AND delta<=b.max_payload_bytes-b.used_payload_bytes
      AND delta>=-b.used_payload_bytes;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB11',MESSAGE='retained payload capacity exhausted';
    END IF;
    IF TG_OP='INSERT' THEN
        INSERT INTO hookstride_data.candidate_retained_payload_rows(event_id,project_id,workspace_id,budget_id,payload_bytes)
        VALUES(NEW.id,NEW.project_id,owner_id,current_budget,bytes);
    ELSE
        UPDATE hookstride_data.candidate_retained_payload_rows r SET payload_bytes=bytes
        WHERE r.event_id=NEW.id AND r.project_id=NEW.project_id
            AND r.workspace_id=owner_id AND r.budget_id=current_budget;
        IF NOT FOUND THEN
            RAISE EXCEPTION USING ERRCODE='HSB11',MESSAGE='retained payload row unavailable';
        END IF;
    END IF;
    RETURN NEW;
END;
$function$;

CREATE TRIGGER candidate_retained_payload_insert
AFTER INSERT ON hookstride_data.events
FOR EACH ROW EXECUTE FUNCTION hookstride_data.candidate_account_retained_payload();
CREATE TRIGGER candidate_retained_payload_update
AFTER UPDATE OF payload,project_id,id ON hookstride_data.events
FOR EACH ROW EXECUTE FUNCTION hookstride_data.candidate_account_retained_payload();
CREATE TRIGGER candidate_retained_payload_delete
AFTER DELETE ON hookstride_data.events
FOR EACH ROW EXECUTE FUNCTION hookstride_data.candidate_account_retained_payload();

REVOKE ALL ON FUNCTION hookstride_data.candidate_payload_lot_terms_immutable() FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.candidate_payload_receipt_immutable() FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.candidate_meter_payload(uuid,uuid,uuid,text,text,bytea,integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.candidate_create_empty_retention_budget(uuid,uuid,uuid,bigint) FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.candidate_attach_empty_retention_project(uuid,uuid,uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.candidate_account_retained_payload() FROM PUBLIC;
REVOKE ALL ON hookstride_data.candidate_payload_lots,hookstride_data.candidate_payload_meter_receipts,
    hookstride_data.candidate_payload_monthly_usage,hookstride_data.candidate_retained_budgets,
    hookstride_data.candidate_retained_project_baseline,hookstride_data.candidate_retained_payload_rows FROM PUBLIC;
