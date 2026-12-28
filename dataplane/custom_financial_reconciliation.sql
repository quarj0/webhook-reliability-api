-- Dormant owner-only exact financial settlement; no payment, role grants,
-- normal installer, provider operations, or source/target split-DB shortcut.
DO $guard$
BEGIN
    IF EXISTS(SELECT FROM hookstride_data.custom_funded_events)
       OR EXISTS(SELECT FROM hookstride_data.custom_funded_inbound_receipts)
       OR EXISTS(SELECT FROM hookstride_data.custom_period_grants WHERE consumed<>0 OR sealed_at IS NOT NULL)
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom financial history requires reviewed migration'; END IF;
END
$guard$;
CREATE TABLE hookstride_data.custom_period_project_usage (
    period_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    consumed bigint NOT NULL CHECK(consumed>0),
    PRIMARY KEY(period_id,project_id),
    FOREIGN KEY(period_id,workspace_id) REFERENCES hookstride_data.custom_period_grants(period_id,workspace_id)
);
ALTER TABLE hookstride_data.custom_funded_events
    ADD COLUMN project_consumed_before bigint NOT NULL CHECK(project_consumed_before>=0),
    ADD COLUMN project_consumed_after bigint NOT NULL
        CHECK(project_consumed_after=project_consumed_before+charged_units);
ALTER TABLE hookstride_data.custom_funded_inbound_receipts
    ADD COLUMN project_consumed_before bigint NOT NULL CHECK(project_consumed_before>=0),
    ADD COLUMN project_consumed_after bigint NOT NULL
        CHECK(project_consumed_after=project_consumed_before+charged_units);
CREATE UNIQUE INDEX custom_event_project_adjacent ON hookstride_data.custom_funded_events
    (period_id,project_id,project_consumed_before);
CREATE UNIQUE INDEX custom_inbound_project_adjacent ON hookstride_data.custom_funded_inbound_receipts
    (period_id,project_id,project_consumed_before);

CREATE FUNCTION hookstride_data.custom_prepare_project_debit()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
DECLARE prior bigint;
BEGIN
    -- The preceding funding guard acquires the exact workspace and grant
    -- locks before this alphabetically later trigger runs.
    SELECT consumed INTO prior FROM hookstride_data.custom_period_project_usage
      WHERE period_id=NEW.period_id AND workspace_id=NEW.workspace_id AND project_id=NEW.project_id
      FOR UPDATE NOWAIT;
    NEW.project_consumed_before:=coalesce(prior,0);
    NEW.project_consumed_after:=NEW.project_consumed_before+NEW.charged_units;
    RETURN NEW;
END
$fn$;
CREATE TRIGGER zz_custom_event_project_prepare BEFORE INSERT ON hookstride_data.custom_funded_events
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.custom_prepare_project_debit();
CREATE TRIGGER zz_custom_inbound_project_prepare BEFORE INSERT ON hookstride_data.custom_funded_inbound_receipts
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.custom_prepare_project_debit();

CREATE FUNCTION hookstride_data.custom_guard_project_usage()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
DECLARE prior bigint; outbound boolean; inbound boolean;
BEGIN
    IF TG_OP='DELETE' THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom project accounting immutable'; END IF;
    IF TG_OP='UPDATE' AND (NEW.period_id,NEW.workspace_id,NEW.project_id)
       IS DISTINCT FROM (OLD.period_id,OLD.workspace_id,OLD.project_id)
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom project accounting scope differs'; END IF;
    prior:=CASE WHEN TG_OP='INSERT' THEN 0 ELSE OLD.consumed END;
    IF NEW.consumed<=prior OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||NEW.workspace_id::text,0))
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom project adjacent usage unavailable'; END IF;
    SELECT EXISTS(SELECT FROM hookstride_data.custom_funded_events r
      WHERE r.period_id=NEW.period_id AND r.workspace_id=NEW.workspace_id AND r.project_id=NEW.project_id
        AND r.project_consumed_before=prior AND r.project_consumed_after=NEW.consumed
        AND r.versioned_acceptance_xid=pg_current_xact_id()) INTO outbound;
    SELECT EXISTS(SELECT FROM hookstride_data.custom_funded_inbound_receipts r
      WHERE r.period_id=NEW.period_id AND r.workspace_id=NEW.workspace_id AND r.project_id=NEW.project_id
        AND r.project_consumed_before=prior AND r.project_consumed_after=NEW.consumed
        AND r.versioned_acceptance_xid=pg_current_xact_id()) INTO inbound;
    IF outbound=inbound THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom project usage lacks exclusive adjacent debit'; END IF;
    RETURN NEW;
