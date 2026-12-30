-- Testing has a separate, finite, workspace-wide budget. Never debit or
-- derive its allocation from the commercial Production grant ledger.
-- The environment activation fence remains until the complete execution,
-- publisher and authorization contract is accepted.
CREATE UNIQUE INDEX IF NOT EXISTS projects_environment_identity_idx
    ON hookstride_data.projects(id, environment);

CREATE TABLE IF NOT EXISTS hookstride_data.testing_intake_projects (
    project_id uuid PRIMARY KEY,
    environment text NOT NULL DEFAULT 'testing' CHECK (environment = 'testing'),
    workspace_id uuid NOT NULL,
    FOREIGN KEY(project_id, environment)
        REFERENCES hookstride_data.projects(id, environment)
);

CREATE TABLE IF NOT EXISTS hookstride_data.testing_intake_grants (
    workspace_id uuid NOT NULL,
    month date NOT NULL CHECK (extract(day FROM month) = 1),
    allocated bigint NOT NULL CHECK (allocated >= 0),
    consumed bigint NOT NULL DEFAULT 0 CHECK (consumed >= 0 AND consumed <= allocated),
    expires_at timestamptz NOT NULL,
    PRIMARY KEY(workspace_id, month)
);

-- Internal admission primitive; invoke exactly once in the same transaction
-- as a newly accepted event and its idempotency receipt. A future trusted
-- publisher owns workspace bindings and finite allocations; clients do not.
CREATE OR REPLACE FUNCTION hookstride_data.reserve_testing_intake(
    target_project uuid, units bigint
) RETURNS bigint LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
DECLARE
    owner_id uuid;
    current_month date;
    remaining bigint;
BEGIN
    IF units IS NULL OR units <= 0 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'invalid testing intake units';
    END IF;
    SELECT binding.workspace_id INTO owner_id
    FROM hookstride_data.testing_intake_projects binding
    JOIN hookstride_data.projects p ON p.id = binding.project_id
        AND p.environment = binding.environment
    WHERE p.id = target_project AND p.environment = 'testing' AND p.active
        AND (p.config_expires_at IS NULL OR p.config_expires_at > clock_timestamp())
    FOR SHARE OF binding, p;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'HSB02', MESSAGE = 'testing allocation unavailable';
    END IF;
    current_month := date_trunc('month', clock_timestamp() AT TIME ZONE 'UTC')::date;
    PERFORM 1 FROM hookstride_data.testing_intake_grants
    WHERE workspace_id = owner_id AND month = current_month FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'HSB02', MESSAGE = 'testing allocation unavailable';
    END IF;
    IF current_month <> date_trunc('month', clock_timestamp() AT TIME ZONE 'UTC')::date THEN
        RAISE EXCEPTION USING ERRCODE = 'HSB02', MESSAGE = 'testing allocation period changed';
    END IF;
    UPDATE hookstride_data.testing_intake_grants SET consumed = consumed + units
    WHERE workspace_id = owner_id AND month = current_month
        AND expires_at > clock_timestamp() AND units <= allocated - consumed
    RETURNING allocated - consumed INTO remaining;
    IF NOT FOUND THEN
        IF EXISTS (SELECT 1 FROM hookstride_data.testing_intake_grants
            WHERE workspace_id = owner_id AND month = current_month
              AND expires_at <= clock_timestamp()) THEN
            RAISE EXCEPTION USING ERRCODE = 'HSB02', MESSAGE = 'testing allocation unavailable';
        END IF;
        RAISE EXCEPTION USING ERRCODE = 'HS429', MESSAGE = 'testing allocation exhausted';
    END IF;
    RETURN remaining;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.reserve_testing_intake(uuid, bigint) FROM PUBLIC;
