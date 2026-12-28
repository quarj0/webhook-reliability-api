-- Review-only restricted Custom HMAC/plain HTTP inbound acceptance.
-- No normal initializer, role grants, source projection, or live routes.
CREATE TABLE IF NOT EXISTS hookstride_data.event_plan_inbound_runtime (
    singleton boolean PRIMARY KEY CHECK(singleton),
    login_oid oid NOT NULL,
    target_id uuid NOT NULL,
    runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest ~ '^[0-9a-f]{64}$'),
    authority_until timestamptz NOT NULL CHECK(isfinite(authority_until))
);
CREATE TABLE IF NOT EXISTS hookstride_data.event_plan_inbound_source_projection (
    source_id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    target_id uuid NOT NULL,
    lot_id uuid,
    custom_period_id uuid,
    CHECK(num_nonnulls(lot_id,custom_period_id)=1),
    activation_id uuid NOT NULL,
    provider text NOT NULL CHECK(provider IN('custom','shopify','checkout','sumsub','standard_webhooks','gitbucket')),
    source_revision timestamptz NOT NULL,
    snapshot_sha256 bytea NOT NULL CHECK(octet_length(snapshot_sha256)=32),
    expires_at timestamptz NOT NULL CHECK(isfinite(expires_at))
);
REVOKE ALL ON TABLE hookstride_data.event_plan_inbound_runtime,
    hookstride_data.event_plan_inbound_source_projection FROM PUBLIC;

-- Existing rows remain NULL. A fresh receipt creation xid is immutable.
ALTER TABLE hookstride_data.inbound_receipts ADD COLUMN IF NOT EXISTS versioned_acceptance_xid xid8;
CREATE OR REPLACE TRIGGER versioned_inbound_receipt_creation_xid
    BEFORE INSERT OR UPDATE ON hookstride_data.inbound_receipts FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.stamp_versioned_acceptance_xid();
ALTER TABLE hookstride_data.event_plan_meter_receipts
    ADD COLUMN IF NOT EXISTS versioned_acceptance_xid xid8;
CREATE OR REPLACE TRIGGER versioned_meter_receipt_creation_xact
    BEFORE INSERT OR UPDATE ON hookstride_data.event_plan_meter_receipts FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.stamp_versioned_acceptance_xid();

