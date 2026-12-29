-- Owner-only, same-database project/delivery handoff. The existing source
-- roster publisher, not this function, stamps permanent billing lineage.
-- Never install a role or synthesize a legacy monthly allocation.
ALTER TABLE hookstride_data.projects ADD COLUMN versioned_delivery_target_id uuid;
ALTER TABLE hookstride_data.projects DROP CONSTRAINT projects_delivery_authority_scope;
ALTER TABLE hookstride_data.projects ADD CONSTRAINT projects_delivery_authority_scope CHECK (
    (delivery_authority_allocation_id IS NULL AND delivery_authority_grant_epoch IS NULL
        AND delivery_authority_handoff_epoch IS NULL)
    OR (delivery_authority_login IS NOT NULL AND delivery_authority_handoff_epoch IS NOT NULL
        AND ((delivery_authority_allocation_id IS NOT NULL AND delivery_authority_grant_epoch > 0
              AND delivery_authority_grant_epoch IS NOT NULL)
             OR (versioned_delivery_target_id IS NOT NULL AND delivery_authority_allocation_id IS NULL
                 AND delivery_authority_grant_epoch IS NULL)))
);
CREATE FUNCTION hookstride_data.guard_versioned_delivery_target()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
BEGIN
 IF TG_OP='INSERT' THEN
   IF NEW.versioned_delivery_target_id IS NOT NULL THEN
     RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned delivery needs exact existing shell';
   END IF;
   RETURN NEW;
 END IF;
 IF OLD.versioned_delivery_target_id IS NOT NULL AND
    (NEW.versioned_delivery_target_id,NEW.delivery_authority_allocation_id,
     NEW.delivery_authority_grant_epoch,NEW.delivery_authority_handoff_epoch)
    IS DISTINCT FROM
    (OLD.versioned_delivery_target_id,OLD.delivery_authority_allocation_id,
     OLD.delivery_authority_grant_epoch,OLD.delivery_authority_handoff_epoch)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned delivery handoff immutable'; END IF;
 IF NEW.versioned_delivery_target_id IS DISTINCT FROM OLD.versioned_delivery_target_id THEN
   IF current_user<>session_user OR session_user::regrole::oid<>
      (SELECT relowner FROM pg_class WHERE oid='hookstride_data.projects'::regclass)
   THEN RAISE insufficient_privilege USING MESSAGE='versioned delivery owner required'; END IF;
   IF NEW.versioned_delivery_target_id IS DISTINCT FROM
      (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
      OR NEW.delivery_authority_epoch<>1 OR NEW.delivery_authority_login IS NULL
      OR NEW.delivery_publisher_login IS NULL
      OR NEW.delivery_authority_login=NEW.delivery_publisher_login OR NOT NEW.active
      OR NOT EXISTS(SELECT FROM public.webhooks_project source
          JOIN hookstride_data.workspace_intake_projects b ON b.project_id=source.id
             AND b.workspace_id=source.account_id
          WHERE source.id=NEW.id AND source.is_active AND source.environment='production'
            AND source.django_admission_epoch=NEW.delivery_authority_handoff_epoch)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned delivery handoff unavailable'; END IF;
 END IF;
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_delivery_target() FROM PUBLIC;
CREATE TRIGGER guard_versioned_delivery_target BEFORE INSERT OR UPDATE ON hookstride_data.projects
 FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_versioned_delivery_target();

-- The new source handoff cannot commit an empty or stale target shell.
CREATE FUNCTION hookstride_data.assert_versioned_delivery_prepared()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $guard$
BEGIN
 IF OLD.versioned_delivery_target_id IS NULL AND NEW.versioned_delivery_target_id IS NOT NULL
    AND NOT EXISTS(SELECT FROM hookstride_data.projects p
        JOIN public.webhooks_project source ON source.id=p.id
        JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
             AND b.workspace_id=source.account_id
        JOIN hookstride_data.workspace_escrow_authority target
             ON target.singleton AND target.id=p.versioned_delivery_target_id
        JOIN hookstride_data.compatible_delivery_logins role ON role.login_oid=p.delivery_authority_login
        JOIN hookstride_data.managed_inbound_authority a ON a.project_id=p.id
             AND a.prepared_allocation_id IS NULL
        WHERE p.id=NEW.id AND p.active AND p.environment='production'
          AND source.environment='production' AND source.is_active
          AND source.django_admission_epoch=p.delivery_authority_handoff_epoch
          AND p.config_generation>0 AND p.config_expires_at>clock_timestamp())
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned delivery configuration not committed'; END IF;
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.assert_versioned_delivery_prepared() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER assert_versioned_delivery_prepared AFTER UPDATE
 ON hookstride_data.projects DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.assert_versioned_delivery_prepared();

-- A current payable plan and its source witness, not a stale target grant
-- or a pending payment, authorizes a pristine new project's scope.
CREATE FUNCTION hookstride_data.versioned_delivery_project_capacity(workspace uuid,target uuid)
RETURNS integer LANGUAGE plpgsql SET search_path=pg_catalog AS $capacity$
DECLARE capacity integer; custom_capacity integer; current_custom boolean:=false;
BEGIN
 IF target IS DISTINCT FROM (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
 OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grants
   WHERE workspace_id=workspace AND sealed_at IS NULL)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned delivery target unavailable'; END IF;
 -- source_matches locks the source payment, record, policy and account.
 SELECT max(CASE l.kind WHEN 'team' THEN 10 WHEN 'flex' THEN 3 ELSE 1 END) INTO capacity
 FROM hookstride_data.event_plan_meter_lots l
 WHERE l.workspace_id=workspace AND l.target_id=target AND l.sealed_at IS NULL
   AND l.published_at=l.activated_at AND l.activated_at<=clock_timestamp()
   AND (l.period_ends_at IS NULL OR l.period_ends_at>clock_timestamp())
   AND (l.kind IN('free','team') OR l.consumed<l.allocated)
   AND hookstride_data.event_plan_meter_source_matches(l);
 IF to_regclass('hookstride_data.custom_period_grants') IS NOT NULL THEN
   EXECUTE $query$SELECT EXISTS(SELECT FROM hookstride_data.custom_period_grants
      WHERE workspace_id=$1 AND sealed_at IS NULL)$query$ INTO current_custom USING workspace;
   IF current_custom THEN
     -- Use the same independently reciprocal activation proof as Custom debit.
     EXECUTE $query$SELECT g.project_limit FROM hookstride_data.custom_period_grants g
       JOIN public.billing_customworkspaceperiod p ON p.id=g.period_id AND p.workspace_id=g.workspace_id
       JOIN public.billing_customgoperiodallocation a ON a.period_id=p.id
       JOIN public.billing_customcheckoutquote q ON q.id=p.quote_id AND q.workspace_id=p.workspace_id
       JOIN public.billing_customcheckoutpolicy policy ON policy.id=q.policy_id
       JOIN public.billing_workspaceenterprisecontract c ON c.id=p.contract_id
       JOIN public.controlplane_billingrecord r ON r.id=p.record_id
       WHERE g.workspace_id=$1 AND g.target_id=$2 AND g.sealed_at IS NULL
         AND g.published_at=g.starts_at AND g.starts_at<=clock_timestamp()
         AND g.ends_at>clock_timestamp() AND p.revoked_at IS NULL AND p.activation_review_at IS NULL
         AND a.workspace_id=p.workspace_id AND a.target_id=g.target_id
         AND a.seal_requested_at IS NULL AND a.reconciled_at IS NULL AND policy.revoked_at IS NULL
         AND q.terms_digest=g.terms_sha256 AND policy.runtime_manifest_digest=g.runtime_manifest_digest
         AND r.status='succeeded' AND r.provider_status='success' AND c.status='approved'
         AND NOT EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots l
                         WHERE l.workspace_id=$1 AND l.sealed_at IS NULL)
       FOR SHARE OF g,p,a,q,policy,c,r NOWAIT$query$ INTO custom_capacity USING workspace,target;
     IF custom_capacity IS NULL OR capacity IS NOT NULL THEN
       RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom scope unavailable';
     END IF;
     EXECUTE $query$SELECT public.hookstride_assert_custom_activation_witness(period_id,true,false)
       FROM hookstride_data.custom_period_grants WHERE workspace_id=$1 AND sealed_at IS NULL$query$
       USING workspace;
     capacity:=custom_capacity;
   END IF;
 END IF;
 RETURN capacity;
