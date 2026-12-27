-- Review-only plan downgrade cutoff for durable polling groups. Accepted
-- positions remain readable/acknowledgeable by prior groups; only current
-- concurrent purchased groups can consume newly accepted positions.
DO $install$
BEGIN
 IF EXISTS(SELECT FROM hookstride_data.event_plan_polling_projection) THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='existing polling group history requires reviewed adoption';
 END IF;
END;
$install$;
CREATE TABLE hookstride_data.versioned_polling_group_scope(
 project_id uuid NOT NULL,
 destination_id uuid NOT NULL,
 consumer_id uuid NOT NULL,
 target_id uuid NOT NULL,
 runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest~'^[a-f0-9]{64}$'),
 config_generation bigint NOT NULL CHECK(config_generation>0),
 lease_epoch uuid NOT NULL,
 -- NULL means eligible for newly accepted positions; value is exact
 -- last committed position when the group became over the purchased cap.
 read_through_position bigint CHECK(read_through_position>=0),
 PRIMARY KEY(project_id,destination_id,consumer_id),
 FOREIGN KEY(project_id,destination_id,consumer_id)
   REFERENCES hookstride_data.polling_consumers(project_id,destination_id,id) ON DELETE CASCADE
);
REVOKE ALL ON TABLE hookstride_data.versioned_polling_group_scope FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_polling_group_scope_private()
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $private$
DECLARE owner_oid oid; relation_oid oid:='hookstride_data.versioned_polling_group_scope'::regclass::oid;
BEGIN
 SELECT nspowner INTO owner_oid FROM pg_namespace WHERE nspname='hookstride_data';
 RETURN EXISTS(SELECT FROM pg_class c WHERE c.oid=relation_oid AND c.relowner=owner_oid AND c.relkind='r')
   AND NOT EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
     WHERE c.oid=relation_oid AND a.grantee<>owner_oid)
   AND NOT EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
     WHERE c.attrelid=relation_oid AND a.grantee<>owner_oid)
   AND NOT EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
     AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
     AND (pg_has_role(r.oid,owner_oid,'MEMBER')
       OR pg_has_role(r.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
       OR pg_has_role(r.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
       OR has_table_privilege(r.oid,relation_oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
       OR has_any_column_privilege(r.oid,relation_oid,'SELECT,INSERT,UPDATE,REFERENCES')));
END;
$private$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_polling_group_scope_private() FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_versioned_polling_group_scope()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $scope$
DECLARE actual_kind text;
BEGIN
 -- Expensive full effective-ACL and actual physical-connection proof
 -- runs once in the enclosing publisher/control wrapper. The adjacent row
 -- guard independently rejects direct DML grants and non-pinned session users.
 SELECT c.kind INTO actual_kind FROM hookstride_data.versioned_billing_role_commission c
 WHERE c.login_oid=session_user::regrole::oid AND c.kind IN('polling_publisher','polling_control')
   AND c.target_id=NEW.target_id AND c.runtime_manifest_digest=NEW.runtime_manifest_digest
   AND c.commissioning_until>clock_timestamp();
 IF NOT FOUND OR current_setting('role',true) IS DISTINCT FROM 'none'
   OR has_table_privilege(session_user,'hookstride_data.versioned_polling_group_scope',
      'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
   OR has_any_column_privilege(session_user,'hookstride_data.versioned_polling_group_scope',
      'SELECT,INSERT,UPDATE,REFERENCES')
 THEN RAISE insufficient_privilege USING MESSAGE='versioned polling group writer unavailable'; END IF;
 IF NOT EXISTS(SELECT FROM hookstride_data.event_plan_polling_projection q
   JOIN hookstride_data.projects p ON p.id=q.project_id AND p.versioned_billing_target_id=q.target_id
   JOIN hookstride_data.polling_consumers group_row ON group_row.project_id=q.project_id
      AND group_row.destination_id=NEW.destination_id AND group_row.id=NEW.consumer_id
   JOIN hookstride_data.polling_streams stream ON stream.project_id=group_row.project_id
      AND stream.destination_id=group_row.destination_id
   WHERE q.project_id=NEW.project_id AND q.target_id=NEW.target_id
     AND q.runtime_manifest_digest=NEW.runtime_manifest_digest AND q.config_generation=NEW.config_generation
     AND q.lease_epoch=NEW.lease_epoch AND q.expires_at>clock_timestamp()
     AND (NEW.read_through_position IS NULL OR NEW.read_through_position<stream.next_position))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling group scope differs'; END IF;
 IF TG_OP='UPDATE' AND (NEW.project_id,NEW.destination_id,NEW.consumer_id,NEW.target_id,NEW.runtime_manifest_digest)
      IS DISTINCT FROM (OLD.project_id,OLD.destination_id,OLD.consumer_id,OLD.target_id,OLD.runtime_manifest_digest)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling group identity differs'; END IF;
 IF actual_kind='polling_control' AND (TG_OP<>'INSERT' OR NEW.read_through_position IS NOT NULL)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling group publisher required'; END IF;
 RETURN NEW;
END;
$scope$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_polling_group_scope() FROM PUBLIC;
CREATE TRIGGER versioned_polling_group_scope_guard BEFORE INSERT OR UPDATE
 ON hookstride_data.versioned_polling_group_scope FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_versioned_polling_group_scope();

-- The exact publisher holds the target project and workspace authority. Lock
-- each source-backed active stream in stable order before capturing its tail.
-- Default group first, then oldest groups by stable creation time and ID.
CREATE FUNCTION hookstride_data.refresh_versioned_polling_group_scope()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $refresh$
DECLARE stream record; funding record; has_current boolean;
BEGIN
 PERFORM hookstride_data.versioned_polling_role_pin('polling_publisher',NEW.target_id,NEW.runtime_manifest_digest);
 IF NOT hookstride_data.versioned_polling_group_scope_private()
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling group scope unavailable'; END IF;
 SELECT * INTO funding FROM hookstride_data.versioned_polling_current_funding(
   NEW.project_id,NEW.target_id,NEW.runtime_manifest_digest);
 has_current:=FOUND;
 IF has_current AND (funding.lot_id,funding.custom_period_id,funding.group_limit)
     IS DISTINCT FROM (NEW.lot_id,NEW.custom_period_id,NEW.group_limit)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='current polling group scope differs'; END IF;
 FOR stream IN SELECT s.destination_id,s.next_position,s.consumer_group_limit
   FROM hookstride_data.polling_streams s
   JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(s.project_id,s.destination_id)
   JOIN public.webhooks_endpoint e ON e.project_id=d.project_id AND e.id=d.id
   WHERE s.project_id=NEW.project_id AND d.active AND d.transport='polling'
     AND e.is_active AND e.transport='polling'
   ORDER BY s.destination_id FOR UPDATE OF s NOWAIT
 LOOP
   IF stream.consumer_group_limit<>NEW.group_limit
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='polling group stream capacity differs'; END IF;
   IF has_current THEN
     INSERT INTO hookstride_data.versioned_polling_group_scope AS scope
       (project_id,destination_id,consumer_id,target_id,runtime_manifest_digest,config_generation,lease_epoch,read_through_position)
     SELECT NEW.project_id,stream.destination_id,ranked.id,NEW.target_id,NEW.runtime_manifest_digest,
       NEW.config_generation,NEW.lease_epoch,
       CASE WHEN ranked.eligible_rank>NEW.group_limit THEN stream.next_position-1 END
     FROM (SELECT c.id,row_number() OVER(ORDER BY (c.name='default') DESC,c.created_at,c.id) eligible_rank
       FROM hookstride_data.polling_consumers c WHERE c.project_id=NEW.project_id
         AND c.destination_id=stream.destination_id) ranked
     ON CONFLICT(project_id,destination_id,consumer_id) DO UPDATE SET
       config_generation=EXCLUDED.config_generation,lease_epoch=EXCLUDED.lease_epoch,
       read_through_position=CASE WHEN EXCLUDED.read_through_position IS NULL THEN NULL
          ELSE least(scope.read_through_position,EXCLUDED.read_through_position) END
     WHERE scope.target_id=EXCLUDED.target_id AND scope.runtime_manifest_digest=EXCLUDED.runtime_manifest_digest;
   ELSE
     -- A historical-only refresh may preserve existing cutoffs and positions
     -- but never invent a new group entitlement.
     UPDATE hookstride_data.versioned_polling_group_scope scope
       SET config_generation=NEW.config_generation,lease_epoch=NEW.lease_epoch
     WHERE scope.project_id=NEW.project_id AND scope.destination_id=stream.destination_id
       AND scope.target_id=NEW.target_id AND scope.runtime_manifest_digest=NEW.runtime_manifest_digest;
   END IF;
   IF EXISTS(SELECT FROM hookstride_data.polling_consumers c
       WHERE c.project_id=NEW.project_id AND c.destination_id=stream.destination_id
         AND NOT EXISTS(SELECT FROM hookstride_data.versioned_polling_group_scope scope
           WHERE (scope.project_id,scope.destination_id,scope.consumer_id)=(c.project_id,c.destination_id,c.id)
             AND scope.target_id=NEW.target_id AND scope.runtime_manifest_digest=NEW.runtime_manifest_digest
             AND scope.config_generation=NEW.config_generation AND scope.lease_epoch=NEW.lease_epoch))
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='polling group historical scope missing'; END IF;
 END LOOP;
 RETURN NEW;
END;
$refresh$;
REVOKE ALL ON FUNCTION hookstride_data.refresh_versioned_polling_group_scope() FROM PUBLIC;
CREATE TRIGGER versioned_polling_group_scope_refresh AFTER INSERT OR UPDATE
 ON hookstride_data.event_plan_polling_projection FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.refresh_versioned_polling_group_scope();

-- New customer-created groups are allowed only by the independently checked
-- current control capability. The first default publisher group is handled
-- by the same transaction's projection trigger above.
CREATE FUNCTION hookstride_data.initialize_versioned_polling_group_scope()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $create$
DECLARE q hookstride_data.event_plan_polling_projection%ROWTYPE;
BEGIN
 IF NOT EXISTS(SELECT FROM hookstride_data.projects WHERE id=NEW.project_id AND versioned_billing_target_id IS NOT NULL)
 THEN RETURN NEW; END IF;
 IF EXISTS(SELECT FROM hookstride_data.versioned_billing_role_commission c
      WHERE c.kind='polling_publisher' AND c.login_oid=session_user::regrole::oid)
 THEN RETURN NEW; END IF;
 SELECT * INTO q FROM hookstride_data.event_plan_polling_projection WHERE project_id=NEW.project_id FOR SHARE NOWAIT;
 IF NOT FOUND OR NOT hookstride_data.versioned_polling_group_scope_private()
    OR hookstride_data.versioned_polling_control_capacity(
   q.project_id,q.workspace_id,q.target_id,q.source_fence_epoch)=0
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='new polling group scope unavailable'; END IF;
 INSERT INTO hookstride_data.versioned_polling_group_scope
 VALUES(NEW.project_id,NEW.destination_id,NEW.id,q.target_id,q.runtime_manifest_digest,
        q.config_generation,q.lease_epoch,NULL);
 RETURN NEW;
END;
$create$;
REVOKE ALL ON FUNCTION hookstride_data.initialize_versioned_polling_group_scope() FROM PUBLIC;
CREATE TRIGGER versioned_polling_group_scope_initialize AFTER INSERT
 ON hookstride_data.polling_consumers FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.initialize_versioned_polling_group_scope();

CREATE FUNCTION hookstride_data.versioned_polling_group_read_through(tenant uuid,destination uuid,consumer uuid)
RETURNS bigint LANGUAGE plpgsql SET search_path=pg_catalog AS $read$
DECLARE cutoff bigint;
BEGIN
 IF NOT EXISTS(SELECT FROM hookstride_data.projects WHERE id=tenant AND (polling_versioned_target_id IS NOT NULL OR versioned_billing_target_id IS NOT NULL))
 THEN RETURN 9223372036854775807; END IF;
 IF NOT hookstride_data.versioned_polling_group_scope_private()
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='polling group scope unavailable'; END IF;
 SELECT scope.read_through_position INTO cutoff FROM hookstride_data.versioned_polling_group_scope scope
 JOIN hookstride_data.event_plan_polling_projection q ON q.project_id=scope.project_id
   AND q.target_id=scope.target_id AND q.runtime_manifest_digest=scope.runtime_manifest_digest
   AND q.config_generation=scope.config_generation AND q.lease_epoch=scope.lease_epoch
 WHERE scope.project_id=tenant AND scope.destination_id=destination AND scope.consumer_id=consumer
   AND q.expires_at>clock_timestamp() FOR SHARE OF scope,q NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='polling group scope unavailable'; END IF;
 RETURN coalesce(cutoff,9223372036854775807);
END;
$read$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_polling_group_read_through(uuid,uuid,uuid) FROM PUBLIC;

-- Exact existing scoped lease/ACK operations with the independently projected
-- group cutoff. No caller-provided position ceiling or second debit.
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
    read_through bigint;
BEGIN
    IF batch_limit IS NULL OR batch_limit NOT BETWEEN 1 AND 10
        OR max_bytes IS NULL OR max_bytes NOT BETWEEN 1024 AND 4194304
    THEN
        RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid polling lease bounds';
    END IF;
    PERFORM hookstride_data.assert_commissioned_polling_runtime(
        key_digest,target_project,target_destination,target_consumer,'read');
    read_through:=hookstride_data.versioned_polling_group_read_through(target_project,target_destination,target_consumer);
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
          AND i.position>acknowledged AND i.position<=read_through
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
    read_through bigint;
BEGIN
    IF requested_lease IS NULL OR requested_position IS NULL OR requested_position<1 THEN
        RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid polling lease acknowledgement';
    END IF;
    PERFORM hookstride_data.assert_commissioned_polling_runtime(
        key_digest,target_project,target_destination,target_consumer,'ack');
    read_through:=hookstride_data.versioned_polling_group_read_through(target_project,target_destination,target_consumer);
    IF requested_position>read_through THEN
        RAISE EXCEPTION USING ERRCODE='HSP06',MESSAGE='polling group position is outside purchased scope';
    END IF;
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

    frontier:=LEAST(delivered,read_through,acknowledged+LEAST(100,9223372036854775807-acknowledged));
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


-- Truthful scoped control metadata: historical cutoff is distinct from an
-- active group's admission to newly accepted positions.
CREATE OR REPLACE FUNCTION hookstride_data.polling_control_inventory(
    target_project uuid,target_destination uuid
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
DECLARE result jsonb; current_admission boolean;
BEGIN
    PERFORM hookstride_data.assert_polling_control_authority(target_project,target_destination,false);
    SELECT EXISTS(SELECT FROM hookstride_data.event_plan_polling_projection q
        CROSS JOIN LATERAL hookstride_data.versioned_polling_current_funding(
            q.project_id,q.target_id,q.runtime_manifest_digest) funding
        WHERE q.project_id=target_project AND q.expires_at>clock_timestamp()
          AND (funding.lot_id,funding.custom_period_id,funding.group_limit)
              IS NOT DISTINCT FROM (q.lot_id,q.custom_period_id,q.group_limit))
    INTO current_admission;
    SELECT jsonb_build_object(
        'group_limit',s.consumer_group_limit,'group_count',s.consumer_group_count,
        'retained_from',s.retained_from::text,'next_position',s.next_position::text,
        'groups',COALESCE((
            SELECT jsonb_agg(jsonb_build_object('id', c.id, 'name',c.name,
                'accepts_new_positions',CASE WHEN p.versioned_billing_target_id IS NULL THEN true
                    ELSE current_admission AND scope.consumer_id IS NOT NULL AND scope.read_through_position IS NULL END,
                'last_authorized_position',scope.read_through_position::text,
                'acknowledged_position',c.acknowledged_position::text,
                'delivered_position',c.delivered_position::text,
                'retained_backlog',(s.next_position-1-GREATEST(c.acknowledged_position,s.retained_from-1))::text,
                'lag',(s.next_position-1-c.acknowledged_position)::text,
                'oldest_unacknowledged_age_seconds',(
                    SELECT GREATEST(0,EXTRACT(epoch FROM statement_timestamp()-e.created_at))::bigint
                    FROM hookstride_data.polling_items i
                    JOIN hookstride_data.events e ON (e.project_id,e.destination_id,e.id)=
                        (i.project_id,i.destination_id,i.event_id)
                    LEFT JOIN hookstride_data.polling_group_leases l
                      ON (l.project_id,l.destination_id,l.consumer_id,l.position)=
                         (i.project_id,i.destination_id,c.id,i.position)
                    WHERE i.project_id=c.project_id AND i.destination_id=c.destination_id
                      AND i.position>c.acknowledged_position AND l.acknowledged_at IS NULL
                    ORDER BY i.position LIMIT 1
                ),
                'retention_gap',c.acknowledged_position<s.retained_from-1,
                'created_at',c.created_at,'last_fetch_at',c.last_fetch_at,'last_ack_at',c.last_ack_at)
                ORDER BY c.name,c.id)
            FROM hookstride_data.polling_consumers c
            LEFT JOIN hookstride_data.event_plan_polling_projection q ON q.project_id=c.project_id
                AND q.expires_at>clock_timestamp()
            LEFT JOIN hookstride_data.versioned_polling_group_scope scope ON
                (scope.project_id,scope.destination_id,scope.consumer_id)=(c.project_id,c.destination_id,c.id)
                AND scope.target_id=q.target_id AND scope.runtime_manifest_digest=q.runtime_manifest_digest
                AND scope.config_generation=q.config_generation AND scope.lease_epoch=q.lease_epoch
            WHERE c.project_id=s.project_id AND c.destination_id=s.destination_id
        ),'[]'::jsonb)
    ) INTO result FROM hookstride_data.polling_streams s
    JOIN hookstride_data.projects p ON p.id=s.project_id
    WHERE s.project_id=target_project AND s.destination_id=target_destination;
    RETURN result;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.polling_control_inventory(uuid,uuid) FROM PUBLIC;

