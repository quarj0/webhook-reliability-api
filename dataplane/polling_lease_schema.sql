-- Additive dormant per-group delivery lease storage; no runtime grants.
ALTER TABLE hookstride_data.projects
    ADD COLUMN IF NOT EXISTS polling_lease_epoch uuid;
CREATE UNIQUE INDEX IF NOT EXISTS polling_credential_scope_digest_idx
    ON hookstride_data.polling_credentials(digest,project_id,destination_id,consumer_id);

-- At most 100 uncommitted positions and 256 recent ack receipts per group
-- are retained by the bounded claim/ack operations. Store no payload copies.
CREATE TABLE IF NOT EXISTS hookstride_data.polling_group_leases(
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    consumer_id uuid NOT NULL,
    position bigint NOT NULL,
    lease_id uuid NOT NULL,
    lease_epoch uuid NOT NULL,
    credential_digest bytea NOT NULL CHECK(octet_length(credential_digest)=32),
    expires_at timestamptz NOT NULL CHECK(isfinite(expires_at)),
    acknowledged_at timestamptz,
    PRIMARY KEY(project_id,destination_id,consumer_id,position),
    FOREIGN KEY(project_id,destination_id,consumer_id)
        REFERENCES hookstride_data.polling_consumers(project_id,destination_id,id) ON DELETE CASCADE,
    FOREIGN KEY(project_id,destination_id,position)
        REFERENCES hookstride_data.polling_items(project_id,destination_id,position) ON DELETE CASCADE,
    FOREIGN KEY(credential_digest,project_id,destination_id,consumer_id)
        REFERENCES hookstride_data.polling_credentials(digest,project_id,destination_id,consumer_id)
        ON DELETE CASCADE
);
-- Optional for pre-upgrade in-flight rows. The first authorized renewal
-- derives their fixed cap from the original 60-second expiry.
ALTER TABLE hookstride_data.polling_group_leases
    ADD COLUMN IF NOT EXISTS renew_until timestamptz CHECK(isfinite(renew_until));
REVOKE ALL ON TABLE hookstride_data.polling_group_leases FROM PUBLIC;


CREATE OR REPLACE FUNCTION hookstride_data.guard_polling_group_lease_identity()
RETURNS trigger LANGUAGE plpgsql SET search_path TO pg_catalog AS $function$
BEGIN
    IF (NEW.project_id,NEW.destination_id,NEW.consumer_id,NEW.position)
       IS DISTINCT FROM (OLD.project_id,OLD.destination_id,OLD.consumer_id,OLD.position)
       OR (OLD.acknowledged_at IS NOT NULL AND NEW IS DISTINCT FROM OLD)
    THEN
        RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='polling lease identity or ack is immutable';
    END IF;
    RETURN NEW;
END;
$function$;
DROP TRIGGER IF EXISTS polling_group_lease_identity_guard ON hookstride_data.polling_group_leases;
CREATE TRIGGER polling_group_lease_identity_guard
BEFORE UPDATE ON hookstride_data.polling_group_leases
FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_polling_group_lease_identity();
REVOKE ALL ON FUNCTION hookstride_data.guard_polling_group_lease_identity() FROM PUBLIC;
