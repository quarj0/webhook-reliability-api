-- Default-inactive authority: existing HTTP configs retain their current
-- semantics. Once a destination is explicitly mTLS-required, older writers
-- cannot replace its config with an ordinary signing-only configuration.
ALTER TABLE hookstride_data.destination_delivery
    ADD COLUMN IF NOT EXISTS mtls_required boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS mtls_workspace uuid,
    ADD COLUMN IF NOT EXISTS mtls_generation uuid,
    ADD COLUMN IF NOT EXISTS mtls_projection_nonce uuid,
    ADD COLUMN IF NOT EXISTS mtls_expires_at timestamptz;

CREATE OR REPLACE FUNCTION hookstride_data.guard_mtls_delivery_config()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
BEGIN
    IF TG_OP='DELETE' THEN
        IF OLD.mtls_required AND EXISTS(
            SELECT 1 FROM hookstride_data.destinations
            WHERE project_id=OLD.project_id AND id=OLD.destination_id
        ) AND NOT (
            -- Preserve permanent account erasure. Only a caller also able to
            -- delete the canonical project and destination, with an inactive
            -- project and no remaining events, may remove the required fence.
            has_table_privilege(session_user,'hookstride_data.projects','DELETE')
            AND has_table_privilege(session_user,'hookstride_data.destinations','DELETE')
            AND EXISTS(SELECT 1 FROM hookstride_data.projects WHERE id=OLD.project_id AND NOT active)
            AND NOT EXISTS(SELECT 1 FROM hookstride_data.events WHERE project_id=OLD.project_id)
        ) THEN RAISE insufficient_privilege USING MESSAGE='Required mTLS cannot be removed by a publisher'; END IF;
        RETURN OLD;
    END IF;
    IF TG_OP='UPDATE' AND OLD.mtls_required THEN
        IF NOT NEW.mtls_required OR NEW.mtls_workspace IS DISTINCT FROM OLD.mtls_workspace THEN
            RAISE insufficient_privilege USING MESSAGE='Required mTLS scope cannot be downgraded';
        END IF;
        -- Old writers may safely tombstone an expired/inactive destination,
        -- but never replace/extend its authenticated active configuration.
        IF octet_length(NEW.config)>0 AND (
            (NEW.config,NEW.expires_at,NEW.mtls_generation,NEW.mtls_expires_at)
            IS DISTINCT FROM (OLD.config,OLD.expires_at,OLD.mtls_generation,OLD.mtls_expires_at)
            AND NEW.mtls_projection_nonce IS NOT DISTINCT FROM OLD.mtls_projection_nonce
        ) THEN RAISE insufficient_privilege USING MESSAGE='mTLS projection generation unavailable'; END IF;
    END IF;
    IF NEW.mtls_required THEN
        IF NEW.mtls_workspace IS NULL OR NEW.mtls_generation IS NULL OR NEW.mtls_projection_nonce IS NULL THEN
            RAISE check_violation USING MESSAGE='Required mTLS scope incomplete';
        END IF;
        IF octet_length(NEW.config)>0 THEN
            IF NEW.mtls_expires_at IS NULL OR NOT isfinite(NEW.mtls_expires_at)
                OR NEW.expires_at IS DISTINCT FROM NEW.mtls_expires_at
                OR NEW.mtls_expires_at>statement_timestamp()+interval '5 minutes'
                OR octet_length(NEW.config)>262144 THEN
                RAISE check_violation USING MESSAGE='Invalid required mTLS projection';
            END IF;
        ELSIF NEW.expires_at>statement_timestamp() THEN
            RAISE check_violation USING MESSAGE='Required mTLS tombstone must be expired';
        END IF;
    ELSIF NEW.mtls_workspace IS NOT NULL OR NEW.mtls_generation IS NOT NULL
       OR NEW.mtls_projection_nonce IS NOT NULL OR NEW.mtls_expires_at IS NOT NULL THEN
        RAISE check_violation USING MESSAGE='Invalid inactive mTLS metadata';
    END IF;
    RETURN NEW;
END;
$function$;
DROP TRIGGER IF EXISTS destination_mtls_projection_guard ON hookstride_data.destination_delivery;
CREATE TRIGGER destination_mtls_projection_guard
BEFORE INSERT OR UPDATE OR DELETE ON hookstride_data.destination_delivery
FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_mtls_delivery_config();
REVOKE ALL ON FUNCTION hookstride_data.guard_mtls_delivery_config() FROM PUBLIC;

