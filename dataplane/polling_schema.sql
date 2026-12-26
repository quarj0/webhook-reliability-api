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
    IF TG_OP='UPDATE' AND
        (NEW.project_id,NEW.destination_id,NEW.position,NEW.event_id)
        IS DISTINCT FROM (OLD.project_id,OLD.destination_id,OLD.position,OLD.event_id)
    THEN
        RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='polling item identity is immutable';
    END IF;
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
BEFORE INSERT OR UPDATE OF event_id, project_id, destination_id, position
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

ALTER TABLE hookstride_data.polling_consumers
    ADD COLUMN IF NOT EXISTS last_fetch_at timestamptz,
    ADD COLUMN IF NOT EXISTS last_ack_at timestamptz;

-- An authoritative control-plane publisher will set the approved per-stream
-- group limit. Zero is fail-closed until that publisher is commissioned.
-- All existing streams are empty under the HTTP-only transport fence.
ALTER TABLE hookstride_data.polling_streams
    ADD COLUMN IF NOT EXISTS consumer_group_limit integer NOT NULL DEFAULT 0
        CHECK (consumer_group_limit >= 0),
    ADD COLUMN IF NOT EXISTS consumer_group_count integer NOT NULL DEFAULT 0
        CHECK (consumer_group_count >= 0);

-- Count actual inserts/deletes, including multi-row INSERT and ON CONFLICT
-- DO NOTHING. An atomic counter update serializes admissions across replicas.
-- Downgrades only change the limit; never discard offsets or existing groups.
CREATE OR REPLACE FUNCTION hookstride_data.enforce_polling_consumer_capacity()
RETURNS trigger LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
BEGIN
    IF TG_OP = 'INSERT' THEN
        UPDATE hookstride_data.polling_streams
        SET consumer_group_count = consumer_group_count + 1
        WHERE project_id = NEW.project_id AND destination_id = NEW.destination_id
            AND consumer_group_count < consumer_group_limit;
        IF NOT FOUND THEN
            RAISE EXCEPTION USING ERRCODE = 'HSP04',
                MESSAGE = 'polling consumer group limit reached';
        END IF;
        RETURN NEW;
    ELSIF TG_OP = 'DELETE' THEN
        UPDATE hookstride_data.polling_streams
        SET consumer_group_count = consumer_group_count - 1
        WHERE project_id = OLD.project_id AND destination_id = OLD.destination_id
            AND consumer_group_count > 0;
        IF NOT FOUND THEN
            RAISE EXCEPTION USING ERRCODE = '23514',
                MESSAGE = 'polling consumer capacity inconsistent';
        END IF;
        RETURN OLD;
    END IF;
    IF (NEW.project_id, NEW.destination_id, NEW.id)
        IS DISTINCT FROM (OLD.project_id, OLD.destination_id, OLD.id) THEN
        RAISE EXCEPTION USING ERRCODE = '23514',
            MESSAGE = 'polling consumer identity is immutable';
    END IF;
    RETURN NEW;
