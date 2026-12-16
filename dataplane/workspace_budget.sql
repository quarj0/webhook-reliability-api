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

-- Preserve every sealed version, including the existing allocation-id foreign keys.
-- A pending successor occupies the sole open slot but cannot accept events.
ALTER TABLE hookstride_data.workspace_intake_grants
    ADD COLUMN IF NOT EXISTS grant_row_id uuid NOT NULL DEFAULT gen_random_uuid(),
    ADD COLUMN IF NOT EXISTS admission_ready boolean NOT NULL DEFAULT true;
CREATE UNIQUE INDEX IF NOT EXISTS workspace_intake_open_month_uniq
    ON hookstride_data.workspace_intake_grants (workspace_id, month)
    WHERE sealed_at IS NULL;
DO $migration$
BEGIN
    IF EXISTS (SELECT FROM pg_constraint
        WHERE conrelid = 'hookstride_data.workspace_intake_grants'::regclass
          AND conname = 'workspace_intake_grants_pkey') THEN
        ALTER TABLE hookstride_data.workspace_intake_grants
            DROP CONSTRAINT workspace_intake_grants_pkey,
            ADD CONSTRAINT workspace_intake_grants_row_pkey PRIMARY KEY (grant_row_id);
    END IF;
END;
$migration$;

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
    grant_row uuid;
    units bigint;
BEGIN
    IF TG_OP = 'UPDATE' AND (NEW.project_id <> OLD.project_id OR NEW.month <> OLD.month) THEN
        RAISE EXCEPTION 'usage identity cannot change';
    END IF;
    SELECT workspace_id INTO owner_id
    FROM hookstride_data.workspace_intake_projects
    WHERE project_id = NEW.project_id FOR SHARE;
    IF NOT FOUND THEN
        RETURN NEW; -- existing isolated pilot and fixture semantics
    END IF;
    units := NEW.accepted;
    IF TG_OP = 'UPDATE' THEN
        units := NEW.accepted - OLD.accepted;
    END IF;
    IF units < 0 THEN
        RAISE EXCEPTION 'workspace usage cannot decrease';
    END IF;
    IF units = 0 THEN
        RETURN NEW;
    END IF;
    -- Check freshness after locking the authoritative budget row. Expiry
    -- or a missing period fails closed rather than minting free credits.
    SELECT allocation_id, grant_row_id INTO version_id, grant_row
    FROM hookstride_data.workspace_intake_grants
    WHERE workspace_id = owner_id AND month = NEW.month
      AND sealed_at IS NULL AND admission_ready FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'HSB02', MESSAGE = 'workspace intake grant unavailable';
    END IF;
    IF version_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM hookstride_data.workspace_intake_grant_projects
        WHERE allocation_id = version_id AND project_id = NEW.project_id
    ) THEN
        RAISE EXCEPTION USING ERRCODE = 'HSB02', MESSAGE = 'project is outside the current grant';
    END IF;
    UPDATE hookstride_data.workspace_intake_grants
    SET consumed = consumed + units
    WHERE grant_row_id = grant_row
      AND sealed_at IS NULL AND admission_ready
      AND expires_at > clock_timestamp() AND units <= allocated - consumed;
    IF NOT FOUND THEN
        IF EXISTS (SELECT 1 FROM hookstride_data.workspace_intake_grants
            WHERE grant_row_id = grant_row
              AND (sealed_at IS NOT NULL OR NOT admission_ready
                   OR expires_at <= clock_timestamp())) THEN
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
