-- Review-only Custom funded HTTP delivery authority. Install only with the
-- exact commissioned worker/retention implementation and reviewed privileges.
-- No runtime login, role grant, feature flag or live schema install here.
CREATE TABLE hookstride_data.custom_dispatch_marks (
    lease_token uuid PRIMARY KEY,
    event_id uuid NOT NULL REFERENCES hookstride_data.custom_funded_events(event_id),
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    permitted_at timestamptz NOT NULL,
    lease_expires_at timestamptz NOT NULL CHECK(lease_expires_at>permitted_at)
);
CREATE INDEX custom_dispatch_window ON hookstride_data.custom_dispatch_marks(workspace_id,permitted_at);
CREATE INDEX custom_dispatch_expiry ON hookstride_data.custom_dispatch_marks(workspace_id,lease_expires_at);

CREATE OR REPLACE FUNCTION hookstride_data.custom_dispatch_authorize(
    requested_project uuid, requested_destination uuid, requested_event uuid, requested_lease uuid
) RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $custom$
DECLARE
    funded hookstride_data.custom_funded_events%ROWTYPE;
    lease_expiry timestamptz;
    checked_at timestamptz;
    capacity smallint;
BEGIN
    IF current_setting('transaction_isolation')<>'read committed'
       OR requested_project IS NULL OR requested_destination IS NULL
       OR requested_event IS NULL OR requested_lease IS NULL THEN
        RAISE insufficient_privilege USING MESSAGE='Custom dispatch scope unavailable';
    END IF;
    -- Identity alone is insufficient: exact current commissioned project,
    -- destination, event and live outbox lease. The worker owns no meter rows.
    SELECT o.available_at INTO lease_expiry
      FROM hookstride_data.delivery_outbox o
      JOIN hookstride_data.events e ON e.id=o.event_id
      JOIN hookstride_data.projects p ON p.id=o.scope_project
      JOIN hookstride_data.destinations d
        ON (d.project_id,d.id)=(o.scope_project,o.scope_destination)
      WHERE o.event_id=requested_event AND o.scope_project=requested_project
        AND o.scope_destination=requested_destination AND o.lease_token=requested_lease
        AND e.project_id=o.scope_project AND e.destination_id=o.scope_destination
        AND e.status='delivering' AND d.active AND d.transport='http'
        AND p.active AND p.delivery_authority_epoch>0
        AND p.delivery_authority_epoch::text=current_setting('hookstride.delivery_epoch',true)
        AND p.delivery_authority_login=session_user::regrole::oid
        AND p.delivery_publisher_login<>p.delivery_authority_login
        AND o.available_at>clock_timestamp()
      FOR SHARE OF o,e,p,d NOWAIT;
    IF NOT FOUND THEN
        RAISE insufficient_privilege USING MESSAGE='Custom dispatch lease unavailable';
    END IF;
    SELECT * INTO funded FROM hookstride_data.custom_funded_events WHERE event_id=requested_event;
    IF NOT FOUND THEN
        -- Already-funded legacy work retains its original delivery policy.
        RETURN 'legacy';
    END IF;
    IF funded.project_id<>requested_project OR funded.destination_id<>requested_destination
       OR funded.delivery_capacity_per_second NOT IN(50,75,100,125,150,175,200) THEN
        RAISE insufficient_privilege USING MESSAGE='Custom funded dispatch scope differs';
    END IF;
    PERFORM 1 FROM hookstride_data.workspace_intake_projects b
      JOIN public.webhooks_project sp ON sp.id=b.project_id
      WHERE b.project_id=funded.project_id AND b.workspace_id=funded.workspace_id
        AND sp.account_id=b.workspace_id AND sp.is_active AND sp.environment='production'
      FOR SHARE OF b,sp NOWAIT;
    IF NOT FOUND THEN
        RAISE insufficient_privilege USING MESSAGE='Custom funded dispatch project unavailable';
    END IF;
    -- Separate workspace dispatch lane. Credit exhaustion, source period
    -- sealing or a pending checkout cannot stop already-funded retries.
    IF NOT pg_try_advisory_xact_lock(hashtextextended(
        'hookstride-custom-dispatch:'||funded.workspace_id::text,0)) THEN
        RETURN 'rate_limited';
    END IF;
    checked_at:=clock_timestamp();
    IF lease_expiry<=checked_at OR lease_expiry>checked_at+interval '30 seconds' THEN
        RAISE insufficient_privilege USING MESSAGE='Custom dispatch lease freshness differs';
    END IF;
    IF EXISTS(SELECT FROM hookstride_data.custom_dispatch_marks m
              WHERE m.lease_token=requested_lease) THEN
        -- Ambiguous caller response does not authorize a second HTTP start.
        RETURN 'already_reserved';
    END IF;
    -- Clean only expired leases outside the rolling window; bounded cleanup
    -- keeps per-workspace dispatch rows proportional to live lease history.
    DELETE FROM hookstride_data.custom_dispatch_marks m USING (
        SELECT lease_token FROM hookstride_data.custom_dispatch_marks expired_mark
        WHERE expired_mark.workspace_id=funded.workspace_id AND expired_mark.lease_expires_at<=checked_at
          AND expired_mark.permitted_at<=checked_at-interval '1 second'
        ORDER BY expired_mark.lease_expires_at,expired_mark.lease_token LIMIT 250 FOR UPDATE SKIP LOCKED
    ) expired WHERE m.lease_token=expired.lease_token;
    -- One workspace cap, never add historical/current period or project
    -- rates. A current eligible paid period governs all funded backlog; with
    -- no current paid period, preserve the original accepted rate.
    SELECT g.delivery_capacity_per_second INTO capacity
      FROM hookstride_data.custom_period_grants g
      JOIN public.billing_customworkspaceperiod p ON p.id=g.period_id
      JOIN public.billing_customgoperiodallocation allocation ON allocation.period_id=p.id
      JOIN public.billing_customcheckoutquote q ON q.id=p.quote_id
      JOIN public.billing_customcheckoutpolicy policy ON policy.id=q.policy_id
      JOIN public.billing_workspaceenterprisecontract c ON c.id=g.contract_id
      JOIN public.controlplane_billingrecord r ON r.id=g.billing_record_id
      WHERE g.workspace_id=funded.workspace_id AND g.published_at=g.starts_at
        AND g.sealed_at IS NULL AND g.starts_at<=checked_at AND g.ends_at>checked_at
        AND p.workspace_id=g.workspace_id AND p.starts_at=g.starts_at AND p.ends_at=g.ends_at
        AND p.activation_digest=g.activation_digest AND p.revoked_at IS NULL
        AND p.record_id=g.billing_record_id AND p.contract_id=g.contract_id
        AND policy.revoked_at IS NULL
        AND q.workspace_id=p.workspace_id AND q.terms_digest=g.terms_sha256
        AND policy.runtime_manifest_digest=g.runtime_manifest_digest
        AND p.activation_review_at IS NULL AND allocation.workspace_id=p.workspace_id
        AND allocation.target_id=g.target_id AND allocation.seal_requested_at IS NULL
        AND allocation.reconciled_at IS NULL AND c.workspace_id=g.workspace_id
        AND c.status='approved' AND c.valid_from=g.starts_at AND c.valid_until=g.ends_at
        AND r.status='succeeded' AND r.provider_status='success';
    capacity:=coalesce(capacity,funded.delivery_capacity_per_second);
    IF (SELECT count(*) FROM hookstride_data.custom_dispatch_marks m
        WHERE m.workspace_id=funded.workspace_id
          AND m.permitted_at>checked_at-interval '1 second')>=capacity THEN
        RETURN 'rate_limited';
    END IF;
    INSERT INTO hookstride_data.custom_dispatch_marks(
        lease_token,event_id,workspace_id,project_id,destination_id,permitted_at,lease_expires_at
    ) VALUES(requested_lease,requested_event,funded.workspace_id,requested_project,
             requested_destination,checked_at,lease_expiry);
    RETURN 'permitted';
