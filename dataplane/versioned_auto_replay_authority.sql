-- Review-only additive recovery authority. Install after existing replay
-- functions, versioned source/target meter+router+connection identity and
-- reviewed project handoff; no role grants or commissioning rows here.
ALTER TABLE hookstride_data.versioned_billing_role_commission
 DROP CONSTRAINT versioned_billing_role_commission_kind_check;
ALTER TABLE hookstride_data.versioned_billing_role_commission
 ADD CONSTRAINT versioned_billing_role_commission_kind_check
 CHECK(kind IN('outbound','inbound','event_scope','custom_scope','replay_worker','replay_publisher'));
ALTER TABLE hookstride_data.recovery_replay_projection
 DROP CONSTRAINT recovery_replay_projection_check;
ALTER TABLE hookstride_data.recovery_replay_projection
 ADD CONSTRAINT recovery_replay_projection_check
 CHECK((plan='flex' AND cap BETWEEN 1 AND 3) OR (plan IN('team','custom') AND cap BETWEEN 1 AND 10));

CREATE TABLE hookstride_data.versioned_replay_worker_receipt(
 login_oid oid PRIMARY KEY,
 target_id uuid NOT NULL,
 runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest ~ '^[a-f0-9]{64}$'),
 epoch bigint NOT NULL CHECK(epoch>0),
 expires_at timestamptz NOT NULL CHECK(isfinite(expires_at))
);
REVOKE ALL ON TABLE hookstride_data.versioned_replay_worker_receipt FROM PUBLIC;

-- Replay worker retains scoped delivery DML already approved by the
-- delivery-role controller; it must never get insert/event/history authority.
CREATE FUNCTION hookstride_data.versioned_replay_role_ready(requested_kind text)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $role$
DECLARE caller oid:=session_user::regrole::oid; pin record; owner_id oid; target uuid;
BEGIN
 SELECT nspowner INTO owner_id FROM pg_namespace WHERE nspname='hookstride_data';
 SELECT c.target_id,c.runtime_manifest_digest,c.commissioning_until INTO pin
 FROM hookstride_data.versioned_billing_role_commission c
 JOIN hookstride_data.versioned_billing_connection_pin p ON p.singleton AND p.target_id=c.target_id
   AND p.runtime_manifest_digest=c.runtime_manifest_digest
 WHERE c.kind=requested_kind AND c.login_oid=caller AND c.commissioning_until>clock_timestamp()
   AND p.commissioning_until>clock_timestamp() FOR SHARE OF c,p NOWAIT;
 IF NOT FOUND OR requested_kind NOT IN('replay_worker','replay_publisher')
   OR current_setting('role',true) IS DISTINCT FROM 'none'
   OR NOT EXISTS(SELECT FROM pg_roles r WHERE r.oid=caller AND r.rolcanlogin AND NOT r.rolsuper
      AND NOT r.rolbypassrls AND NOT r.rolcreaterole AND NOT r.rolcreatedb AND NOT r.rolreplication
      AND (r.rolvaliduntil IS NULL OR r.rolvaliduntil>clock_timestamp()))
   OR pg_has_role(caller,owner_id,'MEMBER')
   OR pg_has_role(caller,'pg_read_all_data'::regrole::oid,'MEMBER')
   OR pg_has_role(caller,'pg_write_all_data'::regrole::oid,'MEMBER')
   OR EXISTS(SELECT FROM pg_auth_members WHERE member=caller OR roleid=caller)
   OR has_database_privilege(caller,current_database(),'CREATE,CONNECT WITH GRANT OPTION,TEMP WITH GRANT OPTION')
   OR EXISTS(SELECT FROM pg_namespace n WHERE n.nspname NOT IN('pg_catalog','information_schema')
        AND n.nspname !~ '^pg_(toast|temp)(_|$)'
        AND has_schema_privilege(caller,n.oid,'CREATE,USAGE WITH GRANT OPTION'))
   OR has_any_column_privilege(caller,'hookstride_data.delivery_outbox','INSERT')
   OR has_any_column_privilege(caller,'hookstride_data.events','INSERT')
   OR has_table_privilege(caller,'hookstride_data.events','DELETE,TRUNCATE')
   OR has_column_privilege(caller,'hookstride_data.events','recovery_replay_count','UPDATE')
   OR has_column_privilege(caller,'hookstride_data.events','recovery_policy','UPDATE')
   OR EXISTS(SELECT FROM pg_attribute a WHERE a.attnum>0 AND NOT a.attisdropped
      AND ((a.attrelid='hookstride_data.events'::regclass AND a.attname<>'status')
        OR (a.attrelid='hookstride_data.delivery_outbox'::regclass
           AND a.attname NOT IN('lease_token','available_at','completed_attempts','payload_contract_snapshot')))
      AND has_column_privilege(caller,a.attrelid,a.attnum,'UPDATE'))
   OR (requested_kind='replay_publisher' AND (
       has_any_column_privilege(caller,'hookstride_data.events','UPDATE')
       OR has_any_column_privilege(caller,'hookstride_data.delivery_outbox','UPDATE')
       OR has_table_privilege(caller,'hookstride_data.delivery_outbox','DELETE,TRUNCATE')))
   OR EXISTS(SELECT FROM unnest(ARRAY[
       'hookstride_data.versioned_replay_role_ready(text)',
       'hookstride_data.versioned_replay_route_kind(uuid)',
       'hookstride_data.versioned_replay_current_plan(uuid)',
       'hookstride_data.versioned_replay_current_until(uuid)',
       'hookstride_data.versioned_replay_policy_allowed(uuid,text,smallint,boolean)',
       'hookstride_data.versioned_replay_event_funded(uuid,uuid)',
       'hookstride_data.versioned_replay_worker_allowed(uuid)',
       'hookstride_data.versioned_replay_publisher_allowed(uuid)',
       'hookstride_data.versioned_replay_readback(uuid,uuid,uuid,uuid,bigint,text,text)',
       'hookstride_data.legacy_replay_grant_valid(uuid)',
       'hookstride_data.legacy_staging_replay_dispatch_allowed(uuid,uuid)'
     ]) name WHERE coalesce(has_function_privilege(caller,to_regprocedure(name),'EXECUTE'),false))
   OR has_any_column_privilege(caller,'hookstride_data.versioned_replay_worker_receipt','SELECT,INSERT,UPDATE,REFERENCES')
   OR has_table_privilege(caller,'hookstride_data.versioned_replay_worker_receipt','DELETE,TRUNCATE,TRIGGER')
   OR has_any_column_privilege(caller,'hookstride_data.scheduled_replay_projection','SELECT,INSERT,UPDATE,REFERENCES')
   OR has_table_privilege(caller,'hookstride_data.scheduled_replay_projection','DELETE,TRUNCATE,TRIGGER')
   OR has_any_column_privilege(caller,'hookstride_data.recovery_replay_projection','SELECT,INSERT,UPDATE,REFERENCES')
   OR has_table_privilege(caller,'hookstride_data.recovery_replay_projection','DELETE,TRUNCATE,TRIGGER')
 THEN RETURN false; END IF;
 SELECT identity.target_id INTO target FROM hookstride_data.versioned_billing_connection_identity() identity;
 IF target IS DISTINCT FROM pin.target_id THEN RETURN false; END IF;
 IF requested_kind='replay_worker' THEN
   RETURN coalesce(current_setting('hookstride.delivery_epoch',true),'') ~ '^[1-9][0-9]{0,17}$'
    AND EXISTS(SELECT FROM hookstride_data.compatible_delivery_logins WHERE login_oid=caller)
    AND NOT EXISTS(SELECT FROM unnest(ARRAY[
        'hookstride_data.refresh_versioned_replay_worker()',
        'hookstride_data.reserve_scheduled_replay(uuid,uuid)',
        'hookstride_data.advance_lease_replay(uuid,uuid,integer)',
        'hookstride_data.due_scheduled_replay_destinations(uuid,integer)',
        'hookstride_data.staging_replay_dispatch_allowed(uuid,uuid)',
        'hookstride_data.versioned_billing_connection_identity()'
      ]) signature
      WHERE to_regprocedure(signature) IS NULL
         OR NOT coalesce(has_function_privilege(caller,to_regprocedure(signature),'EXECUTE'),false)
         OR has_function_privilege(caller,to_regprocedure(signature),'EXECUTE WITH GRANT OPTION'));
 END IF;
 RETURN NOT EXISTS(SELECT FROM unnest(ARRAY[
      'hookstride_data.publish_scheduled_replay(uuid,bigint,jsonb)',
      'hookstride_data.publish_recovery_replay(uuid,bigint,jsonb)',
      'hookstride_data.versioned_billing_connection_identity()'
    ]) signature
    WHERE to_regprocedure(signature) IS NULL
         OR NOT coalesce(has_function_privilege(caller,to_regprocedure(signature),'EXECUTE'),false)
       OR has_function_privilege(caller,to_regprocedure(signature),'EXECUTE WITH GRANT OPTION'));
