-- Dormant Custom paid period: no normal initializer, role grants or routes.
-- Existing calendar grants and source terms remain unchanged.
CREATE TABLE IF NOT EXISTS hookstride_data.custom_period_preparations (
    period_id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    target_id uuid NOT NULL,
    billing_record_id uuid NOT NULL UNIQUE,
    project_ids uuid[] NOT NULL,
    allocated bigint NOT NULL CHECK(allocated BETWEEN 1000000 AND 10000000),
    project_limit smallint NOT NULL CHECK(project_limit BETWEEN 10 AND 50),
    retention_days smallint NOT NULL CHECK(retention_days BETWEEN 7 AND 360),
    delivery_capacity_per_second smallint NOT NULL CHECK(delivery_capacity_per_second IN (50,75,100,125,150,175,200)),
    payload_policy text NOT NULL CHECK(payload_policy='payload-64kib-v1'),
    terms_sha256 text NOT NULL CHECK(terms_sha256 ~ '^[a-f0-9]{64}$'),
    runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest ~ '^[a-f0-9]{64}$'),
    prepared_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    CHECK(cardinality(project_ids) BETWEEN 1 AND project_limit),
    CHECK(expires_at>prepared_at AND expires_at<=prepared_at+interval '15 minutes')
);
CREATE TABLE IF NOT EXISTS hookstride_data.custom_period_grants (
    period_id uuid PRIMARY KEY REFERENCES hookstride_data.custom_period_preparations(period_id),
    workspace_id uuid NOT NULL,
    target_id uuid NOT NULL,
    billing_record_id uuid NOT NULL UNIQUE,
    contract_id uuid NOT NULL UNIQUE,
    starts_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL,
    allocated bigint NOT NULL CHECK(allocated BETWEEN 1000000 AND 10000000),
    consumed bigint NOT NULL DEFAULT 0 CHECK(consumed BETWEEN 0 AND allocated),
    project_limit smallint NOT NULL CHECK(project_limit BETWEEN 10 AND 50),
    retention_days smallint NOT NULL CHECK(retention_days BETWEEN 7 AND 360),
    delivery_capacity_per_second smallint NOT NULL CHECK(delivery_capacity_per_second IN (50,75,100,125,150,175,200)),
    payload_policy text NOT NULL CHECK(payload_policy='payload-64kib-v1'),
    terms_sha256 text NOT NULL CHECK(terms_sha256 ~ '^[a-f0-9]{64}$'),
    runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest ~ '^[a-f0-9]{64}$'),
    activation_digest text NOT NULL CHECK(activation_digest ~ '^[a-f0-9]{64}$'),
    published_at timestamptz,
    authority_until timestamptz,
    sealed_at timestamptz,
    UNIQUE(period_id,workspace_id),
    CHECK(extract(epoch FROM ends_at-starts_at)=2592000),
    CHECK(published_at IS NULL OR published_at=starts_at),
    CHECK(authority_until IS NULL OR (published_at IS NOT NULL AND authority_until<=ends_at))
);
CREATE UNIQUE INDEX IF NOT EXISTS custom_one_unsealed_period_per_workspace
    ON hookstride_data.custom_period_grants(workspace_id) WHERE sealed_at IS NULL;
CREATE TABLE IF NOT EXISTS hookstride_data.custom_period_projects (
    period_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL REFERENCES hookstride_data.projects(id),
    PRIMARY KEY(period_id,project_id),
    FOREIGN KEY(period_id,workspace_id) REFERENCES hookstride_data.custom_period_grants(period_id,workspace_id)
);

-- Optional sibling schema is not required for this dormant install. If it
-- exists, any unsealed lot (even unpublished) excludes Custom authority.
CREATE OR REPLACE FUNCTION hookstride_data.custom_conflicting_event_plan_lot(owner_id uuid)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
DECLARE conflicts boolean;
BEGIN
    IF to_regclass('hookstride_data.event_plan_meter_lots') IS NULL THEN
        RETURN false;
    END IF;
    EXECUTE 'SELECT EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots WHERE workspace_id=$1 AND sealed_at IS NULL)'
        INTO conflicts USING owner_id;
    RETURN conflicts;
END;
$custom$;
REVOKE ALL ON FUNCTION hookstride_data.custom_conflicting_event_plan_lot(uuid) FROM PUBLIC;

