WITH authorized AS MATERIALIZED (
    SELECT p.id
    FROM hookstride_data.scoped_history_keys AS k
    JOIN hookstride_data.projects AS p ON p.id = k.project_id
    WHERE k.digest = $1 AND p.id = $2::uuid AND p.active
      AND p.environment = 'production'
      AND k.revoked_at IS NULL
      AND hookstride_data.key_scope_allowed(k.scopes, 'metrics:read')
      AND (p.config_expires_at IS NULL OR p.config_expires_at > statement_timestamp())
      AND (k.expires_at IS NULL OR k.expires_at > statement_timestamp())
), stream AS MATERIALIZED (
    SELECT s.project_id, s.destination_id, s.retained_from, s.next_position
    FROM authorized AS a
    JOIN hookstride_data.polling_streams AS s ON s.project_id = a.id
    JOIN hookstride_data.destinations AS d
      ON (d.project_id, d.id, d.transport) = (s.project_id, s.destination_id, s.transport)
    WHERE s.destination_id = $3::uuid AND d.active AND d.transport = 'polling'
), page AS MATERIALIZED (
    SELECT c.id, c.name, c.acknowledged_position, s.*
    FROM stream AS s
    JOIN hookstride_data.polling_consumers AS c
      ON (c.project_id, c.destination_id) = (s.project_id, s.destination_id)
    WHERE NULLIF($4::text, '')::uuid IS NULL OR c.id > NULLIF($4::text, '')::uuid
    ORDER BY c.id LIMIT 21
), visible AS (
    SELECT p.*, backlog.item_count, oldest.created_at
    FROM (SELECT * FROM page ORDER BY id LIMIT 20) AS p
    CROSS JOIN LATERAL (
        SELECT count(*) AS item_count FROM (
            SELECT i.position FROM hookstride_data.polling_items AS i
            WHERE (i.project_id, i.destination_id) = (p.project_id, p.destination_id)
              AND i.position > p.acknowledged_position
              AND i.position >= p.retained_from AND i.position < p.next_position
            ORDER BY i.position LIMIT 1001
        ) AS bounded_items
    ) AS backlog
    LEFT JOIN LATERAL (
        SELECT e.created_at
        FROM (
            SELECT i.event_id FROM hookstride_data.polling_items AS i
            WHERE (i.project_id, i.destination_id) = (p.project_id, p.destination_id)
              AND i.position > p.acknowledged_position
              AND i.position >= p.retained_from AND i.position < p.next_position
            ORDER BY i.position LIMIT 1
        ) AS first_item
        JOIN hookstride_data.events AS e
          ON (e.id, e.project_id, e.destination_id)
               = (first_item.event_id, p.project_id, p.destination_id)
    ) AS oldest ON TRUE
)
SELECT a.id::text, (SELECT destination_id::text FROM stream), statement_timestamp(),
       COALESCE((SELECT jsonb_agg(jsonb_build_object(
           'id', v.id,
           'group', v.name,
           'backlog', CASE WHEN v.item_count <= 1000 THEN v.item_count END,
           'backlogLowerBound', CASE WHEN v.item_count > 1000 THEN 1001 END,
           'oldestSec', CASE WHEN v.created_at IS NOT NULL THEN
               GREATEST(0, floor(extract(epoch FROM statement_timestamp() - v.created_at)))
               END,
           'floor', v.retained_from::text,
           'health', CASE WHEN v.acknowledged_position < v.retained_from - 1 THEN 'Gap risk' END
       ) ORDER BY v.id) FROM visible AS v), '[]'::jsonb),
       CASE WHEN (SELECT count(*) FROM page) > 20 THEN
           (SELECT id::text FROM visible ORDER BY id DESC LIMIT 1)
       END
FROM authorized AS a;
