-- Install only with the reviewed delivery authority contract. The owner
-- executes bounded retention. Worker logins receive EXECUTE only.
CREATE OR REPLACE FUNCTION hookstride_data.prune_commissioned_history(target uuid)
RETURNS TABLE(events_deleted bigint, receipts_deleted bigint)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    ids uuid[];
    stream_id uuid;
    pruned bigint;
BEGIN
    PERFORM 1 FROM hookstride_data.projects p
    WHERE p.id = target AND p.active AND p.delivery_authority_epoch > 0
      AND p.delivery_authority_epoch::text = current_setting('hookstride.delivery_epoch', true)
      AND p.delivery_authority_login = session_user::regrole::oid
      AND p.delivery_publisher_login <> p.delivery_authority_login
    FOR SHARE;
    IF NOT FOUND THEN
        RAISE insufficient_privilege USING MESSAGE = 'Retention authority is unavailable';
    END IF;


WITH expired AS MATERIALIZED (
    SELECT e.id
    FROM hookstride_data.events e JOIN hookstride_data.projects p ON p.id = e.project_id
    LEFT JOIN hookstride_data.event_plan_funded_retention f ON f.event_id=e.id
        AND f.project_id=e.project_id AND f.destination_id=e.destination_id
        LEFT JOIN hookstride_data.custom_funded_delivery_terms c ON c.event_id=e.id
            AND c.project_id=e.project_id AND c.destination_id=e.destination_id
    JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(e.project_id,e.destination_id)
        AND d.transport='http'
    LEFT JOIN LATERAL (
        SELECT finished_at FROM hookstride_data.delivery_attempts a
        WHERE a.event_id = e.id ORDER BY attempt_number DESC LIMIT 1
    ) AS last_attempt ON true
    WHERE e.project_id = target AND e.status IN ('delivered', 'failed')
      AND NOT (f.event_id IS NOT NULL AND c.event_id IS NOT NULL)
      AND hookstride_data.event_plan_retention_elapsed(
          coalesce(c.accepted_at,f.funded_at,e.created_at),coalesce(last_attempt.finished_at,c.accepted_at,f.funded_at,e.created_at),
          coalesce(c.retention_days,f.retention_days,p.log_retention_days),statement_timestamp())
      AND ((f.event_id IS NULL AND c.event_id IS NULL) OR NOT EXISTS(SELECT FROM hookstride_data.delivery_attempts a
           WHERE a.event_id=e.id AND (a.finished_at IS NULL OR NOT hookstride_data.event_plan_retention_elapsed(
              coalesce(c.accepted_at,f.funded_at),a.finished_at,coalesce(c.retention_days,f.retention_days),statement_timestamp()))))
      AND NOT EXISTS (SELECT 1 FROM hookstride_data.delivery_outbox o WHERE o.event_id = e.id)
    ORDER BY e.created_at, e.id LIMIT 250 FOR UPDATE OF e SKIP LOCKED
)
SELECT COALESCE(array_agg(id), '{}') INTO ids FROM expired;

UPDATE hookstride_data.acceptance_receipts r
SET expires_at = GREATEST(r.expires_at, statement_timestamp() + interval '365 days')
WHERE r.project_id = target AND EXISTS (
    SELECT 1 FROM hookstride_data.events e
    WHERE e.id = ANY(ids) AND e.project_id = r.project_id
      AND e.idempotency_key = r.idempotency_key
      AND (r.scope = e.destination_id::text OR r.scope = 'fanout'
           OR r.scope = 'replay:' || e.replayed_from::text)
);

DELETE FROM hookstride_data.delivery_attempts WHERE event_id = ANY(ids);
DELETE FROM hookstride_data.events WHERE id = ANY(ids);
GET DIAGNOSTICS events_deleted = ROW_COUNT;

