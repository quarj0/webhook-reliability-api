-- Leased polling is an additive staging runtime contract; old cursor
-- primitives remain owner-only after the reviewed lease authority installer.
-- No public grants or automatic activation.

-- Each claim locks the exact consumer under the existing authorization lock
-- order. Active leases exclude those positions; expired, revoked-credential
-- or old-epoch unacknowledged items are available to another worker. Other groups progress
-- independently. The window bounds holes and scans even for large streams.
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
      AND (l.acknowledged_at<=clock_timestamp()-interval '15 minutes'
           OR l.position<=acknowledged-256);

    RETURN QUERY
    WITH candidates AS MATERIALIZED (
        SELECT i.position,i.event_id,e.event_type,e.payload,e.created_at
        FROM hookstride_data.polling_items i
        JOIN hookstride_data.events e ON (e.project_id,e.destination_id,e.id)=
            (i.project_id,i.destination_id,i.event_id)
        LEFT JOIN hookstride_data.polling_group_leases l
          ON (l.project_id,l.destination_id,l.consumer_id,l.position)=
             (i.project_id,i.destination_id,target_consumer,i.position)
        LEFT JOIN hookstride_data.polling_credentials previous
          ON (previous.project_id,previous.destination_id,previous.consumer_id,previous.digest)=
             (l.project_id,l.destination_id,l.consumer_id,l.credential_digest)
        WHERE i.project_id=target_project AND i.destination_id=target_destination
          AND i.position>acknowledged
          AND i.position<=acknowledged+LEAST(100,9223372036854775807-acknowledged)
          AND (l.position IS NULL OR (l.acknowledged_at IS NULL AND
              (l.expires_at<=clock_timestamp() OR l.lease_epoch<>current_epoch
               OR previous.revoked_at IS NOT NULL OR previous.expires_at<=clock_timestamp())))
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
            credential_digest,expires_at,renew_until
        )
        SELECT target_project,target_destination,target_consumer,b.position,
            claim_id,current_epoch,key_digest,claim_deadline,claim_deadline+interval '4 minutes'
        FROM bounded b WHERE b.rn=1 OR b.bytes<=max_bytes
        ON CONFLICT(project_id,destination_id,consumer_id,position) DO UPDATE
            SET lease_id=EXCLUDED.lease_id,lease_epoch=EXCLUDED.lease_epoch,
                credential_digest=EXCLUDED.credential_digest,expires_at=EXCLUDED.expires_at,
                renew_until=EXCLUDED.renew_until
        WHERE l.acknowledged_at IS NULL AND
            (l.expires_at<=clock_timestamp() OR l.lease_epoch<>current_epoch OR EXISTS (
                SELECT FROM hookstride_data.polling_credentials previous
                WHERE (previous.project_id,previous.destination_id,previous.consumer_id,previous.digest)=
                      (l.project_id,l.destination_id,l.consumer_id,l.credential_digest)
                  AND (previous.revoked_at IS NOT NULL OR previous.expires_at<=clock_timestamp())
            ))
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
    -- A lost successful HTTP response can be retried using this exact
    -- committed receipt only. No new ack of an expired delivery is allowed.
    IF EXISTS (SELECT FROM hookstride_data.polling_group_leases l
         WHERE l.project_id=target_project AND l.destination_id=target_destination
           AND l.consumer_id=target_consumer AND l.position=requested_position
           AND l.lease_id=requested_lease AND l.lease_epoch=current_epoch
           AND l.credential_digest=key_digest
           AND l.acknowledged_at>clock_timestamp()-interval '15 minutes'
           AND l.position>acknowledged-256) THEN
        RETURN acknowledged;
    END IF;
    UPDATE hookstride_data.polling_group_leases l
    SET acknowledged_at=clock_timestamp()
    WHERE l.project_id=target_project AND l.destination_id=target_destination
      AND l.consumer_id=target_consumer AND l.position=requested_position
      AND l.lease_id=requested_lease AND l.lease_epoch=current_epoch
      AND l.credential_digest=key_digest AND l.expires_at>clock_timestamp()
      AND l.acknowledged_at IS NULL;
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
      AND (l.acknowledged_at<=clock_timestamp()-interval '15 minutes'
           OR l.position<=acknowledged-256);
    RETURN acknowledged;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.poll_runtime_lease_ack(bytea,uuid,uuid,uuid,uuid,bigint) FROM PUBLIC;

-- Renew one exact delivery using the same group credential and live epoch.
-- Other items in the batch keep their original deadline. The cap is fixed
-- at claim; repeated heartbeats cannot hold a group's progress indefinitely.
CREATE OR REPLACE FUNCTION hookstride_data.poll_runtime_lease_renew(
    key_digest bytea,target_project uuid,target_destination uuid,target_consumer uuid,
    requested_lease uuid,requested_position bigint
) RETURNS timestamptz LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
DECLARE
    current_epoch uuid;
    renewed_until timestamptz;