EXCEPTION WHEN lock_not_available OR SQLSTATE 'HSB02' THEN
 RETURN false;
END;
$role$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_replay_role_ready(text) FROM PUBLIC;

-- Try-lock before source locks. Worker already holds a project or outbox row;
-- a competing intake/settlement must never deadlock ordinary funded delivery.
CREATE FUNCTION hookstride_data.versioned_replay_route_kind(tenant uuid)
RETURNS text LANGUAGE plpgsql SET search_path=pg_catalog AS $route$
DECLARE owner_id uuid; target uuid; delivery_target uuid;
BEGIN
 SELECT s.account_id INTO owner_id FROM public.webhooks_project s WHERE s.id=tenant;
 IF NOT FOUND OR NOT pg_try_advisory_xact_lock(
    hashtextextended('hookstride-go-escrow:'||owner_id::text,0)) THEN RETURN NULL; END IF;
 SELECT p.versioned_billing_target_id,p.versioned_delivery_target_id INTO target,delivery_target
 FROM hookstride_data.projects p
 JOIN public.webhooks_project s ON s.id=p.id AND s.account_id=owner_id
 JOIN public.webhooks_account a ON a.id=s.account_id
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=owner_id
 WHERE p.id=tenant AND p.active AND s.is_active AND a.is_active
   AND p.environment='production' AND s.environment='production'
   AND p.delivery_authority_handoff_epoch=s.django_admission_epoch
   AND p.config_expires_at>clock_timestamp()
 FOR SHARE OF p,s,a,b NOWAIT;
 IF NOT FOUND THEN RETURN NULL; END IF;
 IF target IS NULL THEN
   IF delivery_target IS NOT NULL OR hookstride_data.versioned_billing_history(owner_id)
   THEN RETURN NULL; END IF;
   RETURN 'legacy';
 END IF;
 IF target IS DISTINCT FROM delivery_target OR target IS DISTINCT FROM
      (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
 THEN RETURN NULL; END IF;
 RETURN 'versioned';
EXCEPTION WHEN lock_not_available OR SQLSTATE 'HSB02' THEN RETURN NULL;
END;
$route$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_replay_route_kind(uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_replay_current_plan(tenant uuid)
RETURNS text LANGUAGE plpgsql SET search_path=pg_catalog AS $plan$
DECLARE owner_id uuid; target uuid; manifest text; selected text; custom_open boolean:=false;
 g record;
BEGIN
 IF hookstride_data.versioned_replay_route_kind(tenant) IS DISTINCT FROM 'versioned' THEN RETURN NULL; END IF;
 SELECT b.workspace_id,p.versioned_billing_target_id,c.runtime_manifest_digest
 INTO owner_id,target,manifest
 FROM hookstride_data.projects p
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
 JOIN hookstride_data.versioned_billing_connection_pin c
   ON c.singleton AND c.target_id=p.versioned_billing_target_id
 WHERE p.id=tenant AND c.commissioning_until>clock_timestamp() FOR SHARE OF c NOWAIT;
 IF NOT FOUND OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grants
      WHERE workspace_id=owner_id AND sealed_at IS NULL) THEN RETURN NULL; END IF;
 IF to_regclass('hookstride_data.custom_period_grants') IS NOT NULL THEN
   EXECUTE 'SELECT EXISTS(SELECT FROM hookstride_data.custom_period_grants
       WHERE workspace_id=$1 AND sealed_at IS NULL)' INTO custom_open USING owner_id;
 END IF;
 IF custom_open THEN
   IF EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots WHERE workspace_id=owner_id
        AND sealed_at IS NULL) THEN RETURN NULL; END IF;
   EXECUTE 'SELECT grant_row.period_id,grant_row.consumed,grant_row.retention_days,
           grant_row.delivery_capacity_per_second
        FROM hookstride_data.custom_period_grants grant_row
        JOIN hookstride_data.custom_period_current_projects s ON s.period_id=grant_row.period_id
           AND s.workspace_id=grant_row.workspace_id
        WHERE grant_row.workspace_id=$1 AND grant_row.target_id=$2 AND s.project_id=$3
          AND grant_row.runtime_manifest_digest=$4 AND grant_row.sealed_at IS NULL
          AND grant_row.authority_until>clock_timestamp() FOR SHARE OF s NOWAIT'
        INTO g USING owner_id,target,tenant,manifest;
   IF g.period_id IS NULL THEN RETURN NULL; END IF;
   -- Shared exact current period/source/contract/counter proof, with zero
   -- delta. Neither this query nor automatic replay writes a debit.
   EXECUTE 'SELECT hookstride_data.custom_check_fresh_grant($1,$2,$3,$4,clock_timestamp(),$5,$5,$6,$7)'
       USING owner_id,tenant,g.period_id,target,g.consumed,g.retention_days,g.delivery_capacity_per_second;
   RETURN 'custom';
 END IF;
 IF EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots l WHERE l.workspace_id=owner_id
     AND l.sealed_at IS NULL AND (l.target_id<>target OR l.runtime_manifest_digest<>manifest))
 THEN RETURN NULL; END IF;
 SELECT CASE WHEN bool_or(l.kind='team') THEN 'team' WHEN bool_or(l.kind='flex') THEN 'flex' END
 INTO selected FROM hookstride_data.event_plan_meter_lots l
 JOIN hookstride_data.event_plan_meter_current_projects s ON s.lot_id=l.lot_id
   AND s.workspace_id=l.workspace_id AND s.project_id=tenant
 WHERE l.workspace_id=owner_id AND l.target_id=target AND l.runtime_manifest_digest=manifest
   AND l.sealed_at IS NULL AND l.published_at=l.activated_at AND l.activated_at<=clock_timestamp()
   AND l.authority_until>clock_timestamp() AND (l.period_ends_at IS NULL OR l.period_ends_at>clock_timestamp())
   AND (l.kind='team' OR (l.kind='flex' AND l.consumed<l.allocated))
   AND hookstride_data.event_plan_meter_source_matches(l)
   AND hookstride_data.event_plan_meter_current_scope_matches(l.lot_id,owner_id,target);
 RETURN selected;
EXCEPTION WHEN lock_not_available OR SQLSTATE 'HSB02' OR SQLSTATE 'HS429' OR undefined_function
    OR undefined_table OR undefined_column THEN RETURN NULL;