CREATE TABLE IF NOT EXISTS hookstride_data.versioned_inbound_acceptance_witness (
    receipt_id uuid PRIMARY KEY,
    source_id uuid NOT NULL,
    project_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    target_id uuid NOT NULL,
    fingerprint bytea NOT NULL CHECK(octet_length(fingerprint)=32),
    raw_payload_bytes integer NOT NULL CHECK(raw_payload_bytes BETWEEN 1 AND 262144),
    routed integer NOT NULL CHECK(routed BETWEEN 0 AND 25),
    transaction_id xid8 NOT NULL DEFAULT pg_current_xact_id()
);
REVOKE ALL ON TABLE hookstride_data.versioned_inbound_acceptance_witness FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.guard_versioned_inbound_witness()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $inbound$
DECLARE event_plan_proof boolean; custom_proof boolean:=false;
BEGIN
    IF TG_OP='UPDATE' THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound acceptance witness immutable';
    ELSIF TG_OP='DELETE' THEN
        SELECT EXISTS(SELECT FROM hookstride_data.event_plan_meter_receipts r
            WHERE r.workspace_id=OLD.workspace_id AND r.project_id=OLD.project_id
              AND r.target_id=OLD.target_id AND r.receipt_id=OLD.receipt_id AND r.kind='inbound'
              AND r.fingerprint_sha256=encode(OLD.fingerprint,'hex')
              AND r.payload_bytes=OLD.raw_payload_bytes
              AND r.versioned_acceptance_xid=OLD.transaction_id)
            AND (SELECT count(*) FROM hookstride_data.event_plan_funded_retention f
                 WHERE f.meter_receipt_id=OLD.receipt_id AND f.workspace_id=OLD.workspace_id
                   AND f.project_id=OLD.project_id AND f.target_id=OLD.target_id
                   AND f.acceptance_xid=OLD.transaction_id)=OLD.routed INTO event_plan_proof;
        IF to_regclass('hookstride_data.custom_funded_inbound_receipts') IS NOT NULL THEN
            EXECUTE 'SELECT EXISTS(SELECT FROM hookstride_data.custom_funded_inbound_receipts r
                JOIN hookstride_data.custom_period_grants g ON g.period_id=r.period_id
                WHERE r.receipt_id=$1 AND r.workspace_id=$2 AND r.project_id=$3 AND r.source_id=$4
                AND r.body_fingerprint=$5 AND r.raw_bytes=$6 AND r.routed=$7
                AND r.versioned_acceptance_xid=$8 AND g.target_id=$9
                AND (SELECT count(*) FROM hookstride_data.custom_inbound_funded_deliveries d
                     WHERE d.receipt_id=r.receipt_id)=r.routed)'
            INTO custom_proof USING OLD.receipt_id,OLD.workspace_id,OLD.project_id,OLD.source_id,
                OLD.fingerprint,OLD.raw_payload_bytes,OLD.routed,OLD.transaction_id,OLD.target_id;
        END IF;
        IF NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||OLD.workspace_id::text,0))
           OR OLD.transaction_id IS DISTINCT FROM pg_current_xact_id()
           OR event_plan_proof IS NOT DISTINCT FROM custom_proof
        THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound witness lacks fresh debit';
        END IF;
        RETURN OLD;
    END IF;
    IF NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||NEW.workspace_id::text,0))
       OR NEW.transaction_id IS DISTINCT FROM pg_current_xact_id()
       OR NEW.target_id IS DISTINCT FROM
          (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
       OR NOT EXISTS(
           SELECT FROM hookstride_data.inbound_receipts r
           JOIN hookstride_data.workspace_intake_projects b ON b.project_id=r.project_id
           WHERE r.id=NEW.receipt_id AND r.source_id=NEW.source_id AND r.project_id=NEW.project_id
             AND b.workspace_id=NEW.workspace_id AND r.fingerprint=NEW.fingerprint AND r.routed=NEW.routed
             AND r.credit_hold_id IS NULL AND r.versioned_acceptance_xid=NEW.transaction_id
           FOR SHARE OF r,b NOWAIT)
       OR (SELECT count(*) FROM hookstride_data.events e
           WHERE e.source_id=NEW.source_id AND e.project_id=NEW.project_id
             AND e.idempotency_key='inbound:'||NEW.receipt_id::text)<>NEW.routed
       OR (SELECT count(*) FROM hookstride_data.events e
           JOIN hookstride_data.destinations d ON d.id=e.destination_id AND d.project_id=e.project_id
           WHERE e.source_id=NEW.source_id AND e.project_id=NEW.project_id
             AND e.idempotency_key='inbound:'||NEW.receipt_id::text AND e.status='pending'
             AND e.replayed_from IS NULL AND e.versioned_acceptance_xid=NEW.transaction_id
             AND hookstride_data.versioned_acceptance_queue_matches(
                 e.id,e.project_id,e.destination_id,d.transport,NEW.transaction_id))<>NEW.routed
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound is not from this acceptance transaction';
    END IF;
    RETURN NEW;
EXCEPTION WHEN lock_not_available THEN
    RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound transaction busy; retry';
END;
$inbound$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_inbound_witness() FROM PUBLIC;
CREATE OR REPLACE TRIGGER versioned_inbound_witness_guard
    BEFORE INSERT OR UPDATE OR DELETE ON hookstride_data.versioned_inbound_acceptance_witness
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_versioned_inbound_witness();
CREATE OR REPLACE FUNCTION hookstride_data.require_consumed_versioned_inbound_witness()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $inbound$
BEGIN
    IF EXISTS(SELECT FROM hookstride_data.versioned_inbound_acceptance_witness
              WHERE receipt_id=NEW.receipt_id) THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='unconsumed inbound acceptance witness';
    END IF;
    RETURN NULL;
END;
$inbound$;
REVOKE ALL ON FUNCTION hookstride_data.require_consumed_versioned_inbound_witness() FROM PUBLIC;
DROP TRIGGER IF EXISTS versioned_inbound_witness_consumed
    ON hookstride_data.versioned_inbound_acceptance_witness;
CREATE CONSTRAINT TRIGGER versioned_inbound_witness_consumed
    AFTER INSERT ON hookstride_data.versioned_inbound_acceptance_witness
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.require_consumed_versioned_inbound_witness();

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_debit_inbound(
    scoped_project uuid, accepted_receipt uuid, body_fingerprint bytea, measured_bytes integer
) RETURNS integer LANGUAGE plpgsql SET search_path=pg_catalog AS $inbound$
DECLARE
    witness hookstride_data.versioned_inbound_acceptance_witness%ROWTYPE;
    charged integer;
    repeated boolean;
BEGIN
    SELECT * INTO witness FROM hookstride_data.versioned_inbound_acceptance_witness w
    WHERE w.project_id=scoped_project AND w.receipt_id=accepted_receipt
      AND w.fingerprint=body_fingerprint AND w.raw_payload_bytes=measured_bytes
      AND w.transaction_id=pg_current_xact_id() FOR UPDATE NOWAIT;
    IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound transaction witness unavailable';
    END IF;
    PERFORM hookstride_data.event_plan_lock_retention_plan(witness.workspace_id,witness.target_id);
    SELECT m.charged_units,m.duplicate INTO charged,repeated
    FROM hookstride_data.event_plan_meter_debit(
        witness.workspace_id,witness.target_id,witness.project_id,witness.receipt_id,
        'inbound',witness.raw_payload_bytes,encode(witness.fingerprint,'hex')
    ) m;
    IF NOT FOUND OR repeated THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound fresh meter receipt unavailable';
    END IF;
    PERFORM hookstride_data.record_event_plan_inbound_funded_retention(accepted_receipt);
    DELETE FROM hookstride_data.versioned_inbound_acceptance_witness WHERE receipt_id=accepted_receipt;
    IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound witness unavailable';
    END IF;
    RETURN charged;
END;
$inbound$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_debit_inbound(uuid,uuid,bytea,integer) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_inbound_pin()
RETURNS hookstride_data.event_plan_inbound_runtime
LANGUAGE plpgsql SET search_path=pg_catalog AS $inbound$
DECLARE caller oid; role_pin hookstride_data.event_plan_inbound_runtime%ROWTYPE;
BEGIN
    SELECT oid INTO caller FROM pg_roles
    WHERE rolname=session_user AND rolcanlogin AND NOT rolsuper AND NOT rolbypassrls
      AND NOT rolinherit AND NOT rolcreaterole AND NOT rolcreatedb AND NOT rolreplication
      AND (rolvaliduntil IS NULL OR rolvaliduntil>clock_timestamp());
    SELECT * INTO role_pin FROM hookstride_data.event_plan_inbound_runtime
    WHERE singleton AND login_oid=caller FOR SHARE NOWAIT;
    IF NOT FOUND OR caller IS NULL OR current_setting('role',true) IS DISTINCT FROM 'none'
       OR role_pin.authority_until<=clock_timestamp()
       OR role_pin.authority_until>clock_timestamp()+interval '120 seconds'
       OR pg_has_role(caller,current_user::regrole::oid,'MEMBER')
       OR pg_has_role(caller,'pg_read_all_data'::regrole::oid,'MEMBER')
       OR pg_has_role(caller,'pg_write_all_data'::regrole::oid,'MEMBER')
       OR EXISTS(SELECT FROM pg_auth_members WHERE member=caller OR roleid=caller)
       OR has_database_privilege(caller,current_database(),'CREATE,CONNECT WITH GRANT OPTION,TEMP WITH GRANT OPTION')
       OR EXISTS(SELECT FROM pg_namespace n WHERE n.nspname NOT IN('pg_catalog','information_schema')
           AND n.nspname NOT LIKE 'pg\_%' ESCAPE '\'
           AND has_schema_privilege(caller,n.oid,'CREATE,USAGE WITH GRANT OPTION'))
       OR coalesce(has_function_privilege(caller,to_regprocedure('hookstride_data.versioned_billing_connection_identity()')::oid,
           'EXECUTE WITH GRANT OPTION'),false)
       OR coalesce(has_function_privilege(caller,to_regprocedure('hookstride_data.versioned_billing_role_heartbeat(text,uuid,text)')::oid,
           'EXECUTE WITH GRANT OPTION'),false)
       OR EXISTS(SELECT FROM unnest(ARRAY[
           'hookstride_data.event_plan_inbound_snapshot(uuid,uuid)'::regprocedure::oid,
           'hookstride_data.event_plan_accept_inbound(uuid,uuid,uuid,bytea,text,text,text,text[])'::regprocedure::oid
       ]) fn(id) WHERE NOT has_function_privilege(caller,fn.id,'EXECUTE')
                       OR has_function_privilege(caller,fn.id,'EXECUTE WITH GRANT OPTION'))
       OR EXISTS(
           SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
           WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg\_%' ESCAPE '\'
                            AND c.relkind IN('r','p','v','m','f')
             THEN has_table_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                  OR has_any_column_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,REFERENCES')
             ELSE false END
       )
       OR EXISTS(
           SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
           WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg\_%' ESCAPE '\' AND c.relkind='S'
               THEN has_sequence_privilege(caller,c.oid,'SELECT,USAGE,UPDATE') ELSE false END
       )
       OR EXISTS(
           SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
           WHERE n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg\_%' ESCAPE '\'
             AND p.oid IS DISTINCT FROM to_regprocedure('hookstride_data.versioned_billing_role_heartbeat(text,uuid,text)')::oid
             AND p.oid IS DISTINCT FROM to_regprocedure('hookstride_data.versioned_billing_connection_identity()')::oid
             AND p.oid NOT IN(
                 'hookstride_data.event_plan_inbound_snapshot(uuid,uuid)'::regprocedure::oid,
                 'hookstride_data.event_plan_accept_inbound(uuid,uuid,uuid,bytea,text,text,text,text[])'::regprocedure::oid
             )
             AND ((p.prosecdef AND has_function_privilege(caller,p.oid,'EXECUTE'))
                  OR EXISTS(SELECT FROM aclexplode(p.proacl) a WHERE a.grantee=caller))
       )
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned runtime unavailable';
    END IF;
    IF role_pin.target_id IS DISTINCT FROM
        (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound target unavailable';
    END IF;
    IF to_regprocedure('hookstride_data.versioned_billing_connection_identity()') IS NOT NULL THEN
        EXECUTE 'SELECT * FROM hookstride_data.versioned_billing_connection_identity()';
    END IF;
    RETURN role_pin;
END;
$inbound$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_inbound_pin() FROM PUBLIC;

-- The exact authenticated source snapshot is independent of fresh financial
-- admission. Historical verified duplicates cannot spend or recreate a row.
CREATE OR REPLACE FUNCTION hookstride_data.event_plan_inbound_identity_scope(
    requested_source uuid, expected_project uuid, expected_target uuid, expected_manifest text
) RETURNS hookstride_data.event_plan_inbound_source_projection
LANGUAGE plpgsql SET search_path=pg_catalog AS $inbound$
DECLARE workspace uuid; projection hookstride_data.event_plan_inbound_source_projection%ROWTYPE;
    custom_valid boolean:=false;
BEGIN
    SELECT r.workspace_id INTO workspace
    FROM hookstride_data.event_plan_inbound_source_projection r
    WHERE r.source_id=requested_source AND (expected_project IS NULL OR r.project_id=expected_project);
    IF NOT FOUND THEN RETURN NULL; END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||workspace::text,0));
    SELECT r.* INTO projection
    FROM hookstride_data.event_plan_inbound_source_projection r
    JOIN public.ingress_incomingsource src ON src.id=r.source_id AND src.project_id=r.project_id
    JOIN public.webhooks_project s ON s.id=r.project_id AND s.account_id=r.workspace_id
    JOIN public.webhooks_account a ON a.id=s.account_id
    JOIN hookstride_data.projects p ON p.id=r.project_id
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=r.workspace_id
    JOIN hookstride_data.managed_inbound_authority own ON own.project_id=p.id
        AND own.activation_id=r.activation_id AND own.prepared_allocation_id IS NULL
    JOIN hookstride_data.inbound_source_configs c ON c.id=r.source_id AND c.project_id=r.project_id
    WHERE r.source_id=requested_source AND r.workspace_id=workspace
      AND (expected_project IS NULL OR r.project_id=expected_project)
      AND r.target_id=expected_target AND r.expires_at>clock_timestamp()
      AND src.provider IN('custom','shopify','checkout','sumsub','standard_webhooks','gitbucket') AND src.provider=r.provider AND src.routing='rules'
      AND src.reference_path='' AND (src.provider='shopify' OR src.go_managed) AND src.is_active
      AND src.updated_at=r.source_revision AND c.control_revision=r.source_revision
      AND sha256(c.config)=r.snapshot_sha256 AND c.expires_at>clock_timestamp()
      AND s.environment='production' AND p.environment='production'
      AND s.is_active AND a.is_active AND p.active AND p.config_expires_at>clock_timestamp()
      AND own.expires_at>clock_timestamp()
    FOR SHARE OF r,src,s,a,p,b,own,c NOWAIT;
    IF NOT FOUND THEN RETURN NULL; END IF;
    IF projection.lot_id IS NOT NULL THEN
        PERFORM 1 FROM hookstride_data.event_plan_meter_lots l
        JOIN hookstride_data.event_plan_meter_projects lp ON lp.lot_id=l.lot_id
          AND lp.project_id=projection.project_id AND lp.workspace_id=projection.workspace_id
        WHERE l.lot_id=projection.lot_id AND l.workspace_id=projection.workspace_id
          AND l.target_id=projection.target_id
          AND l.policy IN('event-v1','payload-64kib-v1') AND l.published_at=l.activated_at
          AND l.runtime_manifest_digest=expected_manifest AND l.activated_at<=clock_timestamp()
        FOR SHARE OF l,lp NOWAIT;
        IF NOT FOUND THEN RETURN NULL; END IF;
    ELSE
        IF to_regclass('hookstride_data.custom_period_grants') IS NULL THEN RETURN NULL; END IF;
        EXECUTE 'SELECT EXISTS(SELECT FROM hookstride_data.custom_period_grants g
            JOIN hookstride_data.custom_period_project_history cp
              ON cp.period_id=g.period_id AND cp.workspace_id=g.workspace_id
            WHERE g.period_id=$1 AND g.workspace_id=$2 AND g.target_id=$3
              AND g.runtime_manifest_digest=$4 AND cp.project_id=$5 AND g.published_at=g.starts_at
              AND g.starts_at<=clock_timestamp()
            FOR SHARE OF g,cp NOWAIT)'
            INTO custom_valid USING projection.custom_period_id,projection.workspace_id,projection.target_id,
                expected_manifest,projection.project_id;
        IF NOT custom_valid THEN RETURN NULL; END IF;
    END IF;
    RETURN projection;