-- Invoker-rights guard distinguishes approved SECURITY DEFINER publication
-- from older table writers, even when they can fabricate a new nonce.
CREATE OR REPLACE FUNCTION hookstride_data.guard_mtls_projection_writer()
RETURNS trigger LANGUAGE plpgsql SECURITY INVOKER SET search_path TO pg_catalog AS $function$
DECLARE table_owner oid;
BEGIN
    SELECT relowner INTO table_owner FROM pg_class WHERE oid=TG_RELID;
    IF to_regrole(current_user)::oid<>table_owner AND (
        (TG_OP='INSERT' AND NEW.mtls_required) OR
        (TG_OP='UPDATE' AND ((NEW.mtls_required,NEW.mtls_workspace,NEW.mtls_generation,
              NEW.mtls_projection_nonce,NEW.mtls_expires_at)
            IS DISTINCT FROM (OLD.mtls_required,OLD.mtls_workspace,OLD.mtls_generation,
              OLD.mtls_projection_nonce,OLD.mtls_expires_at)))
    ) THEN
        RAISE insufficient_privilege USING MESSAGE='mTLS publication requires owner function';
    END IF;
    RETURN NEW;
END;
$function$;
DROP TRIGGER IF EXISTS destination_mtls_projection_writer_guard ON hookstride_data.destination_delivery;
CREATE TRIGGER destination_mtls_projection_writer_guard BEFORE INSERT OR UPDATE
ON hookstride_data.destination_delivery FOR EACH ROW
EXECUTE FUNCTION hookstride_data.guard_mtls_projection_writer();
REVOKE ALL ON FUNCTION hookstride_data.guard_mtls_projection_writer() FROM PUBLIC;