-- Pending Custom preparation may coexist only with an exact current
-- versioned Free lot. Actual paid grant publication still refuses every
-- unsealed EventPlan lot until reciprocal Free-to-Custom transition commits.
CREATE FUNCTION hookstride_data.custom_preparation_conflicting_event_plan_lot(wid uuid,target uuid)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
DECLARE total integer; eligible integer;
BEGIN
    IF to_regclass('hookstride_data.event_plan_meter_lots') IS NULL THEN RETURN false; END IF;
    EXECUTE 'SELECT count(*) FROM hookstride_data.event_plan_meter_lots
        WHERE workspace_id=$1 AND sealed_at IS NULL' INTO total USING wid;
    IF total=0 THEN RETURN false; END IF;
    IF total<>1 OR to_regclass('public.billing_eventplanfreeperiod') IS NULL THEN RETURN true; END IF;
    EXECUTE 'SELECT count(*) FROM hookstride_data.event_plan_meter_lots l
       WHERE l.workspace_id=$1 AND l.target_id=$2 AND l.sealed_at IS NULL AND l.kind=''free''
         AND l.policy=''payload-64kib-v1'' AND l.published_at=l.activated_at
         AND l.period_ends_at>clock_timestamp() AND l.authority_until>clock_timestamp()
         AND hookstride_data.event_plan_meter_source_matches(l)
         AND hookstride_data.event_plan_meter_current_scope_matches(l.lot_id,l.workspace_id,l.target_id)'
       INTO eligible USING wid,target;
    RETURN eligible<>1;
EXCEPTION WHEN undefined_column OR undefined_function OR undefined_table THEN
    RETURN true;