END;
$plan$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_replay_current_plan(uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_replay_policy_allowed(
 tenant uuid,requested_plan text,cap smallint,scheduled boolean
) RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $plan$
DECLARE route text; current_plan text;
BEGIN
 route:=hookstride_data.versioned_replay_route_kind(tenant);
 IF route='legacy' THEN RETURN true; END IF;
 IF route IS DISTINCT FROM 'versioned' THEN RETURN false; END IF;
 current_plan:=hookstride_data.versioned_replay_current_plan(tenant);
 RETURN coalesce((requested_plan IS NULL OR requested_plan=current_plan)
    AND ((current_plan='flex' AND NOT scheduled AND cap BETWEEN 1 AND 3)
         OR (current_plan IN('team','custom') AND cap BETWEEN 1 AND 10)),false);
END;
$plan$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_replay_policy_allowed(uuid,text,smallint,boolean) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_replay_event_funded(tenant uuid,event uuid)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $funded$
DECLARE route text; target uuid; owner_id uuid; destination uuid; origin xid8;
 legacy_key text; event_type text; source_id uuid;
 custom_funded boolean:=false;
BEGIN
 route:=hookstride_data.versioned_replay_route_kind(tenant);
 IF route='legacy' THEN RETURN true; END IF;
 IF route IS DISTINCT FROM 'versioned' THEN RETURN false; END IF;
 SELECT p.versioned_billing_target_id,b.workspace_id,e.destination_id,e.versioned_acceptance_xid,
        e.idempotency_key,e.event_type,e.source_id
 INTO target,owner_id,destination,origin,legacy_key,event_type,source_id FROM hookstride_data.projects p
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
 JOIN hookstride_data.events e ON e.project_id=p.id AND e.id=event
 WHERE p.id=tenant FOR SHARE OF b NOWAIT;
 IF NOT FOUND THEN RETURN false; END IF;
 IF EXISTS(SELECT FROM hookstride_data.event_plan_funded_retention f WHERE f.event_id=event
      AND f.project_id=tenant AND f.workspace_id=owner_id AND f.target_id=target
      AND f.destination_id=destination AND f.queue_kind='http') THEN RETURN true; END IF;
 IF to_regclass('hookstride_data.custom_funded_delivery_terms') IS NOT NULL THEN
   EXECUTE 'SELECT EXISTS(SELECT FROM hookstride_data.custom_funded_delivery_terms f
       JOIN hookstride_data.custom_period_grants g ON g.period_id=f.period_id AND g.workspace_id=f.workspace_id
       WHERE f.event_id=$1 AND f.project_id=$2 AND f.workspace_id=$3 AND f.destination_id=$4
         AND f.queue_kind=''http'' AND g.target_id=$5)'
    INTO custom_funded USING event,tenant,owner_id,destination,target;
 END IF;
 IF custom_funded THEN RETURN true; END IF;
 -- Only an exact retained old acceptance receipt can authorize optional
 -- same-ID recovery; project aggregate usage is not event-level funding.
 -- Older no-key/unprovable events keep ordinary funded retry behavior but
 -- cannot gain a new automatic replay right from this prototype.
 RETURN origin IS NULL AND legacy_key IS NOT NULL AND source_id IS NULL
   AND EXISTS(SELECT FROM hookstride_data.acceptance_receipts receipt
       WHERE receipt.project_id=tenant AND receipt.idempotency_key=legacy_key
         AND receipt.scope IN(destination::text,'fanout')
         AND receipt.result @> jsonb_build_array(jsonb_build_object(
             'id',event::text,'endpoint',destination::text,'event_type',event_type,'status','pending')))
   AND EXISTS(
   SELECT FROM hookstride_data.projects p
   JOIN hookstride_data.workspace_intake_grants g
     ON g.allocation_id=p.delivery_authority_allocation_id AND g.allocation_epoch=p.delivery_authority_grant_epoch
   JOIN public.billing_workspacegoallocation a ON a.id=g.allocation_id AND a.epoch=g.allocation_epoch
   JOIN hookstride_data.workspace_intake_grant_projects gp ON gp.allocation_id=g.allocation_id
     AND gp.project_id=p.id
   WHERE p.id=tenant AND g.workspace_id=owner_id AND a.workspace_id=owner_id AND a.target_id=target
     AND g.sealed_at IS NOT NULL AND a.consumed=g.consumed AND a.units=g.allocated
     AND a.month=g.month AND a.usage_observed_at>=g.sealed_at
     AND a.project_ids @> jsonb_build_array(tenant::text)
     AND coalesce((a.project_usage->>tenant::text)::bigint,0)>0);
EXCEPTION WHEN lock_not_available OR SQLSTATE 'HSB02' OR undefined_table OR undefined_column OR data_exception
 THEN RETURN false;