END;
$capacity$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_delivery_project_capacity(uuid,uuid) FROM PUBLIC;

-- Pristine first-workspace selection, before any legacy or paid reservation.
CREATE FUNCTION hookstride_data.versioned_pristine_free_workspace(workspace uuid,target uuid)
RETURNS boolean LANGUAGE sql SET search_path=pg_catalog AS $pristine$
 SELECT target=(SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
 AND EXISTS(SELECT FROM public.webhooks_account a WHERE a.id=workspace AND a.is_active)
 AND (SELECT count(*) FROM public.webhooks_project s WHERE s.account_id=workspace
      AND s.is_active AND s.environment='production')=1
 AND NOT hookstride_data.versioned_billing_history(workspace)
 AND NOT EXISTS(SELECT FROM public.billing_workspacegoallocation a WHERE a.workspace_id=workspace)
 AND NOT EXISTS(SELECT FROM hookstride_data.workspace_intake_grants g WHERE g.workspace_id=workspace)
 AND NOT EXISTS(SELECT FROM hookstride_data.workspace_intake_projects p WHERE p.workspace_id=workspace)
 AND NOT EXISTS(SELECT FROM public.controlplane_billingrecord r
      JOIN public.controlplane_projectsubscription sub ON sub.id=r.subscription_id
      JOIN public.webhooks_project p ON p.id=sub.project_id WHERE p.account_id=workspace)
 AND NOT EXISTS(SELECT FROM public.controlplane_projectsubscription sub
      JOIN public.webhooks_project p ON p.id=sub.project_id WHERE p.account_id=workspace
      AND (sub.plan_code<>'free' OR sub.current_period_end IS NOT NULL
           OR sub.metadata IS DISTINCT FROM '{}'::jsonb))
 AND NOT EXISTS(SELECT FROM public.webhooks_usagemonthly u
      JOIN public.webhooks_project p ON p.id=u.project_id WHERE p.account_id=workspace
      AND (u.events_ingested>0 OR u.go_events_ingested>0 OR u.monthly_plan_events>0))
 AND NOT EXISTS(SELECT FROM public.billing_eventplanpurchase p WHERE p.workspace_id=workspace)
 AND NOT EXISTS(SELECT FROM public.billing_customworkspaceperiod p WHERE p.workspace_id=workspace);
$pristine$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_pristine_free_workspace(uuid,uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_legacy_free_calendar_workspace(workspace uuid,target uuid)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $legacy$
DECLARE month_at date; observed timestamptz;
BEGIN
 observed:=clock_timestamp();
 month_at:=date_trunc('month',observed AT TIME ZONE 'UTC')::date;
 RETURN target IS NOT DISTINCT FROM (SELECT a.id FROM hookstride_data.workspace_escrow_authority a
                        WHERE a.singleton)
   AND NOT hookstride_data.versioned_billing_history(workspace)
   AND (SELECT count(*) FROM public.webhooks_project p WHERE p.account_id=workspace
           AND p.environment='production' AND p.is_active)=1
   AND EXISTS(SELECT FROM public.webhooks_account a WHERE a.id=workspace AND a.is_active)
   AND EXISTS(SELECT FROM public.webhooks_project s
        JOIN hookstride_data.projects p ON p.id=s.id
        JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
          AND b.workspace_id=s.account_id
        WHERE s.account_id=workspace AND s.environment='production' AND s.is_active
          AND p.environment='production' AND p.active AND s.django_admission_epoch IS NOT NULL
          AND p.delivery_authority_handoff_epoch=s.django_admission_epoch
          AND p.versioned_billing_target_id IS NULL AND p.versioned_delivery_target_id IS NULL)
   AND EXISTS(SELECT FROM (
        SELECT a.* FROM public.billing_workspacegoallocation a
        WHERE a.workspace_id=workspace ORDER BY a.month DESC,a.epoch DESC LIMIT 1
       ) old
       JOIN hookstride_data.workspace_intake_grants g ON g.allocation_id=old.id
        AND g.workspace_id=old.workspace_id AND g.month=old.month
        AND g.allocation_epoch=old.epoch AND g.allocated=old.units AND g.expires_at=old.expires_at
       WHERE old.target_id=target AND old.source IN('free','flex','team') AND old.month<month_at
         AND old.expires_at<=observed)
   AND NOT EXISTS(SELECT FROM public.billing_workspacegoallocation a
          WHERE a.workspace_id=workspace AND (a.month>=month_at OR
              (a.consumed IS NULL AND (a.target_id IS DISTINCT FROM target OR
                                       a.expires_at>observed))))
   AND NOT EXISTS(SELECT FROM hookstride_data.workspace_intake_grants g
          WHERE g.workspace_id=workspace AND (g.month>=month_at OR
               (g.sealed_at IS NULL AND g.expires_at>observed)))
   AND NOT EXISTS(SELECT FROM public.controlplane_projectsubscription sub
        JOIN public.webhooks_project p ON p.id=sub.project_id
        WHERE p.account_id=workspace AND p.environment='production' AND (
          (sub.plan_code='team' AND (sub.current_period_end>observed OR
                  (sub.status='active' AND sub.current_period_end IS NULL)))
          OR (sub.plan_code='flex' AND (sub.status='active' OR coalesce(sub.metadata->>'flex_credits','0') !~ '^0$'
              OR (sub.metadata ? 'flex_credits' AND
                  jsonb_typeof(sub.metadata->'flex_credits') IS DISTINCT FROM 'number')))
          OR (sub.provider NOT IN('direct','manual') AND sub.status<>'inactive')))
   AND NOT EXISTS(SELECT FROM public.billing_workspaceenterprisecontract c
       WHERE c.workspace_id=workspace AND c.status='approved' AND c.valid_until>observed)
   AND NOT EXISTS(SELECT FROM hookstride_data.credit_holds h WHERE h.workspace_id=workspace
                     AND h.state='held');
END;
$legacy$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_legacy_free_calendar_workspace(uuid,uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.prepare_versioned_delivery_project_internal(
 workspace uuid,project uuid,target uuid,handoff uuid,worker name,older_worker name,publisher name,
 pristine_free boolean, legacy_calendar_free boolean
) RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $prepare$
DECLARE p hookstride_data.projects%ROWTYPE; cap integer; scope_count integer;
BEGIN
 IF current_user<>session_user OR session_user::regrole::oid<>
   (SELECT relowner FROM pg_class WHERE oid='hookstride_data.projects'::regclass)
   OR current_setting('session_replication_role')<>'origin'
   OR current_setting('transaction_isolation')<>'read committed'
   OR target IS DISTINCT FROM (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
   OR handoff IS NULL OR handoff='00000000-0000-0000-0000-000000000000'::uuid
   OR worker=older_worker OR worker=publisher OR older_worker=publisher
   OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||workspace::text,0))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned delivery preparation unavailable'; END IF;
 IF (SELECT count(*) FROM pg_roles r WHERE r.rolname=ANY(ARRAY[worker,older_worker,publisher])
       AND r.rolcanlogin AND NOT r.rolsuper AND NOT r.rolbypassrls AND NOT r.rolcreaterole
       AND NOT r.rolcreatedb AND NOT r.rolreplication
       AND (r.rolvaliduntil IS NULL OR r.rolvaliduntil>clock_timestamp())
       AND NOT EXISTS(SELECT FROM pg_auth_members m WHERE m.member=r.oid OR m.roleid=r.oid)
       AND NOT pg_has_role(r.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
       AND NOT pg_has_role(r.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
       AND NOT has_any_column_privilege(r.oid,'hookstride_data.projects','INSERT,UPDATE')
       AND NOT has_table_privilege(r.oid,'hookstride_data.projects','DELETE,TRUNCATE'))<>3
    OR NOT EXISTS(SELECT FROM hookstride_data.compatible_delivery_logins WHERE login_oid=to_regrole(worker)::oid)
    OR NOT has_function_privilege(worker,'hookstride_data.prune_commissioned_history(uuid)','EXECUTE')
    OR has_any_column_privilege(publisher,'hookstride_data.delivery_outbox','INSERT,UPDATE')
    OR has_table_privilege(publisher,'hookstride_data.delivery_outbox','DELETE,TRUNCATE')
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned delivery roles unavailable'; END IF;
 PERFORM 1 FROM public.webhooks_account WHERE id=workspace AND is_active FOR UPDATE NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='workspace unavailable'; END IF;
 PERFORM 1 FROM public.webhooks_project WHERE id=project AND account_id=workspace AND is_active
   AND environment='production' AND django_admission_epoch=handoff FOR UPDATE NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='project handoff unavailable'; END IF;
 IF (pristine_free AND legacy_calendar_free)
   OR (legacy_calendar_free AND NOT hookstride_data.versioned_legacy_free_calendar_workspace(workspace,target))
   OR (NOT pristine_free AND NOT legacy_calendar_free AND NOT hookstride_data.versioned_billing_history(workspace))
   OR (pristine_free IS TRUE AND NOT hookstride_data.versioned_pristine_free_workspace(workspace,target))
   OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grants WHERE workspace_id=workspace AND sealed_at IS NULL)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned delivery workspace unavailable'; END IF;
 SELECT * INTO p FROM hookstride_data.projects WHERE id=project FOR UPDATE NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='project shell unavailable'; END IF;
 IF p.active THEN
   -- Existing funded projects retain the same worker/handoff, even after a
   -- commercial stop. Never manufacture a new project or budget from history.
   IF p.environment<>'production' OR p.delivery_authority_epoch<>1
       OR p.delivery_authority_login IS DISTINCT FROM to_regrole(worker)::oid
       OR p.delivery_publisher_login IS DISTINCT FROM to_regrole(publisher)::oid
       OR p.delivery_authority_handoff_epoch IS DISTINCT FROM handoff
       OR (p.versioned_delivery_target_id IS DISTINCT FROM target AND
           p.versioned_billing_target_id IS DISTINCT FROM target AND NOT legacy_calendar_free)
       OR NOT EXISTS(SELECT FROM hookstride_data.workspace_intake_projects b
         WHERE b.project_id=project AND b.workspace_id=workspace)
       OR p.paid_pending_allocation_id IS NOT NULL OR p.paid_pending_allocation_epoch IS NOT NULL
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='existing delivery handoff differs'; END IF;
   IF p.versioned_delivery_target_id IS NULL THEN
     UPDATE hookstride_data.projects SET versioned_delivery_target_id=target WHERE id=project;
   END IF;
   RETURN false;
 END IF;
 IF legacy_calendar_free THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='historical Free project scope unavailable'; END IF;
 -- Pristine shell only, no historical target rows or old reservations.
 cap:=CASE WHEN pristine_free IS TRUE THEN 1
           ELSE hookstride_data.versioned_delivery_project_capacity(workspace,target) END;
 SELECT count(*) INTO scope_count FROM (
   SELECT 1 FROM public.webhooks_project
   WHERE account_id=workspace AND is_active AND environment='production' LIMIT 51
 ) scope;
 IF cap IS NULL OR scope_count>cap OR p.environment<>'production'
    OR p.monthly_limit IS DISTINCT FROM 0 OR p.config_generation<>0
    OR p.config_expires_at IS DISTINCT FROM TIMESTAMPTZ '1970-01-01 00:00:00+00'
    OR p.delivery_authority_epoch<>0 OR p.delivery_authority_login IS NOT NULL
    OR p.delivery_publisher_login IS NOT NULL OR p.delivery_authority_handoff_epoch IS NOT NULL
    OR p.delivery_authority_allocation_id IS NOT NULL OR p.delivery_authority_grant_epoch IS NOT NULL
    OR p.paid_pending_allocation_id IS NOT NULL OR p.paid_pending_allocation_epoch IS NOT NULL
    OR p.versioned_billing_target_id IS NOT NULL OR p.versioned_delivery_target_id IS NOT NULL
    OR EXISTS(SELECT FROM hookstride_data.workspace_intake_projects WHERE project_id=project)
    OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grant_projects WHERE project_id=project)
    OR EXISTS(SELECT FROM hookstride_data.events WHERE project_id=project)
    OR EXISTS(SELECT FROM hookstride_data.monthly_usage WHERE project_id=project)
    OR EXISTS(SELECT FROM hookstride_data.api_keys WHERE project_id=project)
    OR EXISTS(SELECT FROM hookstride_data.destinations WHERE project_id=project)
    OR EXISTS(SELECT FROM hookstride_data.inbound_source_configs WHERE project_id=project)
    OR EXISTS(SELECT FROM hookstride_data.managed_inbound_authority WHERE project_id=project)
    OR EXISTS(SELECT FROM hookstride_data.acceptance_receipts WHERE project_id=project)
    OR EXISTS(SELECT FROM hookstride_data.inbound_receipts WHERE project_id=project)
    OR EXISTS(SELECT FROM public.webhooks_event e JOIN public.webhooks_endpoint ep
         ON ep.id=e.endpoint_id WHERE ep.project_id=project)
    OR EXISTS(SELECT FROM public.webhooks_acceptancereceipt WHERE project_id=project)
    OR EXISTS(SELECT FROM public.webhooks_usagemonthly WHERE project_id=project AND
         (events_ingested>0 OR go_events_ingested>0 OR monthly_plan_events>0))
    OR EXISTS(SELECT FROM public.ingress_incomingmessage m JOIN public.ingress_incomingsource src
         ON src.id=m.source_id WHERE src.project_id=project)
    OR EXISTS(SELECT FROM public.ingress_incomingreceipt r JOIN public.ingress_incomingsource src
         ON src.id=r.source_id WHERE src.project_id=project)
    OR EXISTS(SELECT FROM public.ingress_localforwardingsession f JOIN public.ingress_incomingsource src
         ON src.id=f.source_id WHERE src.project_id=project AND f.revoked_at IS NULL)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='pristine versioned project unavailable'; END IF;
 INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) VALUES(project,workspace);
 -- The row is never visible active until this transaction commits. The
 -- legacy worker-role validator is reused, without fake allowance fields.
 UPDATE hookstride_data.projects SET active=true,monthly_limit=NULL,
   delivery_publisher_login=to_regrole(publisher)::oid WHERE id=project;
 PERFORM hookstride_data.commission_delivery_claim_login(project,worker,older_worker,0);
 UPDATE hookstride_data.projects SET versioned_delivery_target_id=target,
   delivery_authority_handoff_epoch=handoff WHERE id=project;
 INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at)
 VALUES(project,clock_timestamp()+interval '5 minutes');
 RETURN true;