END;
$custom$;
REVOKE ALL ON FUNCTION hookstride_data.custom_preparation_conflicting_event_plan_lot(uuid,uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.guard_custom_period_preparation()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
BEGIN
    IF TG_OP<>'INSERT' THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='custom preparation is immutable';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||NEW.workspace_id::text,0));
    IF NEW.target_id IS DISTINCT FROM (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
       OR NEW.prepared_at>clock_timestamp() OR NEW.expires_at<=clock_timestamp()
       OR EXISTS(SELECT FROM unnest(NEW.project_ids) AS item(id) WHERE item.id IS NULL)
       OR cardinality(NEW.project_ids)<>(SELECT count(DISTINCT item.id) FROM unnest(NEW.project_ids) AS item(id))
       OR EXISTS(SELECT FROM unnest(NEW.project_ids) AS item(id) WHERE NOT EXISTS(
          SELECT FROM hookstride_data.workspace_intake_projects b
          JOIN hookstride_data.projects p ON p.id=b.project_id
          WHERE b.project_id=item.id AND b.workspace_id=NEW.workspace_id AND p.environment='production' AND p.active))
       OR hookstride_data.custom_preparation_conflicting_event_plan_lot(NEW.workspace_id,NEW.target_id)
       OR EXISTS(SELECT FROM hookstride_data.custom_period_grants g WHERE g.workspace_id=NEW.workspace_id AND g.sealed_at IS NULL) THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='custom preparation scope unavailable';
    END IF;
    RETURN NEW;
END;
$custom$;
CREATE OR REPLACE TRIGGER custom_period_preparation_guard BEFORE INSERT OR UPDATE OR DELETE
    ON hookstride_data.custom_period_preparations FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_custom_period_preparation();

CREATE OR REPLACE FUNCTION hookstride_data.guard_custom_period_project()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
DECLARE parent hookstride_data.custom_period_grants%ROWTYPE;
BEGIN
    IF TG_OP<>'INSERT' THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='custom project scope is immutable';
    END IF;
    SELECT * INTO parent FROM hookstride_data.custom_period_grants
      WHERE period_id=NEW.period_id AND workspace_id=NEW.workspace_id FOR UPDATE;
    IF NOT FOUND OR parent.published_at IS NOT NULL OR parent.sealed_at IS NOT NULL
       OR NOT EXISTS(SELECT FROM hookstride_data.custom_period_preparations prep
          JOIN hookstride_data.workspace_intake_projects b ON b.project_id=NEW.project_id AND b.workspace_id=NEW.workspace_id
          JOIN hookstride_data.projects p ON p.id=b.project_id AND p.environment='production' AND p.active
          WHERE prep.period_id=NEW.period_id AND NEW.project_id=ANY(prep.project_ids)) THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='custom project scope unavailable';
    END IF;
    RETURN NEW;
END;
$custom$;
CREATE OR REPLACE TRIGGER custom_period_project_guard BEFORE INSERT OR UPDATE OR DELETE
    ON hookstride_data.custom_period_projects FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_custom_period_project();

CREATE OR REPLACE FUNCTION hookstride_data.guard_custom_period_grant()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
BEGIN
    IF TG_OP='DELETE' THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='custom grant identity is immutable';
    ELSIF TG_OP='INSERT' THEN
        PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||NEW.workspace_id::text,0));
        IF NEW.target_id IS DISTINCT FROM (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
           OR NEW.published_at IS NOT NULL OR NEW.authority_until IS NOT NULL OR NEW.consumed<>0
           OR NEW.sealed_at IS NOT NULL OR NEW.starts_at>clock_timestamp()
           OR NOT EXISTS(SELECT FROM hookstride_data.custom_period_preparations prep
              WHERE prep.period_id=NEW.period_id AND prep.workspace_id=NEW.workspace_id
                AND prep.target_id=NEW.target_id AND prep.billing_record_id=NEW.billing_record_id
                AND prep.allocated=NEW.allocated AND prep.project_limit=NEW.project_limit
                AND prep.retention_days=NEW.retention_days
                AND prep.delivery_capacity_per_second=NEW.delivery_capacity_per_second
                AND prep.payload_policy=NEW.payload_policy AND prep.terms_sha256=NEW.terms_sha256
                AND prep.runtime_manifest_digest=NEW.runtime_manifest_digest
                AND prep.expires_at>clock_timestamp())
           OR hookstride_data.custom_conflicting_event_plan_lot(NEW.workspace_id)
           OR EXISTS(SELECT FROM hookstride_data.credit_holds WHERE workspace_id=NEW.workspace_id AND state='held')
           OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grants WHERE workspace_id=NEW.workspace_id AND sealed_at IS NULL) THEN
            RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='custom grant authority unavailable';
        END IF;
    ELSE
        IF (NEW.period_id,NEW.workspace_id,NEW.target_id,NEW.billing_record_id,NEW.contract_id,
            NEW.starts_at,NEW.ends_at,NEW.allocated,NEW.project_limit,NEW.retention_days,
            NEW.delivery_capacity_per_second,NEW.payload_policy,NEW.terms_sha256,NEW.runtime_manifest_digest,NEW.activation_digest)
           IS DISTINCT FROM
           (OLD.period_id,OLD.workspace_id,OLD.target_id,OLD.billing_record_id,OLD.contract_id,
            OLD.starts_at,OLD.ends_at,OLD.allocated,OLD.project_limit,OLD.retention_days,
            OLD.delivery_capacity_per_second,OLD.payload_policy,OLD.terms_sha256,OLD.runtime_manifest_digest,OLD.activation_digest)
           OR NEW.consumed<OLD.consumed
           OR (OLD.sealed_at IS NOT NULL AND (NEW.sealed_at,NEW.consumed,NEW.authority_until) IS DISTINCT FROM (OLD.sealed_at,OLD.consumed,OLD.authority_until))
           OR (OLD.published_at IS NOT NULL AND NEW.published_at IS DISTINCT FROM OLD.published_at) THEN
            RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='custom grant terms are immutable';
        END IF;
        IF NEW.authority_until IS DISTINCT FROM OLD.authority_until AND NEW.authority_until IS NOT NULL
           AND (NEW.sealed_at IS NOT NULL OR NEW.published_at IS NULL OR NEW.starts_at>clock_timestamp()
                OR NEW.ends_at<=clock_timestamp() OR NEW.authority_until<=clock_timestamp()
                OR NEW.authority_until>clock_timestamp()+interval '120 seconds') THEN
            RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='custom authority freshness refused';
        END IF;
        IF OLD.published_at IS NULL AND NEW.published_at IS NOT NULL AND (
           NEW.sealed_at IS NOT NULL OR NEW.authority_until IS NULL OR NEW.published_at>clock_timestamp()
           OR NEW.ends_at<=clock_timestamp()
           OR (SELECT array_agg(gp.project_id ORDER BY gp.project_id) FROM hookstride_data.custom_period_projects gp WHERE gp.period_id=NEW.period_id)
              IS DISTINCT FROM (SELECT ARRAY(SELECT unnest(prep.project_ids) ORDER BY 1)
                FROM hookstride_data.custom_period_preparations prep WHERE prep.period_id=NEW.period_id AND prep.expires_at>clock_timestamp())
           OR EXISTS(SELECT FROM hookstride_data.custom_period_projects gp WHERE gp.period_id=NEW.period_id
              AND NOT EXISTS(SELECT FROM hookstride_data.workspace_intake_projects b
                JOIN hookstride_data.projects p ON p.id=b.project_id
                WHERE b.project_id=gp.project_id AND b.workspace_id=NEW.workspace_id AND p.environment='production' AND p.active))
        ) THEN
            RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='custom publication scope unavailable';
        END IF;
    END IF;
    RETURN NEW;
