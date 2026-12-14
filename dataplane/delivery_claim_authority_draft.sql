-- Disposable-only contract for a future named-project worker commissioning step.
-- Intentionally not embedded or applied by application schema initialization.

ALTER TABLE hookstride_data.projects ADD COLUMN delivery_authority_login oid,
    ADD COLUMN delivery_publisher_login oid,
    ADD COLUMN delivery_authority_epoch bigint NOT NULL DEFAULT 0;

-- Only the operator can attest compatibility with the retained v2 backlog.
CREATE TABLE hookstride_data.compatible_delivery_logins (login_oid oid PRIMARY KEY);
REVOKE ALL ON hookstride_data.compatible_delivery_logins FROM PUBLIC;

CREATE FUNCTION hookstride_data.check_delivery_authority_change()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF (NEW.delivery_publisher_login IS DISTINCT FROM OLD.delivery_publisher_login OR
        NEW.delivery_authority_login IS DISTINCT FROM OLD.delivery_authority_login OR
        NEW.delivery_authority_epoch IS DISTINCT FROM OLD.delivery_authority_epoch) AND
       current_user <> pg_get_userbyid((
           SELECT relowner FROM pg_class WHERE oid = 'hookstride_data.projects'::regclass
       )) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Delivery authority is operator-controlled';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER projects_delivery_authority_guard
BEFORE UPDATE OF delivery_authority_login, delivery_authority_epoch, delivery_publisher_login ON hookstride_data.projects
FOR EACH ROW EXECUTE FUNCTION hookstride_data.check_delivery_authority_change();

CREATE FUNCTION hookstride_data.check_delivery_claim_login()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    claimant oid;
    allowed_login oid;
    generation bigint;
    target_project uuid;
BEGIN
    IF TG_TABLE_NAME IN ('destination_delivery','destination_circuits','destination_permits','destination_dispatch_limits') THEN
        IF TG_OP = 'UPDATE' AND (OLD.project_id, OLD.destination_id)
            IS DISTINCT FROM (NEW.project_id, NEW.destination_id) THEN
            RAISE insufficient_privilege USING MESSAGE = 'Destination scope is immutable';
        END IF;
        target_project := CASE WHEN TG_OP = 'DELETE' THEN OLD.project_id ELSE NEW.project_id END;
    ELSIF TG_TABLE_NAME IN ('recovery_notice_sequences','recovery_notices') THEN
        IF TG_OP = 'UPDATE' AND OLD.project_id IS DISTINCT FROM NEW.project_id THEN
            RAISE insufficient_privilege USING MESSAGE = 'Notice scope is immutable';
        END IF;
        target_project := NEW.project_id;
    ELSIF TG_TABLE_NAME = 'events' THEN
        target_project := OLD.project_id;
    ELSIF TG_TABLE_NAME = 'delivery_attempts' THEN
        SELECT project_id INTO STRICT target_project FROM hookstride_data.events
        WHERE id = NEW.event_id;
    ELSIF TG_OP = 'DELETE' THEN
        target_project := OLD.scope_project;
    ELSE
        IF TG_OP = 'UPDATE' THEN
            IF NEW.scope_project IS DISTINCT FROM OLD.scope_project THEN
                RAISE insufficient_privilege USING MESSAGE = 'Delivery project scope is immutable';
            END IF;
        ELSIF NEW.lease_token IS NULL THEN
            -- Intake publishes unleased rows. Workers have no INSERT grant.
            RETURN NEW;
        END IF;
        target_project := NEW.scope_project;
    END IF;

    -- A shared row lock serializes the credential check against commissioning.
    -- Higher transaction isolation rejects a row changed since its snapshot.
    SELECT CASE WHEN TG_TABLE_NAME = 'destination_delivery' THEN delivery_publisher_login
                ELSE delivery_authority_login END, delivery_authority_epoch
    INTO STRICT allowed_login, generation
    FROM hookstride_data.projects WHERE id = target_project FOR SHARE;
    IF allowed_login IS NOT NULL THEN
        SELECT oid INTO STRICT claimant FROM pg_roles WHERE rolname = session_user;
        -- The authenticated table owner already controls this schema and may
        -- perform explicit operator maintenance. Do not use current_user in
        -- this SECURITY DEFINER function to authorize a worker.
        -- The epoch is a freshness check, never a substitute for session_user.
        IF claimant = allowed_login AND TG_TABLE_NAME <> 'destination_delivery'
           AND current_setting('hookstride.delivery_epoch', true) IS DISTINCT FROM generation::text THEN
            RAISE insufficient_privilege USING MESSAGE = 'Stale delivery worker generation';
        END IF;
        IF allowed_login <> claimant AND claimant <> (
            SELECT relowner FROM pg_class
            WHERE oid = 'hookstride_data.delivery_outbox'::regclass
        ) THEN
            RAISE insufficient_privilege USING MESSAGE = 'Delivery claim authority is unavailable';
        END IF;
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.check_delivery_claim_login() FROM PUBLIC;

