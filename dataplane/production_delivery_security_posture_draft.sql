-- Dormant additive receipt contract for the restricted production API.
-- Not embedded, rendered, installed or granted by any runtime/bootstrap path.
-- An observation is advisory evidence of one current worker dispatch attempt,
-- never proof of fleet-wide enforcement or of successful receiver delivery.
ALTER TABLE hookstride_data.delivery_attempts
    ADD COLUMN security_policy_version smallint,
    ADD COLUMN security_project_id uuid,
    ADD COLUMN security_authority_epoch bigint,
    ADD COLUMN security_authority_login oid,
    ADD COLUMN security_publisher_login oid,
    ADD COLUMN security_allocation_id uuid,
    ADD COLUMN security_grant_epoch bigint,
    ADD COLUMN security_handoff_epoch uuid,
    ADD COLUMN security_observed_at timestamptz;

CREATE INDEX delivery_security_production_observation_idx
    ON hookstride_data.delivery_attempts (security_project_id, security_observed_at DESC)
    WHERE security_policy_version=1;

-- Same authority predicate for writers and readers. Invoker-only helper,
-- never exposed to the API role; the two definer functions below own scope.
CREATE FUNCTION hookstride_data.delivery_security_current_authority(uuid)
RETURNS SETOF hookstride_data.projects LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
    SELECT p.* FROM hookstride_data.projects p
    JOIN hookstride_data.workspace_intake_projects wp ON wp.project_id=p.id
    JOIN hookstride_data.workspace_intake_grants g ON g.workspace_id=wp.workspace_id
       AND g.allocation_id=p.delivery_authority_allocation_id
       AND g.allocation_epoch=p.delivery_authority_grant_epoch
    JOIN hookstride_data.workspace_intake_grant_projects gp
       ON gp.allocation_id=g.allocation_id AND gp.project_id=p.id
    WHERE p.id=$1 AND p.active AND p.environment='production'
      AND p.config_expires_at>statement_timestamp()
      AND p.delivery_authority_epoch>0
      AND p.delivery_authority_handoff_epoch IS NOT NULL
      AND p.delivery_authority_handoff_epoch<>'00000000-0000-0000-0000-000000000000'::uuid
      AND p.delivery_authority_login=to_regrole('hookstride_prod_go_worker')::oid
      AND p.delivery_publisher_login=to_regrole('hookstride_prod_go_publisher')::oid
      AND g.sealed_at IS NULL AND g.expires_at>statement_timestamp()
      AND EXISTS(SELECT FROM pg_roles r WHERE r.oid=p.delivery_authority_login
          AND r.rolcanlogin AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb
                         OR r.rolreplication OR r.rolbypassrls OR r.rolinherit)
          AND NOT EXISTS(SELECT FROM pg_auth_members m WHERE m.member=r.oid))
      AND EXISTS(SELECT FROM pg_roles r WHERE r.oid=p.delivery_publisher_login
          AND r.rolcanlogin AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb
                         OR r.rolreplication OR r.rolbypassrls OR r.rolinherit)
          AND NOT EXISTS(SELECT FROM pg_auth_members m WHERE m.member=r.oid));
