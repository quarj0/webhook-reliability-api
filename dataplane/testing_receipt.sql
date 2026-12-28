-- Dormant receipt-only path. No ingress handler, dispatcher, delivery worker,
-- or runtime grant calls it yet. Keep the Production-only project fence.
CREATE TABLE IF NOT EXISTS hookstride_data.testing_callback_sources (
    source_id uuid PRIMARY KEY,
    project_id uuid NOT NULL
        REFERENCES hookstride_data.testing_intake_projects(project_id) ON DELETE CASCADE,
    activation_id uuid NOT NULL UNIQUE,
    expires_at timestamptz NOT NULL CHECK (isfinite(expires_at)),
    UNIQUE(source_id, project_id)
);

CREATE TABLE IF NOT EXISTS hookstride_data.testing_callback_receipts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id uuid NOT NULL,
    project_id uuid NOT NULL,
    source_activation uuid NOT NULL,
    event_identity bytea NOT NULL CHECK (octet_length(event_identity) = 32),
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    -- Receipt-only milestone: a fixed simulated outcome, no network job.
    execution text NOT NULL DEFAULT 'simulated' CHECK (execution = 'simulated'),
    UNIQUE(source_id, project_id, event_identity),
    FOREIGN KEY(source_id, project_id)
        REFERENCES hookstride_data.testing_callback_sources(source_id, project_id) ON DELETE CASCADE
);

-- Helps a future Testing-only retention sweep. Do not activate without a
-- retention policy and idempotency horizon; this migration runs no cleanup.
CREATE INDEX IF NOT EXISTS testing_callback_receipts_received_at_idx
    ON hookstride_data.testing_callback_receipts(received_at);

-- Inputs are derived by a future trusted, verified-ingress adapter, never by
-- accepting an environment selector or arbitrary caller-supplied identity.
-- No payload, receiver URL, credential or production event is stored here.
CREATE OR REPLACE FUNCTION hookstride_data.record_testing_callback(
    target_project uuid, target_source uuid, source_activation uuid,
    verified_identity bytea
) RETURNS TABLE(receipt_id uuid, accepted boolean)
LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
DECLARE
    created uuid;
BEGIN
    IF verified_identity IS NULL OR octet_length(verified_identity) <> 32 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'invalid verified identity';
    END IF;
    PERFORM 1
    FROM hookstride_data.testing_callback_sources source
    JOIN hookstride_data.testing_intake_projects binding ON binding.project_id = source.project_id
    JOIN hookstride_data.projects p ON p.id = binding.project_id AND p.environment = binding.environment
    WHERE source.source_id = target_source AND source.project_id = target_project
        AND source.activation_id = source_activation AND source.expires_at > clock_timestamp()
        AND p.environment = 'testing' AND p.active
        AND (p.config_expires_at IS NULL OR p.config_expires_at > clock_timestamp())
    FOR SHARE OF source, binding, p;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'HSB02', MESSAGE = 'testing callback authority unavailable';
    END IF;

    INSERT INTO hookstride_data.testing_callback_receipts AS receipt(source_id, project_id, source_activation, event_identity)
    VALUES(target_source, target_project, source_activation, verified_identity)
    ON CONFLICT (source_id, project_id, event_identity) DO NOTHING
    RETURNING receipt.id INTO created;
    IF created IS NOT NULL THEN
        -- An unavailable grant aborts the insert in the same transaction.
        PERFORM hookstride_data.reserve_testing_intake(target_project, 1);
        RETURN QUERY SELECT created, true;
        RETURN;
    END IF;
    RETURN QUERY SELECT receipt.id, false
    FROM hookstride_data.testing_callback_receipts receipt
    WHERE receipt.source_id = target_source AND receipt.project_id = target_project
        AND receipt.event_identity = verified_identity;
END;
$function$;
REVOKE ALL ON TABLE hookstride_data.testing_callback_sources,
    hookstride_data.testing_callback_receipts FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.record_testing_callback(uuid, uuid, uuid, bytea) FROM PUBLIC;

-- A transaction can wait on the grant or remain open after recording an
-- event. Recheck the leased Testing authority during ordinary commit, when
-- the receipt and the debit must either become visible together or roll back.
CREATE OR REPLACE FUNCTION hookstride_data.check_testing_callback_commit()
RETURNS trigger LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
BEGIN
    PERFORM 1
    FROM hookstride_data.testing_callback_sources source
    JOIN hookstride_data.testing_intake_projects binding ON binding.project_id = source.project_id
    JOIN hookstride_data.projects p ON p.id = binding.project_id AND p.environment = binding.environment
    JOIN hookstride_data.testing_intake_grants grant_row ON grant_row.workspace_id = binding.workspace_id
        AND grant_row.month = date_trunc('month', NEW.received_at AT TIME ZONE 'UTC')::date
    WHERE grant_row.expires_at > clock_timestamp()
        AND grant_row.month = date_trunc('month', clock_timestamp() AT TIME ZONE 'UTC')::date
        AND source.source_id = NEW.source_id AND source.project_id = NEW.project_id
        AND source.activation_id = NEW.source_activation AND source.expires_at > clock_timestamp()
        AND p.environment = 'testing' AND p.active
        AND (p.config_expires_at IS NULL OR p.config_expires_at > clock_timestamp())
    FOR SHARE OF source, binding, p, grant_row;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'HSB02', MESSAGE = 'testing callback authority expired before commit';
    END IF;
    RETURN NULL;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.check_testing_callback_commit() FROM PUBLIC;
DROP TRIGGER IF EXISTS testing_callback_authority_on_commit ON hookstride_data.testing_callback_receipts;
CREATE CONSTRAINT TRIGGER testing_callback_authority_on_commit
AFTER INSERT ON hookstride_data.testing_callback_receipts
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION hookstride_data.check_testing_callback_commit();