CREATE TRIGGER recovery_notice_sequences_delivery_login
BEFORE INSERT OR UPDATE ON hookstride_data.recovery_notice_sequences
FOR EACH ROW EXECUTE FUNCTION hookstride_data.check_delivery_claim_login();

CREATE TRIGGER recovery_notices_delivery_login
BEFORE INSERT ON hookstride_data.recovery_notices
FOR EACH ROW EXECUTE FUNCTION hookstride_data.check_delivery_claim_login();

CREATE TRIGGER circuits_delivery_login
BEFORE INSERT OR UPDATE OR DELETE ON hookstride_data.destination_circuits
FOR EACH ROW EXECUTE FUNCTION hookstride_data.check_delivery_claim_login();

CREATE TRIGGER dispatch_limits_delivery_login
BEFORE INSERT OR UPDATE OR DELETE ON hookstride_data.destination_dispatch_limits
FOR EACH ROW EXECUTE FUNCTION hookstride_data.check_delivery_claim_login();

CREATE TRIGGER permits_delivery_login
BEFORE INSERT OR UPDATE OR DELETE ON hookstride_data.destination_permits
FOR EACH ROW EXECUTE FUNCTION hookstride_data.check_delivery_claim_login();

CREATE TRIGGER destination_publisher_login
BEFORE INSERT OR UPDATE OR DELETE ON hookstride_data.destination_delivery
FOR EACH ROW EXECUTE FUNCTION hookstride_data.check_delivery_claim_login();

CREATE TRIGGER outbox_delivery_claim_login
BEFORE INSERT OR UPDATE OR DELETE ON hookstride_data.delivery_outbox
FOR EACH ROW EXECUTE FUNCTION hookstride_data.check_delivery_claim_login();

CREATE TRIGGER event_delivery_login
BEFORE UPDATE OF status OR DELETE ON hookstride_data.events
FOR EACH ROW EXECUTE FUNCTION hookstride_data.check_delivery_claim_login();

CREATE TRIGGER attempt_delivery_login
BEFORE INSERT ON hookstride_data.delivery_attempts
FOR EACH ROW EXECUTE FUNCTION hookstride_data.check_delivery_claim_login();

