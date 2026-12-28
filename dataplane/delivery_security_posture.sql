-- Advisory observation attached only to a real, committed ordinary HTTP
-- attempt by a current commissioned worker. Older and synthetic writers omit
-- the version; a missing/invalid observation never changes delivery authority.
ALTER TABLE hookstride_data.delivery_attempts
    ADD COLUMN IF NOT EXISTS security_policy_version smallint,
    ADD COLUMN IF NOT EXISTS security_project_id uuid,
    ADD COLUMN IF NOT EXISTS security_authority_epoch bigint,
    ADD COLUMN IF NOT EXISTS security_authority_login oid,
    ADD COLUMN IF NOT EXISTS security_handoff_epoch uuid,
    ADD COLUMN IF NOT EXISTS security_observed_at timestamptz;

CREATE INDEX IF NOT EXISTS delivery_security_observation_idx
    ON hookstride_data.delivery_attempts (security_project_id, security_observed_at DESC)
    WHERE security_policy_version = 1;

CREATE OR REPLACE FUNCTION hookstride_data.stamp_delivery_security_observation()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog, pg_temp AS $$
DECLARE
    requested boolean := NEW.security_policy_version = 1;
    scoped_project uuid;
    authority_epoch bigint;
    authority_login oid;
    handoff_epoch uuid;
    observed timestamptz;
BEGIN
    -- Never trust caller-supplied scope, epoch, role or observation timestamp.
    NEW.security_policy_version := NULL;
    NEW.security_project_id := NULL;
    NEW.security_authority_epoch := NULL;
    NEW.security_authority_login := NULL;
    NEW.security_handoff_epoch := NULL;
    NEW.security_observed_at := NULL;
    IF requested IS NOT TRUE THEN RETURN NEW; END IF;

    -- Authority columns are installed by fleet commissioning; older projects
    -- never publish a receipt. The existing attempt authority trigger and
    -- lease-commit transaction still enforce authorization independently.
    SELECT p.id, p.delivery_authority_epoch, p.delivery_authority_login,
           p.delivery_authority_handoff_epoch
      INTO scoped_project, authority_epoch, authority_login, handoff_epoch
      FROM hookstride_data.events e JOIN hookstride_data.projects p ON p.id=e.project_id
     WHERE e.id=NEW.event_id AND p.active AND p.environment='production'
       AND p.config_expires_at>statement_timestamp()
       AND p.delivery_authority_epoch>0 AND p.delivery_authority_handoff_epoch IS NOT NULL
       AND p.delivery_publisher_login IS NOT NULL
       AND p.delivery_authority_login=to_regrole(session_user)::oid
       AND p.delivery_authority_epoch::text=current_setting('hookstride.delivery_epoch',true)
       AND EXISTS(SELECT FROM pg_roles r WHERE r.rolname=session_user
           AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls))
     FOR SHARE OF p;
    IF NOT FOUND THEN RETURN NEW; END IF;
    observed := clock_timestamp();
    -- Stamp at most approximately once per minute per scope; racing delivery
    -- slots can leave a few receipts but never serialize on mutable hot rows.
    IF EXISTS (SELECT FROM hookstride_data.delivery_attempts a
        WHERE a.security_project_id=scoped_project AND a.security_policy_version=1
          AND a.security_authority_epoch=authority_epoch
          AND a.security_authority_login=authority_login
          AND a.security_handoff_epoch=handoff_epoch
          AND a.security_observed_at BETWEEN observed-interval '1 minute' AND observed) THEN
        RETURN NEW;
    END IF;
    NEW.security_policy_version := 1;
    NEW.security_project_id := scoped_project;
    NEW.security_authority_epoch := authority_epoch;
    NEW.security_authority_login := authority_login;
    NEW.security_handoff_epoch := handoff_epoch;
    NEW.security_observed_at := observed;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.stamp_delivery_security_observation() FROM PUBLIC;
CREATE OR REPLACE TRIGGER attempt_security_observation
BEFORE INSERT ON hookstride_data.delivery_attempts
FOR EACH ROW EXECUTE FUNCTION hookstride_data.stamp_delivery_security_observation();
