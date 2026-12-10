-- Disposable-only contract for a future named-project worker commissioning step.
-- Intentionally not embedded or applied by application schema initialization.

ALTER TABLE hookstride_data.projects
    ADD COLUMN delivery_authority_login oid,
    ADD COLUMN delivery_authority_allocation_id uuid,
    ADD COLUMN delivery_authority_grant_epoch bigint,
    ADD COLUMN delivery_authority_handoff_epoch uuid,
    ADD CONSTRAINT projects_delivery_authority_scope CHECK (
        (delivery_authority_allocation_id IS NULL AND delivery_authority_grant_epoch IS NULL
            AND delivery_authority_handoff_epoch IS NULL)
        OR (delivery_authority_login IS NOT NULL AND delivery_authority_allocation_id IS NOT NULL
            AND delivery_authority_grant_epoch IS NOT NULL AND delivery_authority_grant_epoch > 0
            AND delivery_authority_handoff_epoch IS NOT NULL)
    );

CREATE FUNCTION hookstride_data.check_delivery_authority_change()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF (NEW.delivery_authority_login, NEW.delivery_authority_allocation_id,
        NEW.delivery_authority_grant_epoch, NEW.delivery_authority_handoff_epoch)
       IS DISTINCT FROM
       (OLD.delivery_authority_login, OLD.delivery_authority_allocation_id,
        OLD.delivery_authority_grant_epoch, OLD.delivery_authority_handoff_epoch) AND
       current_user <> pg_get_userbyid((
           SELECT relowner FROM pg_class WHERE oid = 'hookstride_data.projects'::regclass
       )) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Delivery authority is operator-controlled';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER projects_delivery_authority_guard
BEFORE UPDATE OF delivery_authority_login, delivery_authority_allocation_id,
    delivery_authority_grant_epoch, delivery_authority_handoff_epoch ON hookstride_data.projects
FOR EACH ROW EXECUTE FUNCTION hookstride_data.check_delivery_authority_change();

CREATE FUNCTION hookstride_data.check_delivery_claim_login()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    claimant oid;
    allowed_login oid;
    project_active boolean;
    paid_handoff uuid;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF NEW.scope_project IS DISTINCT FROM OLD.scope_project THEN
            RAISE insufficient_privilege USING MESSAGE = 'Delivery project scope is immutable';
        END IF;
        IF NEW.lease_token IS NOT DISTINCT FROM OLD.lease_token THEN
            RETURN NEW;
        END IF;
    END IF;
    IF NEW.lease_token IS NULL THEN
        RETURN NEW;
    END IF;

    -- A shared row lock serializes the credential check against commissioning.
    -- Higher transaction isolation rejects a row changed since its snapshot.
    SELECT delivery_authority_login, active, delivery_authority_handoff_epoch
    INTO STRICT allowed_login, project_active, paid_handoff
    FROM hookstride_data.projects WHERE id = NEW.scope_project FOR SHARE;
    IF paid_handoff IS NOT NULL AND NOT project_active THEN
        RAISE insufficient_privilege USING MESSAGE = 'Prepared delivery authority is dormant';
    END IF;
    IF allowed_login IS NOT NULL THEN
        SELECT oid INTO STRICT claimant FROM pg_roles WHERE rolname = session_user;
        IF allowed_login <> claimant THEN
            RAISE insufficient_privilege USING MESSAGE = 'Delivery claim authority is unavailable';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.check_delivery_claim_login() FROM PUBLIC;

CREATE TRIGGER outbox_delivery_claim_login
BEFORE INSERT OR UPDATE OF lease_token, scope_project ON hookstride_data.delivery_outbox
FOR EACH ROW EXECUTE FUNCTION hookstride_data.check_delivery_claim_login();

CREATE FUNCTION hookstride_data.commission_delivery_claim_login_internal(
    target_project uuid, compatible_login name, legacy_login name,
    target_workspace uuid, target_allocation uuid, target_grant_epoch bigint, target_handoff_epoch uuid
) RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    selected oid;
    old oid;
    enabled boolean;
    paid_mode boolean := num_nonnulls(
        target_workspace, target_allocation, target_grant_epoch, target_handoff_epoch
    ) > 0;
    previous oid;
    table_owner oid;