CREATE FUNCTION hookstride_data.commission_delivery_claim_login(
    target_project uuid, compatible_login name, legacy_login name, expected_epoch bigint DEFAULT 0
) RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    selected oid;
    old oid;
    enabled boolean;
    previous oid;
    generation bigint;
    publisher oid;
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
        SELECT 1 FROM pg_roles r WHERE r.oid IN (selected, old) AND (
            r.rolbypassrls OR r.rolcreatedb
            OR EXISTS (SELECT FROM pg_auth_members m WHERE m.member = r.oid)
            OR has_table_privilege(r.oid, 'hookstride_data.recovery_notices', 'DELETE,TRUNCATE')
            OR has_any_column_privilege(r.oid, 'hookstride_data.recovery_notices', 'UPDATE,SELECT')
            OR has_table_privilege(r.oid, 'hookstride_data.recovery_notice_sequences', 'DELETE,TRUNCATE')
            OR has_column_privilege(r.oid, 'hookstride_data.recovery_notice_sequences', 'project_id', 'UPDATE')
            OR has_table_privilege(r.oid, 'hookstride_data.destination_circuits', 'TRUNCATE')
            OR has_table_privilege(r.oid, 'hookstride_data.destination_dispatch_limits', 'TRUNCATE')
            OR has_table_privilege(r.oid, 'hookstride_data.destination_permits', 'TRUNCATE')
            OR has_any_column_privilege(r.oid, 'hookstride_data.delivery_outbox', 'INSERT')
            OR has_any_column_privilege(r.oid, 'hookstride_data.events', 'INSERT')
            OR has_table_privilege(r.oid, 'hookstride_data.events', 'DELETE,TRUNCATE')
            OR has_table_privilege(r.oid, 'hookstride_data.delivery_attempts', 'DELETE,TRUNCATE')
            OR has_any_column_privilege(r.oid, 'hookstride_data.delivery_attempts', 'UPDATE')
            OR has_table_privilege(r.oid, 'hookstride_data.destination_delivery', 'DELETE,TRUNCATE')
            OR has_any_column_privilege(r.oid, 'hookstride_data.destination_delivery', 'INSERT,UPDATE')
            OR EXISTS (
                SELECT FROM pg_attribute a WHERE a.attnum > 0 AND NOT a.attisdropped
                AND ((a.attrelid = 'hookstride_data.events'::regclass AND a.attname <> 'status')
                    OR (a.attrelid = 'hookstride_data.delivery_outbox'::regclass
                        AND a.attname NOT IN ('lease_token','available_at','completed_attempts','payload_contract_snapshot')))
                AND has_column_privilege(r.oid, a.attrelid, a.attnum, 'UPDATE')
            )
        )
    ) OR EXISTS (
        SELECT 1 FROM pg_class
        WHERE oid IN ('hookstride_data.projects'::regclass, 'hookstride_data.delivery_outbox'::regclass)
          AND (pg_has_role(selected, relowner, 'MEMBER') OR pg_has_role(old, relowner, 'MEMBER'))
    ) OR EXISTS (
        SELECT 1 FROM pg_namespace WHERE nspname = 'hookstride_data'
          AND (pg_has_role(selected, nspowner, 'MEMBER') OR pg_has_role(old, nspowner, 'MEMBER'))
    ) OR has_table_privilege(selected, 'hookstride_data.projects', 'INSERT,UPDATE,DELETE,TRUNCATE')
      OR has_table_privilege(old, 'hookstride_data.projects', 'INSERT,UPDATE,DELETE,TRUNCATE')
      OR has_any_column_privilege(selected, 'hookstride_data.projects', 'INSERT,UPDATE')
      OR has_any_column_privilege(old, 'hookstride_data.projects', 'INSERT,UPDATE')
      OR has_table_privilege(selected, 'hookstride_data.delivery_outbox', 'TRUNCATE')
      OR has_table_privilege(old, 'hookstride_data.delivery_outbox', 'TRUNCATE') THEN
        RAISE check_violation USING MESSAGE = 'Distinct unprivileged worker logins are required';
    END IF;
    -- Take this lock before checking lease state. Do not take outbox row locks:
    -- claimants acquire the outbox row first and then this project lock.
    SELECT active, delivery_authority_login, delivery_authority_epoch, delivery_publisher_login
    INTO STRICT enabled, previous, generation, publisher
    FROM hookstride_data.projects WHERE id = target_project FOR UPDATE;
    IF NOT enabled OR publisher IS NULL OR publisher IN (selected, old)
       OR NOT EXISTS (
           SELECT FROM pg_roles WHERE oid = publisher AND rolcanlogin AND NOT rolsuper
           AND NOT rolcreaterole AND NOT rolreplication AND NOT rolbypassrls
           AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member = publisher)
           AND NOT has_any_column_privilege(publisher, 'hookstride_data.delivery_outbox', 'UPDATE,INSERT')
           AND NOT has_table_privilege(publisher, 'hookstride_data.delivery_outbox', 'DELETE,TRUNCATE')
           AND NOT has_table_privilege(publisher, 'hookstride_data.destination_delivery', 'TRUNCATE')
           AND NOT has_column_privilege(publisher, 'hookstride_data.projects', 'delivery_authority_login', 'UPDATE')
       )
       OR generation IS DISTINCT FROM expected_epoch
       OR (generation = 0 AND previous IS NOT NULL)
       OR (generation > 0 AND previous IS DISTINCT FROM old)
       OR NOT EXISTS (SELECT FROM hookstride_data.compatible_delivery_logins
                      WHERE login_oid = selected FOR SHARE)
       OR EXISTS (
        SELECT 1 FROM hookstride_data.delivery_outbox
        WHERE scope_project = target_project AND lease_token IS NOT NULL
    ) THEN
        RAISE check_violation USING MESSAGE = 'Delivery authority needs matching authority, compatible login and no leases';
    END IF;
    UPDATE hookstride_data.projects SET delivery_authority_login = selected,
        delivery_authority_epoch = generation + 1 WHERE id = target_project;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.commission_delivery_claim_login(uuid, name, name, bigint) FROM PUBLIC;