END
$fn$;
CREATE TRIGGER custom_project_usage_guard BEFORE INSERT OR UPDATE OR DELETE ON hookstride_data.custom_period_project_usage
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.custom_guard_project_usage();
CREATE FUNCTION hookstride_data.custom_apply_project_usage()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
BEGIN
    IF NEW.project_consumed_before=0 THEN
        INSERT INTO hookstride_data.custom_period_project_usage(period_id,workspace_id,project_id,consumed)
        VALUES(NEW.period_id,NEW.workspace_id,NEW.project_id,NEW.project_consumed_after);
    ELSE
        UPDATE hookstride_data.custom_period_project_usage u SET consumed=NEW.project_consumed_after
        WHERE u.period_id=NEW.period_id AND u.workspace_id=NEW.workspace_id AND u.project_id=NEW.project_id
          AND u.consumed=NEW.project_consumed_before;
        IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom project adjacent usage changed'; END IF;
    END IF;
    RETURN NULL;
END
$fn$;
CREATE TRIGGER zz_custom_event_project_apply AFTER INSERT ON hookstride_data.custom_funded_events
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.custom_apply_project_usage();
CREATE TRIGGER zz_custom_inbound_project_apply AFTER INSERT ON hookstride_data.custom_funded_inbound_receipts
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.custom_apply_project_usage();

-- Bounded actual project totals (at most 50 purchased project identities),
-- never scanning historical funded receipts on the debit or seal path.
CREATE FUNCTION hookstride_data.custom_financial_usage(pid uuid, wid uuid)
RETURNS jsonb LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
DECLARE total bigint; rows_count bigint; usage jsonb; g hookstride_data.custom_period_grants%ROWTYPE;
BEGIN
    SELECT * INTO g FROM hookstride_data.custom_period_grants WHERE period_id=pid AND workspace_id=wid;
    IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom financial grant missing'; END IF;
    SELECT count(*),coalesce(sum(consumed),0)
      INTO rows_count,total FROM hookstride_data.custom_period_project_usage WHERE period_id=pid AND workspace_id=wid;
    IF total<>g.consumed
       OR EXISTS(SELECT FROM hookstride_data.custom_period_project_usage u
          WHERE u.period_id=pid AND NOT EXISTS(SELECT FROM hookstride_data.custom_period_project_history r
             WHERE r.period_id=pid AND r.workspace_id=wid AND r.project_id=u.project_id))
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom financial usage differs from purchased scope'; END IF;
    IF rows_count<=50 THEN
        SELECT coalesce(jsonb_object_agg(project_id::text,consumed),'{}'::jsonb) INTO usage
        FROM hookstride_data.custom_period_project_usage WHERE period_id=pid AND workspace_id=wid;
    ELSE
        usage:=jsonb_build_object('kind','target-project-usage-v1','project_count',rows_count,
                                  'consumed',total,'period_id',pid,'target_id',g.target_id);
    END IF;
    RETURN usage;
END
$fn$;

CREATE FUNCTION hookstride_data.custom_assert_financial_reconciliation(
    pid uuid,wid uuid,target uuid,terms text,manifest text,activation text,
    stopped timestamptz,sealed timestamptz,used bigint,usage jsonb,reconciled timestamptz
) RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
BEGIN
    IF stopped IS NULL OR sealed IS NULL OR reconciled IS NULL OR used IS NULL OR usage IS NULL
       OR stopped>sealed OR sealed>reconciled OR reconciled>clock_timestamp()
       OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||wid::text,0))
       OR NOT EXISTS(SELECT FROM hookstride_data.custom_period_grants g
          JOIN hookstride_data.workspace_escrow_authority a ON a.singleton AND a.id=g.target_id
          WHERE g.period_id=pid AND g.workspace_id=wid AND g.target_id=target
            AND g.terms_sha256=terms AND g.runtime_manifest_digest=manifest AND g.activation_digest=activation
            AND g.sealed_at=sealed AND g.authority_until IS NULL AND g.consumed=used
            AND g.published_at=g.starts_at FOR SHARE OF g,a NOWAIT)
       OR hookstride_data.custom_financial_usage(pid,wid) IS DISTINCT FROM usage
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Exact Custom target seal and financial usage required'; END IF;
    PERFORM public.hookstride_assert_custom_activation_witness(pid,true,false);
END
$fn$;

CREATE FUNCTION hookstride_data.custom_guard_financial_target_seal()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
DECLARE src record;
BEGIN
    IF OLD.sealed_at IS NULL AND NEW.sealed_at IS NOT NULL THEN
        SELECT * INTO src FROM public.billing_customgoperiodallocation
          WHERE period_id=NEW.period_id AND workspace_id=NEW.workspace_id;
        IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom source settlement missing'; END IF;
        PERFORM hookstride_data.custom_assert_financial_reconciliation(
            src.period_id,src.workspace_id,src.target_id,src.terms_digest,src.runtime_manifest_digest,
            src.activation_digest,src.seal_requested_at,src.sealed_at,src.consumed,src.project_usage,src.reconciled_at);
    END IF;
    RETURN NULL;
END
$fn$;
CREATE CONSTRAINT TRIGGER custom_financial_target_seal_witness AFTER UPDATE
    ON hookstride_data.custom_period_grants DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.custom_guard_financial_target_seal();