-- Pull items remain pending in HTTP terminology and can never use terminal
-- HTTP cleanup. Choose the oldest eligible retained heads, then lock streams
-- in canonical UUID order to match fan-out admission and avoid deadlocks.
-- Cap each transaction and allow paused destinations to expire normally.
FOR stream_id IN
    WITH eligible AS MATERIALIZED (
        SELECT s.destination_id,e.created_at
        FROM hookstride_data.polling_streams s
        JOIN hookstride_data.projects p ON p.id=s.project_id
        JOIN hookstride_data.polling_items i ON (i.project_id,i.destination_id,i.position)=
            (s.project_id,s.destination_id,s.retained_from)
        JOIN hookstride_data.events e ON (e.project_id,e.destination_id,e.id)=
            (i.project_id,i.destination_id,i.event_id)
        LEFT JOIN hookstride_data.event_plan_funded_retention f ON f.event_id=e.id
            AND f.project_id=e.project_id AND f.destination_id=e.destination_id
        LEFT JOIN hookstride_data.custom_funded_delivery_terms c ON c.event_id=e.id
            AND c.project_id=e.project_id AND c.destination_id=e.destination_id
        WHERE s.project_id=target AND p.environment='production'
          AND NOT (f.event_id IS NOT NULL AND c.event_id IS NOT NULL)
          AND hookstride_data.event_plan_retention_elapsed(
             coalesce(c.accepted_at,f.funded_at,e.created_at),coalesce(c.accepted_at,f.funded_at,e.created_at),
             coalesce(c.retention_days,f.retention_days,p.log_retention_days),statement_timestamp())
        ORDER BY e.created_at,s.destination_id LIMIT 16
    )
    SELECT s.destination_id FROM eligible x
    JOIN hookstride_data.polling_streams s ON s.project_id=target AND s.destination_id=x.destination_id
    ORDER BY s.destination_id FOR UPDATE OF s SKIP LOCKED
LOOP
    SELECT hookstride_data.prune_polling_stream(target,stream_id,250) INTO pruned;
    events_deleted:=events_deleted+pruned;
END LOOP;

DELETE FROM hookstride_data.acceptance_receipts r
USING (
    SELECT project_id, scope, idempotency_key
    FROM hookstride_data.acceptance_receipts candidate
    WHERE project_id = target AND expires_at <= statement_timestamp()
      AND NOT EXISTS (
          SELECT 1 FROM hookstride_data.events e
          WHERE e.project_id = candidate.project_id AND e.idempotency_key = candidate.idempotency_key
      )
    ORDER BY expires_at LIMIT 250 FOR UPDATE SKIP LOCKED
) expired
WHERE (r.project_id, r.scope, r.idempotency_key) =
      (expired.project_id, expired.scope, expired.idempotency_key);
GET DIAGNOSTICS receipts_deleted = ROW_COUNT;

DELETE FROM hookstride_data.recovery_notices n USING (
 SELECT candidate.project_id,candidate.sequence
 FROM hookstride_data.recovery_notices candidate
 JOIN hookstride_data.projects p ON p.id=candidate.project_id
 WHERE candidate.project_id=target AND candidate.observed_at<
 statement_timestamp()-make_interval(days=>p.log_retention_days)
 ORDER BY candidate.observed_at,candidate.sequence LIMIT 250 FOR UPDATE OF candidate SKIP LOCKED
) expired WHERE (n.project_id,n.sequence)=(expired.project_id,expired.sequence);
PERFORM hookstride_data.custom_prune_dispatch_marks(target);
RETURN NEXT;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.prune_commissioned_history(uuid) FROM PUBLIC;

-- Prefix-only pull retention: each exact funded event has its own window.
CREATE OR REPLACE FUNCTION hookstride_data.prune_polling_stream(
    target_project uuid, target_destination uuid, batch_limit integer
) RETURNS bigint LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
DECLARE
    days integer;
    floor_position bigint;
    frontier bigint;
    next_floor bigint;
    item record;
    ids uuid[] := '{}';
    expired_count bigint;
