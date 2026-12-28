-- The original immutable activation roster remains unchanged. Separate
-- historical membership supports funding/settlement; only current active
-- scope admits new work. No per-workspace deployment flag or live grant.
DO $initial$
BEGIN
    IF EXISTS(SELECT FROM hookstride_data.custom_period_projects)
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom original roster history requires reviewed migration'; END IF;
END
$initial$;
CREATE TABLE hookstride_data.custom_period_project_history (
    period_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    PRIMARY KEY(period_id,project_id),
    UNIQUE(period_id,workspace_id,project_id),
    FOREIGN KEY(period_id,workspace_id) REFERENCES hookstride_data.custom_period_grants(period_id,workspace_id)
);
CREATE TABLE hookstride_data.custom_period_current_projects (
    period_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    PRIMARY KEY(period_id,project_id),
    FOREIGN KEY(period_id,workspace_id,project_id) REFERENCES
        hookstride_data.custom_period_project_history(period_id,workspace_id,project_id)
);
CREATE TABLE hookstride_data.custom_scope_refresh_witness (
    period_id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    target_id uuid NOT NULL,
    roster uuid[] NOT NULL,
    transaction_id xid8 NOT NULL DEFAULT pg_current_xact_id()
);
CREATE FUNCTION hookstride_data.custom_scope_paid_source(pid uuid,wid uuid,target uuid,manifest text)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $scope$
DECLARE g record;
BEGIN
    SELECT g0.* INTO g FROM hookstride_data.custom_period_grants g0
    JOIN public.billing_customworkspaceperiod p ON p.id=g0.period_id AND p.workspace_id=g0.workspace_id
    JOIN public.billing_customgoperiodallocation al ON al.period_id=p.id AND al.workspace_id=p.workspace_id
    JOIN public.billing_customcheckoutquote q ON q.id=p.quote_id AND q.workspace_id=p.workspace_id
    JOIN public.billing_customcheckoutpolicy policy ON policy.id=q.policy_id
    JOIN public.billing_workspaceenterprisecontract c ON c.id=p.contract_id
    JOIN public.controlplane_billingrecord r ON r.id=p.record_id
    JOIN public.controlplane_projectsubscription sub ON sub.id=r.subscription_id
    JOIN public.webhooks_project pay ON pay.id=sub.project_id AND pay.account_id=p.workspace_id
    JOIN public.webhooks_account a ON a.id=p.workspace_id
    WHERE g0.period_id=pid AND g0.workspace_id=wid AND g0.target_id=target
      AND g0.runtime_manifest_digest=manifest AND g0.published_at=g0.starts_at AND g0.sealed_at IS NULL
      AND g0.starts_at<=clock_timestamp() AND g0.ends_at>clock_timestamp()
      AND p.revoked_at IS NULL AND p.activation_review_at IS NULL AND a.is_active
      AND al.seal_requested_at IS NULL AND al.reconciled_at IS NULL
      AND al.activation_confirmed_at=p.starts_at AND al.activation_digest=p.activation_digest
      AND policy.revoked_at IS NULL AND policy.runtime_manifest_digest=manifest
      AND c.workspace_id=wid AND c.status='approved' AND c.valid_from=g0.starts_at AND c.valid_until=g0.ends_at
      AND c.retention_days=g0.retention_days
      AND c.reference='self-service-custom:'||q.id::text
      AND r.status='succeeded' AND r.provider_status='success' AND r.plan_code='custom' AND r.provider='direct'
      AND r.currency=q.currency AND r.amount_minor=q.amount_minor
      AND q.project_id=pay.id AND pay.environment='production'
    FOR SHARE OF g0,p,al,q,policy,c,r,sub,pay,a NOWAIT;
    IF NOT FOUND OR target IS DISTINCT FROM (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
      OR hookstride_data.custom_conflicting_event_plan_lot(wid)
      OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grants WHERE workspace_id=wid AND sealed_at IS NULL)
    THEN RETURN false; END IF;
    PERFORM public.hookstride_assert_custom_activation_witness(pid,true,false);
    RETURN true;
END
$scope$;

