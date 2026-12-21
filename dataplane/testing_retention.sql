-- Dormant Testing-only history/retention contract, intentionally NOT embedded
-- by runtime initialization. No grants, jobs, HTTP readers or activation.
CREATE INDEX IF NOT EXISTS testing_callback_receipts_project_history_idx
    ON hookstride_data.testing_callback_receipts(project_id, received_at, id);

-- The private serving caller must attest workspace/project membership. Text
-- and content are not stored here; never expose the verifier identity digest.
CREATE FUNCTION hookstride_data.list_testing_callback_receipts(
    target_workspace uuid, target_project uuid, page_size integer,
    before_received_at timestamptz DEFAULT NULL, before_id uuid DEFAULT NULL
) RETURNS TABLE(receipt_id uuid, source_id uuid, received_at timestamptz, execution text)
LANGUAGE plpgsql STABLE SET search_path TO pg_catalog AS $function$
BEGIN
    IF page_size IS NULL OR page_size NOT BETWEEN 1 AND 100
        OR (before_received_at IS NULL) <> (before_id IS NULL)
        OR (before_received_at IS NOT NULL AND NOT isfinite(before_received_at)) THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'invalid Testing receipt page';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM hookstride_data.testing_intake_projects binding
        JOIN hookstride_data.projects p
          ON (p.id, p.environment) = (binding.project_id, binding.environment)
        WHERE binding.workspace_id = target_workspace AND binding.project_id = target_project
            AND p.environment = 'testing' AND p.active
    ) THEN
        RAISE EXCEPTION USING ERRCODE = 'HSB02', MESSAGE = 'Testing history scope unavailable';
    END IF;
    RETURN QUERY SELECT receipt.id, receipt.source_id, receipt.received_at, receipt.execution
    FROM hookstride_data.testing_callback_receipts AS receipt
    WHERE receipt.project_id = target_project
        AND receipt.received_at > statement_timestamp() - interval '48 hours'
        AND receipt.received_at <= statement_timestamp()
        AND (before_received_at IS NULL
            OR (receipt.received_at, receipt.id) < (before_received_at, before_id))
    ORDER BY receipt.received_at DESC, receipt.id DESC LIMIT page_size;
END;
$function$;

-- This job contract is not installed or scheduled. Invoke in a short,
-- separate transaction only after role qualification and the retry gates.
-- Retention does not refund already consumed Testing budget or mutate scope.
CREATE FUNCTION hookstride_data.prune_testing_callback_receipts(
    target_workspace uuid, target_project uuid, batch_size integer
) RETURNS integer LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
DECLARE
    deleted integer;
BEGIN
    IF batch_size IS NULL OR batch_size NOT BETWEEN 1 AND 250 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'invalid Testing retention batch';
    END IF;
    -- A disabled Testing project still requires expiry. Lock its exact binding
    -- so the workspace cannot change while a privileged sweep is in progress.
    PERFORM 1
    FROM hookstride_data.testing_intake_projects AS binding
    JOIN hookstride_data.projects AS p
      ON (p.id, p.environment) = (binding.project_id, binding.environment)
    WHERE binding.workspace_id = target_workspace AND binding.project_id = target_project
        AND p.environment = 'testing'
    FOR SHARE OF binding, p;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'HSB02', MESSAGE = 'Testing retention scope unavailable';
    END IF;
    WITH expired AS MATERIALIZED (
        SELECT receipt.id
        FROM hookstride_data.testing_callback_receipts AS receipt
        JOIN hookstride_data.testing_callback_sources AS source
          ON (source.source_id, source.project_id) = (receipt.source_id, receipt.project_id)
        WHERE receipt.project_id = target_project
            AND receipt.received_at <= statement_timestamp() - interval '48 hours'
        ORDER BY receipt.received_at, receipt.id
        -- record_testing_callback locks this source FOR SHARE before consulting
        -- receipts. Avoid pruning underneath an in-flight accepted retry.
        LIMIT batch_size FOR UPDATE OF source SKIP LOCKED
    )
    DELETE FROM hookstride_data.testing_callback_receipts AS receipt
    USING expired
    WHERE receipt.id = expired.id AND receipt.project_id = target_project;
    GET DIAGNOSTICS deleted = ROW_COUNT;
    RETURN deleted;
END;
$function$;

REVOKE ALL ON FUNCTION
    hookstride_data.list_testing_callback_receipts(uuid, uuid, integer, timestamptz, uuid),
    hookstride_data.prune_testing_callback_receipts(uuid, uuid, integer)
FROM PUBLIC;