END;
$function$;
DROP TRIGGER IF EXISTS polling_consumer_capacity_guard ON hookstride_data.polling_consumers;
CREATE TRIGGER polling_consumer_capacity_guard
AFTER INSERT OR DELETE ON hookstride_data.polling_consumers
FOR EACH ROW EXECUTE FUNCTION hookstride_data.enforce_polling_consumer_capacity();
DROP TRIGGER IF EXISTS polling_consumer_identity_guard ON hookstride_data.polling_consumers;
CREATE TRIGGER polling_consumer_identity_guard
BEFORE UPDATE OF project_id, destination_id, id ON hookstride_data.polling_consumers
FOR EACH ROW EXECUTE FUNCTION hookstride_data.enforce_polling_consumer_capacity();
REVOKE ALL ON FUNCTION hookstride_data.enforce_polling_consumer_capacity() FROM PUBLIC;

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
        SELECT i.position, i.event_id,
            CASE WHEN hookstride_data.polling_payload_text_size(e.payload,true) IS NOT NULL
                 THEN e.payload END AS payload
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
            COALESCE((SELECT max(b.position) FROM batch b), c.delivered_position)),
            last_fetch_at = clock_timestamp()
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
    UPDATE hookstride_data.polling_consumers SET acknowledged_position = acknowledged,
        last_ack_at = clock_timestamp()
    WHERE project_id = target_project AND destination_id = target_destination AND id = target_consumer;
    RETURN acknowledged;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.read_polling_batch(uuid, uuid, uuid, integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.acknowledge_polling_position(uuid, uuid, uuid, bigint) FROM PUBLIC;

-- Dedicated consumer credentials cannot be used as project API keys.
-- The complete ownership tuple is fixed at creation. Only digests are stored.
CREATE TABLE IF NOT EXISTS hookstride_data.polling_credentials (
    digest bytea PRIMARY KEY CHECK (octet_length(digest) = 32),
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    consumer_id uuid NOT NULL,
    can_read boolean NOT NULL DEFAULT false,
    can_ack boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    FOREIGN KEY(project_id, destination_id, consumer_id)
        REFERENCES hookstride_data.polling_consumers(project_id, destination_id, id),
    CHECK (can_read OR can_ack),
    CHECK (expires_at > created_at)
);
CREATE INDEX IF NOT EXISTS polling_credentials_consumer_idx
    ON hookstride_data.polling_credentials(project_id, destination_id, consumer_id);

-- Opaque non-secret lifecycle handle, separate from the digest used by the
-- authentication parser. Empty prefix is permitted for dormant older fixtures.
ALTER TABLE hookstride_data.polling_credentials
    ADD COLUMN IF NOT EXISTS credential_id uuid NOT NULL DEFAULT gen_random_uuid(),
    ADD COLUMN IF NOT EXISTS display_prefix text NOT NULL DEFAULT ''
        CHECK(display_prefix = '' OR display_prefix ~ '^whpc_[a-f0-9]{8}\.\.\.[a-f0-9]{4}$');
CREATE UNIQUE INDEX IF NOT EXISTS polling_credential_handle_idx
    ON hookstride_data.polling_credentials(credential_id);
CREATE INDEX IF NOT EXISTS polling_credential_metadata_idx
    ON hookstride_data.polling_credentials(project_id, destination_id, consumer_id, created_at DESC, credential_id DESC);

-- Caller supplies the digest of an independently parsed high-entropy polling
-- token, never a digest from a project/history credential parser.
-- Bind to the exact consumer and hold the credential lock until the
-- read/ack transaction commits. Revocation linearizes against this lock.
CREATE OR REPLACE FUNCTION hookstride_data.authorize_polling_consumer(
    key_digest bytea, target_project uuid, target_destination uuid,
    target_consumer uuid, action text
) RETURNS void LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
BEGIN
    IF key_digest IS NULL OR octet_length(key_digest) <> 32
        OR action IS NULL OR action NOT IN ('read', 'ack') THEN
        RAISE EXCEPTION USING ERRCODE = 'HSP03', MESSAGE = 'invalid polling credential';
    END IF;
    -- A non-locking scope check rejects random credentials before acquiring
    -- stream/consumer locks. Recheck under the credential lock after waiting.
    PERFORM 1 FROM hookstride_data.polling_credentials k
    WHERE k.digest = key_digest AND k.project_id = target_project
        AND k.destination_id = target_destination AND k.consumer_id = target_consumer
        AND k.revoked_at IS NULL AND k.expires_at > clock_timestamp()
        AND CASE action WHEN 'read' THEN k.can_read WHEN 'ack' THEN k.can_ack ELSE false END;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'HSP03', MESSAGE = 'invalid polling credential';
    END IF;
    -- Consistent project -> destination -> stream -> consumer -> credential
    -- lock order for reads, acknowledgements, issuance, rotation and deletion.
    PERFORM 1 FROM hookstride_data.projects p
    JOIN hookstride_data.destinations d ON d.project_id = p.id
    WHERE p.id = target_project AND p.active AND p.environment = 'production'
        AND (p.config_expires_at IS NULL OR p.config_expires_at > clock_timestamp())
        AND d.id = target_destination AND d.active AND d.transport = 'polling'
    FOR SHARE OF p, d;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'HSP03', MESSAGE = 'invalid polling credential';
    END IF;
    PERFORM 1 FROM hookstride_data.polling_streams
    WHERE project_id = target_project AND destination_id = target_destination FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'HSP03', MESSAGE = 'invalid polling credential';
    END IF;
    PERFORM 1 FROM hookstride_data.polling_consumers
    WHERE project_id = target_project AND destination_id = target_destination
        AND id = target_consumer FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'HSP03', MESSAGE = 'invalid polling credential';
    END IF;
    PERFORM 1 FROM hookstride_data.polling_credentials k
    WHERE k.digest = key_digest AND k.project_id = target_project
        AND k.destination_id = target_destination AND k.consumer_id = target_consumer
        AND k.revoked_at IS NULL AND k.expires_at > clock_timestamp()
        AND CASE action WHEN 'read' THEN k.can_read WHEN 'ack' THEN k.can_ack ELSE false END
    FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'HSP03', MESSAGE = 'invalid polling credential';
    END IF;
END;
$function$;

-- Authenticated operations are single transaction statements. They are not
-- yet exposed over HTTP. Raw read/ack remain internal, owner-only primitives.
CREATE OR REPLACE FUNCTION hookstride_data.poll_with_credential(
    key_digest bytea, target_project uuid, target_destination uuid,
    target_consumer uuid, batch_limit integer
) RETURNS TABLE(item_position bigint, item_event_id uuid, item_payload jsonb)
LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
BEGIN
    PERFORM hookstride_data.authorize_polling_consumer(
        key_digest, target_project, target_destination, target_consumer, 'read');
    RETURN QUERY SELECT * FROM hookstride_data.read_polling_batch(
        target_project, target_destination, target_consumer, batch_limit);
END;
$function$;

CREATE OR REPLACE FUNCTION hookstride_data.ack_with_credential(
    key_digest bytea, target_project uuid, target_destination uuid,
    target_consumer uuid, requested_position bigint
) RETURNS bigint LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
BEGIN
    PERFORM hookstride_data.authorize_polling_consumer(
        key_digest, target_project, target_destination, target_consumer, 'ack');
    RETURN hookstride_data.acknowledge_polling_position(
        target_project, target_destination, target_consumer, requested_position);
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.authorize_polling_consumer(bytea, uuid, uuid, uuid, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.poll_with_credential(bytea, uuid, uuid, uuid, integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.ack_with_credential(bytea, uuid, uuid, uuid, bigint) FROM PUBLIC;

-- Trusted control-plane provisioning primitives. No public execution grants.
-- Lock order: project, destination, stream, consumer, credential. The caller
-- must authenticate membership and resolve the current canonical workspace
-- entitlement before publishing a group limit or invoking management.
CREATE OR REPLACE FUNCTION hookstride_data.lock_polling_management_stream(
    target_project uuid, target_destination uuid
) RETURNS bigint LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
DECLARE
    initial_position bigint;
BEGIN
    PERFORM 1 FROM hookstride_data.projects
    WHERE id = target_project AND active AND environment = 'production'
        AND (config_expires_at IS NULL OR config_expires_at > clock_timestamp())
    FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'polling project unavailable';
    END IF;
    PERFORM 1 FROM hookstride_data.destinations
    WHERE project_id = target_project AND id = target_destination AND active
        AND transport = 'polling'
    FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'polling destination unavailable';
    END IF;
    SELECT retained_from - 1 INTO initial_position
    FROM hookstride_data.polling_streams
    WHERE project_id = target_project AND destination_id = target_destination
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'polling stream unavailable';
    END IF;
    RETURN initial_position;
END;
$function$;

CREATE OR REPLACE FUNCTION hookstride_data.create_polling_consumer(
    target_project uuid, target_destination uuid, consumer_name text
) RETURNS uuid LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
DECLARE
    initial_position bigint;
    consumer_id uuid;
BEGIN
    IF consumer_name IS NULL OR length(btrim(consumer_name)) NOT BETWEEN 1 AND 120
        OR consumer_name <> btrim(consumer_name) OR consumer_name ~ '[[:cntrl:]]' THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'invalid polling consumer name';
    END IF;
    initial_position := hookstride_data.lock_polling_management_stream(
        target_project, target_destination);
    -- New groups start at the oldest retained event, not a silently skipped
    -- backlog. The capacity trigger atomically enforces the published limit.
    INSERT INTO hookstride_data.polling_consumers
        (project_id, destination_id, name, acknowledged_position, delivered_position)
    VALUES (target_project, target_destination, consumer_name, initial_position, initial_position)
    RETURNING id INTO consumer_id;
    RETURN consumer_id;
END;
$function$;

CREATE OR REPLACE FUNCTION hookstride_data.issue_polling_credential(
    target_project uuid, target_destination uuid, target_consumer uuid,
    key_digest bytea, allow_read boolean, allow_ack boolean, expiration timestamptz
) RETURNS void LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
BEGIN
    IF key_digest IS NULL OR octet_length(key_digest) <> 32
        OR allow_read IS NULL OR allow_ack IS NULL OR NOT (allow_read OR allow_ack)
        OR expiration IS NULL OR expiration <= clock_timestamp()
        OR NOT isfinite(expiration) THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'invalid polling credential grant';
    END IF;
    PERFORM hookstride_data.lock_polling_management_stream(target_project, target_destination);
    PERFORM 1 FROM hookstride_data.polling_consumers
    WHERE project_id = target_project AND destination_id = target_destination
        AND id = target_consumer FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'polling consumer unavailable';
    END IF;
    -- Bound credential fanout independently of paid group allowances. This is
    -- an operational safety bound; rotation revokes its predecessor in the
    -- same transaction before issuing the successor.
    IF (SELECT count(*) FROM hookstride_data.polling_credentials
        WHERE project_id = target_project AND destination_id = target_destination
            AND consumer_id = target_consumer AND revoked_at IS NULL
            AND expires_at > clock_timestamp()) >= 10 THEN
        RAISE EXCEPTION USING ERRCODE = 'HSP05',
            MESSAGE = 'polling credential capacity reached';
    END IF;
    INSERT INTO hookstride_data.polling_credentials
        (digest, project_id, destination_id, consumer_id, can_read, can_ack, expires_at)
    VALUES (key_digest, target_project, target_destination, target_consumer,
        allow_read, allow_ack, expiration);
END;
$function$;

-- Revocation is monotonic and remains possible for an inactive project.
-- The complete ownership tuple prevents cross-consumer credential mutation.
CREATE OR REPLACE FUNCTION hookstride_data.revoke_polling_credential(
    target_project uuid, target_destination uuid, target_consumer uuid, key_digest bytea
) RETURNS boolean LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
BEGIN
    UPDATE hookstride_data.polling_credentials k
    SET revoked_at = COALESCE(k.revoked_at, clock_timestamp())
    FROM hookstride_data.projects p, hookstride_data.destinations d
    WHERE k.digest = key_digest AND k.project_id = target_project
        AND k.destination_id = target_destination AND k.consumer_id = target_consumer
        AND p.id = k.project_id AND p.environment = 'production'
        AND d.project_id = k.project_id AND d.id = k.destination_id AND d.transport = 'polling';
    RETURN FOUND;
END;
$function$;

REVOKE ALL ON FUNCTION hookstride_data.lock_polling_management_stream(uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.create_polling_consumer(uuid, uuid, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.issue_polling_credential(uuid, uuid, uuid, bytea, boolean, boolean, timestamptz) FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.revoke_polling_credential(uuid, uuid, uuid, bytea) FROM PUBLIC;

-- Bounded polling read: stops at max_bytes inside PostgreSQL using true
-- uncompressed JSON byte length so delivered_position always matches the
-- exact last event returned in the response. Always returns at least 1 item.
CREATE OR REPLACE FUNCTION hookstride_data.read_polling_batch_bounded(
    target_project uuid, target_destination uuid, target_consumer uuid,
    batch_limit integer, max_bytes integer
) RETURNS TABLE(item_position bigint, item_event_id uuid, item_payload jsonb)
LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
DECLARE
    floor_position bigint;
    acknowledged bigint;
BEGIN
    IF batch_limit IS NULL OR batch_limit < 1 OR batch_limit > 100 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'invalid polling batch size';
    END IF;
    IF max_bytes IS NULL OR max_bytes < 1024 OR max_bytes > 4194304 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'invalid polling batch byte limit';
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
    WITH candidates AS MATERIALIZED (
        -- Limit before evaluating payloads. Never materialize the whole
        -- retained stream just to calculate the next batch budget.
        SELECT i.position, i.event_id, e.payload, e.event_type
        FROM hookstride_data.polling_items i
        JOIN hookstride_data.events e ON e.id = i.event_id
            AND e.project_id = i.project_id AND e.destination_id = i.destination_id
        WHERE i.project_id = target_project AND i.destination_id = target_destination
            AND i.position > acknowledged
        ORDER BY i.position
        LIMIT batch_limit
    ), ordered AS MATERIALIZED (
        SELECT c.*, row_number() OVER (ORDER BY c.position) AS rn FROM candidates c
    ), sized AS MATERIALIZED (
        SELECT o.*, COALESCE(hookstride_data.polling_payload_text_size(o.payload,o.rn=1),max_bytes+1) AS payload_bytes
        FROM ordered o
    ), bounded AS (
        SELECT s.*, sum(s.payload_bytes::bigint
            + pg_catalog.octet_length(pg_catalog.to_json(s.event_type)::text) + 256)
            OVER (ORDER BY s.position) AS running_bytes
        FROM sized s
    ), batch AS MATERIALIZED (
        SELECT c.position, c.event_id, c.payload
        FROM bounded c
        WHERE c.rn = 1 OR c.running_bytes <= max_bytes
    ), advanced AS (
        UPDATE hookstride_data.polling_consumers pc
        SET delivered_position = GREATEST(pc.delivered_position,
            COALESCE((SELECT max(b.position) FROM batch b), pc.delivered_position)),
            last_fetch_at = clock_timestamp()
        WHERE pc.project_id = target_project AND pc.destination_id = target_destination
            AND pc.id = target_consumer
        RETURNING pc.id
    )
    SELECT b.position, b.event_id, b.payload FROM batch b CROSS JOIN advanced
    ORDER BY b.position;
END;
$function$;

CREATE OR REPLACE FUNCTION hookstride_data.poll_with_credential_bounded(
    key_digest bytea, target_project uuid, target_destination uuid,
    target_consumer uuid, batch_limit integer, max_bytes integer
) RETURNS TABLE(item_position bigint, item_event_id uuid, item_payload jsonb)
LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
BEGIN
    PERFORM hookstride_data.authorize_polling_consumer(
        key_digest, target_project, target_destination, target_consumer, 'read');
    RETURN QUERY SELECT * FROM hookstride_data.read_polling_batch_bounded(
        target_project, target_destination, target_consumer, batch_limit, max_bytes);
END;
$function$;

REVOKE ALL ON FUNCTION hookstride_data.read_polling_batch_bounded(uuid, uuid, uuid, integer, integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.poll_with_credential_bounded(bytea, uuid, uuid, uuid, integer, integer) FROM PUBLIC;

-- Trusted publisher primitive; deliberately not called by the old HTTP-only
-- configuration publisher. Only canonical Free/Flex/Team allocations or zero
-- (no allocation) can be projected until approved custom contracts exist.
CREATE OR REPLACE FUNCTION hookstride_data.sync_polling_stream(
    target_project uuid, target_destination uuid, approved_group_limit integer
) RETURNS void LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
BEGIN
    IF approved_group_limit IS NULL OR approved_group_limit NOT IN (0, 1, 3, 10) THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'invalid polling group allocation';
    END IF;
    PERFORM 1 FROM hookstride_data.projects
    WHERE id = target_project AND active AND environment = 'production'
        AND config_expires_at > clock_timestamp() FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'polling project unavailable';
    END IF;
    PERFORM 1 FROM hookstride_data.destinations
    WHERE project_id = target_project AND id = target_destination AND active
        AND transport = 'polling' FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'polling destination unavailable';
    END IF;
    INSERT INTO hookstride_data.polling_streams(project_id, destination_id, consumer_group_limit)
    VALUES(target_project, target_destination, approved_group_limit)
    ON CONFLICT(project_id, destination_id) DO UPDATE
    SET consumer_group_limit = EXCLUDED.consumer_group_limit;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.sync_polling_stream(uuid, uuid, integer) FROM PUBLIC;

-- Explicitly deleting a consumer relinquishes only that group's offsets and
-- credentials, never the stream or its accepted events. Allow cleanup of a
-- paused/uncommissioned destination, still bound to its exact ownership.
CREATE OR REPLACE FUNCTION hookstride_data.delete_polling_consumer(
    target_project uuid, target_destination uuid, target_consumer uuid
) RETURNS boolean LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
BEGIN
    PERFORM 1 FROM hookstride_data.projects p
    JOIN hookstride_data.destinations d ON d.project_id = p.id
    WHERE p.id = target_project AND p.environment = 'production'
        AND d.id = target_destination AND d.transport = 'polling'
    FOR SHARE OF p, d;
    IF NOT FOUND THEN RETURN false; END IF;
    PERFORM 1 FROM hookstride_data.polling_streams
    WHERE project_id = target_project AND destination_id = target_destination FOR UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;
    PERFORM 1 FROM hookstride_data.polling_consumers
    WHERE project_id = target_project AND destination_id = target_destination
        AND id = target_consumer FOR UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;
    DELETE FROM hookstride_data.polling_credentials
    WHERE project_id = target_project AND destination_id = target_destination
        AND consumer_id = target_consumer;
    DELETE FROM hookstride_data.polling_consumers
    WHERE project_id = target_project AND destination_id = target_destination
        AND id = target_consumer;
    RETURN FOUND;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.delete_polling_consumer(uuid, uuid, uuid) FROM PUBLIC;