END;
$custom$;
CREATE OR REPLACE TRIGGER custom_period_grant_guard BEFORE INSERT OR UPDATE OR DELETE
    ON hookstride_data.custom_period_grants FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_custom_period_grant();

-- A target grant is only provisional inside the activation transaction.
-- At commit it must have the exact reciprocal same-database source clock.
-- Later historical target mutations do not rerun initial activation checks.
CREATE OR REPLACE FUNCTION hookstride_data.guard_custom_target_publication()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
BEGIN
    IF TG_OP='INSERT' OR OLD.published_at IS NULL THEN
        IF to_regprocedure('public.hookstride_assert_custom_activation_witness(uuid,boolean,boolean)') IS NULL THEN
            RAISE insufficient_privilege USING MESSAGE='Custom source witness function unavailable';
        END IF;
        PERFORM public.hookstride_assert_custom_activation_witness(NEW.period_id,true,true);
    END IF;
    RETURN NULL;
END;
$custom$;
REVOKE ALL ON FUNCTION hookstride_data.guard_custom_target_publication() FROM PUBLIC;
DROP TRIGGER IF EXISTS custom_target_publication_witness ON hookstride_data.custom_period_grants;
CREATE CONSTRAINT TRIGGER custom_target_publication_witness
    AFTER INSERT OR UPDATE ON hookstride_data.custom_period_grants
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_custom_target_publication();

-- Existing monthly authority cannot overlap a Custom grant. These guards
-- are installed only by the disposable rehearsal, not normal schema init.
CREATE OR REPLACE FUNCTION hookstride_data.guard_legacy_against_custom()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $custom$
BEGIN
    IF NEW.sealed_at IS NULL AND (TG_OP='INSERT' OR OLD.sealed_at IS NOT NULL) THEN
        PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||NEW.workspace_id::text,0));
        IF EXISTS(SELECT FROM hookstride_data.custom_period_grants
                  WHERE workspace_id=NEW.workspace_id AND sealed_at IS NULL) THEN
            RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='custom period owns workspace intake';
        END IF;
    END IF;
    RETURN NEW;
END;
$custom$;
CREATE OR REPLACE TRIGGER legacy_grant_custom_fence BEFORE INSERT OR UPDATE OF sealed_at
    ON hookstride_data.workspace_intake_grants FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_legacy_against_custom();
CREATE OR REPLACE FUNCTION hookstride_data.guard_legacy_usage_against_custom()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $custom$
BEGIN
    IF EXISTS(SELECT FROM hookstride_data.workspace_intake_projects b
             JOIN hookstride_data.custom_period_grants g USING(workspace_id)
             WHERE b.project_id=NEW.project_id AND g.sealed_at IS NULL) THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='custom period requires its scoped meter';
    END IF;
    RETURN NEW;
END;
$custom$;
CREATE OR REPLACE TRIGGER custom_period_legacy_usage_fence BEFORE INSERT OR UPDATE
    ON hookstride_data.monthly_usage FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_legacy_usage_against_custom();
REVOKE ALL ON TABLE hookstride_data.custom_period_preparations,hookstride_data.custom_period_grants,hookstride_data.custom_period_projects FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.guard_custom_period_preparation(),hookstride_data.guard_custom_period_project(),hookstride_data.guard_custom_period_grant(),hookstride_data.guard_legacy_against_custom(),hookstride_data.guard_legacy_usage_against_custom() FROM PUBLIC;

-- The owner-only rehearsal must not silently inherit a runtime grant from
-- deployment default ACLs or owner membership. This is a fail-closed
-- installation check, not a privilege grant or a production migration.
DO $custom_acl$
DECLARE
    schema_owner oid;
    operator_oid oid;
    object_oid oid;
    candidate record;