BEGIN
    -- A stale transaction snapshot can miss a newly committed legacy lease.
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE invalid_transaction_state USING MESSAGE = 'Delivery authority requires READ COMMITTED';
    END IF;
    SELECT relowner INTO STRICT table_owner
    FROM pg_class WHERE oid = 'hookstride_data.projects'::regclass;
    IF current_user <> pg_get_userbyid(table_owner) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Delivery authority is operator-controlled';
    END IF;
    SELECT oid INTO selected FROM pg_roles
    WHERE rolname = compatible_login AND rolcanlogin AND NOT rolsuper
      AND NOT rolcreaterole AND NOT rolreplication AND NOT pg_has_role(oid, table_owner, 'MEMBER');
    SELECT oid INTO old FROM pg_roles
    WHERE rolname = legacy_login AND rolcanlogin AND NOT rolsuper
      AND NOT rolcreaterole AND NOT rolreplication AND NOT pg_has_role(oid, table_owner, 'MEMBER');
    IF selected IS NULL OR old IS NULL OR selected = old OR EXISTS (
        SELECT 1 FROM pg_class
        WHERE oid IN ('hookstride_data.projects'::regclass, 'hookstride_data.delivery_outbox'::regclass)
          AND (pg_has_role(selected, relowner, 'MEMBER') OR pg_has_role(old, relowner, 'MEMBER'))
    ) OR EXISTS (
        SELECT 1 FROM pg_namespace WHERE nspname = 'hookstride_data'
          AND (pg_has_role(selected, nspowner, 'MEMBER') OR pg_has_role(old, nspowner, 'MEMBER'))
    ) OR has_table_privilege(selected, 'hookstride_data.projects', 'INSERT,UPDATE,DELETE,TRUNCATE')
      OR has_table_privilege(old, 'hookstride_data.projects', 'INSERT,UPDATE,DELETE,TRUNCATE') THEN
        RAISE check_violation USING MESSAGE = 'Distinct unprivileged worker logins are required';
    END IF;
    IF has_any_column_privilege(selected, 'hookstride_data.projects', 'INSERT,UPDATE')
       OR has_any_column_privilege(old, 'hookstride_data.projects', 'INSERT,UPDATE') THEN
        RAISE check_violation USING MESSAGE = 'Worker logins must not control project columns';
    END IF;

    IF paid_mode THEN
        IF target_workspace IS NULL OR target_allocation IS NULL OR target_grant_epoch IS NULL
           OR target_grant_epoch <= 0 OR target_handoff_epoch IS NULL
           OR target_handoff_epoch = '00000000-0000-0000-0000-000000000000'::uuid THEN
            RAISE check_violation USING MESSAGE = 'Prepared project authority requires complete scope';
        END IF;
        -- Same lock order as Django escrow: workspace, then project/grant rows.
        PERFORM pg_advisory_xact_lock(hashtextextended(
            'hookstride-go-escrow:' || target_workspace::text, 0
        ));
    END IF;

    -- Take this lock before checking lease state. Do not take outbox row locks:
    -- claimants acquire the outbox row first and then this project lock.
    SELECT active, delivery_authority_login INTO STRICT enabled, previous
    FROM hookstride_data.projects WHERE id = target_project FOR UPDATE;
    IF enabled = paid_mode OR previous IS NOT NULL OR EXISTS (
        SELECT 1 FROM hookstride_data.delivery_outbox
        WHERE scope_project = target_project AND lease_token IS NOT NULL
    ) THEN
        RAISE check_violation USING MESSAGE = 'Delivery authority needs the expected project state and no leases';
    END IF;
    IF paid_mode THEN
        PERFORM 1 FROM hookstride_data.projects p
        JOIN hookstride_data.managed_inbound_authority a ON a.project_id = p.id
        JOIN hookstride_data.workspace_intake_projects b ON b.project_id = p.id
        JOIN hookstride_data.workspace_intake_grants g ON g.workspace_id = b.workspace_id
        JOIN hookstride_data.workspace_intake_grant_projects gp
          ON gp.project_id = p.id AND gp.allocation_id = g.allocation_id
        WHERE p.id = target_project AND b.workspace_id = target_workspace
          AND p.paid_pending_allocation_id = target_allocation
          AND p.paid_pending_allocation_epoch = target_grant_epoch
          AND a.prepared_allocation_id = target_allocation
          AND g.allocation_id = target_allocation AND g.allocation_epoch = target_grant_epoch
          AND g.month = date_trunc('month', clock_timestamp() AT TIME ZONE 'UTC')::date
          AND p.config_expires_at = g.expires_at AND a.expires_at = g.expires_at
          AND g.sealed_at IS NULL
          AND g.expires_at > clock_timestamp() AND g.consumed < g.allocated
        FOR SHARE OF a, b, g, gp;
        IF NOT FOUND THEN
            RAISE check_violation USING MESSAGE = 'No matching prepared project authority';
        END IF;
    END IF;
    UPDATE hookstride_data.projects
       SET delivery_authority_login = selected,
           delivery_authority_allocation_id = target_allocation,
           delivery_authority_grant_epoch = target_grant_epoch,
           delivery_authority_handoff_epoch = target_handoff_epoch
     WHERE id = target_project;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.commission_delivery_claim_login_internal(
    uuid, name, name, uuid, uuid, bigint, uuid
) FROM PUBLIC;

CREATE FUNCTION hookstride_data.commission_delivery_claim_login(
    target_project uuid, compatible_login name, legacy_login name
) RETURNS void LANGUAGE sql SET search_path = pg_catalog AS $$
    SELECT hookstride_data.commission_delivery_claim_login_internal(
        target_project, compatible_login, legacy_login, NULL, NULL, NULL, NULL
    );
$$;
REVOKE ALL ON FUNCTION hookstride_data.commission_delivery_claim_login(uuid, name, name) FROM PUBLIC;

-- This records which handoff the worker fence is intended for. It cannot attest
-- Django's separate-DB freeze or authorize admission; no runtime calls this.
CREATE FUNCTION hookstride_data.prepare_paid_delivery_claim_login(
    target_project uuid, compatible_login name, legacy_login name,
    target_workspace uuid, target_allocation uuid, target_grant_epoch bigint, target_handoff_epoch uuid
) RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF target_workspace IS NULL OR target_allocation IS NULL OR target_grant_epoch IS NULL
       OR target_handoff_epoch IS NULL THEN
        RAISE check_violation USING MESSAGE = 'Prepared project authority requires complete scope';
    END IF;
    PERFORM hookstride_data.commission_delivery_claim_login_internal(
        target_project, compatible_login, legacy_login, target_workspace, target_allocation,
        target_grant_epoch, target_handoff_epoch
    );
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.prepare_paid_delivery_claim_login(
    uuid, name, name, uuid, uuid, bigint, uuid
) FROM PUBLIC;
