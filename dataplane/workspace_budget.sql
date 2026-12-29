-- Persist the authority even before a grant is written. A different Go database
-- must not be allowed to seal an empty tombstone and release the same credits.
CREATE TABLE IF NOT EXISTS hookstride_data.workspace_escrow_authority (
    singleton boolean PRIMARY KEY CHECK (singleton),
    id uuid NOT NULL DEFAULT gen_random_uuid()
);
INSERT INTO hookstride_data.workspace_escrow_authority (singleton)
VALUES (true) ON CONFLICT DO NOTHING;

-- A finite grant is an independently reserved Go intake budget,
-- never a copy of an unreserved commercial balance.
CREATE TABLE IF NOT EXISTS hookstride_data.workspace_intake_grants (
    workspace_id uuid NOT NULL,
    month date NOT NULL CHECK (extract(day FROM month) = 1),
    allocated bigint NOT NULL CHECK (allocated >= 0),
    consumed bigint NOT NULL DEFAULT 0 CHECK (consumed >= 0 AND consumed <= allocated),
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (workspace_id, month)
);

ALTER TABLE hookstride_data.workspace_intake_grants
    ADD COLUMN IF NOT EXISTS allocation_id uuid,
    ADD COLUMN IF NOT EXISTS allocation_epoch bigint CHECK (allocation_epoch > 0),
    ADD COLUMN IF NOT EXISTS sealed_at timestamptz;
CREATE UNIQUE INDEX IF NOT EXISTS workspace_intake_allocation_id_uniq
    ON hookstride_data.workspace_intake_grants (allocation_id);

CREATE TABLE IF NOT EXISTS hookstride_data.workspace_intake_grant_projects (
    allocation_id uuid NOT NULL REFERENCES hookstride_data.workspace_intake_grants(allocation_id),
    project_id uuid NOT NULL REFERENCES hookstride_data.projects(id),
    PRIMARY KEY (allocation_id, project_id)
);

CREATE TABLE IF NOT EXISTS hookstride_data.workspace_intake_projects (
    project_id uuid PRIMARY KEY REFERENCES hookstride_data.projects(id),
    workspace_id uuid NOT NULL
);

-- All existing acceptance paths meter through monthly_usage. AFTER triggers
-- observe the actual inserted/updated row, not the tentative INSERT of an
-- UPSERT that takes the conflict path. Both ledgers commit or roll back
-- together with the receipt, event and outbox.
CREATE OR REPLACE FUNCTION hookstride_data.reserve_workspace_intake()
RETURNS trigger LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
DECLARE
    owner_id uuid;
    version_id uuid;
    project_environment text;
    quota_delta bigint;
    held_priority bigint := 0;
    funding text;