END;
$prepare$;
REVOKE ALL ON FUNCTION hookstride_data.prepare_versioned_delivery_project_internal(uuid,uuid,uuid,uuid,name,name,name,boolean,boolean)
 FROM PUBLIC;

CREATE FUNCTION hookstride_data.prepare_versioned_delivery_project(
 workspace uuid,project uuid,target uuid,handoff uuid,worker name,older_worker name,publisher name
) RETURNS boolean LANGUAGE sql SET search_path=pg_catalog AS $prepare$
 SELECT hookstride_data.prepare_versioned_delivery_project_internal($1,$2,$3,$4,$5,$6,$7,false,false);
$prepare$;
REVOKE ALL ON FUNCTION hookstride_data.prepare_versioned_delivery_project(uuid,uuid,uuid,uuid,name,name,name) FROM PUBLIC;

CREATE FUNCTION hookstride_data.prepare_pristine_versioned_free_project(
 workspace uuid,project uuid,target uuid,handoff uuid,worker name,older_worker name,publisher name
) RETURNS boolean LANGUAGE sql SET search_path=pg_catalog AS $prepare$
 SELECT hookstride_data.prepare_versioned_delivery_project_internal($1,$2,$3,$4,$5,$6,$7,true,false);
$prepare$;
REVOKE ALL ON FUNCTION hookstride_data.prepare_pristine_versioned_free_project(uuid,uuid,uuid,uuid,name,name,name) FROM PUBLIC;

