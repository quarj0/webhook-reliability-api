-- Reuse exact automatic replay publication with a current paid owner
-- witness; worker heartbeat remains independently authenticated. No debit,
-- new event or retry is created by publication.

CREATE FUNCTION hookstride_data.versioned_paid_replay_project_publisher(tenant uuid)
RETURNS oid LANGUAGE plpgsql SET search_path=pg_catalog AS $owner$
DECLARE selected hookstride_data.versioned_paid_owner_projection_witness%ROWTYPE;
BEGIN
 IF current_user<>session_user OR current_user::regrole::oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
 THEN RETURN NULL; END IF;
 SELECT q.* INTO STRICT selected FROM hookstride_data.versioned_paid_owner_projection_witness q
  JOIN hookstride_data.projects p ON p.id=q.project_id AND p.delivery_publisher_login=q.login_oid
 WHERE q.role_kind='replay_publisher' AND q.project_id=tenant AND q.transaction_id=pg_current_xact_id();
 IF hookstride_data.versioned_paid_owner_projection_deadline(
    'replay_publisher',tenant,selected.target_id,selected.runtime_manifest_digest)<=clock_timestamp()
 THEN RETURN NULL; END IF;
 RETURN selected.login_oid;
EXCEPTION WHEN no_data_found OR too_many_rows OR SQLSTATE 'HSB02' THEN RETURN NULL;
END;
$owner$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_paid_replay_project_publisher(uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.publish_scheduled_replay(p uuid, generation bigint, snapshot jsonb)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $publisher$
DECLARE
    a hookstride_data.projects%ROWTYPE;
    rows bigint;
BEGIN
    SELECT * INTO a FROM hookstride_data.projects WHERE id = p FOR UPDATE;
    IF NOT FOUND OR a.delivery_publisher_login IS NULL
       OR a.delivery_publisher_login IS DISTINCT FROM (
         CASE WHEN current_user=session_user AND a.versioned_billing_target_id IS NOT NULL
              THEN hookstride_data.versioned_paid_replay_project_publisher(a.id)
              ELSE session_user::regrole::oid END)
       OR a.delivery_authority_login IS NULL
       OR a.delivery_authority_login = a.delivery_publisher_login
       OR a.delivery_authority_epoch <= 0
       OR a.config_generation IS DISTINCT FROM generation
       OR a.environment IS DISTINCT FROM 'production' OR NOT a.active
       OR a.config_expires_at IS NULL OR a.config_expires_at <= clock_timestamp()
       OR NOT (CASE WHEN current_user=session_user AND a.versioned_billing_target_id IS NOT NULL
           THEN hookstride_data.versioned_paid_replay_project_publisher(a.id) IS NOT NULL
           ELSE hookstride_data.versioned_replay_publisher_allowed(a.id) END)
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

CREATE OR REPLACE FUNCTION hookstride_data.publish_recovery_replay(p uuid, generation bigint, snapshot jsonb)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $publisher$
DECLARE
    a hookstride_data.projects%ROWTYPE;
    rows bigint;
BEGIN
    SELECT * INTO a FROM hookstride_data.projects WHERE id = p FOR UPDATE;
    IF NOT FOUND OR a.delivery_publisher_login IS NULL
       OR a.delivery_publisher_login IS DISTINCT FROM (
         CASE WHEN current_user=session_user AND a.versioned_billing_target_id IS NOT NULL
              THEN hookstride_data.versioned_paid_replay_project_publisher(a.id)
              ELSE session_user::regrole::oid END)
       OR a.delivery_authority_login IS NULL
       OR a.delivery_authority_login = a.delivery_publisher_login
       OR a.delivery_authority_epoch <= 0
       OR a.config_generation IS DISTINCT FROM generation
       OR a.environment IS DISTINCT FROM 'production' OR NOT a.active
       OR a.config_expires_at IS NULL OR a.config_expires_at <= clock_timestamp()
       OR NOT (CASE WHEN current_user=session_user AND a.versioned_billing_target_id IS NOT NULL
           THEN hookstride_data.versioned_paid_replay_project_publisher(a.id) IS NOT NULL
           ELSE hookstride_data.versioned_replay_publisher_allowed(a.id) END)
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

CREATE FUNCTION hookstride_data.versioned_paid_replay_snapshot(
 tenant uuid,requested_workspace uuid,requested_target uuid,requested_manifest text)
RETURNS TABLE(plan text,generation bigint,epoch bigint,handoff uuid,scheduled jsonb,recovery jsonb,verified_until timestamptz)
LANGUAGE plpgsql SET search_path=pg_catalog AS $snapshot$
DECLARE p hookstride_data.projects%ROWTYPE; selected_plan text; cap smallint;
        expected integer; actual integer; a jsonb; b jsonb; deadline timestamptz; delivery_until timestamptz;
BEGIN
 SELECT target.* INTO STRICT p FROM hookstride_data.projects target
 JOIN public.webhooks_project s ON s.id=target.id AND s.account_id=requested_workspace
 JOIN public.webhooks_account account ON account.id=s.account_id AND account.is_active
 JOIN hookstride_data.workspace_intake_projects r ON r.project_id=target.id AND r.workspace_id=s.account_id
 WHERE target.id=tenant AND s.is_active AND target.active
   AND s.environment='production' AND target.environment='production'
   AND target.versioned_billing_target_id=requested_target AND target.versioned_delivery_target_id=requested_target
   AND target.delivery_authority_handoff_epoch=s.django_admission_epoch AND target.config_expires_at>clock_timestamp()
 FOR SHARE OF target,s,account,r NOWAIT;
 IF hookstride_data.versioned_delivery_configuration_fresh(tenant,false) IS NOT TRUE
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid replay source not ready'; END IF;
 selected_plan:=hookstride_data.versioned_replay_current_plan(tenant);
 IF selected_plan NOT IN('flex','team','custom') OR selected_plan IS NULL
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid replay plan not ready'; END IF;
 cap:=CASE WHEN selected_plan='flex' THEN 3 ELSE 10 END;
 PERFORM 1 FROM public.webhooks_endpoint e WHERE e.project_id=tenant AND e.is_active
   ORDER BY e.id FOR SHARE NOWAIT;
 SELECT count(*) INTO expected FROM public.webhooks_endpoint e
 WHERE e.project_id=tenant AND e.is_active AND e.transport='http'
   AND e.auto_replay_preference IS DISTINCT FROM false AND e.auto_replay_epoch IS NOT NULL
   AND e.auto_replay_max_replays BETWEEN 1 AND cap
   AND (e.auto_replay_trigger='successful_delivery'
      OR (selected_plan IN('team','custom') AND e.auto_replay_trigger='scheduled_sweeps'));
 IF expected>256 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid replay source inventory exceeds bound'; END IF;
 SELECT count(*),min(m.expires_at),
   coalesce(jsonb_agg(jsonb_build_object('destination_id',e.id,'policy',encode(m.auto_replay_policy,'hex'),
     'cap',e.auto_replay_max_replays) ORDER BY e.id) FILTER (WHERE e.auto_replay_trigger='scheduled_sweeps'),'[]'),
   coalesce(jsonb_agg(jsonb_build_object('destination_id',e.id,'policy',encode(m.auto_replay_policy,'hex'),
     'cap',e.auto_replay_max_replays,'plan',selected_plan) ORDER BY e.id)
        FILTER(WHERE e.auto_replay_trigger='successful_delivery'),'[]')
 INTO actual,delivery_until,a,b
 FROM public.webhooks_endpoint e
 JOIN hookstride_data.destinations d ON d.project_id=e.project_id AND d.id=e.id
 JOIN hookstride_data.destination_delivery m ON m.project_id=d.project_id AND m.destination_id=d.id
 WHERE e.project_id=tenant AND e.is_active AND e.transport='http'
   AND e.auto_replay_preference IS DISTINCT FROM false AND e.auto_replay_epoch IS NOT NULL
   AND e.auto_replay_max_replays BETWEEN 1 AND cap AND d.active AND d.transport='http'
   AND (e.auto_replay_trigger='successful_delivery'
      OR (selected_plan IN('team','custom') AND e.auto_replay_trigger='scheduled_sweeps'))
   AND m.auto_replay_policy IS NOT NULL AND octet_length(m.auto_replay_policy)=32
   AND m.auto_replay_config_digest=sha256(m.config) AND m.auto_replay_activated_at IS NOT NULL
   AND m.expires_at>clock_timestamp();
 IF actual<>expected THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid replay target snapshot incomplete'; END IF;
 IF expected>0 THEN
   deadline:=hookstride_data.versioned_replay_readback(tenant,requested_workspace,requested_target,
      p.delivery_authority_handoff_epoch,p.config_generation,requested_manifest,selected_plan);
   deadline:=least(deadline,delivery_until);
   IF deadline IS NULL OR deadline<=clock_timestamp()
     OR NOT EXISTS(SELECT FROM hookstride_data.versioned_billing_role_commission c
         JOIN hookstride_data.versioned_replay_worker_receipt w ON w.login_oid=c.login_oid
           AND w.target_id=c.target_id AND w.runtime_manifest_digest=c.runtime_manifest_digest
         WHERE c.kind='replay_worker' AND c.login_oid=p.delivery_authority_login
           AND c.target_id=requested_target AND c.runtime_manifest_digest=requested_manifest
           AND w.epoch=p.delivery_authority_epoch AND w.expires_at>clock_timestamp()
           AND hookstride_data.versioned_billing_role_readback('replay_worker',c.login_oid,
               c.target_id,c.runtime_manifest_digest,c.commissioning_until))
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid replay actual worker not ready'; END IF;
 END IF;
 RETURN QUERY SELECT selected_plan,p.config_generation,p.delivery_authority_epoch,
  p.delivery_authority_handoff_epoch,a,b,deadline;
EXCEPTION WHEN no_data_found OR too_many_rows OR lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid replay scope unavailable';
END;
$snapshot$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_paid_replay_snapshot(uuid,uuid,uuid,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_paid_replay_scope_ready(
 tenant uuid,requested_workspace uuid,requested_target uuid,requested_manifest text)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $ready$
DECLARE snapshot record; a jsonb; b jsonb;
BEGIN
 SELECT * INTO STRICT snapshot FROM hookstride_data.versioned_paid_replay_snapshot(
   tenant,requested_workspace,requested_target,requested_manifest);
 SELECT coalesce(jsonb_agg(jsonb_build_object('destination_id',q.destination_id,'policy',encode(q.policy,'hex'),
   'cap',q.cap) ORDER BY q.destination_id),'[]') INTO a
 FROM hookstride_data.scheduled_replay_projection q
 WHERE q.project_id=tenant AND q.generation=snapshot.generation AND q.epoch=snapshot.epoch
   AND q.expires_at>clock_timestamp();
 SELECT coalesce(jsonb_agg(jsonb_build_object('destination_id',q.destination_id,'policy',encode(q.policy,'hex'),
   'cap',q.cap,'plan',q.plan) ORDER BY q.destination_id),'[]') INTO b
 FROM hookstride_data.recovery_replay_projection q
 WHERE q.project_id=tenant AND q.generation=snapshot.generation AND q.epoch=snapshot.epoch
   AND q.expires_at>clock_timestamp();
 RETURN a=snapshot.scheduled AND b=snapshot.recovery;
EXCEPTION WHEN no_data_found OR too_many_rows OR lock_not_available OR SQLSTATE 'HSB02' THEN RETURN false;
END;
$ready$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_paid_replay_scope_ready(uuid,uuid,uuid,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.publish_atomic_paid_replay(
 requested_workspace uuid,requested_target uuid,requested_manifest text)
RETURNS integer LANGUAGE plpgsql SET search_path=pg_catalog AS $owner$
DECLARE item record; snapshot record; published integer:=0;
BEGIN
 IF current_user<>session_user OR current_user::regrole::oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
   OR NOT EXISTS(SELECT FROM hookstride_data.versioned_paid_configuration_witness w
     WHERE w.workspace_id=requested_workspace AND w.target_id=requested_target
       AND w.runtime_manifest_digest=requested_manifest AND w.activation_xid=pg_current_xact_id())
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid replay configuration witness unavailable'; END IF;
 FOR item IN SELECT p.id FROM public.webhooks_project s JOIN hookstride_data.projects p ON p.id=s.id
   WHERE s.account_id=requested_workspace AND s.environment='production' AND s.is_active
   ORDER BY p.id FOR SHARE OF s,p NOWAIT LOOP
   SELECT * INTO STRICT snapshot FROM hookstride_data.versioned_paid_replay_snapshot(
     item.id,requested_workspace,requested_target,requested_manifest);
   IF jsonb_array_length(snapshot.scheduled)+jsonb_array_length(snapshot.recovery)>0
      OR EXISTS(SELECT FROM hookstride_data.scheduled_replay_projection q WHERE q.project_id=item.id)
      OR EXISTS(SELECT FROM hookstride_data.recovery_replay_projection q WHERE q.project_id=item.id) THEN
     PERFORM hookstride_data.begin_paid_owner_projection('replay_publisher',item.id,requested_target,requested_manifest);
     PERFORM hookstride_data.publish_scheduled_replay(item.id,snapshot.generation,snapshot.scheduled);
     PERFORM hookstride_data.publish_recovery_replay(item.id,snapshot.generation,snapshot.recovery);
     IF hookstride_data.versioned_paid_replay_scope_ready(
         item.id,requested_workspace,requested_target,requested_manifest) IS NOT TRUE
     THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid replay projection differs'; END IF;
     PERFORM hookstride_data.finish_paid_owner_projection('replay_publisher',item.id,requested_target,requested_manifest);
     published:=published+1;
   END IF;
 END LOOP;
 RETURN published;
END;
$owner$;
REVOKE ALL ON FUNCTION hookstride_data.publish_atomic_paid_replay(uuid,uuid,text) FROM PUBLIC;

-- Final paid clock and funded source/target publication must commit with
-- the exact current delivery configuration and every existing transport.
-- No runtime grant or role is installed here.
CREATE OR REPLACE FUNCTION hookstride_data.versioned_paid_activation_configuration_ready(
 requested_workspace uuid,requested_target uuid,requested_manifest text)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $ready$
DECLARE source_count integer; checked_count integer:=0; source_row record; scoped record;
BEGIN
 IF current_user::regrole::oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
   OR requested_target IS DISTINCT FROM
       (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
   OR hookstride_data.versioned_billing_workspace_source_compatible(requested_workspace) IS NOT TRUE
   OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||requested_workspace::text,0))
 THEN RETURN false; END IF;
 PERFORM 1 FROM public.webhooks_account a WHERE a.id=requested_workspace AND a.is_active FOR SHARE NOWAIT;
 IF NOT FOUND THEN RETURN false; END IF;
 SELECT count(*) INTO source_count FROM (
   SELECT s.id FROM public.webhooks_project s
   WHERE s.account_id=requested_workspace AND s.environment='production' AND s.is_active
   ORDER BY s.id LIMIT 51 FOR SHARE NOWAIT) expected;
 IF source_count NOT BETWEEN 1 AND 50 THEN RETURN false; END IF;
 FOR source_row IN SELECT s.id,s.django_admission_epoch FROM public.webhooks_project s
   WHERE s.account_id=requested_workspace AND s.environment='production' AND s.is_active
   ORDER BY s.id LIMIT 51 FOR SHARE NOWAIT LOOP
   IF NOT EXISTS(SELECT FROM hookstride_data.projects p
      JOIN hookstride_data.workspace_intake_projects b
        ON b.workspace_id=requested_workspace AND b.project_id=p.id
      JOIN hookstride_data.compatible_delivery_logins role ON role.login_oid=p.delivery_authority_login
      WHERE p.id=source_row.id AND p.active AND p.environment='production'
        AND p.versioned_billing_target_id=requested_target
        AND p.versioned_delivery_target_id=requested_target
        AND p.delivery_authority_handoff_epoch=source_row.django_admission_epoch
        AND p.config_generation>0 AND p.config_expires_at>clock_timestamp()
        AND p.delivery_authority_epoch>0
      FOR SHARE OF p,b NOWAIT)
      OR hookstride_data.versioned_delivery_configuration_fresh(source_row.id,false) IS NOT TRUE
   THEN RETURN false; END IF;
   IF hookstride_data.versioned_paid_replay_scope_ready(
        source_row.id,requested_workspace,requested_target,requested_manifest) IS NOT TRUE
   THEN RETURN false; END IF;
   checked_count:=checked_count+1;
   -- Each existing active source/destination must be usable under the new
   -- scope before a paid clock commits. A future publisher retry is not proof.
   FOR scoped IN SELECT id FROM public.ingress_incomingsource r
     WHERE r.project_id=source_row.id AND r.is_active ORDER BY r.id FOR SHARE NOWAIT LOOP
     IF (hookstride_data.event_plan_inbound_scope(
       scoped.id,source_row.id,requested_target,requested_manifest)).source_id IS NULL
     THEN RETURN false; END IF;
   END LOOP;
   FOR scoped IN SELECT id FROM public.webhooks_endpoint e WHERE e.project_id=source_row.id
     AND e.is_active AND e.transport='polling' ORDER BY e.id FOR SHARE NOWAIT LOOP
     PERFORM hookstride_data.assert_event_plan_polling(
       source_row.id,scoped.id,requested_target,requested_manifest,true);
   END LOOP;
   FOR scoped IN SELECT e.id FROM public.destinations_endpointmtlscredential c
     JOIN public.webhooks_endpoint e ON e.id=c.endpoint_id
     WHERE e.project_id=source_row.id AND e.is_active AND c.required_at IS NOT NULL
     FOR SHARE OF c,e NOWAIT LOOP
     IF hookstride_data.versioned_mtls_delivery_current(source_row.id,scoped.id) IS NOT TRUE
     THEN RETURN false; END IF;
   END LOOP;
   FOR scoped IN SELECT c.external_digest,c.certificate_fingerprint FROM public.destinations_inboundmtlscredential c
     WHERE c.project_id=source_row.id AND c.account_id=requested_workspace
       AND c.environment='production' AND c.revoked_at IS NULL
       AND c.expires_at>clock_timestamp() AND c.certificate_expires_at>clock_timestamp()
     FOR SHARE NOWAIT LOOP
     IF NOT EXISTS(SELECT FROM hookstride_data.versioned_mtls_current_binding(
       decode(scoped.external_digest,'hex'),decode(scoped.certificate_fingerprint,'hex'),
       requested_target,requested_manifest))
     THEN RETURN false; END IF;
   END LOOP;
 END LOOP;
 RETURN checked_count=source_count;
EXCEPTION WHEN lock_not_available OR undefined_function OR undefined_table OR SQLSTATE 'HSB02' THEN
 RETURN false;
END;
$ready$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_paid_activation_configuration_ready(uuid,uuid,text) FROM PUBLIC;


DO $acl$
DECLARE owner_oid oid; f oid;
BEGIN
 owner_oid:=current_user::regrole::oid;
 IF current_user<>session_user OR owner_oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
   OR NOT hookstride_data.versioned_paid_owner_projection_private()
 THEN RAISE insufficient_privilege USING MESSAGE='paid replay owner unavailable'; END IF;
 FOREACH f IN ARRAY ARRAY[
   'hookstride_data.versioned_paid_replay_project_publisher(uuid)'::regprocedure::oid,
   'hookstride_data.versioned_paid_replay_snapshot(uuid,uuid,uuid,text)'::regprocedure::oid,
   'hookstride_data.versioned_paid_replay_scope_ready(uuid,uuid,uuid,text)'::regprocedure::oid,
   'hookstride_data.publish_atomic_paid_replay(uuid,uuid,text)'::regprocedure::oid
 ] LOOP
  IF NOT EXISTS(SELECT FROM pg_proc WHERE oid=f AND proowner=owner_oid)
   OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
      WHERE p.oid=f AND a.grantee<>owner_oid)
   OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
      AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
      AND (pg_has_role(r.oid,owner_oid,'MEMBER') OR has_function_privilege(r.oid,f,'EXECUTE')))
  THEN RAISE insufficient_privilege USING MESSAGE='paid replay owner ACL unavailable'; END IF;
 END LOOP;
END;
$acl$;
