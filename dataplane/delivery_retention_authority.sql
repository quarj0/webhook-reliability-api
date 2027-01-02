-- Install only with the reviewed delivery authority contract. The owner
-- executes bounded retention. Worker logins receive EXECUTE only.
CREATE FUNCTION hookstride_data.prune_commissioned_history(target uuid)
RETURNS TABLE(events_deleted bigint, receipts_deleted bigint)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    ids uuid[];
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
    LEFT JOIN LATERAL (
        SELECT finished_at FROM hookstride_data.delivery_attempts a
        WHERE a.event_id = e.id ORDER BY attempt_number DESC LIMIT 1
    ) AS last_attempt ON true
    WHERE e.project_id = target AND e.status IN ('delivered', 'failed')
      AND e.created_at < statement_timestamp() - make_interval(days => p.log_retention_days)
      AND COALESCE(last_attempt.finished_at, e.created_at)
          < statement_timestamp() - make_interval(days => p.log_retention_days)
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
           OR r.scope = 'replay:' || e.replayed_from::text
           OR r.scope = 'dashboard-replay:' || e.replayed_from::text)
);

DELETE FROM hookstride_data.delivery_attempts WHERE event_id = ANY(ids);
DELETE FROM hookstride_data.events WHERE id = ANY(ids);
GET DIAGNOSTICS events_deleted = ROW_COUNT;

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
RETURN NEXT;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.prune_commissioned_history(uuid) FROM PUBLIC;