BEGIN
    SELECT nspowner INTO schema_owner FROM pg_namespace WHERE nspname='hookstride_data';
    SELECT oid INTO operator_oid FROM pg_roles WHERE rolname=current_user;
    IF current_user<>session_user OR operator_oid IS DISTINCT FROM schema_owner THEN
        RAISE insufficient_privilege USING MESSAGE='Custom foundation requires exact schema owner';
    END IF;
    IF EXISTS(
        SELECT FROM pg_default_acl a
        CROSS JOIN LATERAL aclexplode(a.defaclacl) grant_row
        WHERE a.defaclrole=operator_oid
          AND a.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
          AND a.defaclobjtype IN('r','f') AND grant_row.grantee<>operator_oid
    ) THEN
        RAISE insufficient_privilege USING MESSAGE='Custom foundation default ACL is not owner-only';
    END IF;
    -- PostgreSQL predefined all-data roles inherently have broad effective
    -- rights; they are NOLOGIN. No other role may inherit or SET ROLE into
    -- either role or the actual owner. Explicit ACLs are still inspected for
    -- every grantee, including predefined roles.
    IF EXISTS(
        SELECT FROM pg_roles r WHERE r.oid<>operator_oid AND NOT r.rolsuper
          AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
          AND (pg_has_role(r.oid,operator_oid,'MEMBER')
            OR pg_has_role(r.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
            OR pg_has_role(r.oid,'pg_write_all_data'::regrole::oid,'MEMBER'))
    ) THEN
        RAISE insufficient_privilege USING MESSAGE='Custom foundation broad role membership';
    END IF;
    FOREACH object_oid IN ARRAY ARRAY[
        'hookstride_data.custom_period_preparations'::regclass::oid,
        'hookstride_data.custom_period_grants'::regclass::oid,
        'hookstride_data.custom_period_projects'::regclass::oid
    ] LOOP
        IF (SELECT relowner FROM pg_class WHERE oid=object_oid) IS DISTINCT FROM operator_oid THEN
            RAISE insufficient_privilege USING MESSAGE='Custom foundation table owner differs';
        END IF;
        IF EXISTS(SELECT FROM pg_class c
            CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
            WHERE c.oid=object_oid AND a.grantee<>operator_oid)
            OR EXISTS(SELECT FROM pg_attribute c
                CROSS JOIN LATERAL aclexplode(c.attacl) a
                WHERE c.attrelid=object_oid AND a.grantee<>operator_oid) THEN
            RAISE insufficient_privilege USING MESSAGE='Custom foundation explicit table ACL';
        END IF;
        FOR candidate IN SELECT oid FROM pg_roles WHERE oid<>operator_oid AND NOT rolsuper
            AND rolname NOT IN('pg_read_all_data','pg_write_all_data') LOOP
            IF has_table_privilege(candidate.oid,object_oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
               OR has_any_column_privilege(candidate.oid,object_oid,'SELECT,INSERT,UPDATE,REFERENCES') THEN
                RAISE insufficient_privilege USING MESSAGE='Custom foundation has non-owner table access';
            END IF;
        END LOOP;
    END LOOP;
    FOREACH object_oid IN ARRAY ARRAY[
        'hookstride_data.guard_custom_target_publication()'::regprocedure::oid,
        'hookstride_data.custom_conflicting_event_plan_lot(uuid)'::regprocedure::oid,
        'hookstride_data.custom_preparation_conflicting_event_plan_lot(uuid,uuid)'::regprocedure::oid,
        'hookstride_data.guard_custom_period_preparation()'::regprocedure::oid,
        'hookstride_data.guard_custom_period_project()'::regprocedure::oid,
        'hookstride_data.guard_custom_period_grant()'::regprocedure::oid,
        'hookstride_data.guard_legacy_against_custom()'::regprocedure::oid,
        'hookstride_data.guard_legacy_usage_against_custom()'::regprocedure::oid
    ] LOOP
        IF (SELECT proowner FROM pg_proc WHERE oid=object_oid) IS DISTINCT FROM operator_oid THEN
            RAISE insufficient_privilege USING MESSAGE='Custom foundation function owner differs';
        END IF;
        IF EXISTS(SELECT FROM pg_proc p
            CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
            WHERE p.oid=object_oid AND a.grantee<>operator_oid) THEN
            RAISE insufficient_privilege USING MESSAGE='Custom foundation explicit function ACL';
        END IF;
        FOR candidate IN SELECT oid FROM pg_roles WHERE oid<>operator_oid AND NOT rolsuper LOOP
            IF has_function_privilege(candidate.oid,object_oid,'EXECUTE') THEN
                RAISE insufficient_privilege USING MESSAGE='Custom foundation has non-owner function access';
            END IF;
        END LOOP;
    END LOOP;
END;
$custom_acl$;