BEGIN
    IF batch_limit IS NULL OR batch_limit NOT BETWEEN 1 AND 250 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'invalid polling retention limit';
    END IF;
    -- Retain/purge inactive streams too; the project's trusted plan retention
    -- remains authoritative and the caller cannot pass an arbitrary cutoff.
    SELECT p.log_retention_days INTO days
    FROM hookstride_data.projects p
    JOIN hookstride_data.destinations d ON d.project_id = p.id
    WHERE p.id = target_project AND p.environment = 'production'
        AND d.id = target_destination AND d.transport = 'polling'
    FOR SHARE OF p,d;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'polling retention target unavailable';
    END IF;
    SELECT retained_from, next_position INTO floor_position, frontier
    FROM hookstride_data.polling_streams
    WHERE project_id = target_project AND destination_id = target_destination FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'polling retention target unavailable';
    END IF;
    next_floor := floor_position;
    FOR item IN
        SELECT i.position,e.id,coalesce(c.accepted_at,f.funded_at,e.created_at) funded_at,
               coalesce(c.retention_days,f.retention_days,days) retention_days,
               (f.event_id IS NOT NULL AND c.event_id IS NOT NULL) AS conflicting_funding
        FROM hookstride_data.polling_items i
        JOIN hookstride_data.events e ON e.id = i.event_id
            AND e.project_id = i.project_id AND e.destination_id = i.destination_id
        LEFT JOIN hookstride_data.event_plan_funded_retention f ON f.event_id=e.id
            AND f.project_id=e.project_id AND f.destination_id=e.destination_id
        LEFT JOIN hookstride_data.custom_funded_delivery_terms c ON c.event_id=e.id
            AND c.project_id=e.project_id AND c.destination_id=e.destination_id
        WHERE i.project_id = target_project AND i.destination_id = target_destination
            AND i.position >= floor_position
        ORDER BY i.position LIMIT batch_limit FOR UPDATE OF i,e
    LOOP
        IF item.position <> next_floor THEN
            RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'polling stream retention discontinuity';
        END IF;
        EXIT WHEN item.conflicting_funding OR NOT hookstride_data.event_plan_retention_elapsed(
            item.funded_at,item.funded_at,item.retention_days,statement_timestamp());
        ids := array_append(ids, item.id);
        next_floor := next_floor + 1;
    END LOOP;
    IF cardinality(ids) = 0 THEN
        RETURN 0;
    END IF;
    IF next_floor > frontier THEN
        RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'polling retention frontier mismatch';
    END IF;
    -- Receipt lifetime follows existing HTTP retention policy, independent
    -- of the retained stream payload, and cannot re-charge a prior request.
    UPDATE hookstride_data.acceptance_receipts r
    SET expires_at = GREATEST(r.expires_at, statement_timestamp() + interval '365 days')
    WHERE r.project_id = target_project AND EXISTS (
        SELECT 1 FROM hookstride_data.events e
        WHERE e.id = ANY(ids) AND e.project_id = r.project_id
            AND e.destination_id = target_destination AND e.idempotency_key = r.idempotency_key
            AND (r.scope = e.destination_id::text OR r.scope = 'fanout'
                OR r.scope = 'replay:' || e.replayed_from::text)
    );
    DELETE FROM hookstride_data.polling_items
    WHERE project_id = target_project AND destination_id = target_destination
        AND event_id = ANY(ids);
    GET DIAGNOSTICS expired_count = ROW_COUNT;
    IF expired_count <> cardinality(ids) THEN
        RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'polling retention item mismatch';
    END IF;
    DELETE FROM hookstride_data.events
    WHERE project_id = target_project AND destination_id = target_destination
        AND id = ANY(ids);
    GET DIAGNOSTICS expired_count = ROW_COUNT;
    IF expired_count <> cardinality(ids) THEN
        RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'polling retention event mismatch';
    END IF;
    UPDATE hookstride_data.polling_streams SET retained_from = next_floor
    WHERE project_id = target_project AND destination_id = target_destination;
    RETURN expired_count;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.prune_polling_stream(uuid, uuid, integer) FROM PUBLIC;

CREATE FUNCTION hookstride_data.custom_delivery_prune_contract() RETURNS text
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $custom$
    SELECT 'custom-and-event-plan-funded-retention-v3'::text
$custom$;
REVOKE ALL ON FUNCTION hookstride_data.custom_delivery_prune_contract() FROM PUBLIC;