CREATE FUNCTION hookstride_data.custom_exact_active_roster(wid uuid,pid uuid)
RETURNS uuid[] LANGUAGE plpgsql SET search_path=pg_catalog AS $scope$
DECLARE roster uuid[]; cap integer; valid_count integer;
BEGIN
    SELECT project_limit INTO cap FROM hookstride_data.custom_period_grants
      WHERE period_id=pid AND workspace_id=wid;
    IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom grant missing'; END IF;
    SELECT coalesce(array_agg(id ORDER BY id),'{}'::uuid[]) INTO roster
    FROM (SELECT s.id FROM public.webhooks_project s
          WHERE s.account_id=wid AND s.environment='production' AND s.is_active
          ORDER BY s.id LIMIT 51 FOR SHARE NOWAIT) active_scope;
    IF cardinality(roster)>cap OR EXISTS(SELECT FROM public.webhooks_project
           WHERE id=ANY(roster) AND django_admission_epoch IS NULL)
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom active project capacity differs'; END IF;
    PERFORM 1 FROM hookstride_data.projects p
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=wid
    WHERE p.id=ANY(roster) AND p.active AND p.environment='production'
      AND p.config_expires_at>clock_timestamp() FOR SHARE OF p,b NOWAIT;
    GET DIAGNOSTICS valid_count=ROW_COUNT;
    IF valid_count<>cardinality(roster) THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom target roster incomplete'; END IF;
    RETURN roster;
END
$scope$;

CREATE FUNCTION hookstride_data.custom_scope_refresh_guard()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $scope$
DECLARE g record; current_ids uuid[];
BEGIN
    IF TG_OP='UPDATE' THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom scope witness immutable'; END IF;
    IF TG_OP='DELETE' THEN
        SELECT coalesce(array_agg(project_id ORDER BY project_id),'{}'::uuid[]) INTO current_ids
          FROM hookstride_data.custom_period_current_projects
          WHERE period_id=OLD.period_id AND workspace_id=OLD.workspace_id;
        IF OLD.transaction_id<>pg_current_xact_id() OR current_ids IS DISTINCT FROM OLD.roster
           OR current_ids IS DISTINCT FROM hookstride_data.custom_exact_active_roster(OLD.workspace_id,OLD.period_id)
        THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom current roster incomplete'; END IF;
        RETURN OLD;
    END IF;
    IF NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||NEW.workspace_id::text,0))
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom scope refresh busy'; END IF;
    SELECT * INTO g FROM hookstride_data.custom_period_grants
      WHERE period_id=NEW.period_id AND workspace_id=NEW.workspace_id AND target_id=NEW.target_id FOR UPDATE NOWAIT;
    IF NOT FOUND OR NEW.transaction_id<>pg_current_xact_id()
       OR NOT hookstride_data.custom_scope_paid_source(NEW.period_id,NEW.workspace_id,NEW.target_id,g.runtime_manifest_digest)
       OR NEW.roster IS DISTINCT FROM hookstride_data.custom_exact_active_roster(NEW.workspace_id,NEW.period_id)
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom refresh witness unavailable'; END IF;
    RETURN NEW;
END
$scope$;
CREATE TRIGGER custom_scope_refresh_guard BEFORE INSERT OR UPDATE OR DELETE ON hookstride_data.custom_scope_refresh_witness
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.custom_scope_refresh_guard();
CREATE FUNCTION hookstride_data.custom_scope_require_consumed()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $scope$
BEGIN
    IF EXISTS(SELECT FROM hookstride_data.custom_scope_refresh_witness WHERE period_id=NEW.period_id)
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom scope refresh not consumed'; END IF;
    RETURN NULL;
END
$scope$;
CREATE CONSTRAINT TRIGGER custom_scope_refresh_consumed AFTER INSERT ON hookstride_data.custom_scope_refresh_witness
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION hookstride_data.custom_scope_require_consumed();

CREATE FUNCTION hookstride_data.custom_scope_member_guard()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $scope$
DECLARE member record; g record;
BEGIN
    IF TG_OP='UPDATE' OR (TG_OP='DELETE' AND TG_TABLE_NAME='custom_period_project_history')
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom project history immutable'; END IF;
    IF TG_OP='DELETE' THEN member:=OLD; ELSE member:=NEW; END IF;
    SELECT * INTO g FROM hookstride_data.custom_period_grants
      WHERE period_id=member.period_id AND workspace_id=member.workspace_id;
    IF TG_OP='INSERT' AND g.published_at IS NULL AND EXISTS(
        SELECT FROM hookstride_data.custom_period_projects p WHERE p.period_id=member.period_id
          AND p.workspace_id=member.workspace_id AND p.project_id=member.project_id)
    THEN RETURN NEW; END IF;
    IF NOT EXISTS(SELECT FROM hookstride_data.custom_scope_refresh_witness w
        WHERE w.period_id=member.period_id AND w.workspace_id=member.workspace_id
          AND w.target_id=g.target_id AND w.transaction_id=pg_current_xact_id()
          AND ((TG_OP='INSERT' AND member.project_id=ANY(w.roster))
               OR (TG_OP='DELETE' AND NOT member.project_id=ANY(w.roster))))
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom current roster mutation not witnessed'; END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END
$scope$;
CREATE TRIGGER custom_history_guard BEFORE INSERT OR UPDATE OR DELETE ON hookstride_data.custom_period_project_history
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.custom_scope_member_guard();
CREATE TRIGGER custom_current_guard BEFORE INSERT OR UPDATE OR DELETE ON hookstride_data.custom_period_current_projects
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.custom_scope_member_guard();
CREATE FUNCTION hookstride_data.custom_seed_initial_scope()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $scope$
BEGIN
    INSERT INTO hookstride_data.custom_period_project_history VALUES(NEW.period_id,NEW.workspace_id,NEW.project_id);
    INSERT INTO hookstride_data.custom_period_current_projects VALUES(NEW.period_id,NEW.workspace_id,NEW.project_id);
    RETURN NULL;
