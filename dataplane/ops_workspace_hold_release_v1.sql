-- Appended only by the versioned existing-fleet installer. No transaction
-- control: the caller installs the guard stack and receipt atomically.
CREATE TABLE hookstride_data.ops_workspace_hold_release (
    version integer PRIMARY KEY CHECK (version=1),
    target uuid NOT NULL,
    publisher oid NOT NULL,
    source_sha256 text NOT NULL CHECK (source_sha256 ~ '^[a-f0-9]{64}$'),
    catalog_sha256 text NOT NULL CHECK (catalog_sha256 ~ '^[a-f0-9]{64}$')
);
REVOKE ALL ON TABLE hookstride_data.ops_workspace_hold_release FROM PUBLIC;

-- Compare exact canonical definitions and effective trigger settings for the
-- guarded entrypoint, its actual guard functions and all guard attachments.
CREATE FUNCTION hookstride_data.ops_workspace_hold_catalog_v1()
RETURNS text LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
    WITH definitions AS (
        SELECT p.proname AS label, pg_get_functiondef(p.oid) ||
            format(':%s:%s', p.proowner, coalesce(p.proacl::text, '')) AS body
        FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='hookstride_data' AND p.proname IN (
            'project_ops_hold_publish','project_ops_hold_observe',
            'guard_ops_hold_delivery_acquisition','destination_ops_hold_change',
            'destination_ops_pause_publish','destination_ops_resume_publish',
            'destination_ops_pause_allows_candidate','guard_ops_destination_hold_acquisition',
            'workspace_ops_hold_publish','guard_ops_workspace_hold',
            'ops_workspace_hold_catalog_v1','workspace_ops_hold_publish_v1',
            'check_ops_workspace_hold_request_deadline'
        )
        UNION ALL
        SELECT c.relname, format('%s:%s:%s',c.relowner,coalesce(c.relacl::text,''),(
            SELECT jsonb_agg(jsonb_build_array(a.attname,a.attacl::text) ORDER BY a.attnum)
            FROM pg_attribute a WHERE a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
        ))
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='hookstride_data' AND c.relname IN (
            'ops_delivery_hold_projection','ops_destination_hold_projection',
            'ops_destination_hold_receipts','ops_workspace_hold_projection',
            'ops_workspace_hold_receipts','ops_workspace_hold_release'
        )
        UNION ALL
        SELECT t.tgname, pg_get_triggerdef(t.oid, false) ||
            format(':%s:%s', t.tgenabled, t.tgfoid)
        FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='hookstride_data' AND t.tgname IN (
            'ops_workspace_event_admission', 'ops_workspace_outbox_acquisition',
            'ops_workspace_permit_acquisition', 'ops_hold_outbox_acquisition',
            'ops_hold_permit_acquisition', 'ops_hold_destination_outbox', 'ops_workspace_hold_commit_deadline',
            'ops_hold_destination_permit'
        )
    )
    SELECT CASE WHEN count(*)=27 THEN encode(
        sha256(convert_to(jsonb_agg(jsonb_build_array(label,body) ORDER BY label,body)::text,'UTF8')), 'hex'
    ) END FROM definitions;
$$;
REVOKE ALL ON FUNCTION hookstride_data.ops_workspace_hold_catalog_v1() FROM PUBLIC;

CREATE FUNCTION hookstride_data.workspace_ops_hold_publish_v1(
    target_id uuid, target_workspace uuid, target_projects uuid[],
    target_allocation uuid, target_grant_epoch bigint, target_epoch bigint,
    target_handoff uuid, expected_version bigint, target_held boolean,
    target_request uuid, not_after timestamptz
) RETURNS TABLE (hold_version bigint, fenced_at timestamptz)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM hookstride_data.ops_workspace_hold_release r
        WHERE r.version=1 AND r.target=target_id AND r.publisher=session_user::regrole::oid
          AND r.source_sha256='@@OPS_WORKSPACE_SOURCE_SHA256@@'
          AND r.catalog_sha256=hookstride_data.ops_workspace_hold_catalog_v1()
    ) THEN
        RAISE object_not_in_prerequisite_state USING MESSAGE = 'Qualified workspace Ops schema unavailable';
    END IF;
    RETURN QUERY SELECT * FROM hookstride_data.workspace_ops_hold_publish(
        target_id,target_workspace,target_projects,target_allocation,target_grant_epoch,target_epoch,
        target_handoff,expected_version,target_held,target_request,not_after
    );
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.workspace_ops_hold_publish_v1(
    uuid,uuid,uuid[],uuid,bigint,bigint,uuid,bigint,boolean,uuid,timestamptz
) FROM PUBLIC;

-- The trusted publisher may stage an operation before the deadline and then
-- wait on independent Django revalidation. Check at deferred commit
-- validation, not only when staging. A historical retry inserts nothing.
CREATE FUNCTION hookstride_data.check_ops_workspace_hold_request_deadline()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    IF clock_timestamp() >= NEW.request_expires_at THEN
        RAISE invalid_parameter_value USING MESSAGE = 'Workspace Ops commit deadline expired';
    END IF;
    RETURN NULL;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.check_ops_workspace_hold_request_deadline() FROM PUBLIC;

CREATE CONSTRAINT TRIGGER ops_workspace_hold_commit_deadline
AFTER INSERT ON hookstride_data.ops_workspace_hold_receipts
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
EXECUTE FUNCTION hookstride_data.check_ops_workspace_hold_request_deadline();