BEGIN
    IF requested_lease IS NULL OR requested_position IS NULL OR requested_position<1 THEN
        RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid polling lease renewal';
    END IF;
    PERFORM hookstride_data.assert_commissioned_polling_runtime(
        key_digest,target_project,target_destination,target_consumer,'ack');
    SELECT polling_lease_epoch INTO current_epoch FROM hookstride_data.projects WHERE id=target_project;
    IF current_epoch IS NULL THEN
        RAISE EXCEPTION USING ERRCODE='HSP03',MESSAGE='invalid polling credential';
    END IF;
    UPDATE hookstride_data.polling_group_leases l
    SET expires_at=GREATEST(l.expires_at,LEAST(
            COALESCE(l.renew_until,l.expires_at+interval '4 minutes'),
            clock_timestamp()+interval '60 seconds')),
        renew_until=COALESCE(l.renew_until,l.expires_at+interval '4 minutes')
    WHERE l.project_id=target_project AND l.destination_id=target_destination
      AND l.consumer_id=target_consumer AND l.position=requested_position
      AND l.lease_id=requested_lease AND l.lease_epoch=current_epoch
      AND l.credential_digest=key_digest AND l.expires_at>clock_timestamp()
      AND l.acknowledged_at IS NULL
    RETURNING l.expires_at INTO renewed_until;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSP06',MESSAGE='stale or foreign polling lease';
    END IF;
    RETURN renewed_until;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.poll_runtime_lease_renew(bytea,uuid,uuid,uuid,uuid,bigint) FROM PUBLIC;

-- Distinct lease receipt: old cursor readiness can never commission leases.
CREATE OR REPLACE FUNCTION hookstride_data.polling_lease_runtime_ready(expected_target uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
DECLARE
    renewal text := 'hookstride_data.poll_runtime_lease_renew(bytea,uuid,uuid,uuid,uuid,bigint)';
    public_ready text := 'hookstride_data.polling_lease_public_ready(uuid)';
    expected text[] := ARRAY[
        'hookstride_data.polling_lease_runtime_ready(uuid)',
        'hookstride_data.poll_runtime_lease_batch(bytea,uuid,uuid,uuid,integer,integer)',
        'hookstride_data.poll_runtime_lease_ack(bytea,uuid,uuid,uuid,uuid,bigint)'
    ];
BEGIN
    -- Existing three-function roles continue to claim and ack during
    -- mixed deployment; the optional fourth grant enables only renewal.
    IF has_function_privilege(session_user,renewal,'EXECUTE') THEN
        expected := array_append(expected,renewal);
    END IF;
    IF has_function_privilege(session_user, to_regprocedure(public_ready)::oid, 'EXECUTE') THEN
        expected := array_append(expected,public_ready);
    END IF;
    IF current_database()='hookstride' AND session_user<>'hookstride_go_polling_runtime' THEN
        RETURN false;
    END IF;
    PERFORM hookstride_data.assert_polling_role_functions(expected);
    IF expected_target IS NULL OR NOT EXISTS (
        SELECT FROM hookstride_data.workspace_escrow_authority WHERE singleton AND id=expected_target
    ) THEN
        RETURN false;
    END IF;
    INSERT INTO hookstride_data.polling_runtime_receipts(target_id,login_oid,expires_at,protocol)
    VALUES(expected_target,session_user::regrole::oid,clock_timestamp()+interval '90 seconds','lease_v1')
    ON CONFLICT(target_id,login_oid) DO UPDATE SET
        expires_at=EXCLUDED.expires_at,protocol=EXCLUDED.protocol;
    RETURN true;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.polling_lease_runtime_ready(uuid) FROM PUBLIC;


-- Read-only public receipt. The bootstrap lease receipt is intentionally
-- allowed while the old HTTP-only transport constraint is still installed.
CREATE OR REPLACE FUNCTION hookstride_data.polling_lease_public_ready(expected_target uuid)
RETURNS boolean LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path TO pg_catalog AS $function$
BEGIN
    IF current_database()<>'hookstride' OR session_user<>'hookstride_go_polling_runtime'
        OR to_regprocedure('hookstride_data.polling_transport_schema_ready()') IS NULL THEN
        RETURN false;
    END IF;
    PERFORM hookstride_data.assert_polling_role_functions(ARRAY[
        'hookstride_data.polling_lease_runtime_ready(uuid)',
        'hookstride_data.poll_runtime_lease_batch(bytea,uuid,uuid,uuid,integer,integer)',
        'hookstride_data.poll_runtime_lease_ack(bytea,uuid,uuid,uuid,uuid,bigint)',
        'hookstride_data.poll_runtime_lease_renew(bytea,uuid,uuid,uuid,uuid,bigint)',
        'hookstride_data.polling_lease_public_ready(uuid)'
    ]);
    RETURN hookstride_data.polling_transport_schema_ready()
        AND EXISTS(SELECT FROM hookstride_data.workspace_escrow_authority
            WHERE singleton AND id=expected_target)
        AND EXISTS(SELECT FROM hookstride_data.polling_runtime_receipts
            WHERE target_id=expected_target AND login_oid=session_user::regrole::oid
              AND expires_at>clock_timestamp() AND protocol='lease_v1');
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.polling_lease_public_ready(uuid) FROM PUBLIC;