CREATE FUNCTION hookstride_data.prepare_legacy_calendar_free_project(
 workspace uuid,project uuid,target uuid,handoff uuid,worker name,older_worker name,publisher name
) RETURNS boolean LANGUAGE sql SET search_path=pg_catalog AS $prepare$
 SELECT hookstride_data.prepare_versioned_delivery_project_internal($1,$2,$3,$4,$5,$6,$7,false,true);
$prepare$;
REVOKE ALL ON FUNCTION hookstride_data.prepare_legacy_calendar_free_project(uuid,uuid,uuid,uuid,name,name,name) FROM PUBLIC;
-- The owner-sealed ciphertext must be present in the exact current config
-- transaction. Source resource identities/revisions are checked independently;
-- no plaintext, receiver secret or key digest is exposed by the receipt.
CREATE TABLE hookstride_data.versioned_delivery_configuration_receipt(
 project_id uuid PRIMARY KEY REFERENCES hookstride_data.projects(id),
 workspace_id uuid NOT NULL,
 target_id uuid NOT NULL,
 handoff_epoch uuid NOT NULL,
 generation bigint NOT NULL CHECK(generation>0),
 source_digest bytea NOT NULL CHECK(octet_length(source_digest)=32),
 target_digest bytea NOT NULL CHECK(octet_length(target_digest)=32),
 transaction_id xid8 NOT NULL,
 expires_at timestamptz NOT NULL
);
REVOKE ALL ON TABLE hookstride_data.versioned_delivery_configuration_receipt FROM PUBLIC;
CREATE FUNCTION hookstride_data.versioned_delivery_source_fingerprint(tenant uuid)
RETURNS bytea LANGUAGE plpgsql SET search_path=pg_catalog SET TimeZone='UTC' AS $source$
DECLARE snapshot jsonb;
BEGIN
 PERFORM 1 FROM public.webhooks_apikey WHERE project_id=tenant FOR SHARE NOWAIT;
 PERFORM 1 FROM public.webhooks_endpoint WHERE project_id=tenant FOR SHARE NOWAIT;
 PERFORM 1 FROM public.ingress_incomingsource WHERE project_id=tenant FOR SHARE NOWAIT;
 PERFORM 1 FROM public.ingress_eventroute r JOIN public.ingress_incomingsource s ON s.id=r.source_id
   WHERE s.project_id=tenant FOR SHARE OF r NOWAIT;
 PERFORM 1 FROM public.ingress_endpointdeliverycontract c
   JOIN public.webhooks_endpoint e ON e.id=c.endpoint_id WHERE e.project_id=tenant FOR SHARE OF c NOWAIT;
 SELECT jsonb_build_object(
   'keys',(SELECT coalesce(jsonb_agg(jsonb_build_object('id',k.id,'digest',k.key_hash,'scopes',k.scopes,
           'active',k.is_active,'expiry',k.expires_at,'revoked',k.revoked_at) ORDER BY k.id),'[]')
           FROM public.webhooks_apikey k WHERE k.project_id=tenant),
   'destinations',(SELECT coalesce(jsonb_agg(to_jsonb(e) ORDER BY e.id),'[]')
           FROM public.webhooks_endpoint e WHERE e.project_id=tenant),
   'sources',(SELECT coalesce(jsonb_agg(to_jsonb(s) ORDER BY s.id),'[]')
           FROM public.ingress_incomingsource s WHERE s.project_id=tenant),
   'routes',(SELECT coalesce(jsonb_agg(to_jsonb(r) ORDER BY r.id),'[]')
           FROM public.ingress_eventroute r JOIN public.ingress_incomingsource s ON s.id=r.source_id
           WHERE s.project_id=tenant),
   'contracts',(SELECT coalesce(jsonb_agg(to_jsonb(c) ORDER BY c.endpoint_id),'[]')
           FROM public.ingress_endpointdeliverycontract c JOIN public.webhooks_endpoint e ON e.id=c.endpoint_id
           WHERE e.project_id=tenant)) INTO snapshot;
 RETURN sha256(convert_to(snapshot::text,'UTF8'));
