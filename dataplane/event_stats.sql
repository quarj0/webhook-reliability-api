SELECT p.id::text, totals.total, totals.delivered, totals.failed, totals.pending
FROM hookstride_data.scoped_history_keys k
JOIN hookstride_data.projects p ON p.id = k.project_id
CROSS JOIN LATERAL (
    SELECT count(*) AS total,
           count(*) FILTER (WHERE status = 'delivered') AS delivered,
           count(*) FILTER (WHERE status = 'failed') AS failed,
           count(*) FILTER (WHERE status IN ('pending', 'delivering')) AS pending
    FROM hookstride_data.events WHERE project_id = p.id
) totals
WHERE k.digest = $1 AND octet_length($1) = 32
  AND (SELECT count(*) FROM hookstride_data.scoped_history_keys h WHERE h.digest = $1) = 1
  AND p.environment = 'production' AND p.active AND k.revoked_at IS NULL
  AND (session_user <> 'hookstride_prod_go_api' OR p.config_expires_at > statement_timestamp())
  AND hookstride_data.key_scope_allowed(k.scopes, 'metrics:read')
  AND (p.config_expires_at IS NULL OR p.config_expires_at > statement_timestamp())
  AND (k.expires_at IS NULL OR k.expires_at > statement_timestamp());