EXCEPTION WHEN lock_not_available THEN
    RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound scope busy; retry';
END;
$inbound$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_inbound_identity_scope(uuid,uuid,uuid,text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_inbound_scope(
    requested_source uuid, expected_project uuid, expected_target uuid, expected_manifest text
) RETURNS hookstride_data.event_plan_inbound_source_projection
LANGUAGE plpgsql SET search_path=pg_catalog AS $inbound$
DECLARE workspace uuid; projection hookstride_data.event_plan_inbound_source_projection%ROWTYPE;
    custom_valid boolean:=false;
BEGIN
    SELECT r.workspace_id INTO workspace
    FROM hookstride_data.event_plan_inbound_source_projection r
    WHERE r.source_id=requested_source AND (expected_project IS NULL OR r.project_id=expected_project);
    IF NOT FOUND THEN RETURN NULL; END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||workspace::text,0));
    SELECT r.* INTO projection
    FROM hookstride_data.event_plan_inbound_source_projection r
    JOIN public.ingress_incomingsource src ON src.id=r.source_id AND src.project_id=r.project_id
    JOIN public.webhooks_project s ON s.id=r.project_id AND s.account_id=r.workspace_id
    JOIN public.webhooks_account a ON a.id=s.account_id
    JOIN hookstride_data.projects p ON p.id=r.project_id
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=r.workspace_id
    JOIN hookstride_data.managed_inbound_authority own ON own.project_id=p.id
        AND own.activation_id=r.activation_id AND own.prepared_allocation_id IS NULL
    JOIN hookstride_data.inbound_source_configs c ON c.id=r.source_id AND c.project_id=r.project_id
    WHERE r.source_id=requested_source AND r.workspace_id=workspace
      AND (expected_project IS NULL OR r.project_id=expected_project)
      AND r.target_id=expected_target AND r.expires_at>clock_timestamp()
      AND src.provider IN('custom','shopify','checkout','sumsub','standard_webhooks','gitbucket') AND src.provider=r.provider AND src.routing='rules'
      AND src.reference_path='' AND (src.provider='shopify' OR src.go_managed) AND src.is_active
      AND src.updated_at=r.source_revision AND c.control_revision=r.source_revision
      AND sha256(c.config)=r.snapshot_sha256 AND c.expires_at>clock_timestamp()
      AND s.environment='production' AND p.environment='production'
      AND s.is_active AND a.is_active AND p.active AND p.config_expires_at>clock_timestamp()
      AND own.expires_at>clock_timestamp()
    FOR SHARE OF r,src,s,a,p,b,own,c NOWAIT;
    IF NOT FOUND THEN RETURN NULL; END IF;
    IF projection.lot_id IS NOT NULL THEN
        PERFORM 1 FROM hookstride_data.event_plan_meter_lots l
        JOIN hookstride_data.event_plan_meter_current_projects lp ON lp.lot_id=l.lot_id
          AND lp.project_id=projection.project_id AND lp.workspace_id=projection.workspace_id
        WHERE l.lot_id=projection.lot_id AND l.workspace_id=projection.workspace_id
          AND l.target_id=projection.target_id
          AND l.policy IN('event-v1','payload-64kib-v1') AND l.published_at=l.activated_at
          AND l.sealed_at IS NULL AND l.authority_until>clock_timestamp()
          AND l.activated_at<=clock_timestamp()
          AND (l.period_ends_at IS NULL OR l.period_ends_at>clock_timestamp())
          AND l.runtime_manifest_digest=expected_manifest
          AND hookstride_data.event_plan_meter_source_matches(l)
          AND hookstride_data.event_plan_meter_current_scope_matches(l.lot_id,projection.workspace_id,projection.target_id)
        FOR SHARE OF l,lp NOWAIT;
        IF NOT FOUND THEN RETURN NULL; END IF;
    ELSE
        IF to_regclass('hookstride_data.custom_period_grants') IS NULL THEN RETURN NULL; END IF;
        EXECUTE 'SELECT EXISTS(SELECT FROM hookstride_data.custom_period_grants g
            JOIN hookstride_data.custom_period_current_projects cp
              ON cp.period_id=g.period_id AND cp.workspace_id=g.workspace_id
            WHERE g.period_id=$1 AND g.workspace_id=$2 AND g.target_id=$3
              AND g.runtime_manifest_digest=$4 AND cp.project_id=$5 AND g.published_at=g.starts_at
              AND g.starts_at<=clock_timestamp() AND g.ends_at>clock_timestamp()
             AND g.sealed_at IS NULL AND g.authority_until>clock_timestamp()
             AND hookstride_data.custom_scope_paid_source(g.period_id,g.workspace_id,g.target_id,g.runtime_manifest_digest)
            FOR SHARE OF g,cp NOWAIT)'
            INTO custom_valid USING projection.custom_period_id,projection.workspace_id,projection.target_id,
                expected_manifest,projection.project_id;
        IF NOT custom_valid THEN RETURN NULL; END IF;
    END IF;
    RETURN projection;