END;
$source$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_delivery_source_fingerprint(uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_delivery_target_snapshot(tenant uuid)
RETURNS TABLE(target_digest bytea,delivery_hashes jsonb,inbound_hashes jsonb)
LANGUAGE plpgsql SET search_path=pg_catalog SET TimeZone='UTC' AS $target$
DECLARE keys jsonb; snapshot jsonb;
BEGIN
 -- Source and target scopes must match exactly, including explicit key
 -- domain separation and bounded expiry. No extra or foreign active key.
 IF EXISTS(SELECT FROM public.webhooks_apikey k
     WHERE k.project_id=tenant AND k.is_active AND k.revoked_at IS NULL
       AND (k.key_hash !~ '^[a-f0-9]{64}$' OR NOT EXISTS(
       SELECT FROM hookstride_data.api_keys g WHERE g.project_id=tenant AND g.revoked_at IS NULL
         AND g.digest=CASE WHEN k.scopes IS NULL THEN decode(k.key_hash,'hex')
             ELSE sha256(convert_to('hookstride:scoped-event-key:v1','UTF8')||decode('00','hex')||decode(k.key_hash,'hex')) END
         AND to_jsonb(g.scopes) IS NOT DISTINCT FROM k.scopes
         AND ((k.scopes IS NULL AND g.expires_at IS NOT DISTINCT FROM k.expires_at)
           OR (k.scopes IS NOT NULL AND k.expires_at IS NOT NULL AND g.expires_at<=k.expires_at
             AND (g.expires_at>clock_timestamp() OR g.expires_at=k.expires_at)
             AND g.expires_at<=clock_timestamp()+interval '2 minutes')))))
 OR (SELECT count(*) FROM hookstride_data.api_keys WHERE project_id=tenant AND revoked_at IS NULL)
      <>(SELECT count(*) FROM public.webhooks_apikey WHERE project_id=tenant AND is_active AND revoked_at IS NULL)
 OR EXISTS(SELECT FROM public.webhooks_endpoint e WHERE e.project_id=tenant AND e.is_active AND e.transport='http'
       AND NOT EXISTS(SELECT FROM hookstride_data.destinations d
         JOIN hookstride_data.destination_delivery m ON (m.project_id,m.destination_id)=(d.project_id,d.id)
         WHERE d.project_id=tenant AND d.id=e.id AND d.active AND d.transport='http'
           AND d.name=e.name AND octet_length(m.config)>0 AND m.expires_at>clock_timestamp()))
 OR EXISTS(SELECT FROM hookstride_data.destinations d WHERE d.project_id=tenant AND d.active AND d.transport='http'
       AND NOT EXISTS(SELECT FROM public.webhooks_endpoint e WHERE e.project_id=tenant AND e.id=d.id
          AND e.is_active AND e.transport='http'))
 OR EXISTS(SELECT FROM public.ingress_incomingsource s WHERE s.project_id=tenant AND s.is_active
      AND NOT EXISTS(SELECT FROM hookstride_data.inbound_source_configs c
        WHERE c.project_id=tenant AND c.id=s.id AND c.control_revision=s.updated_at
           AND octet_length(c.config)>0 AND c.expires_at>clock_timestamp()))
 OR EXISTS(SELECT FROM hookstride_data.inbound_source_configs c WHERE c.project_id=tenant AND c.expires_at>clock_timestamp()
       AND octet_length(c.config)>0 AND NOT EXISTS(SELECT FROM public.ingress_incomingsource s
          WHERE s.project_id=tenant AND s.id=c.id AND s.is_active AND s.updated_at=c.control_revision))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned delivery source configuration differs'; END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object('digest',encode(digest,'hex'),'scopes',scopes,
            'expiry',expires_at) ORDER BY digest),'[]') INTO keys
 FROM hookstride_data.api_keys WHERE project_id=tenant AND revoked_at IS NULL;
 SELECT coalesce(jsonb_object_agg(m.destination_id::text,encode(sha256(m.config),'hex')),'{}')
 INTO delivery_hashes FROM hookstride_data.destination_delivery m
 JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(m.project_id,m.destination_id)
 WHERE m.project_id=tenant AND d.active AND d.transport='http';
 SELECT coalesce(jsonb_object_agg(c.id::text,encode(sha256(c.config),'hex')),'{}')
 INTO inbound_hashes FROM hookstride_data.inbound_source_configs c
 WHERE c.project_id=tenant AND c.expires_at>clock_timestamp() AND octet_length(c.config)>0;
 snapshot:=jsonb_build_object('keys',keys,'delivery',delivery_hashes,'inbound',inbound_hashes,
    'http_expiry',(SELECT coalesce(jsonb_agg(jsonb_build_array(m.destination_id,m.expires_at)
                        ORDER BY m.destination_id),'[]')
       FROM hookstride_data.destination_delivery m JOIN hookstride_data.destinations d
         ON (d.project_id,d.id)=(m.project_id,m.destination_id)
       WHERE m.project_id=tenant AND d.active AND d.transport='http'),
    'inbound_expiry',(SELECT coalesce(jsonb_agg(jsonb_build_array(c.id,c.expires_at,c.control_revision)
                           ORDER BY c.id),'[]') FROM hookstride_data.inbound_source_configs c
       WHERE c.project_id=tenant AND c.expires_at>clock_timestamp() AND octet_length(c.config)>0));
 target_digest:=sha256(convert_to(snapshot::text,'UTF8'));
 RETURN NEXT;
