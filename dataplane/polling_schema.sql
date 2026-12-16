-- Inactive pull-stream storage. HTTP-only transport fence remains intact.
CREATE UNIQUE INDEX IF NOT EXISTS destinations_transport_identity_idx
    ON hookstride_data.destinations(project_id, id, transport);

CREATE TABLE IF NOT EXISTS hookstride_data.polling_streams (
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    transport text NOT NULL DEFAULT 'polling' CHECK (transport = 'polling'),
    next_position bigint NOT NULL DEFAULT 1 CHECK (next_position > 0),
    retained_from bigint NOT NULL DEFAULT 1 CHECK (retained_from > 0),
    PRIMARY KEY(project_id, destination_id),
    FOREIGN KEY(project_id, destination_id, transport)
        REFERENCES hookstride_data.destinations(project_id, id, transport),
    CHECK (retained_from <= next_position)
);

-- Pointer to the existing event, not a duplicate payload or billing debit.
CREATE TABLE IF NOT EXISTS hookstride_data.polling_items (
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    position bigint NOT NULL CHECK (position > 0),
    event_id uuid NOT NULL UNIQUE REFERENCES hookstride_data.events(id),
    PRIMARY KEY(project_id, destination_id, position),
    FOREIGN KEY(project_id, destination_id)
        REFERENCES hookstride_data.polling_streams(project_id, destination_id)
);

-- Guard ownership without adding a large redundant index to live events.
-- Future reads must join on the complete project/destination/event tuple.
CREATE OR REPLACE FUNCTION hookstride_data.guard_polling_item_owner()
RETURNS trigger LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
BEGIN
    PERFORM 1 FROM hookstride_data.events
    WHERE id = NEW.event_id AND project_id = NEW.project_id
        AND destination_id = NEW.destination_id
    FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = '23514',
            MESSAGE = 'polling item event ownership mismatch';
    END IF;
    RETURN NEW;
END;
$function$;
DROP TRIGGER IF EXISTS polling_item_owner_guard ON hookstride_data.polling_items;
CREATE TRIGGER polling_item_owner_guard
BEFORE INSERT OR UPDATE OF event_id, project_id, destination_id
ON hookstride_data.polling_items
FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_polling_item_owner();

CREATE TABLE IF NOT EXISTS hookstride_data.polling_consumers (
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    name text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
    acknowledged_position bigint NOT NULL DEFAULT 0 CHECK (acknowledged_position >= 0),
    delivered_position bigint NOT NULL DEFAULT 0 CHECK (delivered_position >= 0),
    created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY(project_id, destination_id, id),
    UNIQUE(project_id, destination_id, name),
    FOREIGN KEY(project_id, destination_id)
        REFERENCES hookstride_data.polling_streams(project_id, destination_id),
    CHECK (acknowledged_position <= delivered_position)
);

-- Stream row is locked through commit. Later positions cannot overtake
-- earlier uncommitted publications; rollback restores the counter.
-- Only the future internal acceptance transaction may call this primitive.
CREATE OR REPLACE FUNCTION hookstride_data.publish_polling_item(
    target_project uuid, target_destination uuid, target_event uuid
) RETURNS bigint LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
DECLARE
    allocated bigint;
    existing bigint;
BEGIN
    SELECT next_position INTO allocated FROM hookstride_data.polling_streams
    WHERE project_id = target_project AND destination_id = target_destination
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'polling stream unavailable';
    END IF;

    SELECT position INTO existing FROM hookstride_data.polling_items
    WHERE project_id = target_project AND destination_id = target_destination
        AND event_id = target_event;
    IF FOUND THEN
        RETURN existing;
    END IF;

    INSERT INTO hookstride_data.polling_items(project_id, destination_id, position, event_id)
    VALUES(target_project, target_destination, allocated, target_event);
    UPDATE hookstride_data.polling_streams SET next_position = allocated + 1
    WHERE project_id = target_project AND destination_id = target_destination;
    RETURN allocated;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.publish_polling_item(uuid, uuid, uuid) FROM PUBLIC;