EXCEPTION WHEN lock_not_available THEN
    RETURN 'rate_limited';
END;
$custom$;

-- Active permit marks cannot be edited or prematurely removed to evade the
-- rolling cap. The only delete is bounded lease/window expiry cleanup.
CREATE OR REPLACE FUNCTION hookstride_data.guard_custom_dispatch_mark()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
BEGIN
    IF TG_OP='UPDATE' THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom dispatch mark is immutable';
    END IF;
    IF TG_OP='DELETE' THEN
        IF OLD.lease_expires_at>clock_timestamp()
           OR OLD.permitted_at>clock_timestamp()-interval '1 second' THEN
            RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom dispatch mark still active';
        END IF;
        RETURN OLD;
    END IF;
    IF NOT EXISTS(
        SELECT FROM hookstride_data.custom_funded_events f
        JOIN hookstride_data.delivery_outbox o ON o.event_id=f.event_id
        JOIN hookstride_data.projects p ON p.id=f.project_id
        WHERE f.event_id=NEW.event_id AND f.workspace_id=NEW.workspace_id
          AND f.project_id=NEW.project_id AND f.destination_id=NEW.destination_id
          AND o.scope_project=NEW.project_id AND o.scope_destination=NEW.destination_id
          AND o.lease_token=NEW.lease_token AND o.available_at=NEW.lease_expires_at
          AND p.delivery_authority_login=session_user::regrole::oid
          AND p.delivery_authority_epoch::text=current_setting('hookstride.delivery_epoch',true)
    ) THEN
        RAISE insufficient_privilege USING MESSAGE='Custom dispatch mark scope unavailable';
    END IF;
    RETURN NEW;