BEGIN
    IF TG_OP = 'UPDATE' AND (NEW.project_id <> OLD.project_id OR NEW.month <> OLD.month) THEN
        RAISE EXCEPTION 'usage identity cannot change';
    END IF;
    -- This is the legacy Production accounting authority. Fail closed even
    -- for an unmapped project; a Testing project must not fall through to
    -- fixture/pilot semantics or reserve a Production workspace grant.
    SELECT environment INTO project_environment
    FROM hookstride_data.projects WHERE id = NEW.project_id;
    IF project_environment IS DISTINCT FROM 'production' THEN
        RAISE EXCEPTION USING ERRCODE = 'HSB02', MESSAGE = 'execution environment grant unavailable';
    END IF;
    SELECT workspace_id INTO owner_id
    FROM hookstride_data.workspace_intake_projects
    WHERE project_id = NEW.project_id FOR SHARE;
    IF NOT FOUND THEN
        RETURN NEW; -- existing isolated pilot and fixture semantics
    END IF;
    quota_delta := NEW.accepted;
    IF TG_OP = 'UPDATE' THEN
        quota_delta := NEW.accepted - OLD.accepted;
    END IF;
    IF quota_delta < 0 THEN
        RAISE EXCEPTION 'workspace usage cannot decrease';
    END IF;
    IF quota_delta = 0 THEN
        RETURN NEW;
    END IF;
    -- Check freshness after locking the authoritative budget row. Expiry
    -- or a missing period fails closed rather than minting free credits.
    SELECT allocation_id INTO version_id FROM hookstride_data.workspace_intake_grants
    WHERE workspace_id = owner_id AND month = NEW.month FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'HSB02', MESSAGE = 'workspace intake grant unavailable';
    END IF;
    IF version_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM hookstride_data.workspace_intake_grant_projects
        WHERE allocation_id = version_id AND project_id = NEW.project_id
    ) THEN
        RAISE EXCEPTION USING ERRCODE = 'HSB02', MESSAGE = 'project is outside the current grant';
    END IF;
    -- When a top-up lands, preserve room for earlier ready holds rather
    -- than letting new requests consume the reservation before reconciliation.
    -- This is the same grant row and trigger, not another balance. Only the
    -- trusted hold release function marks its exact locked receipt.
    funding := current_setting('hookstride.credit_hold_funding',true);
    IF funding IS NULL OR funding = '' THEN
        -- Older isolated fixtures/rollout schemas do not have credit holds.
        -- They retain ordinary escrow semantics until additive installation.
        IF to_regprocedure('hookstride_data.credit_hold_priority_units(uuid)') IS NOT NULL THEN
            held_priority := hookstride_data.credit_hold_priority_units(owner_id);
        END IF;
    ELSIF NOT EXISTS (SELECT 1 FROM hookstride_data.credit_holds h
        WHERE h.id::text=funding AND h.project_id=NEW.project_id
          AND h.workspace_id=owner_id AND h.state='held' AND h.units=quota_delta
          AND h.expires_at>clock_timestamp()) THEN
        RAISE EXCEPTION USING ERRCODE='HS429',MESSAGE='credit hold funding scope unavailable';
    END IF;
    UPDATE hookstride_data.workspace_intake_grants
    SET consumed = consumed + quota_delta
    WHERE workspace_id = owner_id AND month = NEW.month
      AND sealed_at IS NULL AND expires_at > clock_timestamp() AND quota_delta <= allocated - consumed - held_priority;
    IF NOT FOUND THEN
        IF EXISTS (SELECT 1 FROM hookstride_data.workspace_intake_grants
            WHERE workspace_id = owner_id AND month = NEW.month
              AND (sealed_at IS NOT NULL OR expires_at <= clock_timestamp())) THEN
            RAISE EXCEPTION USING ERRCODE = 'HSB02', MESSAGE = 'workspace intake grant unavailable';
        END IF;
        RAISE EXCEPTION USING ERRCODE = 'HS429', MESSAGE = 'workspace intake grant exhausted';
    END IF;
    RETURN NEW;
END;
$function$;

DROP TRIGGER IF EXISTS workspace_intake_usage_guard ON hookstride_data.monthly_usage;
CREATE TRIGGER workspace_intake_usage_guard
AFTER INSERT OR UPDATE ON hookstride_data.monthly_usage
FOR EACH ROW EXECUTE FUNCTION hookstride_data.reserve_workspace_intake();

-- Traffic admission only. Never debit the commercial grant here.
CREATE TABLE IF NOT EXISTS hookstride_data.workspace_event_rates (
    workspace_id uuid PRIMARY KEY,
    events_per_second integer NOT NULL CHECK (events_per_second IN (10,50,100,200)),
    next_at timestamptz NOT NULL DEFAULT '-infinity'
);

-- A legacy publisher can advance config_generation without updating rates.
-- Its project must not inherit an earlier, potentially higher entitlement.
ALTER TABLE hookstride_data.projects
    ADD COLUMN IF NOT EXISTS event_rate_generation bigint
    CHECK (event_rate_generation IS NULL OR event_rate_generation <= config_generation);