$$;
REVOKE ALL ON FUNCTION hookstride_data.delivery_security_current_authority(uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.stamp_production_delivery_security_observation()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE
    requested boolean := NEW.security_policy_version=1;
    p hookstride_data.projects%ROWTYPE;
    scoped_project uuid;
    observed timestamptz;
    scoped_workspace uuid;
    grant_deadline timestamptz;
BEGIN
    -- Caller fields cannot set identity, authority or timestamp.
    NEW.security_policy_version := NULL;
    NEW.security_project_id := NULL;
    NEW.security_authority_epoch := NULL;
    NEW.security_authority_login := NULL;
    NEW.security_publisher_login := NULL;
    NEW.security_allocation_id := NULL;
    NEW.security_grant_epoch := NULL;
    NEW.security_handoff_epoch := NULL;
    NEW.security_observed_at := NULL;
    IF requested IS NOT TRUE OR session_user<>'hookstride_prod_go_worker'
        OR current_setting('hookstride.security_dispatch_lease',true) IS NULL
    THEN RETURN NEW; END IF;

    -- Normal finishDelivery holds this exact outbox row before inserting an
    -- attempt; the ordinary authority trigger independently checks session and
    -- generation. Require the actual lease and next attempt, including both
    -- denormalized scope fields. No caller-supplied lease is ever persisted.
    SELECT e.project_id INTO scoped_project
    FROM hookstride_data.events e
    JOIN hookstride_data.delivery_outbox o ON o.event_id=e.id
        AND (o.scope_project,o.scope_destination)=(e.project_id,e.destination_id)
    WHERE e.id=NEW.event_id AND o.lease_token IS NOT NULL
      AND o.lease_token::text=current_setting('hookstride.security_dispatch_lease',true)
      AND o.available_at>clock_timestamp()
      AND NEW.attempt_number=o.completed_attempts+1
    FOR SHARE OF o;
    IF NOT FOUND THEN RETURN NEW; END IF;

    -- The new trigger sorts before the existing authority trigger. Preserve
    -- the actual result transaction's outbox -> project lock order, including
    -- a direct writer that did not already lock the outbox.
    PERFORM 1 FROM hookstride_data.projects WHERE id=scoped_project FOR SHARE;
    SELECT * INTO p FROM hookstride_data.delivery_security_current_authority(scoped_project);
    IF NOT FOUND OR p.delivery_authority_epoch::text IS DISTINCT FROM
        current_setting('hookstride.delivery_epoch',true)
    THEN RETURN NEW; END IF;

    -- Skip already-sampled observations before touching the hot grant row.
    observed := clock_timestamp();
    IF EXISTS (SELECT FROM hookstride_data.delivery_attempts a
        WHERE a.security_policy_version=1 AND a.security_project_id=p.id
          AND (a.security_authority_epoch,a.security_authority_login,a.security_publisher_login,
               a.security_allocation_id,a.security_grant_epoch,a.security_handoff_epoch)=
              (p.delivery_authority_epoch,p.delivery_authority_login,p.delivery_publisher_login,
               p.delivery_authority_allocation_id,p.delivery_authority_grant_epoch,p.delivery_authority_handoff_epoch)
          AND a.security_observed_at BETWEEN observed-interval '1 minute' AND observed)
    THEN RETURN NEW; END IF;

    -- Only one prospective sample per scope takes the exact workspace grant
    -- locks, in the same project -> mapping -> grant -> grant-project order
    -- as publisher/meters. Recheck actual wall clock after any lock wait;
    -- statement_timestamp() alone could approve a now-expired lease/grant.
    SELECT wp.workspace_id INTO scoped_workspace
    FROM hookstride_data.workspace_intake_projects wp WHERE wp.project_id=p.id FOR SHARE OF wp;
    IF NOT FOUND THEN RETURN NEW; END IF;
    SELECT g.expires_at INTO grant_deadline FROM hookstride_data.workspace_intake_grants g
    WHERE g.workspace_id=scoped_workspace AND g.allocation_id=p.delivery_authority_allocation_id
      AND g.allocation_epoch=p.delivery_authority_grant_epoch AND g.sealed_at IS NULL
    FOR SHARE OF g;
    IF NOT FOUND THEN RETURN NEW; END IF;
    PERFORM 1 FROM hookstride_data.workspace_intake_grant_projects gp
    WHERE gp.allocation_id=p.delivery_authority_allocation_id AND gp.project_id=p.id
    FOR SHARE OF gp;
    IF NOT FOUND THEN RETURN NEW; END IF;
    observed := clock_timestamp();
    IF p.config_expires_at<=observed OR grant_deadline<=observed OR NOT EXISTS (
        SELECT FROM hookstride_data.events e JOIN hookstride_data.delivery_outbox o ON o.event_id=e.id
        WHERE e.id=NEW.event_id AND e.project_id=p.id
          AND (o.scope_project,o.scope_destination)=(e.project_id,e.destination_id)
          AND o.lease_token::text=current_setting('hookstride.security_dispatch_lease',true)
          AND o.available_at>observed AND NEW.attempt_number=o.completed_attempts+1
    ) THEN RETURN NEW; END IF;

    NEW.security_policy_version := 1;
    NEW.security_project_id := p.id;
    NEW.security_authority_epoch := p.delivery_authority_epoch;
    NEW.security_authority_login := p.delivery_authority_login;
    NEW.security_publisher_login := p.delivery_publisher_login;
    NEW.security_allocation_id := p.delivery_authority_allocation_id;
    NEW.security_grant_epoch := p.delivery_authority_grant_epoch;
    NEW.security_handoff_epoch := p.delivery_authority_handoff_epoch;
    NEW.security_observed_at := observed;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.stamp_production_delivery_security_observation() FROM PUBLIC;
CREATE TRIGGER attempt_00_production_security_observation
BEFORE INSERT ON hookstride_data.delivery_attempts
FOR EACH ROW EXECUTE FUNCTION hookstride_data.stamp_production_delivery_security_observation();

-- Exact dashboard digest uniqueness, not an identity-only authorization.
-- No public EXECUTE; not even production API is granted EXECUTE by this file.
-- Future reviewed role inventory must include this exact function before use.
CREATE FUNCTION hookstride_data.api_delivery_security_posture(bytea,uuid,uuid)
RETURNS TABLE(project text,environment text,runtime_verification text,observed_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
    SELECT p.id::text,p.environment,
        CASE WHEN receipt.observed_at IS NULL THEN 'not_attested' ELSE 'recent_worker_observation' END,
        receipt.observed_at
    FROM hookstride_data.api_dashboard_scope($1) own
    JOIN LATERAL hookstride_data.delivery_security_current_authority(own) p ON true
    LEFT JOIN LATERAL (
        SELECT a.security_observed_at AS observed_at FROM hookstride_data.delivery_attempts a
        WHERE a.security_policy_version=1 AND a.security_project_id=p.id
          AND (a.security_authority_epoch,a.security_authority_login,a.security_publisher_login,
               a.security_allocation_id,a.security_grant_epoch,a.security_handoff_epoch)=
              (p.delivery_authority_epoch,p.delivery_authority_login,p.delivery_publisher_login,
               p.delivery_authority_allocation_id,p.delivery_authority_grant_epoch,p.delivery_authority_handoff_epoch)
          AND a.security_observed_at BETWEEN statement_timestamp()-interval '15 minutes' AND statement_timestamp()
        ORDER BY a.security_observed_at DESC LIMIT 1
    ) receipt ON true
    WHERE session_user='hookstride_prod_go_api'
      AND p.id=$2 AND p.delivery_authority_handoff_epoch=$3;
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_delivery_security_posture(bytea,uuid,uuid) FROM PUBLIC;