-- Internal primitives only: a future caller must authenticate and authorize
-- the exact consumer before invoking either operation in its transaction.
-- Never hold these locks during a long-poll wait or network transmission.
CREATE OR REPLACE FUNCTION hookstride_data.read_polling_batch(
    target_project uuid, target_destination uuid, target_consumer uuid, batch_limit integer
) RETURNS TABLE(item_position bigint, item_event_id uuid, item_payload jsonb)
LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
DECLARE
    floor_position bigint;
    acknowledged bigint;
BEGIN
    IF batch_limit IS NULL OR batch_limit < 1 OR batch_limit > 100 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'invalid polling batch size';
    END IF;
    -- Consistent stream -> consumer lock order also coordinates retention.
    SELECT retained_from INTO floor_position FROM hookstride_data.polling_streams
    WHERE project_id = target_project AND destination_id = target_destination
    FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'polling stream unavailable';
    END IF;
    SELECT acknowledged_position INTO acknowledged FROM hookstride_data.polling_consumers
    WHERE project_id = target_project AND destination_id = target_destination
        AND id = target_consumer
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'polling consumer unavailable';
    END IF;
    IF acknowledged < floor_position - 1 THEN
        RAISE EXCEPTION USING ERRCODE = 'HSP01', MESSAGE = 'polling retention gap';
    END IF;
    RETURN QUERY
    WITH batch AS MATERIALIZED (
        SELECT i.position, i.event_id, e.payload
        FROM hookstride_data.polling_items i
        JOIN hookstride_data.events e ON e.id = i.event_id
            AND e.project_id = i.project_id AND e.destination_id = i.destination_id
        WHERE i.project_id = target_project AND i.destination_id = target_destination
            AND i.position > acknowledged
        ORDER BY i.position
        LIMIT batch_limit
    ), advanced AS (
        UPDATE hookstride_data.polling_consumers c
        SET delivered_position = GREATEST(c.delivered_position,
            COALESCE((SELECT max(b.position) FROM batch b), c.delivered_position))
        WHERE c.project_id = target_project AND c.destination_id = target_destination
            AND c.id = target_consumer
        RETURNING c.id
    )
    SELECT b.position, b.event_id, b.payload FROM batch b CROSS JOIN advanced
    ORDER BY b.position;
END;
$function$;

CREATE OR REPLACE FUNCTION hookstride_data.acknowledge_polling_position(
    target_project uuid, target_destination uuid, target_consumer uuid, requested_position bigint
) RETURNS bigint LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
DECLARE
    acknowledged bigint;
    delivered bigint;
BEGIN
    IF requested_position IS NULL OR requested_position < 0 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'invalid polling acknowledgement';
    END IF;
    PERFORM 1 FROM hookstride_data.polling_streams
    WHERE project_id = target_project AND destination_id = target_destination
    FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'polling stream unavailable';
    END IF;
    SELECT acknowledged_position, delivered_position INTO acknowledged, delivered
    FROM hookstride_data.polling_consumers
    WHERE project_id = target_project AND destination_id = target_destination
        AND id = target_consumer
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'polling consumer unavailable';
    END IF;
    IF requested_position > delivered THEN
        RAISE EXCEPTION USING ERRCODE = 'HSP02', MESSAGE = 'acknowledgement exceeds delivered window';
    END IF;
    acknowledged := GREATEST(acknowledged, requested_position);
    UPDATE hookstride_data.polling_consumers SET acknowledged_position = acknowledged
    WHERE project_id = target_project AND destination_id = target_destination AND id = target_consumer;
    RETURN acknowledged;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.read_polling_batch(uuid, uuid, uuid, integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.acknowledge_polling_position(uuid, uuid, uuid, bigint) FROM PUBLIC;