END;
$custom$;
CREATE TRIGGER custom_dispatch_mark_guard BEFORE INSERT OR UPDATE OR DELETE
    ON hookstride_data.custom_dispatch_marks FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.guard_custom_dispatch_mark();

CREATE OR REPLACE FUNCTION hookstride_data.custom_retention_elapsed(
    accepted_at timestamptz, last_activity timestamptz, retention_days integer, observed_at timestamptz
) RETURNS boolean LANGUAGE sql STABLE STRICT SET search_path=pg_catalog AS $custom$
    SELECT retention_days > 0
      AND accepted_at<observed_at-make_interval(days=>retention_days)
      AND last_activity<observed_at-make_interval(days=>retention_days)
$custom$;

-- Serialize published/closed rate authority transitions with issued
-- dispatch marks, without taking the credit reservation lock in workers.
CREATE OR REPLACE FUNCTION hookstride_data.custom_dispatch_transition_lock()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
BEGIN
    IF TG_OP='INSERT' OR (NEW.published_at,NEW.sealed_at)
                        IS DISTINCT FROM (OLD.published_at,OLD.sealed_at) THEN
        PERFORM pg_advisory_xact_lock(hashtextextended(
            'hookstride-custom-dispatch:'||NEW.workspace_id::text,0));
    END IF;
    RETURN NEW;
END;
$custom$;
CREATE TRIGGER custom_dispatch_period_transition BEFORE INSERT OR UPDATE OF published_at,sealed_at
    ON hookstride_data.custom_period_grants FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.custom_dispatch_transition_lock();

-- The existing scoped commissioned retention job also drains expired
-- authorization marks from otherwise idle workspaces, at most 250 per call.
CREATE OR REPLACE FUNCTION hookstride_data.custom_prune_dispatch_marks(requested_project uuid)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
DECLARE workspace uuid; observed_at timestamptz:=statement_timestamp();
BEGIN
    SELECT workspace_id INTO workspace FROM hookstride_data.workspace_intake_projects
      WHERE project_id=requested_project;
    IF NOT FOUND OR NOT pg_try_advisory_xact_lock(hashtextextended(
        'hookstride-custom-dispatch:'||workspace::text,0)) THEN
        RETURN;
    END IF;
    DELETE FROM hookstride_data.custom_dispatch_marks m USING (
        SELECT lease_token FROM hookstride_data.custom_dispatch_marks candidate
        WHERE candidate.workspace_id=workspace AND candidate.lease_expires_at<=observed_at
          AND candidate.permitted_at<=observed_at-interval '1 second'
        ORDER BY candidate.lease_expires_at,candidate.lease_token LIMIT 250 FOR UPDATE SKIP LOCKED
    ) expired WHERE m.lease_token=expired.lease_token;
END;
$custom$;

-- Even an old retention selector cannot erase a funded payload/attempt
-- before its purchased snapshot. The reviewed worker selector avoids
-- selecting these rows early, so other ordinary retention is not stalled.
CREATE OR REPLACE FUNCTION hookstride_data.guard_custom_funded_retention()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $custom$
DECLARE
    funded hookstride_data.custom_funded_events%ROWTYPE;
    event_identity uuid;
    checked_at timestamptz:=statement_timestamp();
BEGIN
    IF TG_TABLE_NAME='events' THEN
        event_identity:=OLD.id;
    ELSE
        event_identity:=OLD.event_id;
    END IF;
    SELECT * INTO funded FROM hookstride_data.custom_funded_events WHERE event_id=event_identity;
    IF NOT FOUND THEN
        RETURN OLD;
    END IF;
    IF NOT hookstride_data.custom_retention_elapsed(
            funded.accepted_at,funded.accepted_at,funded.retention_days,checked_at)
       OR NOT EXISTS(SELECT FROM hookstride_data.events e
           WHERE e.id=event_identity AND e.project_id=funded.project_id
             AND e.destination_id=funded.destination_id AND e.status IN('delivered','failed'))
       OR EXISTS(SELECT FROM hookstride_data.delivery_outbox o WHERE o.event_id=event_identity)
       OR EXISTS(SELECT FROM hookstride_data.delivery_attempts a WHERE a.event_id=event_identity
           AND NOT hookstride_data.custom_retention_elapsed(
              funded.accepted_at,a.finished_at,funded.retention_days,checked_at)) THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Purchased Custom delivery retention active';
    END IF;
    RETURN OLD;
