-- Dormant publisher entry point, never included in runtime bootstrap.
BEGIN;
CREATE FUNCTION hookstride_data.publish_recovery_replay(p uuid, generation bigint, snapshot jsonb)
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
       OR NOT hookstride_data.replay_grant_valid(a.id) THEN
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
        OR (item.plan='team' AND item.cap BETWEEN 1 AND 10))
      AND m.expires_at > clock_timestamp() AND m.auto_replay_activated_at IS NOT NULL
      AND m.auto_replay_config_digest = sha256(m.config)
      AND item.policy = encode(m.auto_replay_policy, 'hex');
    IF (SELECT count(*) FROM hookstride_data.recovery_replay_projection WHERE project_id = p) <> rows THEN
        RAISE invalid_parameter_value USING MESSAGE = 'Recovery policy no longer matches the destination snapshot';
    END IF;
END;
$publisher$;
REVOKE ALL ON FUNCTION hookstride_data.publish_recovery_replay(uuid, bigint, jsonb) FROM PUBLIC;
COMMIT;
