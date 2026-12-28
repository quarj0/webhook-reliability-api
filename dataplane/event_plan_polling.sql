-- Review-only versioned polling funding projection. No legacy grant reopening,
-- transport-fence removal, publisher installation or actual grants.
CREATE TABLE hookstride_data.event_plan_polling_projection(
 project_id uuid PRIMARY KEY,
 workspace_id uuid NOT NULL,
 target_id uuid NOT NULL,
 lot_id uuid,
 custom_period_id uuid,
 CHECK(num_nonnulls(lot_id,custom_period_id)=1),
 runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest ~ '^[a-f0-9]{64}$'),
 config_generation bigint NOT NULL CHECK(config_generation>0),
 source_fence_epoch uuid NOT NULL,
 admission_epoch uuid NOT NULL,
 lease_epoch uuid NOT NULL,
 runtime_login_oid oid NOT NULL,
 group_limit smallint NOT NULL CHECK(group_limit IN(1,3,10)),
 expires_at timestamptz NOT NULL CHECK(isfinite(expires_at))
);
REVOKE ALL ON TABLE hookstride_data.event_plan_polling_projection FROM PUBLIC;

-- Durable lineage is not a plan switch. Removing/replacing the short-lived
-- projection cannot reopen old grant authorization for a versioned stream.
ALTER TABLE hookstride_data.projects ADD COLUMN polling_versioned_target_id uuid;
CREATE FUNCTION hookstride_data.guard_polling_versioned_lineage()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $poll$
BEGIN
 IF OLD.polling_versioned_target_id IS NOT NULL
    AND NEW.polling_versioned_target_id IS DISTINCT FROM OLD.polling_versioned_target_id THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='polling funding lineage is immutable';
 END IF;
 RETURN NEW;
END;
$poll$;
REVOKE ALL ON FUNCTION hookstride_data.guard_polling_versioned_lineage() FROM PUBLIC;
CREATE TRIGGER polling_versioned_lineage_guard BEFORE UPDATE ON hookstride_data.projects
 FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_polling_versioned_lineage();
CREATE FUNCTION hookstride_data.stamp_polling_versioned_projection()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $poll$
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||NEW.workspace_id::text,0));
 UPDATE hookstride_data.projects p SET polling_versioned_target_id=NEW.target_id
 WHERE p.id=NEW.project_id AND (p.polling_versioned_target_id IS NULL OR p.polling_versioned_target_id=NEW.target_id);
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='polling funding lineage differs'; END IF;
 RETURN NEW;
END;
$poll$;
REVOKE ALL ON FUNCTION hookstride_data.stamp_polling_versioned_projection() FROM PUBLIC;
CREATE TRIGGER stamp_polling_versioned_projection BEFORE INSERT OR UPDATE
 ON hookstride_data.event_plan_polling_projection FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.stamp_polling_versioned_projection();

CREATE FUNCTION hookstride_data.event_plan_polling_login_exact(caller oid)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $poll$
DECLARE allowed oid[]:=ARRAY[
 'hookstride_data.polling_lease_runtime_ready(uuid)'::regprocedure::oid,
 'hookstride_data.poll_runtime_lease_batch(bytea,uuid,uuid,uuid,integer,integer)'::regprocedure::oid,
 'hookstride_data.poll_runtime_lease_ack(bytea,uuid,uuid,uuid,uuid,bigint)'::regprocedure::oid
];
BEGIN
 RETURN EXISTS(SELECT FROM pg_roles r WHERE r.oid=caller AND rolcanlogin AND NOT rolsuper
   AND NOT rolbypassrls AND NOT rolinherit AND NOT rolcreaterole AND NOT rolcreatedb
   AND NOT rolreplication AND (rolvaliduntil IS NULL OR rolvaliduntil>clock_timestamp()))
 AND NOT pg_has_role(caller,current_user::regrole::oid,'MEMBER')
 AND NOT pg_has_role(caller,'pg_read_all_data'::regrole::oid,'MEMBER')
 AND NOT pg_has_role(caller,'pg_write_all_data'::regrole::oid,'MEMBER')
 AND NOT EXISTS(SELECT FROM pg_auth_members WHERE member=caller OR roleid=caller)
 AND NOT has_database_privilege(caller,current_database(),'CREATE,CONNECT WITH GRANT OPTION,TEMP WITH GRANT OPTION')
 AND NOT EXISTS(SELECT FROM pg_namespace n WHERE n.nspname NOT IN('pg_catalog','information_schema')
     AND n.nspname NOT LIKE 'pg\_%' ESCAPE '\'
     AND has_schema_privilege(caller,n.oid,'CREATE,USAGE WITH GRANT OPTION'))
 AND NOT EXISTS(SELECT FROM unnest(allowed) a(id) JOIN pg_proc f ON f.oid=a.id
   WHERE NOT f.prosecdef OR f.proowner<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
      OR NOT coalesce(f.proconfig @> ARRAY['search_path=pg_catalog'],false)
      OR NOT has_function_privilege(caller,a.id,'EXECUTE')
      OR has_function_privilege(caller,a.id,'EXECUTE WITH GRANT OPTION'))
 AND NOT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
   WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg\_%' ESCAPE '\' AND c.relkind IN('r','p','v','m','f')
       THEN has_table_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
         OR has_any_column_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,REFERENCES') ELSE false END)
 AND NOT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
   WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg\_%' ESCAPE '\' AND c.relkind='S'
       THEN has_sequence_privilege(caller,c.oid,'SELECT,USAGE,UPDATE') ELSE false END)
 AND NOT EXISTS(SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
   WHERE n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg\_%' ESCAPE '\' AND NOT p.oid=ANY(allowed)
     AND ((p.prosecdef AND has_function_privilege(caller,p.oid,'EXECUTE'))
       OR EXISTS(SELECT FROM aclexplode(p.proacl) a WHERE a.grantee=caller)));