END;
$target$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_delivery_target_snapshot(uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.finish_versioned_delivery_configuration(
 tenant uuid,workspace uuid,target uuid,handoff uuid,generation bigint,
 expected_source bytea,expected_delivery jsonb,expected_inbound jsonb
) RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $finish$
DECLARE observed record; expiry timestamptz;
BEGIN
 IF current_user<>session_user OR session_user::regrole::oid<>
    (SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
 OR expected_source IS DISTINCT FROM hookstride_data.versioned_delivery_source_fingerprint(tenant)
 THEN RAISE insufficient_privilege USING MESSAGE='versioned source configuration witness unavailable'; END IF;
 SELECT p.config_expires_at INTO expiry FROM hookstride_data.projects p
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=workspace
 JOIN public.webhooks_project s ON s.id=p.id AND s.account_id=workspace
 WHERE p.id=tenant AND p.versioned_delivery_target_id=target AND p.config_generation=generation
   AND p.delivery_authority_handoff_epoch=handoff AND s.django_admission_epoch=handoff
   AND p.active AND s.is_active AND p.environment='production' AND s.environment='production'
   AND p.config_expires_at>clock_timestamp();
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned config generation unavailable'; END IF;
 SELECT * INTO observed FROM hookstride_data.versioned_delivery_target_snapshot(tenant);
 IF observed.delivery_hashes IS DISTINCT FROM expected_delivery OR observed.inbound_hashes IS DISTINCT FROM expected_inbound
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned sealed projection digest differs'; END IF;
 INSERT INTO hookstride_data.versioned_delivery_configuration_receipt VALUES(
    tenant,workspace,target,handoff,generation,expected_source,observed.target_digest,pg_current_xact_id(),expiry)
 ON CONFLICT(project_id) DO UPDATE SET workspace_id=EXCLUDED.workspace_id,target_id=EXCLUDED.target_id,
    handoff_epoch=EXCLUDED.handoff_epoch,generation=EXCLUDED.generation,source_digest=EXCLUDED.source_digest,
    target_digest=EXCLUDED.target_digest,transaction_id=EXCLUDED.transaction_id,expires_at=EXCLUDED.expires_at;
 IF to_regprocedure('hookstride_data.record_versioned_bearer_projections(uuid,uuid,uuid,bigint,jsonb)') IS NOT NULL THEN
    EXECUTE 'SELECT hookstride_data.record_versioned_bearer_projections($1,$2,$3,$4,$5)'
      USING tenant,workspace,target,generation,expected_inbound;
 END IF;
END;
$finish$;
REVOKE ALL ON FUNCTION hookstride_data.finish_versioned_delivery_configuration(uuid,uuid,uuid,uuid,bigint,bytea,jsonb,jsonb) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_delivery_configuration_fresh(tenant uuid,require_current_xid boolean)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $fresh$
DECLARE receipt hookstride_data.versioned_delivery_configuration_receipt%ROWTYPE; observed record;
BEGIN
 SELECT r.* INTO receipt FROM hookstride_data.versioned_delivery_configuration_receipt r
 JOIN hookstride_data.projects p ON p.id=r.project_id AND p.versioned_delivery_target_id=r.target_id
    AND p.delivery_authority_handoff_epoch=r.handoff_epoch AND p.config_generation=r.generation
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=r.workspace_id
 JOIN public.webhooks_project s ON s.id=p.id AND s.account_id=r.workspace_id AND s.django_admission_epoch=r.handoff_epoch
 WHERE r.project_id=tenant AND p.active AND s.is_active AND r.expires_at=p.config_expires_at
   AND r.expires_at>clock_timestamp() AND (NOT require_current_xid OR r.transaction_id=pg_current_xact_id());
 IF NOT FOUND OR receipt.source_digest IS DISTINCT FROM hookstride_data.versioned_delivery_source_fingerprint(tenant)
 THEN RETURN false; END IF;
 SELECT * INTO observed FROM hookstride_data.versioned_delivery_target_snapshot(tenant);
 RETURN receipt.target_digest=observed.target_digest;
EXCEPTION WHEN lock_not_available OR SQLSTATE 'HSB02' THEN RETURN false;
END;
$fresh$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_delivery_configuration_fresh(uuid,boolean) FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_versioned_delivery_configuration()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $config$
BEGIN
 IF NEW.versioned_delivery_target_id IS NOT NULL AND
    (OLD.versioned_delivery_target_id IS DISTINCT FROM NEW.versioned_delivery_target_id
      OR OLD.config_generation IS DISTINCT FROM NEW.config_generation)
    AND (NOT hookstride_data.versioned_delivery_configuration_fresh(NEW.id,true)
      OR NOT EXISTS(SELECT FROM hookstride_data.workspace_intake_projects b
          JOIN public.webhooks_project src ON src.id=b.project_id AND src.account_id=b.workspace_id
          WHERE b.project_id=NEW.id AND hookstride_data.versioned_billing_history(b.workspace_id)))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned delivery configuration receipt unavailable'; END IF;
 RETURN NEW;
END;
$config$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_delivery_configuration() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER guard_versioned_delivery_configuration AFTER UPDATE ON hookstride_data.projects
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_versioned_delivery_configuration();

CREATE FUNCTION hookstride_data.guard_versioned_lineage_configuration()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $config$
BEGIN
 IF NEW.versioned_billing_target_id IS NOT NULL AND NEW.versioned_delivery_target_id IS NOT NULL
    AND NOT hookstride_data.versioned_delivery_configuration_fresh(NEW.id,false)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned lineage configuration unavailable'; END IF;
 RETURN NEW;
END;
$config$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_lineage_configuration() FROM PUBLIC;
CREATE TRIGGER guard_versioned_lineage_configuration BEFORE UPDATE OF versioned_billing_target_id
 ON hookstride_data.projects FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_versioned_lineage_configuration();

DO $acl$
DECLARE owner_oid oid; receipt_oid oid:='hookstride_data.versioned_delivery_configuration_receipt'::regclass;
BEGIN
 SELECT nspowner INTO owner_oid FROM pg_namespace WHERE nspname='hookstride_data';
 IF current_user<>session_user OR owner_oid<>session_user::regrole::oid
 OR (SELECT relowner FROM pg_class WHERE oid=receipt_oid)<>owner_oid
 OR EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
       WHERE c.oid=receipt_oid AND a.grantee<>owner_oid)
 OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
       WHERE c.attrelid=receipt_oid AND a.grantee<>owner_oid)
 OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
      AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
      AND (pg_has_role(r.oid,owner_oid,'MEMBER') OR pg_has_role(r.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
         OR pg_has_role(r.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
         OR has_table_privilege(r.oid,receipt_oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
         OR has_any_column_privilege(r.oid,receipt_oid,'SELECT,INSERT,UPDATE,REFERENCES')))
 OR EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
      WHERE d.defaclrole=owner_oid AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
        AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_oid)
 THEN RAISE insufficient_privilege USING MESSAGE='versioned config receipt ACL unavailable'; END IF;
END;
$acl$;