CREATE FUNCTION hookstride_data.custom_reconcile_stopped_period(pid uuid,wid uuid)
RETURNS bigint LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
DECLARE src record; g hookstride_data.custom_period_grants%ROWTYPE; observed timestamptz; usage jsonb;
BEGIN
    IF NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||wid::text,0))
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom financial reconciliation busy'; END IF;
    SELECT * INTO src FROM public.billing_customgoperiodallocation
      WHERE period_id=pid AND workspace_id=wid FOR UPDATE NOWAIT;
    IF NOT FOUND OR src.activation_confirmed_at IS NULL
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Exact activated Custom source missing'; END IF;
    IF src.reconciled_at IS NOT NULL THEN
        PERFORM hookstride_data.custom_assert_financial_reconciliation(
            pid,wid,src.target_id,src.terms_digest,src.runtime_manifest_digest,src.activation_digest,
            src.seal_requested_at,src.sealed_at,src.consumed,src.project_usage,src.reconciled_at);
        RETURN src.consumed;
    END IF;
    IF src.seal_requested_at IS NULL THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom source stop not requested'; END IF;
    SELECT * INTO g FROM hookstride_data.custom_period_grants WHERE period_id=pid AND workspace_id=wid
      AND target_id=src.target_id AND sealed_at IS NULL FOR UPDATE NOWAIT;
    IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Exact Custom target grant unavailable'; END IF;
    PERFORM public.hookstride_assert_custom_activation_witness(pid,true,false);
    usage:=hookstride_data.custom_financial_usage(pid,wid);
    observed:=clock_timestamp();
    UPDATE hookstride_data.custom_period_grants SET sealed_at=observed,authority_until=NULL WHERE period_id=pid;
    UPDATE public.billing_customgoperiodallocation SET sealed_at=observed,consumed=g.consumed,
        project_usage=usage,reconciled_at=observed WHERE period_id=pid AND workspace_id=wid;
    RETURN g.consumed;
END
$fn$;

REVOKE ALL ON TABLE hookstride_data.custom_period_project_usage FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.custom_prepare_project_debit(),hookstride_data.custom_guard_project_usage(),
    hookstride_data.custom_apply_project_usage(),hookstride_data.custom_financial_usage(uuid,uuid),
    hookstride_data.custom_assert_financial_reconciliation(uuid,uuid,uuid,text,text,text,timestamptz,timestamptz,bigint,jsonb,timestamptz),
    hookstride_data.custom_guard_financial_target_seal(),hookstride_data.custom_reconcile_stopped_period(uuid,uuid) FROM PUBLIC;
DO $acl$
DECLARE owner_id oid; r record; object_id oid;
BEGIN
    SELECT nspowner INTO owner_id FROM pg_namespace WHERE nspname='hookstride_data';
    IF current_user<>session_user OR owner_id<>current_user::regrole::oid
       OR owner_id<>(SELECT relowner FROM pg_class WHERE oid='public.billing_customgoperiodallocation'::regclass)
       OR EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
          WHERE d.defaclrole=owner_id AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
            AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_id)
    THEN RAISE insufficient_privilege USING MESSAGE='Custom financial owner scope unavailable'; END IF;
    object_id:='hookstride_data.custom_period_project_usage'::regclass::oid;
    IF EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
          WHERE c.oid=object_id AND a.grantee<>owner_id)
       OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
          WHERE c.attrelid=object_id AND a.grantee<>owner_id)
    THEN RAISE insufficient_privilege USING MESSAGE='Custom financial table ACL differs'; END IF;
    FOR r IN SELECT oid FROM pg_roles WHERE oid<>owner_id AND NOT rolsuper
      AND rolname NOT IN('pg_read_all_data','pg_write_all_data') LOOP
        IF pg_has_role(r.oid,owner_id,'MEMBER') OR pg_has_role(r.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
           OR pg_has_role(r.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
           OR has_table_privilege(r.oid,object_id,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
           OR has_any_column_privilege(r.oid,object_id,'SELECT,INSERT,UPDATE,REFERENCES')
        THEN RAISE insufficient_privilege USING MESSAGE='Custom financial non-owner access'; END IF;
    END LOOP;
    FOR object_id IN SELECT p.oid FROM pg_proc p WHERE p.pronamespace='hookstride_data'::regnamespace
      AND p.proname IN('custom_prepare_project_debit','custom_guard_project_usage','custom_apply_project_usage',
        'custom_financial_usage','custom_assert_financial_reconciliation','custom_guard_financial_target_seal',
        'custom_reconcile_stopped_period') LOOP
        IF (SELECT proowner FROM pg_proc WHERE oid=object_id)<>owner_id
          OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
             WHERE p.oid=object_id AND a.grantee<>owner_id)
        THEN RAISE insufficient_privilege USING MESSAGE='Custom financial function ACL differs'; END IF;
        FOR r IN SELECT oid FROM pg_roles WHERE oid<>owner_id AND NOT rolsuper LOOP
            IF has_function_privilege(r.oid,object_id,'EXECUTE')
            THEN RAISE insufficient_privilege USING MESSAGE='Custom financial function non-owner access'; END IF;
        END LOOP;
    END LOOP;
END
$acl$;