END;
$poll$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_polling_login_exact(oid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.assert_event_plan_polling(
 tenant uuid,destination uuid,target uuid,manifest text,new_intake boolean
) RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $poll$
DECLARE q hookstride_data.event_plan_polling_projection%ROWTYPE;
 lot hookstride_data.event_plan_meter_lots%ROWTYPE;
 custom_valid boolean:=false;
BEGIN
 SELECT proj.* INTO q FROM hookstride_data.event_plan_polling_projection proj
 JOIN hookstride_data.projects p ON p.id=proj.project_id
 JOIN public.webhooks_project s ON s.id=p.id AND s.account_id=proj.workspace_id
 JOIN public.webhooks_account a ON a.id=s.account_id
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=proj.workspace_id
 JOIN hookstride_data.destinations d ON d.project_id=p.id AND d.id=destination
 JOIN public.webhooks_endpoint e ON e.project_id=d.project_id AND e.id=d.id
 JOIN hookstride_data.polling_streams stream ON stream.project_id=p.id AND stream.destination_id=d.id
 JOIN hookstride_data.polling_runtime_receipts r ON r.target_id=proj.target_id AND r.login_oid=proj.runtime_login_oid
 WHERE proj.project_id=tenant AND proj.target_id=target AND proj.runtime_manifest_digest=manifest
   AND proj.expires_at>clock_timestamp() AND proj.expires_at<=clock_timestamp()+interval '120 seconds'
   AND target=(SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
   AND p.active AND s.is_active AND a.is_active AND p.environment='production' AND s.environment='production'
   AND p.config_expires_at>clock_timestamp() AND p.config_generation=proj.config_generation
   AND p.polling_versioned_target_id=proj.target_id
   AND s.django_admission_epoch=proj.source_fence_epoch
   AND p.polling_admission_epoch=proj.admission_epoch AND p.polling_lease_epoch=proj.lease_epoch
   AND d.active AND e.is_active AND d.transport='polling' AND e.transport='polling'
   AND stream.consumer_group_limit=proj.group_limit
   AND r.protocol='lease_v1' AND r.expires_at>clock_timestamp()
   AND hookstride_data.event_plan_polling_login_exact(proj.runtime_login_oid)
   AND (new_intake OR (proj.runtime_login_oid=session_user::regrole::oid
          AND current_setting('role',true)='none'))
 FOR SHARE OF proj,p,s,a,b,d,e,stream,r NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling authority unavailable'; END IF;
 IF new_intake AND q.custom_period_id IS NOT NULL THEN
    IF to_regclass('hookstride_data.custom_period_current_projects') IS NULL OR q.group_limit<>10
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom polling scope unavailable'; END IF;
    EXECUTE 'SELECT EXISTS(SELECT FROM hookstride_data.custom_period_grants g
        JOIN hookstride_data.custom_period_current_projects cp ON cp.period_id=g.period_id
          AND cp.workspace_id=g.workspace_id
        WHERE g.period_id=$1 AND g.workspace_id=$2 AND g.target_id=$3 AND g.runtime_manifest_digest=$4
          AND cp.project_id=$5 AND g.published_at=g.starts_at AND g.sealed_at IS NULL
          AND g.starts_at<=clock_timestamp() AND g.ends_at>clock_timestamp() AND g.authority_until>clock_timestamp()
          AND hookstride_data.custom_scope_paid_source(g.period_id,g.workspace_id,g.target_id,g.runtime_manifest_digest)
        FOR SHARE OF g,cp NOWAIT)'
    INTO custom_valid USING q.custom_period_id,q.workspace_id,q.target_id,q.runtime_manifest_digest,tenant;
    IF NOT custom_valid THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom polling funding unavailable'; END IF;
 ELSIF new_intake THEN
    SELECT l.* INTO lot FROM hookstride_data.event_plan_meter_lots l
    JOIN hookstride_data.event_plan_meter_current_projects b ON b.lot_id=l.lot_id AND b.workspace_id=l.workspace_id
    WHERE l.lot_id=q.lot_id AND l.workspace_id=q.workspace_id AND l.target_id=q.target_id
      AND l.runtime_manifest_digest=q.runtime_manifest_digest AND b.project_id=tenant
      AND l.policy='payload-64kib-v1' AND l.published_at=l.activated_at AND l.activated_at<=clock_timestamp()
      AND l.sealed_at IS NULL AND l.authority_until>clock_timestamp()
      AND (l.period_ends_at IS NULL OR l.period_ends_at>clock_timestamp())
      AND q.group_limit=hookstride_data.event_plan_effective_project_limit(q.workspace_id,q.target_id)
    FOR SHARE OF l,b NOWAIT;
    IF NOT FOUND OR NOT hookstride_data.event_plan_meter_source_matches(lot)
      OR NOT hookstride_data.event_plan_meter_current_scope_matches(lot.lot_id,q.workspace_id,q.target_id)
      OR hookstride_data.event_plan_meter_conflicting_grant(q.workspace_id)
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling funding unavailable'; END IF;
 END IF;
 -- Reading an already funded retained position does not consume a second
 -- credit or require unspent balance; exact scope/lease readiness remains.
END;
$poll$;
REVOKE ALL ON FUNCTION hookstride_data.assert_event_plan_polling(uuid,uuid,uuid,text,boolean) FROM PUBLIC;

-- Reuse existing real lease and acknowledgement operations. Legacy projects
-- retain the exact existing authorization path; the versioned projection
-- additionally requires its own current scoped runtime/epoch proof.
CREATE OR REPLACE FUNCTION hookstride_data.assert_commissioned_polling_runtime(
 key_digest bytea,target_project uuid,target_destination uuid,target_consumer uuid,operation text
) RETURNS void LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
DECLARE q hookstride_data.event_plan_polling_projection%ROWTYPE;
BEGIN
 PERFORM hookstride_data.assert_polling_runtime_login();
 PERFORM hookstride_data.authorize_polling_consumer(
   key_digest,target_project,target_destination,target_consumer,operation);
 SELECT * INTO q FROM hookstride_data.event_plan_polling_projection WHERE project_id=target_project;
 IF FOUND THEN
   PERFORM hookstride_data.assert_event_plan_polling(
       target_project,target_destination,q.target_id,q.runtime_manifest_digest,false);
   RETURN;
 END IF;
 IF EXISTS(SELECT FROM hookstride_data.projects WHERE id=target_project AND polling_versioned_target_id IS NOT NULL)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling projection unavailable'; END IF;
 PERFORM 1 FROM hookstride_data.projects p JOIN hookstride_data.destinations d ON d.project_id=p.id
 WHERE p.id=target_project AND p.active AND p.environment='production'
   AND p.polling_admission_epoch IS NOT NULL AND p.config_expires_at>clock_timestamp()
   AND d.id=target_destination AND d.active AND d.transport='polling'
 FOR SHARE OF p,d;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSP03',MESSAGE='invalid polling credential'; END IF;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.assert_commissioned_polling_runtime(bytea,uuid,uuid,uuid,text) FROM PUBLIC;

-- Exact existing leased read and acknowledgement with a final versioned
-- authority recheck after any blocking claim/cursor work. No new grants.
CREATE OR REPLACE FUNCTION hookstride_data.poll_runtime_lease_batch(
    key_digest bytea,target_project uuid,target_destination uuid,target_consumer uuid,
    batch_limit integer,max_bytes integer
) RETURNS TABLE(
    item_position bigint,item_event_id uuid,item_event_type text,item_payload jsonb,
    item_created_at timestamptz,item_lease_id uuid,item_lease_expires_at timestamptz
)
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
DECLARE
    floor_position bigint;
    acknowledged bigint;
    current_epoch uuid;
    claim_id uuid := gen_random_uuid();
    claim_deadline timestamptz;
BEGIN
    IF batch_limit IS NULL OR batch_limit NOT BETWEEN 1 AND 10
        OR max_bytes IS NULL OR max_bytes NOT BETWEEN 1024 AND 4194304
    THEN
        RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid polling lease bounds';
    END IF;
    PERFORM hookstride_data.assert_commissioned_polling_runtime(
        key_digest,target_project,target_destination,target_consumer,'read');
    SELECT polling_lease_epoch INTO current_epoch
    FROM hookstride_data.projects WHERE id=target_project;
    IF current_epoch IS NULL THEN
        RAISE EXCEPTION USING ERRCODE='HSP03',MESSAGE='invalid polling credential';
    END IF;
    claim_deadline:=clock_timestamp()+interval '60 seconds';
    SELECT retained_from INTO floor_position FROM hookstride_data.polling_streams
    WHERE project_id=target_project AND destination_id=target_destination;
    SELECT acknowledged_position INTO acknowledged FROM hookstride_data.polling_consumers
    WHERE project_id=target_project AND destination_id=target_destination AND id=target_consumer;
    IF acknowledged<floor_position-1 THEN
        RAISE EXCEPTION USING ERRCODE='HSP01',MESSAGE='polling retention gap';
    END IF;
    DELETE FROM hookstride_data.polling_group_leases l
    WHERE l.project_id=target_project AND l.destination_id=target_destination
      AND l.consumer_id=target_consumer AND l.position<=acknowledged
      AND (l.expires_at<=clock_timestamp() OR l.position<=acknowledged-256);

    RETURN QUERY
    WITH candidates AS MATERIALIZED (
        SELECT i.position,i.event_id,e.event_type,e.payload,e.created_at
        FROM hookstride_data.polling_items i
        JOIN hookstride_data.events e ON (e.project_id,e.destination_id,e.id)=
            (i.project_id,i.destination_id,i.event_id)
        LEFT JOIN hookstride_data.polling_group_leases l
          ON (l.project_id,l.destination_id,l.consumer_id,l.position)=
             (i.project_id,i.destination_id,target_consumer,i.position)
        WHERE i.project_id=target_project AND i.destination_id=target_destination
          AND i.position>acknowledged
          AND i.position<=acknowledged+LEAST(100,9223372036854775807-acknowledged)
          AND (l.position IS NULL OR (l.acknowledged_at IS NULL AND
              (l.expires_at<=clock_timestamp() OR l.lease_epoch<>current_epoch)))
        ORDER BY i.position LIMIT batch_limit
    ), bounded AS (
        SELECT c.*,row_number() OVER(ORDER BY c.position) rn,
            sum(octet_length(c.payload::text)::bigint+
                octet_length(to_json(c.event_type)::text)+384)
                OVER(ORDER BY c.position) bytes
        FROM candidates c
    ), claimed AS (
        INSERT INTO hookstride_data.polling_group_leases AS l(
            project_id,destination_id,consumer_id,position,lease_id,lease_epoch,
            credential_digest,expires_at
        )
        SELECT target_project,target_destination,target_consumer,b.position,
            claim_id,current_epoch,key_digest,claim_deadline
        FROM bounded b WHERE b.rn=1 OR b.bytes<=max_bytes
        ON CONFLICT(project_id,destination_id,consumer_id,position) DO UPDATE
            SET lease_id=EXCLUDED.lease_id,lease_epoch=EXCLUDED.lease_epoch,
                credential_digest=EXCLUDED.credential_digest,expires_at=EXCLUDED.expires_at
        WHERE l.acknowledged_at IS NULL AND
            (l.expires_at<=clock_timestamp() OR l.lease_epoch<>current_epoch)
        RETURNING l.position,l.lease_id,l.expires_at
    ), advanced AS (
        UPDATE hookstride_data.polling_consumers c
        SET delivered_position=GREATEST(c.delivered_position,
            COALESCE((SELECT max(claimed.position) FROM claimed),c.delivered_position)),
            last_fetch_at=clock_timestamp()
        WHERE c.project_id=target_project AND c.destination_id=target_destination
          AND c.id=target_consumer AND EXISTS(SELECT FROM claimed)
        RETURNING c.id
    )
    SELECT b.position,b.event_id,b.event_type,b.payload,b.created_at,
        l.lease_id,l.expires_at
    FROM bounded b JOIN claimed l ON l.position=b.position CROSS JOIN advanced
    ORDER BY b.position;
    IF EXISTS(SELECT FROM hookstride_data.projects WHERE id=target_project AND polling_versioned_target_id IS NOT NULL) THEN
        PERFORM hookstride_data.assert_commissioned_polling_runtime(
            key_digest,target_project,target_destination,target_consumer,'read');
    END IF;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.poll_runtime_lease_batch(bytea,uuid,uuid,uuid,integer,integer) FROM PUBLIC;

-- Acknowledge exactly one delivery in a current, unexpired lease with the
-- same authenticated credential and group. Out-of-order successful processing
-- is retained but cannot advance the cumulative cursor across a hole.
CREATE OR REPLACE FUNCTION hookstride_data.poll_runtime_lease_ack(
    key_digest bytea,target_project uuid,target_destination uuid,target_consumer uuid,
    requested_lease uuid,requested_position bigint
) RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
DECLARE
    current_epoch uuid;
    acknowledged bigint;
    delivered bigint;
    floor_position bigint;
    frontier bigint;
    gap bigint;
BEGIN
    IF requested_lease IS NULL OR requested_position IS NULL OR requested_position<1 THEN
        RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid polling lease acknowledgement';
    END IF;
    PERFORM hookstride_data.assert_commissioned_polling_runtime(
        key_digest,target_project,target_destination,target_consumer,'ack');
    SELECT polling_lease_epoch INTO current_epoch FROM hookstride_data.projects WHERE id=target_project;
    IF current_epoch IS NULL THEN
        RAISE EXCEPTION USING ERRCODE='HSP03',MESSAGE='invalid polling credential';
    END IF;
    SELECT retained_from INTO floor_position FROM hookstride_data.polling_streams
    WHERE project_id=target_project AND destination_id=target_destination;
    SELECT acknowledged_position,delivered_position INTO acknowledged,delivered
    FROM hookstride_data.polling_consumers
    WHERE project_id=target_project AND destination_id=target_destination AND id=target_consumer;
    IF acknowledged<floor_position-1 THEN
        RAISE EXCEPTION USING ERRCODE='HSP01',MESSAGE='polling retention gap';
    END IF;
    UPDATE hookstride_data.polling_group_leases l
    SET acknowledged_at=COALESCE(l.acknowledged_at,clock_timestamp())
    WHERE l.project_id=target_project AND l.destination_id=target_destination
      AND l.consumer_id=target_consumer AND l.position=requested_position
      AND l.lease_id=requested_lease AND l.lease_epoch=current_epoch
      AND l.credential_digest=key_digest AND l.expires_at>clock_timestamp();
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSP06',MESSAGE='stale or foreign polling lease';
    END IF;

    frontier:=LEAST(delivered,acknowledged+LEAST(100,9223372036854775807-acknowledged));
    IF frontier>acknowledged THEN
        SELECT min(p.position) INTO gap
        FROM generate_series(acknowledged+1,frontier) AS p(position)
        LEFT JOIN hookstride_data.polling_group_leases l
          ON (l.project_id,l.destination_id,l.consumer_id,l.position)=
             (target_project,target_destination,target_consumer,p.position)
        WHERE l.acknowledged_at IS NULL;
        acknowledged:=COALESCE(gap-1,frontier);
    END IF;
    UPDATE hookstride_data.polling_consumers c
    SET acknowledged_position=acknowledged,last_ack_at=clock_timestamp()
    WHERE c.project_id=target_project AND c.destination_id=target_destination AND c.id=target_consumer;
    DELETE FROM hookstride_data.polling_group_leases l
    WHERE l.project_id=target_project AND l.destination_id=target_destination
      AND l.consumer_id=target_consumer AND l.position<=acknowledged
      AND (l.expires_at<=clock_timestamp() OR l.position<=acknowledged-256);
    IF EXISTS(SELECT FROM hookstride_data.projects WHERE id=target_project AND polling_versioned_target_id IS NOT NULL) THEN
        PERFORM hookstride_data.assert_commissioned_polling_runtime(
            key_digest,target_project,target_destination,target_consumer,'ack');
    END IF;
    RETURN acknowledged;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.poll_runtime_lease_ack(bytea,uuid,uuid,uuid,uuid,bigint) FROM PUBLIC;


