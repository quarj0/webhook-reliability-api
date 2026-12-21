-- Dormant transport-aware intake and retention boundaries. The HTTP-only
-- destination constraint is deliberately unchanged; do not enable live pull
-- routes until the authoritative publisher and all runtime roles are reviewed.

-- Persisted admission authority (not a customer-controlled feature flag).
-- HTTP projects do not acquire polling locks or pay an extra query. A future
-- verified control-plane publisher must commission this epoch before accepting
-- polling traffic; the default remains uncommissioned after any schema upgrade.
ALTER TABLE hookstride_data.projects
    ADD COLUMN IF NOT EXISTS polling_admission_epoch uuid,
    ADD COLUMN IF NOT EXISTS polling_lease_epoch uuid;

CREATE OR REPLACE FUNCTION hookstride_data.guard_destination_transport_identity()
RETURNS trigger LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
BEGIN
    IF NEW.transport IS DISTINCT FROM OLD.transport THEN
        RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = 'destination_transport_identity_guard',
            MESSAGE = 'destination transport is immutable';
    END IF;
    RETURN NEW;
END;
$function$;
DROP TRIGGER IF EXISTS destination_transport_identity_guard ON hookstride_data.destinations;
CREATE TRIGGER destination_transport_identity_guard
BEFORE UPDATE OF transport ON hookstride_data.destinations
FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_destination_transport_identity();
REVOKE ALL ON FUNCTION hookstride_data.guard_destination_transport_identity() FROM PUBLIC;

-- A mixed-version intake binary must never enqueue a polling event for HTTP.
-- Bind the queued job to the entire existing event/destination ownership tuple.
CREATE OR REPLACE FUNCTION hookstride_data.guard_http_outbox_transport()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
BEGIN
    PERFORM 1 FROM hookstride_data.events e
    JOIN hookstride_data.destinations d ON d.project_id = e.project_id AND d.id = e.destination_id
    WHERE e.id = NEW.event_id AND e.project_id = NEW.scope_project
        AND e.destination_id = NEW.scope_destination AND d.transport = 'http';
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'HTTP outbox transport or ownership mismatch';
    END IF;
    RETURN NEW;
END;
$function$;
DROP TRIGGER IF EXISTS http_outbox_transport_guard ON hookstride_data.delivery_outbox;
CREATE TRIGGER http_outbox_transport_guard
BEFORE INSERT OR UPDATE OF event_id, scope_project, scope_destination
ON hookstride_data.delivery_outbox
FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_http_outbox_transport();
REVOKE ALL ON FUNCTION hookstride_data.guard_http_outbox_transport() FROM PUBLIC;

-- Older destination publishers must never attach an HTTP receiver config to
-- an immutable polling destination, even after the transport fence is lifted.
-- The owner-installed guard reads only the exact tuple; do not widen the
-- existing config publisher role with a destinations-table SELECT grant.
CREATE OR REPLACE FUNCTION hookstride_data.guard_http_delivery_config_transport()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
BEGIN
    PERFORM 1 FROM hookstride_data.destinations
    WHERE project_id = NEW.project_id AND id = NEW.destination_id AND transport = 'http';
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'HTTP delivery config transport mismatch';
    END IF;
    RETURN NEW;
END;
$function$;
DROP TRIGGER IF EXISTS http_delivery_config_transport_guard ON hookstride_data.destination_delivery;
CREATE TRIGGER http_delivery_config_transport_guard
BEFORE INSERT OR UPDATE OF project_id, destination_id
ON hookstride_data.destination_delivery
FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_http_delivery_config_transport();
REVOKE ALL ON FUNCTION hookstride_data.guard_http_delivery_config_transport() FROM PUBLIC;

-- Bounded contiguous-prefix retention. A later expired item may have been
-- accepted in an earlier-started transaction, so never advance past the first
-- unexpired position. Keep consumer offsets unchanged: a lagging consumer
-- receives an explicit retention-gap response instead of silently skipping.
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
        SELECT i.position, e.id, e.created_at
        FROM hookstride_data.polling_items i
        JOIN hookstride_data.events e ON e.id = i.event_id
            AND e.project_id = i.project_id AND e.destination_id = i.destination_id
        WHERE i.project_id = target_project AND i.destination_id = target_destination
            AND i.position >= floor_position
        ORDER BY i.position LIMIT batch_limit FOR UPDATE OF i,e
    LOOP
        IF item.position <> next_floor THEN
            RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'polling stream retention discontinuity';
        END IF;
        EXIT WHEN item.created_at >= statement_timestamp() - make_interval(days => days);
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
