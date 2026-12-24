-- Deliberately not installed automatically. Requires the prototype reservation
-- schema. A scheduler gets only destination IDs, never event or config data.
BEGIN;
CREATE FUNCTION hookstride_data.due_scheduled_replay_destinations(p uuid, batch integer)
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
COMMIT;