END;
$funded$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_replay_event_funded(uuid,uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.refresh_versioned_replay_worker()
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $heartbeat$
DECLARE pin record;
BEGIN
 IF NOT hookstride_data.versioned_replay_role_ready('replay_worker') THEN RETURN false; END IF;
 SELECT target_id,runtime_manifest_digest,commissioning_until INTO pin
 FROM hookstride_data.versioned_billing_role_commission
 WHERE kind='replay_worker' AND login_oid=session_user::regrole::oid;
 IF NOT FOUND OR pin.commissioning_until<=clock_timestamp() THEN RETURN false; END IF;
 INSERT INTO hookstride_data.versioned_replay_worker_receipt VALUES(
   session_user::regrole::oid,pin.target_id,pin.runtime_manifest_digest,
   current_setting('hookstride.delivery_epoch')::bigint,
   least(pin.commissioning_until,clock_timestamp()+interval '90 seconds'))
 ON CONFLICT(login_oid) DO UPDATE SET target_id=EXCLUDED.target_id,
   runtime_manifest_digest=EXCLUDED.runtime_manifest_digest,epoch=EXCLUDED.epoch,expires_at=EXCLUDED.expires_at;
 RETURN true;
END;
$heartbeat$;
REVOKE ALL ON FUNCTION hookstride_data.refresh_versioned_replay_worker() FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_replay_worker_allowed(tenant uuid)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $worker$
DECLARE route text;
BEGIN
 route:=hookstride_data.versioned_replay_route_kind(tenant);
 IF route='legacy' THEN RETURN true; END IF;
 IF route IS DISTINCT FROM 'versioned' OR NOT hookstride_data.versioned_replay_role_ready('replay_worker')
 THEN RETURN false; END IF;
 RETURN EXISTS(SELECT FROM hookstride_data.projects p
   JOIN hookstride_data.versioned_replay_worker_receipt r ON r.login_oid=p.delivery_authority_login
     AND r.epoch=p.delivery_authority_epoch AND r.target_id=p.versioned_billing_target_id
   JOIN hookstride_data.versioned_billing_role_commission c ON c.kind='replay_worker'
     AND c.login_oid=r.login_oid AND c.target_id=r.target_id
     AND c.runtime_manifest_digest=r.runtime_manifest_digest
   WHERE p.id=tenant AND p.delivery_authority_login=session_user::regrole::oid
     AND p.delivery_authority_epoch::text=current_setting('hookstride.delivery_epoch',true)
     AND least(r.expires_at,c.commissioning_until)>clock_timestamp());
END;
$worker$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_replay_worker_allowed(uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_replay_publisher_allowed(tenant uuid)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $publisher$
DECLARE route text;
BEGIN
 route:=hookstride_data.versioned_replay_route_kind(tenant);
 IF route='legacy' THEN RETURN true; END IF;
 RETURN coalesce(route='versioned' AND hookstride_data.versioned_replay_role_ready('replay_publisher')
    AND EXISTS(SELECT FROM hookstride_data.projects p WHERE p.id=tenant
       AND p.delivery_publisher_login=session_user::regrole::oid),false);
END;
$publisher$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_replay_publisher_allowed(uuid) FROM PUBLIC;

-- The original legacy functions remain unchanged for a genuine never-versioned
-- workspace; a failed versioned scope may never fall back.
CREATE FUNCTION hookstride_data.legacy_replay_grant_valid(p uuid)
RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog
AS $grant$
    SELECT EXISTS (
      SELECT FROM hookstride_data.projects scope
      WHERE scope.id=p AND scope.active AND scope.environment='production'
      AND EXISTS (
          SELECT FROM hookstride_data.workspace_intake_projects w
          JOIN hookstride_data.workspace_intake_grants g
            ON (g.workspace_id,g.allocation_id,g.allocation_epoch)=
               (w.workspace_id,scope.delivery_authority_allocation_id,scope.delivery_authority_grant_epoch)
          JOIN hookstride_data.workspace_intake_grant_projects gp
            ON (gp.allocation_id,gp.project_id)=(g.allocation_id,scope.id)
          WHERE w.project_id=scope.id AND scope.delivery_authority_handoff_epoch IS NOT NULL
            AND g.sealed_at IS NULL AND g.expires_at>clock_timestamp()
      ))
$grant$;
REVOKE ALL ON FUNCTION hookstride_data.legacy_replay_grant_valid(uuid) FROM PUBLIC;


CREATE OR REPLACE FUNCTION hookstride_data.replay_grant_valid(p uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $grant$
BEGIN
 IF hookstride_data.versioned_replay_route_kind(p)='legacy' THEN
   RETURN hookstride_data.legacy_replay_grant_valid(p);
 END IF;
 RETURN hookstride_data.versioned_replay_current_plan(p) IS NOT NULL;
END;
$grant$;
REVOKE ALL ON FUNCTION hookstride_data.replay_grant_valid(uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.reserve_scheduled_replay(p uuid, d uuid)
RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $reservation$
DECLARE
    auth hookstride_data.projects%ROWTYPE;
    config hookstride_data.destination_delivery%ROWTYPE;
    policy hookstride_data.scheduled_replay_projection%ROWTYPE;
    candidate uuid;
    checked_at timestamptz;
BEGIN
    SELECT * INTO auth FROM hookstride_data.projects
    WHERE id = p FOR SHARE;
    IF NOT FOUND OR auth.delivery_authority_login IS NULL OR NOT auth.active
       OR auth.environment IS DISTINCT FROM 'production'
       OR auth.config_expires_at IS NULL OR auth.config_expires_at <= clock_timestamp()
       OR auth.delivery_authority_login IS DISTINCT FROM
            (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = session_user)
       OR current_setting('hookstride.delivery_epoch', true) IS DISTINCT FROM auth.delivery_authority_epoch::text
       OR auth.delivery_authority_epoch IS NULL
       OR NOT hookstride_data.replay_grant_valid(p)
       OR NOT hookstride_data.versioned_replay_worker_allowed(p) THEN
        RETURN false;
    END IF;

    -- Serialize contenders per destination, while policy revocation waits on
    -- the same projection row rather than racing a write after the cap check.
    SELECT m.* INTO config
    FROM hookstride_data.destination_delivery m
    JOIN hookstride_data.destinations target ON (target.project_id, target.id) = (m.project_id, m.destination_id)
    WHERE m.project_id = p AND m.destination_id = d AND target.active AND target.transport='http'
    FOR UPDATE OF m, target;
    IF NOT FOUND THEN RETURN false; END IF;
    SELECT * INTO policy FROM hookstride_data.scheduled_replay_projection
    WHERE project_id = p AND destination_id = d FOR SHARE;
    IF NOT FOUND OR NOT hookstride_data.versioned_replay_policy_allowed(p,NULL,policy.cap,true)
    THEN RETURN false; END IF;

    checked_at := clock_timestamp();
    IF policy.epoch IS DISTINCT FROM auth.delivery_authority_epoch
       OR policy.generation IS DISTINCT FROM auth.config_generation
       OR least(policy.expires_at, config.expires_at, auth.config_expires_at) <= checked_at
       OR policy.policy IS DISTINCT FROM config.auto_replay_policy
       OR config.auto_replay_config_digest IS DISTINCT FROM sha256(config.config)
       OR config.auto_replay_activated_at IS NULL
       OR EXISTS (
          SELECT FROM hookstride_data.delivery_outbox o
          WHERE o.scope_project = p AND o.scope_destination = d AND o.auto_replay_policy IS NOT NULL
       ) THEN RETURN false; END IF;

    SELECT e.id INTO candidate FROM hookstride_data.events e
    JOIN LATERAL (
        SELECT a.outcome, a.failure_type, a.http_status
        FROM hookstride_data.delivery_attempts a WHERE a.event_id = e.id
        ORDER BY a.attempt_number DESC LIMIT 1
    ) latest ON latest.outcome='failed' AND latest.failure_type='receiver_http'
        AND latest.http_status BETWEEN 500 AND 599
    WHERE e.project_id = p AND e.destination_id = d AND e.status = 'failed'
       AND e.replayed_from IS NULL
       AND hookstride_data.versioned_replay_event_funded(p,e.id)
       AND e.recovery_policy = policy.policy
       AND e.created_at >= config.auto_replay_activated_at
       AND e.recovery_due_at <= checked_at
       AND e.recovery_due_at > checked_at - interval '48 hours'
       AND e.recovery_failed_at > checked_at - interval '48 hours'
       AND e.recovery_failed_at <= e.recovery_due_at
       AND greatest(e.recovery_replay_count, (e.recovery_replayed_at IS NOT NULL)::integer) < policy.cap
       AND NOT EXISTS (SELECT FROM hookstride_data.events manual
           WHERE manual.project_id = p AND manual.replayed_from = e.id)
    ORDER BY e.recovery_due_at, e.id LIMIT 1 FOR UPDATE OF e SKIP LOCKED;
    IF NOT FOUND THEN RETURN false; END IF;

    -- Recheck wall-clock eligibility and the manual path after the event lock.
    -- UPDATE and the same-original-ID outbox INSERT are one atomic statement.
    WITH last_attempt AS MATERIALIZED (
        SELECT attempt_number, outcome, failure_type, http_status
        FROM hookstride_data.delivery_attempts WHERE event_id = candidate
        ORDER BY attempt_number DESC LIMIT 1
    ), reserved AS (
        UPDATE hookstride_data.events e
        SET status = 'pending',
            recovery_replay_count = greatest(e.recovery_replay_count, (e.recovery_replayed_at IS NOT NULL)::integer) + 1,
            recovery_replayed_at = clock_timestamp()
        FROM last_attempt a
        WHERE e.id = candidate AND e.project_id = p AND e.destination_id = d AND e.status = 'failed'
          AND a.outcome = 'failed' AND a.failure_type = 'receiver_http' AND a.http_status BETWEEN 500 AND 599
          AND e.recovery_failed_at > clock_timestamp() - interval '48 hours'
          AND least(policy.expires_at, config.expires_at, auth.config_expires_at) > clock_timestamp()
          AND hookstride_data.replay_grant_valid(p)
          AND hookstride_data.versioned_replay_worker_allowed(p)
          AND hookstride_data.versioned_replay_policy_allowed(p,NULL,policy.cap,true)
          AND hookstride_data.versioned_replay_event_funded(p,e.id)
          AND NOT EXISTS (SELECT FROM hookstride_data.events manual
              WHERE manual.project_id = p AND manual.replayed_from = e.id)
        RETURNING e.id, e.project_id, e.destination_id, e.recovery_snapshot, e.recovery_policy, a.attempt_number
    )
    INSERT INTO hookstride_data.delivery_outbox
      (event_id, scope_project, scope_destination, completed_attempts, available_at, payload_contract_snapshot, auto_replay_policy)
    SELECT id, project_id, destination_id, attempt_number, clock_timestamp(),
           recovery_snapshot, recovery_policy FROM reserved;
    RETURN FOUND;
END;
$reservation$;

-- The trusted projector must issue entries only for a currently entitled Team
-- scheduled_sweeps destination and withdraw them transactionally on downgrade.
-- No current caller or worker gets privileges from this experimental DDL.
REVOKE ALL ON FUNCTION hookstride_data.reserve_scheduled_replay(uuid, uuid) FROM PUBLIC;

-- Deliberately not installed automatically. Requires the prototype reservation
-- schema. A scheduler gets only destination IDs, never event or config data.

CREATE OR REPLACE FUNCTION hookstride_data.due_scheduled_replay_destinations(p uuid, batch integer)
RETURNS TABLE(destination_id uuid)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog
AS $function$
    SELECT c.destination_id
    FROM hookstride_data.projects scope
    JOIN hookstride_data.scheduled_replay_projection c ON c.project_id = scope.id
    JOIN hookstride_data.destination_delivery live ON
         (live.project_id, live.destination_id) = (c.project_id, c.destination_id)
    JOIN hookstride_data.destinations target ON
         (target.project_id, target.id) = (c.project_id, c.destination_id)
    JOIN LATERAL (
        SELECT e.recovery_due_at, e.id
        FROM hookstride_data.events e
        JOIN LATERAL (
            SELECT a.outcome, a.failure_type, a.http_status
            FROM hookstride_data.delivery_attempts a WHERE a.event_id = e.id
            ORDER BY a.attempt_number DESC LIMIT 1
        ) a ON a.outcome = 'failed' AND a.failure_type = 'receiver_http'
            AND a.http_status BETWEEN 500 AND 599
        WHERE e.project_id = c.project_id AND e.destination_id = c.destination_id
          AND e.status = 'failed' AND e.replayed_from IS NULL AND e.recovery_policy = c.policy
          AND hookstride_data.versioned_replay_event_funded(scope.id,e.id)
          AND e.recovery_due_at <= statement_timestamp()
          AND e.recovery_due_at > statement_timestamp() - interval '48 hours'
          AND e.recovery_failed_at > statement_timestamp() - interval '48 hours'
          AND e.recovery_failed_at <= e.recovery_due_at
          AND e.created_at >= live.auto_replay_activated_at
          AND greatest(e.recovery_replay_count, (e.recovery_replayed_at IS NOT NULL)::integer) < c.cap
          AND NOT EXISTS (SELECT FROM hookstride_data.events manual
              WHERE manual.project_id = scope.id AND manual.replayed_from = e.id)
        ORDER BY e.recovery_due_at, e.id LIMIT 1
    ) candidate ON true
    WHERE scope.id = p AND batch BETWEEN 1 AND 8 AND scope.active AND target.active
      AND scope.environment = 'production' AND target.transport='http'
      AND hookstride_data.replay_grant_valid(scope.id)
      AND hookstride_data.versioned_replay_worker_allowed(scope.id)
      AND hookstride_data.versioned_replay_policy_allowed(scope.id,NULL,c.cap,true)
      AND scope.delivery_authority_login = session_user::regrole::oid
      AND current_setting('hookstride.delivery_epoch', true) = scope.delivery_authority_epoch::text
      AND c.generation = scope.config_generation AND c.epoch = scope.delivery_authority_epoch
      AND c.expires_at > statement_timestamp() AND live.expires_at > statement_timestamp()
      AND scope.config_expires_at > statement_timestamp()
      AND c.policy = live.auto_replay_policy AND live.auto_replay_config_digest = sha256(live.config)
      AND NOT EXISTS (SELECT FROM hookstride_data.delivery_outbox o
          WHERE o.scope_project = scope.id AND o.scope_destination = c.destination_id
            AND o.auto_replay_policy IS NOT NULL)
    ORDER BY candidate.recovery_due_at, candidate.id, c.destination_id
    LIMIT CASE WHEN batch BETWEEN 1 AND 8 THEN batch ELSE 0 END
$function$;
REVOKE ALL ON FUNCTION hookstride_data.due_scheduled_replay_destinations(uuid, integer) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.advance_lease_replay(finishing_event uuid, finishing_lease uuid, retry_after_seconds integer)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $recovery$
DECLARE
    job hookstride_data.delivery_outbox%ROWTYPE;
    a hookstride_data.projects%ROWTYPE;
    m hookstride_data.destination_delivery%ROWTYPE;
    policy hookstride_data.recovery_replay_projection%ROWTYPE;
    attempt hookstride_data.delivery_attempts%ROWTYPE;
    source uuid;
    at_time timestamptz;
    scheduled_policy boolean:=false;
BEGIN
    SELECT * INTO job FROM hookstride_data.delivery_outbox
    WHERE event_id = finishing_event AND lease_token = finishing_lease FOR UPDATE;
    IF NOT FOUND OR job.available_at <= clock_timestamp() THEN RETURN false; END IF;
    SELECT * INTO a FROM hookstride_data.projects WHERE id = job.scope_project FOR SHARE;
    IF NOT FOUND OR NOT a.active OR a.environment IS DISTINCT FROM 'production'
       OR a.config_expires_at IS NULL OR a.config_expires_at <= clock_timestamp()
       OR a.delivery_authority_epoch <= 0
       OR a.delivery_authority_login IS DISTINCT FROM session_user::regrole::oid
       OR current_setting('hookstride.delivery_epoch', true) IS DISTINCT FROM a.delivery_authority_epoch::text
       OR NOT hookstride_data.replay_grant_valid(a.id)
       OR NOT hookstride_data.versioned_replay_worker_allowed(a.id)
       OR NOT hookstride_data.versioned_replay_event_funded(a.id,finishing_event) THEN
        RETURN false;
    END IF;
    SELECT * INTO attempt FROM hookstride_data.delivery_attempts
    WHERE event_id = finishing_event AND attempt_number = job.completed_attempts + 1
       AND finished_at > job.available_at - interval '30 seconds';
    IF NOT FOUND OR attempt.http_status IS NULL OR NOT (
        (attempt.outcome = 'delivered' AND attempt.http_status BETWEEN 200 AND 299)
        OR (attempt.outcome = 'failed' AND attempt.failure_type = 'receiver_http' AND attempt.http_status BETWEEN 500 AND 599)
    ) THEN RETURN false; END IF;

    SELECT live.* INTO m FROM hookstride_data.destination_delivery live
    JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(live.project_id,live.destination_id)
    WHERE live.project_id=job.scope_project AND live.destination_id=job.scope_destination
        AND d.active AND d.transport = 'http' FOR UPDATE OF live;
    IF NOT FOUND THEN RETURN false; END IF;
    SELECT * INTO policy FROM hookstride_data.recovery_replay_projection
    WHERE project_id=job.scope_project AND destination_id=job.scope_destination FOR SHARE;
    IF NOT FOUND AND attempt.outcome = 'failed' THEN
        scheduled_policy:=true;
        SELECT q.project_id,q.destination_id,q.generation,q.epoch,q.policy,
          coalesce(hookstride_data.versioned_replay_current_plan(a.id),'team'),q.cap,q.expires_at
        INTO policy FROM hookstride_data.scheduled_replay_projection q
        WHERE q.project_id=job.scope_project AND q.destination_id=job.scope_destination FOR SHARE;
    END IF;
    IF NOT FOUND OR NOT hookstride_data.versioned_replay_policy_allowed(a.id,policy.plan,policy.cap,scheduled_policy)
    THEN RETURN false; END IF;
    at_time := clock_timestamp();
    IF policy.generation IS DISTINCT FROM a.config_generation
       OR policy.epoch IS DISTINCT FROM a.delivery_authority_epoch
       OR policy.policy IS DISTINCT FROM m.auto_replay_policy
       OR m.auto_replay_config_digest IS DISTINCT FROM sha256(m.config)
       OR m.auto_replay_activated_at IS NULL
       OR least(job.available_at,a.config_expires_at,m.expires_at,policy.expires_at) <= at_time THEN
        RETURN false;
    END IF;

    IF attempt.outcome = 'failed' THEN
        -- The first failure anchors the window. Later automatic 5xx results
        -- update eligibility without reopening a longer window.
        UPDATE hookstride_data.events e
        SET recovery_policy=policy.policy,
            recovery_snapshot=CASE WHEN e.recovery_failed_at IS NULL
                THEN job.payload_contract_snapshot ELSE e.recovery_snapshot END,
            recovery_failed_at=coalesce(e.recovery_failed_at, at_time),
            recovery_due_at=at_time + make_interval(secs => greatest(10,
                least(coalesce(retry_after_seconds, 0), 3600),
                10 * (1 << least(e.recovery_replay_count, 6))))
        WHERE e.id=finishing_event AND e.project_id=job.scope_project AND e.destination_id=job.scope_destination
          AND hookstride_data.replay_grant_valid(a.id)
          AND hookstride_data.versioned_replay_worker_allowed(a.id)
          AND hookstride_data.versioned_replay_policy_allowed(a.id,policy.plan,policy.cap,scheduled_policy)
          AND hookstride_data.versioned_replay_event_funded(a.id,e.id)
          AND e.replayed_from IS NULL AND e.created_at >= m.auto_replay_activated_at
          AND greatest(e.recovery_replay_count, (e.recovery_replayed_at IS NOT NULL)::integer) < policy.cap
          AND ((e.recovery_failed_at IS NULL AND job.auto_replay_policy IS NULL)
              OR (e.recovery_policy=policy.policy AND job.auto_replay_policy=policy.policy
                  AND e.recovery_failed_at > at_time - interval '48 hours'));
        RETURN FOUND;
    END IF;

    IF EXISTS (SELECT FROM hookstride_data.delivery_outbox o
        WHERE o.scope_project=job.scope_project AND o.scope_destination=job.scope_destination
          AND o.auto_replay_policy IS NOT NULL AND o.event_id<>finishing_event) THEN RETURN false; END IF;

    SELECT e.id INTO source FROM hookstride_data.events e
    JOIN LATERAL (
        SELECT h.outcome, h.failure_type, h.http_status, h.finished_at
        FROM hookstride_data.delivery_attempts h WHERE h.event_id=e.id
        ORDER BY h.attempt_number DESC LIMIT 1
    ) last_result ON last_result.outcome='failed' AND last_result.failure_type='receiver_http'
        AND last_result.http_status BETWEEN 500 AND 599
        AND last_result.finished_at < job.available_at - interval '30 seconds'
    WHERE e.project_id=job.scope_project AND e.destination_id=job.scope_destination
      AND e.id<>finishing_event AND e.status='failed' AND e.replayed_from IS NULL
      AND hookstride_data.versioned_replay_event_funded(a.id,e.id)
      AND e.created_at >= m.auto_replay_activated_at AND e.recovery_policy=policy.policy
      AND e.recovery_due_at <= at_time AND e.recovery_failed_at > at_time - interval '48 hours'
      AND e.recovery_failed_at < job.available_at - interval '30 seconds'
      AND greatest(e.recovery_replay_count, (e.recovery_replayed_at IS NOT NULL)::integer) < policy.cap
      AND NOT EXISTS (SELECT FROM hookstride_data.events manual
          WHERE manual.project_id=e.project_id AND manual.replayed_from=e.id)
    ORDER BY e.recovery_due_at,e.id LIMIT 1 FOR UPDATE OF e SKIP LOCKED;
    IF NOT FOUND THEN RETURN false; END IF;
    WITH reserved AS (
        UPDATE hookstride_data.events e
        SET status='pending', recovery_replayed_at=clock_timestamp(),
            recovery_replay_count=greatest(e.recovery_replay_count,(e.recovery_replayed_at IS NOT NULL)::integer)+1
        WHERE e.id=source AND e.project_id=job.scope_project AND e.destination_id=job.scope_destination
          AND e.status='failed'
          AND e.recovery_failed_at > clock_timestamp() - interval '48 hours'
          AND least(job.available_at,a.config_expires_at,m.expires_at,policy.expires_at) > clock_timestamp()
          AND hookstride_data.replay_grant_valid(a.id)
          AND hookstride_data.versioned_replay_worker_allowed(a.id)
          AND hookstride_data.versioned_replay_policy_allowed(a.id,policy.plan,policy.cap,scheduled_policy)
          AND hookstride_data.versioned_replay_event_funded(a.id,e.id)
          AND NOT EXISTS (SELECT FROM hookstride_data.events manual
              WHERE manual.project_id=e.project_id AND manual.replayed_from=e.id)
        RETURNING e.id,e.project_id,e.destination_id,e.recovery_snapshot,e.recovery_policy
    )
    INSERT INTO hookstride_data.delivery_outbox
      (event_id,scope_project,scope_destination,completed_attempts,available_at,payload_contract_snapshot,auto_replay_policy)
    SELECT id,project_id,destination_id,
           (SELECT max(attempt_number) FROM hookstride_data.delivery_attempts WHERE event_id=reserved.id),
           clock_timestamp()+interval '10 seconds',recovery_snapshot,recovery_policy
    FROM reserved;
    RETURN FOUND;
END;
$recovery$;
REVOKE ALL ON FUNCTION hookstride_data.advance_lease_replay(uuid,uuid,integer) FROM PUBLIC;

-- Dormant publisher entry point, never included in runtime bootstrap.

CREATE OR REPLACE FUNCTION hookstride_data.publish_scheduled_replay(p uuid, generation bigint, snapshot jsonb)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $publisher$
DECLARE
    a hookstride_data.projects%ROWTYPE;
    rows bigint;
BEGIN
    SELECT * INTO a FROM hookstride_data.projects WHERE id = p FOR UPDATE;
    IF NOT FOUND OR a.delivery_publisher_login IS NULL
       OR a.delivery_publisher_login IS DISTINCT FROM session_user::regrole::oid
       OR a.delivery_authority_login IS NULL
       OR a.delivery_authority_login = a.delivery_publisher_login
       OR a.delivery_authority_epoch <= 0
       OR a.config_generation IS DISTINCT FROM generation
       OR a.environment IS DISTINCT FROM 'production' OR NOT a.active
       OR a.config_expires_at IS NULL OR a.config_expires_at <= clock_timestamp()
       OR NOT hookstride_data.versioned_replay_publisher_allowed(a.id)
       OR (NOT hookstride_data.replay_grant_valid(a.id) AND
         (snapshot IS DISTINCT FROM '[]'::jsonb OR
          hookstride_data.versioned_replay_route_kind(a.id) IS DISTINCT FROM 'versioned')) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Scheduled replay publication authority unavailable';
    END IF;
    IF jsonb_typeof(snapshot) IS DISTINCT FROM 'array' THEN
        RAISE invalid_parameter_value USING MESSAGE = 'Expected a complete scheduled replay snapshot';
    END IF;
    rows := jsonb_array_length(snapshot);
    IF rows > 256 OR (SELECT count(DISTINCT item.destination_id)
        FROM jsonb_to_recordset(snapshot) AS item(destination_id uuid)) <> rows THEN
        RAISE invalid_parameter_value USING MESSAGE = 'Invalid scheduled replay snapshot scope';
    END IF;
    -- Serialize withdrawal and renewal with reservations by holding project
    -- authority first. Any invalid row rolls back both DELETE and INSERT.
    DELETE FROM hookstride_data.scheduled_replay_projection WHERE project_id = p;
    INSERT INTO hookstride_data.scheduled_replay_projection
      (project_id, destination_id, generation, epoch, policy, cap, expires_at)
    SELECT p, item.destination_id, generation, a.delivery_authority_epoch,
           m.auto_replay_policy, item.cap, least(a.config_expires_at, m.expires_at)
    FROM jsonb_to_recordset(snapshot) AS item(destination_id uuid, policy text, cap smallint)
    JOIN hookstride_data.destination_delivery m ON (m.project_id, m.destination_id) = (p, item.destination_id)
    JOIN hookstride_data.destinations d ON (d.project_id, d.id) = (p, item.destination_id)
    WHERE d.active AND d.transport = 'http' AND item.cap BETWEEN 1 AND 10
      AND hookstride_data.versioned_replay_policy_allowed(a.id,NULL,item.cap,true)
      AND m.expires_at > clock_timestamp() AND m.auto_replay_activated_at IS NOT NULL
      AND m.auto_replay_config_digest = sha256(m.config)
      AND item.policy = encode(m.auto_replay_policy, 'hex');
    IF (SELECT count(*) FROM hookstride_data.scheduled_replay_projection WHERE project_id = p) <> rows THEN
        RAISE invalid_parameter_value USING MESSAGE = 'Scheduled policy no longer matches the destination snapshot';
    END IF;
END;
$publisher$;
REVOKE ALL ON FUNCTION hookstride_data.publish_scheduled_replay(uuid, bigint, jsonb) FROM PUBLIC;

-- Dormant publisher entry point, never included in runtime bootstrap.

CREATE OR REPLACE FUNCTION hookstride_data.publish_recovery_replay(p uuid, generation bigint, snapshot jsonb)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $publisher$
DECLARE
    a hookstride_data.projects%ROWTYPE;
    rows bigint;
BEGIN
    SELECT * INTO a FROM hookstride_data.projects WHERE id = p FOR UPDATE;
    IF NOT FOUND OR a.delivery_publisher_login IS NULL
       OR a.delivery_publisher_login IS DISTINCT FROM session_user::regrole::oid
       OR a.delivery_authority_login IS NULL
       OR a.delivery_authority_login = a.delivery_publisher_login
       OR a.delivery_authority_epoch <= 0
       OR a.config_generation IS DISTINCT FROM generation
       OR a.environment IS DISTINCT FROM 'production' OR NOT a.active
       OR a.config_expires_at IS NULL OR a.config_expires_at <= clock_timestamp()
       OR NOT hookstride_data.versioned_replay_publisher_allowed(a.id)
       OR (NOT hookstride_data.replay_grant_valid(a.id) AND
         (snapshot IS DISTINCT FROM '[]'::jsonb OR
          hookstride_data.versioned_replay_route_kind(a.id) IS DISTINCT FROM 'versioned')) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Recovery replay publication authority unavailable';
    END IF;
    IF jsonb_typeof(snapshot) IS DISTINCT FROM 'array' THEN
        RAISE invalid_parameter_value USING MESSAGE = 'Expected a complete recovery replay snapshot';
    END IF;
    rows := jsonb_array_length(snapshot);
    IF rows > 256 OR (SELECT count(DISTINCT item.destination_id)
        FROM jsonb_to_recordset(snapshot) AS item(destination_id uuid)) <> rows THEN
        RAISE invalid_parameter_value USING MESSAGE = 'Invalid recovery replay snapshot scope';
    END IF;
    -- Serialize withdrawal and renewal with reservations by holding project
    -- authority first. Any invalid row rolls back both DELETE and INSERT.
    DELETE FROM hookstride_data.recovery_replay_projection WHERE project_id = p;
    INSERT INTO hookstride_data.recovery_replay_projection
      (project_id, destination_id, generation, epoch, policy, plan, cap, expires_at)
    SELECT p, item.destination_id, generation, a.delivery_authority_epoch,
           m.auto_replay_policy, item.plan, item.cap, least(a.config_expires_at, m.expires_at)
    FROM jsonb_to_recordset(snapshot) AS item(destination_id uuid, policy text, plan text, cap smallint)
    JOIN hookstride_data.destination_delivery m ON (m.project_id, m.destination_id) = (p, item.destination_id)
    JOIN hookstride_data.destinations d ON (d.project_id, d.id) = (p, item.destination_id)
    WHERE d.active AND d.transport = 'http' AND ((item.plan='flex' AND item.cap BETWEEN 1 AND 3)
        OR (item.plan IN('team','custom') AND item.cap BETWEEN 1 AND 10))
      AND hookstride_data.versioned_replay_policy_allowed(a.id,item.plan,item.cap,false)
      AND m.expires_at > clock_timestamp() AND m.auto_replay_activated_at IS NOT NULL
      AND m.auto_replay_config_digest = sha256(m.config)
      AND item.policy = encode(m.auto_replay_policy, 'hex');
    IF (SELECT count(*) FROM hookstride_data.recovery_replay_projection WHERE project_id = p) <> rows THEN
        RAISE invalid_parameter_value USING MESSAGE = 'Recovery policy no longer matches the destination snapshot';
    END IF;
END;
$publisher$;
REVOKE ALL ON FUNCTION hookstride_data.publish_recovery_replay(uuid, bigint, jsonb) FROM PUBLIC;

CREATE TABLE IF NOT EXISTS hookstride_data.staging_replay_worker_receipt (
 login_oid oid NOT NULL, epoch bigint NOT NULL CHECK(epoch>0),
 expires_at timestamptz NOT NULL CHECK(isfinite(expires_at)), PRIMARY KEY(login_oid,epoch)
);
REVOKE ALL ON TABLE hookstride_data.staging_replay_worker_receipt FROM PUBLIC;
CREATE FUNCTION hookstride_data.legacy_staging_replay_dispatch_allowed(finishing_event uuid, finishing_lease uuid)
RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog
AS $dispatch$
    SELECT current_database()='hookstride_go_staging'
       AND session_user='hookstride_go_fleet_worker'
       AND EXISTS (
        SELECT FROM hookstride_data.delivery_outbox o
        JOIN hookstride_data.events e ON (e.project_id,e.destination_id,e.id)=
            (o.scope_project,o.scope_destination,o.event_id)
        JOIN hookstride_data.projects p ON p.id=o.scope_project
        JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(o.scope_project,o.scope_destination)
        JOIN hookstride_data.destination_delivery m ON (m.project_id,m.destination_id)=(d.project_id,d.id)
        JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
        JOIN hookstride_data.workspace_intake_grants g
          ON (g.workspace_id,g.allocation_id,g.allocation_epoch)=
             (w.workspace_id,p.delivery_authority_allocation_id,p.delivery_authority_grant_epoch)
        JOIN hookstride_data.workspace_intake_grant_projects gp
          ON (gp.allocation_id,gp.project_id)=(g.allocation_id,p.id)
        JOIN hookstride_data.staging_replay_worker_receipt r
          ON (r.login_oid,r.epoch)=(p.delivery_authority_login,p.delivery_authority_epoch)
        JOIN (
          SELECT project_id,destination_id,generation,epoch,policy,cap,expires_at
            FROM hookstride_data.scheduled_replay_projection
          UNION ALL
          SELECT project_id,destination_id,generation,epoch,policy,cap,expires_at
            FROM hookstride_data.recovery_replay_projection
        ) policy ON (policy.project_id,policy.destination_id)=(o.scope_project,o.scope_destination)
        WHERE o.event_id=finishing_event AND o.lease_token=finishing_lease
          AND e.status='delivering' AND e.replayed_from IS NULL
          AND p.active AND d.active AND p.config_expires_at>clock_timestamp()
          AND p.environment='production' AND d.transport='http'
          AND p.delivery_authority_login=session_user::regrole::oid
          AND p.delivery_authority_epoch::text=current_setting('hookstride.delivery_epoch',true)
          AND policy.epoch=p.delivery_authority_epoch AND policy.generation=p.config_generation
          AND o.auto_replay_policy=policy.policy AND e.recovery_policy=policy.policy
          AND m.auto_replay_policy=policy.policy AND m.auto_replay_config_digest=sha256(m.config)
          AND m.auto_replay_activated_at IS NOT NULL
          AND e.created_at>=m.auto_replay_activated_at
          AND e.recovery_failed_at>clock_timestamp()-interval '48 hours'
          AND e.recovery_replay_count BETWEEN 1 AND policy.cap
          AND g.sealed_at IS NULL
          AND LEAST(o.available_at,p.config_expires_at,m.expires_at,policy.expires_at,
                    r.expires_at,g.expires_at)>clock_timestamp()
    )
$dispatch$;
REVOKE ALL ON FUNCTION hookstride_data.legacy_staging_replay_dispatch_allowed(uuid,uuid) FROM PUBLIC;


CREATE OR REPLACE FUNCTION hookstride_data.staging_replay_dispatch_allowed(finishing_event uuid, finishing_lease uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $dispatch$
DECLARE tenant uuid; route text;
BEGIN
 SELECT o.scope_project INTO tenant FROM hookstride_data.delivery_outbox o
 WHERE o.event_id=finishing_event AND o.lease_token=finishing_lease;
 IF NOT FOUND THEN RETURN false; END IF;
 route:=hookstride_data.versioned_replay_route_kind(tenant);
 IF route='legacy' THEN RETURN hookstride_data.legacy_staging_replay_dispatch_allowed(finishing_event,finishing_lease); END IF;
 IF route IS DISTINCT FROM 'versioned' OR NOT hookstride_data.versioned_replay_worker_allowed(tenant)
    OR NOT hookstride_data.versioned_replay_event_funded(tenant,finishing_event) THEN RETURN false; END IF;
 RETURN EXISTS(SELECT FROM hookstride_data.delivery_outbox o
   JOIN hookstride_data.events e ON (e.project_id,e.destination_id,e.id)=
      (o.scope_project,o.scope_destination,o.event_id)
   JOIN hookstride_data.projects p ON p.id=o.scope_project
   JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(o.scope_project,o.scope_destination)
   JOIN hookstride_data.destination_delivery m ON (m.project_id,m.destination_id)=(d.project_id,d.id)
   JOIN (SELECT project_id,destination_id,generation,epoch,policy,cap,expires_at,NULL::text AS plan,true AS scheduled
            FROM hookstride_data.scheduled_replay_projection
         UNION ALL
         SELECT project_id,destination_id,generation,epoch,policy,cap,expires_at,plan,false
            FROM hookstride_data.recovery_replay_projection) policy
      ON (policy.project_id,policy.destination_id)=(o.scope_project,o.scope_destination)
   WHERE o.event_id=finishing_event AND o.lease_token=finishing_lease AND o.scope_project=tenant
      AND e.status='delivering' AND e.replayed_from IS NULL AND p.active AND d.active
      AND p.environment='production' AND d.transport='http'
      AND p.delivery_authority_login=session_user::regrole::oid
      AND p.delivery_authority_epoch::text=current_setting('hookstride.delivery_epoch',true)
      AND policy.epoch=p.delivery_authority_epoch AND policy.generation=p.config_generation
      AND o.auto_replay_policy=policy.policy AND e.recovery_policy=policy.policy
      AND m.auto_replay_policy=policy.policy AND m.auto_replay_config_digest=sha256(m.config)
      AND m.auto_replay_activated_at IS NOT NULL AND e.created_at>=m.auto_replay_activated_at
      AND e.recovery_failed_at>clock_timestamp()-interval '48 hours'
      AND e.recovery_replay_count BETWEEN 1 AND policy.cap
      AND least(o.available_at,p.config_expires_at,m.expires_at,policy.expires_at)>clock_timestamp()
      AND hookstride_data.versioned_replay_policy_allowed(tenant,policy.plan,policy.cap,policy.scheduled));
EXCEPTION WHEN lock_not_available OR SQLSTATE 'HSB02' THEN RETURN false;
END;
$dispatch$;
REVOKE ALL ON FUNCTION hookstride_data.staging_replay_dispatch_allowed(uuid,uuid) FROM PUBLIC;

-- Only the actual authenticated worker (never a config publisher or table
-- owner posing as a worker) can renew the operational readback receipt.
CREATE FUNCTION hookstride_data.guard_versioned_replay_worker_receipt()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $receipt$
BEGIN
 IF NEW.login_oid<>session_user::regrole::oid
   OR NOT hookstride_data.versioned_replay_role_ready('replay_worker')
   OR NEW.epoch::text IS DISTINCT FROM current_setting('hookstride.delivery_epoch',true)
   OR NOT EXISTS(SELECT FROM hookstride_data.versioned_billing_role_commission c
       WHERE c.kind='replay_worker' AND c.login_oid=NEW.login_oid AND c.target_id=NEW.target_id
         AND c.runtime_manifest_digest=NEW.runtime_manifest_digest
         AND NEW.expires_at>clock_timestamp() AND NEW.expires_at<=c.commissioning_until
         AND NEW.expires_at<=clock_timestamp()+interval '90 seconds')
 THEN RAISE insufficient_privilege USING MESSAGE='versioned replay receipt authority unavailable'; END IF;
 RETURN NEW;
END;
$receipt$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_replay_worker_receipt() FROM PUBLIC;
CREATE TRIGGER guard_versioned_replay_worker_receipt BEFORE INSERT OR UPDATE
 ON hookstride_data.versioned_replay_worker_receipt FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_versioned_replay_worker_receipt();


CREATE FUNCTION hookstride_data.versioned_replay_current_until(tenant uuid)
RETURNS timestamptz LANGUAGE plpgsql SET search_path=pg_catalog AS $until$
DECLARE selected text; owner_id uuid; target uuid; manifest text; until_at timestamptz;
BEGIN
 selected:=hookstride_data.versioned_replay_current_plan(tenant);
 IF selected IS NULL THEN RETURN NULL; END IF;
 SELECT b.workspace_id,p.versioned_billing_target_id,c.runtime_manifest_digest
 INTO owner_id,target,manifest FROM hookstride_data.projects p
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
 JOIN hookstride_data.versioned_billing_connection_pin c ON c.singleton AND c.target_id=p.versioned_billing_target_id
 WHERE p.id=tenant;
 IF selected='custom' THEN
   EXECUTE 'SELECT least(g.authority_until,g.ends_at) FROM hookstride_data.custom_period_grants g
       JOIN hookstride_data.custom_period_current_projects s ON s.period_id=g.period_id
          AND s.workspace_id=g.workspace_id AND s.project_id=$3
       WHERE g.workspace_id=$1 AND g.target_id=$2 AND g.runtime_manifest_digest=$4
         AND g.sealed_at IS NULL AND g.authority_until>clock_timestamp()'
    INTO until_at USING owner_id,target,tenant,manifest;
 ELSE
   SELECT min(least(l.authority_until,l.period_ends_at)) INTO until_at
   FROM hookstride_data.event_plan_meter_lots l
   JOIN hookstride_data.event_plan_meter_current_projects s ON s.lot_id=l.lot_id
     AND s.workspace_id=l.workspace_id AND s.project_id=tenant
   WHERE l.workspace_id=owner_id AND l.target_id=target AND l.kind=selected
     AND l.runtime_manifest_digest=manifest AND l.sealed_at IS NULL
     AND l.authority_until>clock_timestamp() AND (l.period_ends_at IS NULL OR l.period_ends_at>clock_timestamp())
     AND (l.kind='team' OR l.consumed<l.allocated)
     AND hookstride_data.event_plan_meter_source_matches(l)
     AND hookstride_data.event_plan_meter_current_scope_matches(l.lot_id,owner_id,target);
 END IF;
 RETURN until_at;
EXCEPTION WHEN lock_not_available OR SQLSTATE 'HSB02' OR undefined_table OR undefined_column THEN RETURN NULL;
END;
$until$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_replay_current_until(uuid) FROM PUBLIC;

-- Independent source readback after actual publisher and worker transactions.
-- No grant automatically; a future restricted control reader needs exact
-- identity/scope review. This returns only the scoped receipt expiry.
CREATE FUNCTION hookstride_data.versioned_replay_readback(
 tenant uuid,workspace uuid,target uuid,handoff uuid,generation bigint,manifest text,plan text
) RETURNS timestamptz LANGUAGE plpgsql SET search_path=pg_catalog AS $readback$
DECLARE until_at timestamptz; paid_until timestamptz;
BEGIN
 IF hookstride_data.versioned_replay_current_plan(tenant) IS DISTINCT FROM plan THEN RETURN NULL; END IF;
 paid_until:=hookstride_data.versioned_replay_current_until(tenant);
 IF paid_until IS NULL OR paid_until<=clock_timestamp() THEN RETURN NULL; END IF;
 SELECT least(paid_until,p.config_expires_at,r.expires_at,c.commissioning_until) INTO until_at
 FROM hookstride_data.projects p
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=workspace
 JOIN hookstride_data.versioned_replay_worker_receipt r ON r.login_oid=p.delivery_authority_login
    AND r.epoch=p.delivery_authority_epoch AND r.target_id=p.versioned_billing_target_id
 JOIN hookstride_data.versioned_billing_role_commission c ON c.kind='replay_worker'
    AND c.login_oid=r.login_oid AND c.target_id=r.target_id AND c.runtime_manifest_digest=r.runtime_manifest_digest
 WHERE p.id=tenant AND p.versioned_billing_target_id=target AND p.delivery_authority_handoff_epoch=handoff
   AND p.config_generation=generation AND r.runtime_manifest_digest=manifest
   AND least(paid_until,p.config_expires_at,r.expires_at,c.commissioning_until)>clock_timestamp();
 RETURN until_at;
EXCEPTION WHEN lock_not_available OR SQLSTATE 'HSB02' THEN RETURN NULL;
END;
$readback$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_replay_readback(uuid,uuid,uuid,uuid,bigint,text,text) FROM PUBLIC;

DO $acl$
DECLARE table_owner oid; relation oid:='hookstride_data.versioned_replay_worker_receipt'::regclass;
BEGIN
 SELECT nspowner INTO table_owner FROM pg_namespace WHERE nspname='hookstride_data';
 IF current_user<>session_user OR table_owner<>session_user::regrole::oid
 OR (SELECT relowner FROM pg_class WHERE oid=relation)<>table_owner
 OR EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
       WHERE c.oid=relation AND a.grantee<>table_owner)
 OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
       WHERE c.attrelid=relation AND a.grantee<>table_owner)
 OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>table_owner AND NOT r.rolsuper
      AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
      AND (pg_has_role(r.oid,table_owner,'MEMBER')
         OR pg_has_role(r.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
         OR pg_has_role(r.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
         OR has_table_privilege(r.oid,relation,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
         OR has_any_column_privilege(r.oid,relation,'SELECT,INSERT,UPDATE,REFERENCES')))
 OR EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
      WHERE d.defaclrole=table_owner AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
        AND d.defaclobjtype IN('r','f') AND a.grantee<>table_owner)
 THEN RAISE insufficient_privilege USING MESSAGE='versioned replay receipt ACL unavailable'; END IF;
END;
$acl$;