END;
$custom$;
CREATE TRIGGER custom_event_retention_guard BEFORE DELETE ON hookstride_data.events
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_custom_funded_retention();
CREATE TRIGGER custom_attempt_retention_guard BEFORE DELETE ON hookstride_data.delivery_attempts
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_custom_funded_retention();

REVOKE ALL ON TABLE hookstride_data.custom_dispatch_marks FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.custom_dispatch_authorize(uuid,uuid,uuid,uuid),
    hookstride_data.guard_custom_funded_retention(),
    hookstride_data.guard_custom_dispatch_mark(),
    hookstride_data.custom_retention_elapsed(timestamptz,timestamptz,integer,timestamptz),
    hookstride_data.custom_dispatch_transition_lock(),
    hookstride_data.custom_prune_dispatch_marks(uuid) FROM PUBLIC;

DO $custom_delivery_acl$
DECLARE owner_id oid; candidate record; object_oid oid;
BEGIN
    SELECT nspowner INTO owner_id FROM pg_namespace WHERE nspname='hookstride_data';
    IF owner_id<>current_user::regrole::oid OR current_user<>session_user
       OR to_regprocedure('hookstride_data.commission_delivery_claim_login(uuid,name,name,bigint)') IS NULL
       OR to_regprocedure('hookstride_data.prune_commissioned_history(uuid)') IS NULL
       OR (SELECT relowner FROM pg_class
             WHERE oid='hookstride_data.custom_dispatch_marks'::regclass)<>owner_id
       OR EXISTS(SELECT FROM pg_class c
           CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
           WHERE c.oid='hookstride_data.custom_dispatch_marks'::regclass AND a.grantee<>owner_id)
       OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
           WHERE c.attrelid='hookstride_data.custom_dispatch_marks'::regclass AND a.grantee<>owner_id)
       OR EXISTS(SELECT FROM pg_default_acl d
           CROSS JOIN LATERAL aclexplode(d.defaclacl) a
           WHERE d.defaclrole=owner_id AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
             AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_id) THEN
        RAISE insufficient_privilege USING MESSAGE='Custom delivery installation authority differs';
    END IF;
    FOR candidate IN SELECT oid FROM pg_roles WHERE oid<>owner_id AND NOT rolsuper
       AND rolname NOT IN('pg_read_all_data','pg_write_all_data') LOOP
        IF pg_has_role(candidate.oid,owner_id,'MEMBER')
           OR pg_has_role(candidate.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
           OR pg_has_role(candidate.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
           OR has_table_privilege(candidate.oid,'hookstride_data.custom_dispatch_marks',
                                  'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
           OR has_any_column_privilege(candidate.oid,'hookstride_data.custom_dispatch_marks',
                                      'SELECT,INSERT,UPDATE,REFERENCES') THEN
            RAISE insufficient_privilege USING MESSAGE='Custom delivery meter table not owner-only';
        END IF;
    END LOOP;
    FOREACH object_oid IN ARRAY ARRAY[
        'hookstride_data.custom_dispatch_authorize(uuid,uuid,uuid,uuid)'::regprocedure::oid,
        'hookstride_data.guard_custom_funded_retention()'::regprocedure::oid,
        'hookstride_data.guard_custom_dispatch_mark()'::regprocedure::oid,
        'hookstride_data.custom_retention_elapsed(timestamptz,timestamptz,integer,timestamptz)'::regprocedure::oid,
        'hookstride_data.custom_dispatch_transition_lock()'::regprocedure::oid,
        'hookstride_data.custom_prune_dispatch_marks(uuid)'::regprocedure::oid
    ] LOOP
        IF (SELECT proowner FROM pg_proc WHERE oid=object_oid)<>owner_id
           OR EXISTS(SELECT FROM pg_proc p
               CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
               WHERE p.oid=object_oid AND a.grantee<>owner_id) THEN
            RAISE insufficient_privilege USING MESSAGE='Custom delivery function ACL differs';
        END IF;
        FOR candidate IN SELECT oid FROM pg_roles WHERE oid<>owner_id AND NOT rolsuper LOOP
            IF has_function_privilege(candidate.oid,object_oid,'EXECUTE') THEN
                RAISE insufficient_privilege USING MESSAGE='Custom delivery function not owner-only';
            END IF;
        END LOOP;
    END LOOP;
END;
$custom_delivery_acl$;