END
$scope$;
CREATE TRIGGER custom_seed_initial_scope AFTER INSERT ON hookstride_data.custom_period_projects
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.custom_seed_initial_scope();

REVOKE ALL ON TABLE hookstride_data.custom_period_project_history,hookstride_data.custom_period_current_projects,
    hookstride_data.custom_scope_refresh_witness FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.custom_scope_paid_source(uuid,uuid,uuid,text),
    hookstride_data.custom_exact_active_roster(uuid,uuid),hookstride_data.custom_scope_refresh_guard(),
    hookstride_data.custom_scope_require_consumed(),hookstride_data.custom_scope_member_guard(),
    hookstride_data.custom_seed_initial_scope() FROM PUBLIC;
DO $acl$
DECLARE owner_id oid; object_id oid; candidate record;
BEGIN
    SELECT nspowner INTO owner_id FROM pg_namespace WHERE nspname='hookstride_data';
    IF current_user<>session_user OR owner_id<>current_user::regrole::oid
       OR EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
           WHERE d.defaclrole=owner_id AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
             AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_id)
    THEN RAISE insufficient_privilege USING MESSAGE='Custom scope owner unavailable'; END IF;
    FOREACH object_id IN ARRAY ARRAY[
        'hookstride_data.custom_period_project_history'::regclass::oid,
        'hookstride_data.custom_period_current_projects'::regclass::oid,
        'hookstride_data.custom_scope_refresh_witness'::regclass::oid
    ] LOOP
        IF (SELECT relowner FROM pg_class WHERE oid=object_id)<>owner_id
           OR EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
               WHERE c.oid=object_id AND a.grantee<>owner_id)
           OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
               WHERE c.attrelid=object_id AND a.grantee<>owner_id)
        THEN RAISE insufficient_privilege USING MESSAGE='Custom scope table ACL differs'; END IF;
        FOR candidate IN SELECT oid FROM pg_roles WHERE oid<>owner_id AND NOT rolsuper
            AND rolname NOT IN('pg_read_all_data','pg_write_all_data') LOOP
            IF pg_has_role(candidate.oid,owner_id,'MEMBER')
               OR pg_has_role(candidate.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
               OR pg_has_role(candidate.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
               OR has_table_privilege(candidate.oid,object_id,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
               OR has_any_column_privilege(candidate.oid,object_id,'SELECT,INSERT,UPDATE,REFERENCES')
            THEN RAISE insufficient_privilege USING MESSAGE='Custom scope non-owner authority'; END IF;
        END LOOP;
    END LOOP;
    FOR object_id IN SELECT oid FROM pg_proc WHERE pronamespace='hookstride_data'::regnamespace
       AND proname IN ('custom_scope_paid_source','custom_exact_active_roster','custom_scope_refresh_guard',
           'custom_scope_require_consumed','custom_scope_member_guard','custom_seed_initial_scope') LOOP
        IF (SELECT proowner FROM pg_proc WHERE oid=object_id)<>owner_id
           OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
               WHERE p.oid=object_id AND a.grantee<>owner_id)
        THEN RAISE insufficient_privilege USING MESSAGE='Custom scope function ACL differs'; END IF;
        FOR candidate IN SELECT oid FROM pg_roles WHERE oid<>owner_id AND NOT rolsuper LOOP
            IF has_function_privilege(candidate.oid,object_id,'EXECUTE')
            THEN RAISE insufficient_privilege USING MESSAGE='Custom scope function non-owner access'; END IF;
        END LOOP;
    END LOOP;
END
$acl$;
