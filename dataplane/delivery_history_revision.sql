-- Bounded, indexed project invalidation counters. There is no backfill or scan
-- of retained events. Every event mutation statement bumps one bucket for each
-- affected project using the transaction's existing ID, so concurrent writes
-- spread across 64 buckets instead of serializing through one project hot row.
CREATE TABLE IF NOT EXISTS hookstride_data.delivery_history_revisions (
    project_id uuid NOT NULL REFERENCES hookstride_data.projects(id) ON DELETE CASCADE,
    bucket smallint NOT NULL CHECK (bucket >= 0 AND bucket < 64),
    revision bigint NOT NULL CHECK (revision > 0),
    PRIMARY KEY (project_id, bucket)
);

-- Static, fully scoped writes only. Restricted delivery and intake workers do
-- not receive direct access to the counters. Transition tables contain only
-- the rows that the triggering statement was already authorized to mutate.
CREATE OR REPLACE FUNCTION hookstride_data.bump_delivery_history_revision()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    shard smallint := (pg_current_xact_id()::text::bigint % 64)::smallint;
BEGIN
    IF TG_TABLE_SCHEMA <> 'hookstride_data' OR TG_TABLE_NAME <> 'events' THEN
        RAISE EXCEPTION 'invalid delivery revision trigger scope';
    END IF;
    INSERT INTO hookstride_data.delivery_history_revisions AS target(project_id,bucket,revision)
    SELECT DISTINCT project_id, shard, 1 FROM changed_events ORDER BY project_id
    ON CONFLICT (project_id,bucket) DO UPDATE SET revision=target.revision+1;
    RETURN NULL;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.bump_delivery_history_revision() FROM PUBLIC;
CREATE OR REPLACE TRIGGER events_history_revision_insert
AFTER INSERT ON hookstride_data.events
REFERENCING NEW TABLE AS changed_events
FOR EACH STATEMENT EXECUTE FUNCTION hookstride_data.bump_delivery_history_revision();
CREATE OR REPLACE TRIGGER events_history_revision_update
AFTER UPDATE ON hookstride_data.events
REFERENCING NEW TABLE AS changed_events
FOR EACH STATEMENT EXECUTE FUNCTION hookstride_data.bump_delivery_history_revision();
CREATE OR REPLACE TRIGGER events_history_revision_delete
AFTER DELETE ON hookstride_data.events
REFERENCING OLD TABLE AS changed_events
FOR EACH STATEMENT EXECUTE FUNCTION hookstride_data.bump_delivery_history_revision();