EXCEPTION WHEN lock_not_available THEN
    RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound scope busy; retry';
END;
$inbound$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_inbound_scope(uuid,uuid,uuid,text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_inbound_snapshot(
    requested_source uuid, expected_project uuid
) RETURNS TABLE(project_id text, activation_id text, config bytea)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $inbound$
DECLARE
    pin hookstride_data.event_plan_inbound_runtime%ROWTYPE;
    source_scope hookstride_data.event_plan_inbound_source_projection%ROWTYPE;
BEGIN
    pin:=hookstride_data.event_plan_inbound_pin();
    source_scope:=hookstride_data.event_plan_inbound_identity_scope(
        requested_source,expected_project,pin.target_id,pin.runtime_manifest_digest);
    IF source_scope.source_id IS NULL THEN RETURN; END IF;
    IF hookstride_data.event_plan_inbound_pin() IS DISTINCT FROM pin
       OR hookstride_data.event_plan_inbound_identity_scope(
           requested_source,expected_project,pin.target_id,pin.runtime_manifest_digest
       ) IS DISTINCT FROM source_scope
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound authority expired';
    END IF;
    RETURN QUERY SELECT source_scope.project_id::text,source_scope.activation_id::text,c.config
    FROM hookstride_data.inbound_source_configs c
    WHERE c.id=source_scope.source_id AND c.project_id=source_scope.project_id
      AND c.expires_at>clock_timestamp() AND pin.authority_until>clock_timestamp()
      AND sha256(c.config)=source_scope.snapshot_sha256;
END;
$inbound$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_inbound_snapshot(uuid,uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_accept_inbound(
    requested_source uuid, requested_project uuid, requested_activation uuid,
    encrypted_snapshot_digest bytea, raw_json text, external_key text,
    requested_type text, requested_destinations text[]
) RETURNS TABLE(result jsonb)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $inbound$
DECLARE
    pin hookstride_data.event_plan_inbound_runtime%ROWTYPE;
    source_scope hookstride_data.event_plan_inbound_source_projection%ROWTYPE;
    original jsonb;
    body_digest bytea;
    verified_key text;
    verified_type text;
    receipt uuid;
    prior hookstride_data.inbound_receipts%ROWTYPE;
    expected_destinations uuid[];
    submitted_destinations uuid[];
    destination uuid;
    accepted_event uuid;
    queue_kind text;
    routed integer;
    older_waiting boolean:=false;
    held_result jsonb;
BEGIN
    pin:=hookstride_data.event_plan_inbound_pin();
    source_scope:=hookstride_data.event_plan_inbound_identity_scope(
        requested_source,requested_project,pin.target_id,pin.runtime_manifest_digest);
    IF source_scope.source_id IS NULL OR source_scope.activation_id IS DISTINCT FROM requested_activation
       OR source_scope.snapshot_sha256 IS DISTINCT FROM encrypted_snapshot_digest
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound source changed';
    END IF;
    IF raw_json IS NULL OR octet_length(raw_json) NOT BETWEEN 1 AND 262144
       OR requested_destinations IS NULL OR cardinality(requested_destinations)>25
       OR EXISTS(SELECT FROM unnest(requested_destinations) item(id)
                 WHERE item.id IS NULL OR item.id !~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$')
       OR cardinality(requested_destinations)<>(SELECT count(DISTINCT id) FROM unnest(requested_destinations) ids(id))
    THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid measured inbound notification';
    END IF;
    original:=raw_json::jsonb;
    IF jsonb_typeof(original) IS DISTINCT FROM 'object' THEN
        RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid inbound object';
    END IF;
    body_digest:=sha256(convert_to(raw_json,'UTF8'));
    verified_key:=encode(body_digest,'hex');
    IF source_scope.provider='shopify' THEN
        -- Shopify's HMAC does not bind delivery ID or topic headers.
        verified_type:='shopify.event';
    ELSIF source_scope.provider='gitbucket' THEN
        -- GitBucket's HMAC does not bind Github-style headers.
        verified_type:='gitbucket.event';
    ELSIF source_scope.provider='standard_webhooks' THEN
        -- Trusted restricted Go ingress has verified the canonical
        -- Webhook-Id/timestamp/body signature; it is not an unsigned body ID.
        IF external_key IS NULL OR octet_length(external_key) NOT BETWEEN 1 AND 255
           OR external_key COLLATE "C" !~ '^[!-~]+$'
           OR position('.' in external_key)>0 OR position(',' in external_key)>0
        THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid signed event identity'; END IF;
        verified_key:=external_key;
        verified_type:=CASE WHEN jsonb_typeof(original->'type')='string' AND original->>'type'<>''
                          THEN original->>'type' ELSE 'standard_webhooks.event' END;
    ELSE
        -- The current managed Custom, Checkout.com and Sumsub contracts
        -- bind the entire JSON body and use its signed string ID/type.
        IF original ? 'id' AND original->'id'<>'null'::jsonb THEN
            IF jsonb_typeof(original->'id') IS DISTINCT FROM 'string'
               OR octet_length(original->>'id') NOT BETWEEN 1 AND 255
            THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid signed event identity'; END IF;
            verified_key:=original->>'id';
        END IF;
        verified_type:=CASE WHEN jsonb_typeof(original->'type')='string' THEN original->>'type' ELSE '' END;
        IF verified_type='' THEN
            verified_type:=CASE WHEN jsonb_typeof(original->'event_type')='string'
                                THEN original->>'event_type' ELSE '' END;
        END IF;
    END IF;
    IF verified_key IS DISTINCT FROM external_key OR verified_type IS DISTINCT FROM requested_type
       OR verified_type COLLATE "C" !~ '^[ -~]{1,160}$'
    THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='signed event identity differs';
    END IF;
    submitted_destinations:=ARRAY(SELECT id::uuid FROM unnest(requested_destinations) ids(id) ORDER BY id);
    routed:=cardinality(submitted_destinations);
    INSERT INTO hookstride_data.inbound_receipts(project_id,source_id,external_id,fingerprint,routed)
    VALUES(requested_project,requested_source,external_key,body_digest,routed)
    ON CONFLICT DO NOTHING RETURNING id INTO receipt;
    IF NOT FOUND THEN
        SELECT * INTO prior FROM hookstride_data.inbound_receipts r
        WHERE r.project_id=requested_project AND r.source_id=requested_source AND r.external_id=external_key;
        IF NOT FOUND OR prior.fingerprint IS DISTINCT FROM body_digest THEN
            RAISE EXCEPTION USING ERRCODE='HS409',MESSAGE='inbound receipt differs';
        END IF;
        IF hookstride_data.event_plan_inbound_pin() IS DISTINCT FROM pin
           OR hookstride_data.event_plan_inbound_identity_scope(
               requested_source,requested_project,pin.target_id,pin.runtime_manifest_digest
           ) IS DISTINCT FROM source_scope
        THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound authority expired';
        END IF;
        RETURN QUERY SELECT jsonb_build_object(
            'id',prior.id,'event_type',verified_type,'routed',prior.routed,'duplicate',true,
            'status',coalesce(CASE WHEN prior.credit_hold_status='held_for_credits'
                AND prior.credit_hold_expires_at<=clock_timestamp() THEN 'expired_for_credits'
                ELSE prior.credit_hold_status END,''),
            'credit_hold_expires_at',prior.credit_hold_expires_at);
        RETURN;
    END IF;
    -- A new receipt still requires exact current lot authority. An expired
    -- projection can authenticate only its historical same-source receipt.
    IF hookstride_data.event_plan_inbound_scope(
         requested_source,requested_project,pin.target_id,pin.runtime_manifest_digest
       ) IS DISTINCT FROM source_scope
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound financial authority unavailable'; END IF;
    -- Initial review-only Custom HMAC/basic rules: independently derive
    -- the exact active source routes, including commissioned polling. Advanced,
    -- reference and transformed routes still need their own exact authority.
    PERFORM 1 FROM public.ingress_eventroute r
    JOIN public.webhooks_endpoint e ON e.id=r.endpoint_id
    WHERE r.source_id=requested_source AND r.is_active FOR SHARE OF r,e NOWAIT;
    IF EXISTS(SELECT FROM public.ingress_eventroute r
              JOIN public.webhooks_endpoint e ON e.id=r.endpoint_id
              WHERE r.source_id=requested_source AND r.is_active
                AND (e.project_id<>requested_project OR r.match_path<>'' OR r.match_value<>''
                     OR r.conditions IS DISTINCT FROM '{}'::jsonb OR r.condition_signature<>'' OR r.condition_pattern<>'' ))
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned advanced inbound route unavailable';
    END IF;
    SELECT coalesce(array_agg(DISTINCT r.endpoint_id ORDER BY r.endpoint_id),'{}'::uuid[])
    INTO expected_destinations FROM public.ingress_eventroute r
    JOIN public.webhooks_endpoint e ON e.id=r.endpoint_id AND e.project_id=requested_project
    WHERE r.source_id=requested_source AND r.is_active AND e.is_active
      AND (r.event_pattern=verified_type OR (right(r.event_pattern,1)='*'
           AND left(verified_type,length(r.event_pattern)-1)=left(r.event_pattern,length(r.event_pattern)-1)));
    IF expected_destinations IS DISTINCT FROM submitted_destinations
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='source destination set differs';
    END IF;
    BEGIN
    older_waiting:=hookstride_data.event_plan_older_hold_waiting(
       source_scope.workspace_id,pin.target_id,pin.runtime_manifest_digest);
    IF older_waiting THEN RAISE EXCEPTION USING ERRCODE='HS429',MESSAGE='older held events have funding priority'; END IF;
    FOREACH destination IN ARRAY expected_destinations LOOP
        SELECT d.transport INTO queue_kind FROM hookstride_data.destinations d
        JOIN public.webhooks_endpoint e ON e.id=d.id AND e.project_id=d.project_id
        WHERE d.project_id=requested_project AND d.id=destination AND d.active AND e.is_active
          AND d.transport=e.transport AND d.transport IN('http','polling')
        FOR SHARE OF d,e NOWAIT;
        IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound transport unavailable';
        END IF;
        IF queue_kind='polling' THEN
            PERFORM hookstride_data.assert_event_plan_polling(
                requested_project,destination,pin.target_id,pin.runtime_manifest_digest,true);
            PERFORM 1 FROM hookstride_data.polling_streams
            WHERE project_id=requested_project AND destination_id=destination FOR UPDATE NOWAIT;
            IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound polling stream unavailable'; END IF;
        END IF;
        accepted_event:=gen_random_uuid();
        INSERT INTO hookstride_data.events
            (id,project_id,destination_id,event_type,payload,idempotency_key,source_id)
        VALUES (accepted_event,requested_project,destination,verified_type,original,
                'inbound:'||receipt::text,requested_source);
        IF queue_kind='polling' THEN
            IF hookstride_data.publish_polling_item(requested_project,destination,accepted_event)<=0 THEN
                RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound polling position unavailable';
            END IF;
        ELSE
            INSERT INTO hookstride_data.delivery_outbox(event_id,scope_project,scope_destination)
            VALUES(accepted_event,requested_project,destination);
        END IF;
    END LOOP;
    INSERT INTO hookstride_data.versioned_inbound_acceptance_witness
        (receipt_id,source_id,project_id,workspace_id,target_id,fingerprint,raw_payload_bytes,routed)
    VALUES(receipt,requested_source,requested_project,source_scope.workspace_id,pin.target_id,
           body_digest,octet_length(raw_json),routed);
    IF source_scope.custom_period_id IS NOT NULL THEN
        EXECUTE 'SELECT hookstride_data.custom_debit_inbound($1,$2,$3,$4)'
            USING requested_project,receipt,body_digest,octet_length(raw_json);
        DELETE FROM hookstride_data.versioned_inbound_acceptance_witness WHERE receipt_id=receipt;
    ELSE
        PERFORM hookstride_data.event_plan_debit_inbound(
            requested_project,receipt,body_digest,octet_length(raw_json));
    END IF;
    IF hookstride_data.event_plan_inbound_pin() IS DISTINCT FROM pin
       OR hookstride_data.event_plan_inbound_scope(
           requested_source,requested_project,pin.target_id,pin.runtime_manifest_digest
       ) IS DISTINCT FROM source_scope
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound authority expired';
    END IF;
    FOREACH destination IN ARRAY expected_destinations LOOP
        IF EXISTS(SELECT FROM hookstride_data.destinations d
                  WHERE d.project_id=requested_project AND d.id=destination AND d.transport='polling') THEN
            PERFORM hookstride_data.assert_event_plan_polling(
                requested_project,destination,pin.target_id,pin.runtime_manifest_digest,true);
        END IF;
    END LOOP;
    EXCEPTION WHEN SQLSTATE 'HS429' THEN
        held_result:=hookstride_data.event_plan_hold_inbound(
           requested_source,requested_project,pin.target_id,pin.runtime_manifest_digest,receipt,
           body_digest,raw_json,external_key,verified_type,expected_destinations,older_waiting);
        IF hookstride_data.event_plan_inbound_pin() IS DISTINCT FROM pin
           OR hookstride_data.event_plan_inbound_scope(
               requested_source,requested_project,pin.target_id,pin.runtime_manifest_digest
           ) IS DISTINCT FROM source_scope
        THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold authority expired'; END IF;
        RETURN QUERY SELECT held_result;
        RETURN;
    END;
    RETURN QUERY SELECT jsonb_build_object(
        'id',receipt,'event_type',verified_type,'routed',routed,'duplicate',false);
EXCEPTION WHEN lock_not_available THEN
    RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound scope busy; retry';
END;
$inbound$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_accept_inbound(uuid,uuid,uuid,bytea,text,text,text,text[])
    FROM PUBLIC;

-- The installer cannot grant or inherit authority accidentally. Exact
-- restricted lookup/accept EXECUTE comes only from later commissioning.
DO $authority$
DECLARE owner_id oid; object_id oid; role_row record;
BEGIN
    SELECT oid INTO owner_id FROM pg_roles WHERE rolname=current_user;
    IF current_user<>session_user
       OR (SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')<>owner_id
       OR EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
                 WHERE d.defaclrole=owner_id
                   AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
                   AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_id)
    THEN RAISE insufficient_privilege USING MESSAGE='versioned inbound ownership unavailable';
    END IF;
    FOREACH object_id IN ARRAY ARRAY[
        'hookstride_data.event_plan_inbound_runtime'::regclass::oid,
        'hookstride_data.event_plan_inbound_source_projection'::regclass::oid,
        'hookstride_data.versioned_inbound_acceptance_witness'::regclass::oid
    ] LOOP
        IF (SELECT relowner FROM pg_class WHERE oid=object_id)<>owner_id
           OR EXISTS(SELECT FROM pg_class c
                     CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
                     WHERE c.oid=object_id AND a.grantee<>owner_id)
           OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
                     WHERE c.attrelid=object_id AND a.grantee<>owner_id)
        THEN RAISE insufficient_privilege USING MESSAGE='versioned inbound ACL unavailable';
        END IF;
        FOR role_row IN SELECT oid,rolname FROM pg_roles WHERE oid<>owner_id AND NOT rolsuper
            AND rolname NOT IN('pg_read_all_data','pg_write_all_data') LOOP
            IF has_table_privilege(role_row.oid,object_id,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER,REFERENCES')
               OR has_any_column_privilege(role_row.oid,object_id,'SELECT,INSERT,UPDATE,REFERENCES')
               OR pg_has_role(role_row.oid,owner_id,'MEMBER')
               OR pg_has_role(role_row.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
               OR pg_has_role(role_row.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
            THEN RAISE insufficient_privilege USING MESSAGE='versioned inbound role access unavailable';
            END IF;
        END LOOP;
    END LOOP;
    FOREACH object_id IN ARRAY ARRAY[
        'hookstride_data.guard_versioned_inbound_witness()'::regprocedure::oid,
        'hookstride_data.require_consumed_versioned_inbound_witness()'::regprocedure::oid,
        'hookstride_data.event_plan_debit_inbound(uuid,uuid,bytea,integer)'::regprocedure::oid,
        'hookstride_data.event_plan_inbound_pin()'::regprocedure::oid,
        'hookstride_data.event_plan_inbound_scope(uuid,uuid,uuid,text)'::regprocedure::oid,
        'hookstride_data.event_plan_inbound_identity_scope(uuid,uuid,uuid,text)'::regprocedure::oid,
        'hookstride_data.event_plan_inbound_snapshot(uuid,uuid)'::regprocedure::oid,
        'hookstride_data.event_plan_accept_inbound(uuid,uuid,uuid,bytea,text,text,text,text[])'::regprocedure::oid
    ] LOOP
        IF (SELECT proowner FROM pg_proc WHERE oid=object_id)<>owner_id
           OR (SELECT prosecdef FROM pg_proc WHERE oid=object_id) IS DISTINCT FROM
              (object_id IN(
                'hookstride_data.event_plan_inbound_snapshot(uuid,uuid)'::regprocedure::oid,
                'hookstride_data.event_plan_accept_inbound(uuid,uuid,uuid,bytea,text,text,text,text[])'::regprocedure::oid
              ))
           OR EXISTS(SELECT FROM pg_proc p
                     CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
                     WHERE p.oid=object_id AND a.grantee<>owner_id)
        THEN RAISE insufficient_privilege USING MESSAGE='versioned inbound function access unavailable';
        END IF;
    END LOOP;
END;
$authority$;