CREATE OR REPLACE FUNCTION hookstride_data.publish_mtls_delivery_projection(
    target_project uuid,target_workspace uuid,target_destination uuid,binding_generation uuid,
    sealed_blob bytea,expiry timestamptz,replay_policy bytea
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
DECLARE
    current_expiry timestamptz;
BEGIN
    IF target_project IS NULL OR target_workspace IS NULL OR target_destination IS NULL OR binding_generation IS NULL
        OR sealed_blob IS NULL OR octet_length(sealed_blob) NOT BETWEEN 29 AND 262144
        OR expiry IS NULL OR NOT isfinite(expiry) OR expiry<=statement_timestamp()
        OR expiry>statement_timestamp()+interval '5 minutes'
        OR (replay_policy IS NOT NULL AND octet_length(replay_policy)<>32) THEN RETURN false; END IF;
    SELECT p.config_expires_at INTO current_expiry
    FROM hookstride_data.projects p
    JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
    JOIN hookstride_data.destinations d ON d.project_id=p.id
    WHERE p.id=target_project AND w.workspace_id=target_workspace AND p.environment='production'
        AND p.active AND p.config_expires_at>statement_timestamp()
        AND d.id=target_destination AND d.transport='http' AND d.active
    FOR SHARE OF p,w,d;
    IF NOT FOUND OR expiry>current_expiry OR NOT hookstride_data.check_mtls_publication_authority(target_project,target_workspace,false,true) THEN RETURN false; END IF;
    INSERT INTO hookstride_data.destination_delivery(
        project_id,destination_id,config,expires_at,mtls_required,mtls_workspace,
        mtls_generation,mtls_projection_nonce,mtls_expires_at,auto_replay_policy,
        auto_replay_config_digest,auto_replay_activated_at
    ) VALUES(target_project,target_destination,sealed_blob,expiry,true,target_workspace,
             binding_generation,gen_random_uuid(),expiry,replay_policy,
             CASE WHEN replay_policy IS NULL THEN NULL ELSE sha256(sealed_blob) END,
             CASE WHEN replay_policy IS NULL THEN NULL ELSE statement_timestamp() END)
    ON CONFLICT(project_id,destination_id) DO UPDATE
    SET config=excluded.config,expires_at=excluded.expires_at,mtls_required=true,
        mtls_workspace=excluded.mtls_workspace,mtls_generation=excluded.mtls_generation,
        mtls_projection_nonce=excluded.mtls_projection_nonce,mtls_expires_at=excluded.mtls_expires_at,
        auto_replay_policy=excluded.auto_replay_policy,
        auto_replay_config_digest=excluded.auto_replay_config_digest,
        auto_replay_activated_at=CASE
            WHEN excluded.auto_replay_policy IS NULL THEN NULL
            WHEN destination_delivery.auto_replay_policy=excluded.auto_replay_policy
                AND destination_delivery.auto_replay_config_digest=sha256(destination_delivery.config)
              THEN COALESCE(destination_delivery.auto_replay_activated_at,excluded.auto_replay_activated_at)
            ELSE excluded.auto_replay_activated_at END
    WHERE NOT destination_delivery.mtls_required OR destination_delivery.mtls_workspace=target_workspace;
    RETURN FOUND;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.publish_mtls_delivery_projection(uuid,uuid,uuid,uuid,bytea,timestamptz,bytea) FROM PUBLIC;


CREATE OR REPLACE FUNCTION hookstride_data.tombstone_required_mtls_delivery(
    target_project uuid,target_workspace uuid,target_destination uuid,binding_generation uuid
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $function$
BEGIN
    IF target_project IS NULL OR target_workspace IS NULL OR target_destination IS NULL OR binding_generation IS NULL THEN RETURN false; END IF;
    PERFORM 1 FROM hookstride_data.projects p
    JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
    JOIN hookstride_data.destinations d ON d.project_id=p.id
    WHERE p.id=target_project AND w.workspace_id=target_workspace AND p.environment='production'
        AND d.id=target_destination AND d.transport='http' FOR SHARE OF p,w,d;
    IF NOT FOUND OR NOT hookstride_data.check_mtls_publication_authority(target_project,target_workspace,false,false) THEN RETURN false; END IF;
    INSERT INTO hookstride_data.destination_delivery(
        project_id,destination_id,config,expires_at,mtls_required,mtls_workspace,
        mtls_generation,mtls_projection_nonce,mtls_expires_at
    ) VALUES(target_project,target_destination,''::bytea,statement_timestamp(),true,target_workspace,
             binding_generation,gen_random_uuid(),NULL)
    ON CONFLICT(project_id,destination_id) DO UPDATE
    SET config=''::bytea,expires_at=statement_timestamp(),mtls_required=true,
        mtls_workspace=excluded.mtls_workspace,mtls_generation=excluded.mtls_generation,
        mtls_projection_nonce=excluded.mtls_projection_nonce,mtls_expires_at=NULL,
        auto_replay_policy=NULL,auto_replay_config_digest=NULL,auto_replay_activated_at=NULL
    WHERE NOT destination_delivery.mtls_required OR destination_delivery.mtls_workspace=target_workspace;
    RETURN FOUND;
END;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.tombstone_required_mtls_delivery(uuid,uuid,uuid,uuid) FROM PUBLIC;


-- Worker may verify only the exact current admitted delivery lease and
-- active configuration digest. Do not grant worker read access to unrelated
-- workspace intake metadata or customer key material.
CREATE OR REPLACE FUNCTION hookstride_data.verify_mtls_delivery_claim(
    target_project uuid,target_workspace uuid,target_destination uuid,binding_generation uuid,
    target_event uuid,lease uuid,config_digest bytea
) RETURNS boolean LANGUAGE sql SECURITY DEFINER STABLE SET search_path TO pg_catalog AS $function$
    SELECT EXISTS(
        SELECT 1 FROM hookstride_data.delivery_outbox o
        JOIN hookstride_data.destinations d ON d.id=o.scope_destination AND d.project_id=o.scope_project
        JOIN hookstride_data.projects p ON p.id=d.project_id
        JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
        JOIN hookstride_data.destination_delivery m ON m.project_id=d.project_id AND m.destination_id=d.id
        JOIN hookstride_data.mtls_runtime_authority a ON a.project_id=p.id AND a.workspace_id=w.workspace_id
        WHERE p.id=target_project AND d.id=target_destination AND w.workspace_id=target_workspace
            AND p.environment='production' AND p.active AND p.config_expires_at>statement_timestamp()
            AND a.worker_login=to_regrole(session_user)::oid AND a.outbound_enabled
            AND a.expires_at>statement_timestamp()
            AND d.active AND d.transport='http' AND m.mtls_required
            AND m.mtls_workspace=target_workspace AND m.mtls_generation=binding_generation
            AND m.mtls_expires_at>statement_timestamp() AND m.expires_at>statement_timestamp()
            AND o.event_id=target_event AND o.lease_token=lease AND o.available_at>statement_timestamp()
            AND sha256(m.config)=config_digest
    )
$function$;
REVOKE ALL ON FUNCTION hookstride_data.verify_mtls_delivery_claim(uuid,uuid,uuid,uuid,uuid,uuid,bytea) FROM PUBLIC;
