-- Review-only same-DB mixed-lot accounting foundation.
-- Not installed by initializeSchema; no public/runtime role grants or routes.
CREATE TABLE IF NOT EXISTS hookstride_data.event_plan_meter_lots (
    lot_id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    target_id uuid NOT NULL,
    purchase_id uuid UNIQUE REFERENCES public.billing_eventplanpurchase(id),
    source_reservation_id uuid UNIQUE REFERENCES public.billing_eventplanlegacyreservation(id),
    kind text NOT NULL CHECK(kind IN ('flex','team')),
    policy text NOT NULL CHECK(policy IN ('event-v1','payload-64kib-v1')),
    terms_sha256 text NOT NULL CHECK(terms_sha256 ~ '^[a-f0-9]{64}$'),
    runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest ~ '^[a-f0-9]{64}$'),
    activation_digest text NOT NULL CHECK(activation_digest ~ '^[a-f0-9]{64}$'),
    allocated bigint NOT NULL CHECK(allocated>0),
    consumed bigint NOT NULL DEFAULT 0 CHECK(consumed BETWEEN 0 AND allocated),
    activated_at timestamptz NOT NULL CHECK(isfinite(activated_at)),
    period_ends_at timestamptz,
    published_at timestamptz,
    authority_until timestamptz,
    sealed_at timestamptz,
    UNIQUE(lot_id,workspace_id),
    UNIQUE(lot_id,workspace_id,policy),
    CHECK(
        (policy='event-v1' AND kind='flex' AND source_reservation_id IS NOT NULL AND purchase_id IS NULL)
        OR (policy='payload-64kib-v1' AND purchase_id IS NOT NULL AND source_reservation_id IS NULL)
    ),
    CHECK(
        (kind='flex' AND period_ends_at IS NULL)
        OR (kind='team' AND period_ends_at IS NOT NULL
            AND extract(epoch FROM period_ends_at-activated_at)=2592000)
    ),
    CHECK(published_at IS NULL OR published_at=activated_at),
    CHECK(authority_until IS NULL OR (
        published_at IS NOT NULL AND isfinite(authority_until)
        AND (period_ends_at IS NULL OR authority_until<=period_ends_at)
    ))
);
CREATE UNIQUE INDEX IF NOT EXISTS event_plan_meter_one_unsealed_team
    ON hookstride_data.event_plan_meter_lots(workspace_id)
    WHERE kind='team' AND sealed_at IS NULL;
CREATE INDEX IF NOT EXISTS event_plan_meter_workspace_open
    ON hookstride_data.event_plan_meter_lots(workspace_id,policy,activated_at,lot_id)
    WHERE sealed_at IS NULL;

CREATE TABLE IF NOT EXISTS hookstride_data.event_plan_meter_projects (
    lot_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL REFERENCES hookstride_data.projects(id),
    PRIMARY KEY(lot_id,project_id),
    FOREIGN KEY(lot_id,workspace_id)
        REFERENCES hookstride_data.event_plan_meter_lots(lot_id,workspace_id)
);
CREATE TABLE IF NOT EXISTS hookstride_data.event_plan_meter_receipts (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL REFERENCES hookstride_data.projects(id),
    receipt_id uuid NOT NULL,
    target_id uuid NOT NULL,
    kind text NOT NULL CHECK(kind IN ('outbound','inbound','manual_replay')),
    payload_bytes integer NOT NULL CHECK(payload_bytes BETWEEN 0 AND 262144),
    fingerprint_sha256 text NOT NULL CHECK(fingerprint_sha256 ~ '^[a-f0-9]{64}$'),
    policy text NOT NULL CHECK(policy IN ('event-v1','payload-64kib-v1')),
    units integer NOT NULL CHECK(units BETWEEN 1 AND 4),
    accepted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(workspace_id,project_id,receipt_id),
    UNIQUE(workspace_id,project_id,receipt_id,policy),
    CHECK(
        (policy='event-v1' AND units=1)
        OR (policy='payload-64kib-v1' AND units=greatest(1,(payload_bytes+65535)/65536))
    )
);
CREATE TABLE IF NOT EXISTS hookstride_data.event_plan_meter_parts (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    receipt_id uuid NOT NULL,
    lot_id uuid NOT NULL,
    policy text NOT NULL,
    units integer NOT NULL CHECK(units BETWEEN 1 AND 4),
    PRIMARY KEY(workspace_id,project_id,receipt_id,lot_id),
    FOREIGN KEY(workspace_id,project_id,receipt_id,policy)
        REFERENCES hookstride_data.event_plan_meter_receipts(workspace_id,project_id,receipt_id,policy),
    FOREIGN KEY(lot_id,workspace_id,policy)
        REFERENCES hookstride_data.event_plan_meter_lots(lot_id,workspace_id,policy),
    FOREIGN KEY(lot_id,project_id)
        REFERENCES hookstride_data.event_plan_meter_projects(lot_id,project_id)
);
CREATE INDEX IF NOT EXISTS event_plan_meter_parts_lot ON hookstride_data.event_plan_meter_parts(lot_id);

-- Source proof is same DB, exact identity AND workspace/terms. Source revocation
-- locks its own row; a new debit cannot race past a committed stop.
CREATE OR REPLACE FUNCTION hookstride_data.event_plan_meter_source_matches(
    candidate hookstride_data.event_plan_meter_lots
) RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $meter$
BEGIN
    IF candidate.policy='payload-64kib-v1' THEN
        PERFORM 1 FROM public.billing_eventplanpurchase p
        JOIN public.billing_eventplancheckoutquote q ON q.id=p.quote_id
        JOIN public.billing_eventplancheckoutpolicy cp ON cp.id=q.policy_id
        JOIN public.billing_billingcheckoutintent i ON i.id=q.intent_id
        JOIN public.controlplane_billingrecord r ON r.id=p.record_id AND i.charge_id=r.id
        JOIN public.controlplane_projectsubscription s ON s.id=r.subscription_id
        JOIN public.webhooks_project w ON w.id=s.project_id
        WHERE p.id=candidate.purchase_id AND p.workspace_id=candidate.workspace_id
          AND q.workspace_id=p.workspace_id AND q.project_id=w.id
          AND w.account_id=p.workspace_id AND w.environment='production'
          AND r.provider='direct' AND r.status='succeeded' AND r.provider_status='success'
          AND r.plan_code=p.plan_code AND r.external_id ~ '^whr-plan-v2-[0-9a-f]{32}$'
          AND r.purchase_terms->>'version'='2' AND r.purchase_terms->>'quote_id'=q.id::text
          AND r.purchase_terms->>'payload_policy'='payload-64kib-v1'
          AND r.purchase_terms->>'terms_digest'=q.terms_digest
          AND r.purchase_terms->>'plan'=p.plan_code
          AND r.purchase_terms->>'capacity_units'=p.credit_units::text
          AND r.purchase_terms->>'project_limit'=p.project_limit::text
          AND r.purchase_terms->>'retention_days'=p.retention_days::text
          AND q.selection->>'plan'=p.plan_code
          AND q.selection->>'credit_unit_policy_id'=p.payload_policy
          AND q.selection->>'capacity_units'=p.credit_units::text
          AND q.selection->>'workspace_projects'=p.project_limit::text
          AND q.selection->>'retention_days'=p.retention_days::text
          AND q.selection->>'catalog_revision'=cp.catalog_revision
          AND r.amount_minor=q.amount_minor AND r.currency=q.currency
          AND i.subscription_id=r.subscription_id
          AND i.owner_id IS NOT DISTINCT FROM q.owner_id
          AND q.owner_identity<>''
          AND (q.owner_id IS NULL OR q.owner_identity=q.owner_id::text)
          AND i.integration_identity=cp.integration_identity
          AND (
              (p.plan_code='team' AND r.reserved_plan->>'monthly_event_quota'=p.credit_units::text)
              OR (p.plan_code='flex' AND r.reserved_plan->>'credits_per_purchase'=p.credit_units::text)
          )
          AND p.plan_code=candidate.kind AND cp.plan_code=p.plan_code
          AND p.payload_policy=candidate.policy AND p.credit_units=candidate.allocated
          AND p.activated_at=candidate.activated_at
          AND p.period_ends_at IS NOT DISTINCT FROM candidate.period_ends_at
          AND p.activation_digest=candidate.activation_digest
          AND q.terms_digest=candidate.terms_sha256
          AND cp.runtime_manifest_digest=candidate.runtime_manifest_digest
          AND p.revoked_at IS NULL AND p.seal_requested_at IS NULL
          AND p.activation_review_at IS NULL
        FOR SHARE OF p;
    ELSIF candidate.policy='event-v1' THEN
        -- A later refund of the new purchase cannot erase the separate old lot.
        PERFORM 1 FROM public.billing_eventplanlegacyreservation l
        JOIN public.billing_eventplanpurchase p ON p.id=l.transition_purchase_id
        JOIN public.billing_eventplancheckoutquote q ON q.id=p.quote_id
        JOIN public.billing_eventplancheckoutpolicy cp ON cp.id=q.policy_id
        JOIN public.controlplane_projectsubscription s ON s.id=l.subscription_id
        JOIN public.webhooks_project w ON w.id=s.project_id
        WHERE l.id=candidate.source_reservation_id AND l.workspace_id=candidate.workspace_id
          AND l.target_id=candidate.target_id AND p.workspace_id=l.workspace_id
          AND w.account_id=l.workspace_id AND w.environment='production'
          AND l.units=candidate.allocated AND l.balance_before=l.units AND l.balance_after=0
          AND l.terms_sha256=candidate.terms_sha256
          AND l.reservation_digest=candidate.activation_digest
          AND cp.runtime_manifest_digest=candidate.runtime_manifest_digest
          AND p.activated_at=candidate.activated_at AND candidate.kind='flex'
          AND l.revoked_at IS NULL AND l.reconciled_at IS NULL
        FOR SHARE OF l;
    ELSE
        RETURN false;
    END IF;
    RETURN FOUND;
END;
$meter$;

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_meter_conflicting_grant(owner_id uuid)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $meter$
DECLARE conflict boolean;
BEGIN
    IF EXISTS(SELECT FROM hookstride_data.workspace_intake_grants
              WHERE workspace_id=owner_id AND sealed_at IS NULL)
       OR EXISTS(SELECT FROM public.billing_customworkspaceperiod
                 WHERE workspace_id=owner_id AND revoked_at IS NULL
                   AND starts_at<=clock_timestamp() AND ends_at>clock_timestamp())
    THEN RETURN true;
    END IF;
    IF to_regclass('hookstride_data.custom_period_grants') IS NOT NULL THEN
        EXECUTE 'SELECT EXISTS(SELECT FROM hookstride_data.custom_period_grants
                               WHERE workspace_id=$1 AND sealed_at IS NULL)'
        INTO conflict USING owner_id;
        RETURN conflict;
    END IF;
    RETURN false;
END;
$meter$;

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_meter_guard_lot()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $meter$
DECLARE
    project_count integer;
    max_projects integer;
    accounted numeric;
BEGIN
    IF TG_OP='DELETE' THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan lot identity immutable';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||NEW.workspace_id::text,0));
    IF TG_OP='INSERT' THEN
        IF NEW.target_id IS DISTINCT FROM (
            SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton
        ) OR NEW.published_at IS NOT NULL OR NEW.authority_until IS NOT NULL
           OR NEW.sealed_at IS NOT NULL OR NEW.consumed<>0
           OR NEW.activated_at>clock_timestamp()
           OR hookstride_data.event_plan_meter_conflicting_grant(NEW.workspace_id)
           OR NOT hookstride_data.event_plan_meter_source_matches(NEW)
        THEN RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan lot source unavailable';
        END IF;
        RETURN NEW;
    END IF;
    IF to_jsonb(OLD)-ARRAY['consumed','published_at','authority_until','sealed_at'] <>
       to_jsonb(NEW)-ARRAY['consumed','published_at','authority_until','sealed_at']
       OR NEW.consumed<OLD.consumed
       OR (OLD.sealed_at IS NOT NULL AND (
            NEW.sealed_at,NEW.consumed,NEW.authority_until,NEW.published_at
          ) IS DISTINCT FROM (OLD.sealed_at,OLD.consumed,OLD.authority_until,OLD.published_at))
       OR (OLD.published_at IS NOT NULL AND NEW.published_at IS DISTINCT FROM OLD.published_at)
    THEN RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan lot terms immutable';
    END IF;
    IF NEW.consumed<>OLD.consumed THEN
        SELECT coalesce(sum(parts.units),0) INTO accounted
        FROM hookstride_data.event_plan_meter_parts parts WHERE parts.lot_id=NEW.lot_id;
        IF accounted<>NEW.consumed OR OLD.published_at IS NULL OR OLD.sealed_at IS NOT NULL
           OR OLD.authority_until IS NULL OR OLD.authority_until<=clock_timestamp()
           OR hookstride_data.event_plan_meter_conflicting_grant(NEW.workspace_id)
           OR NOT hookstride_data.event_plan_meter_source_matches(NEW)
        THEN RAISE EXCEPTION USING ERRCODE='HSB02',
            MESSAGE='event plan debit lacks exact authority';
        END IF;
    END IF;
    IF NEW.published_at IS DISTINCT FROM OLD.published_at
       OR NEW.authority_until IS DISTINCT FROM OLD.authority_until
          AND NEW.authority_until IS NOT NULL
    THEN
        SELECT count(*) INTO project_count
        FROM hookstride_data.event_plan_meter_projects WHERE lot_id=NEW.lot_id;
        IF NEW.purchase_id IS NOT NULL THEN
            SELECT project_limit INTO max_projects
            FROM public.billing_eventplanpurchase WHERE id=NEW.purchase_id;
        ELSE
            SELECT p.project_limit INTO max_projects
            FROM public.billing_eventplanlegacyreservation r
            JOIN public.billing_eventplanpurchase p ON p.id=r.transition_purchase_id
            WHERE r.id=NEW.source_reservation_id;
        END IF;
        IF NEW.published_at IS NULL OR NEW.sealed_at IS NOT NULL
           OR NEW.authority_until IS NULL OR NEW.authority_until<=clock_timestamp()
           OR NEW.authority_until>clock_timestamp()+interval '120 seconds'
           OR project_count=0 OR max_projects IS NULL OR project_count>max_projects
           OR EXISTS(SELECT FROM hookstride_data.event_plan_meter_projects s
                     JOIN hookstride_data.projects p ON p.id=s.project_id
                     WHERE s.lot_id=NEW.lot_id AND (NOT p.active OR p.environment<>'production'
                           OR p.config_expires_at IS NULL OR p.config_expires_at<=clock_timestamp()))
           OR hookstride_data.event_plan_meter_conflicting_grant(NEW.workspace_id)
           OR NOT hookstride_data.event_plan_meter_source_matches(NEW)
        THEN RAISE EXCEPTION USING ERRCODE='HSB02',
            MESSAGE='event plan publication scope unavailable';
        END IF;
    END IF;
    RETURN NEW;
END;
$meter$;
CREATE OR REPLACE TRIGGER event_plan_meter_lot_guard BEFORE INSERT OR UPDATE OR DELETE
    ON hookstride_data.event_plan_meter_lots
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.event_plan_meter_guard_lot();

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_meter_guard_project()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $meter$
DECLARE lot hookstride_data.event_plan_meter_lots%ROWTYPE;
BEGIN
    IF TG_OP<>'INSERT' THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan project scope immutable';
    END IF;
    SELECT * INTO lot FROM hookstride_data.event_plan_meter_lots
    WHERE lot_id=NEW.lot_id AND workspace_id=NEW.workspace_id FOR UPDATE;
    IF NOT FOUND OR lot.published_at IS NOT NULL OR lot.sealed_at IS NOT NULL
       OR NOT EXISTS(
           SELECT FROM hookstride_data.workspace_intake_projects b
           JOIN hookstride_data.projects p ON p.id=b.project_id
           JOIN public.webhooks_project s ON s.id=p.id
           WHERE b.project_id=NEW.project_id AND b.workspace_id=NEW.workspace_id
             AND p.active AND p.environment='production'
             AND p.config_expires_at>clock_timestamp()
             AND s.account_id=NEW.workspace_id AND s.is_active AND s.environment='production'
       )
    THEN RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan project outside scope';
    END IF;
    RETURN NEW;
END;
$meter$;
CREATE OR REPLACE TRIGGER event_plan_meter_project_guard BEFORE INSERT OR UPDATE OR DELETE
    ON hookstride_data.event_plan_meter_projects
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.event_plan_meter_guard_project();

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_meter_immutable_receipt()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $meter$
BEGIN
    RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan debit evidence immutable';
END;
$meter$;
CREATE OR REPLACE TRIGGER event_plan_meter_receipt_immutable BEFORE UPDATE OR DELETE
    ON hookstride_data.event_plan_meter_receipts
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.event_plan_meter_immutable_receipt();
CREATE OR REPLACE TRIGGER event_plan_meter_part_immutable BEFORE UPDATE OR DELETE
    ON hookstride_data.event_plan_meter_parts
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.event_plan_meter_immutable_receipt();

-- Receipt and lot sums are checked on commit, not on transient insertion order.
CREATE OR REPLACE FUNCTION hookstride_data.event_plan_meter_guard_commit()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $meter$
DECLARE
    expected integer;
    actual numeric;
    lot_expected bigint;
    lot_actual numeric;
BEGIN
    SELECT units INTO expected FROM hookstride_data.event_plan_meter_receipts
    WHERE workspace_id=NEW.workspace_id AND project_id=NEW.project_id
      AND receipt_id=NEW.receipt_id;
    SELECT coalesce(sum(p.units),0) INTO actual FROM hookstride_data.event_plan_meter_parts p
    WHERE p.workspace_id=NEW.workspace_id AND p.project_id=NEW.project_id
      AND p.receipt_id=NEW.receipt_id;
    IF expected IS NULL OR actual<>expected THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan receipt parts differ';
    END IF;
    IF TG_TABLE_NAME='event_plan_meter_parts' THEN
        SELECT consumed INTO lot_expected FROM hookstride_data.event_plan_meter_lots
        WHERE lot_id=NEW.lot_id;
        SELECT coalesce(sum(p.units),0) INTO lot_actual
        FROM hookstride_data.event_plan_meter_parts p WHERE p.lot_id=NEW.lot_id;
        IF lot_expected IS NULL OR lot_actual<>lot_expected THEN
            RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan lot ledger differs';
        END IF;
    END IF;
    RETURN NEW;
END;
$meter$;
DROP TRIGGER IF EXISTS event_plan_meter_receipt_complete
    ON hookstride_data.event_plan_meter_receipts;
CREATE CONSTRAINT TRIGGER event_plan_meter_receipt_complete
    AFTER INSERT ON hookstride_data.event_plan_meter_receipts
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.event_plan_meter_guard_commit();
DROP TRIGGER IF EXISTS event_plan_meter_part_complete
    ON hookstride_data.event_plan_meter_parts;
CREATE CONSTRAINT TRIGGER event_plan_meter_part_complete
    AFTER INSERT ON hookstride_data.event_plan_meter_parts
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.event_plan_meter_guard_commit();

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_meter_debit(
    owner_id uuid, expected_target uuid, scoped_project uuid, acceptance_id uuid,
    acceptance_kind text, raw_bytes integer, request_digest text
) RETURNS TABLE(unit_policy text, charged_units integer, duplicate boolean)
LANGUAGE plpgsql SET search_path=pg_catalog AS $meter$
DECLARE
    prior hookstride_data.event_plan_meter_receipts%ROWTYPE;
    candidate hookstride_data.event_plan_meter_lots%ROWTYPE;
    v_now timestamptz;
    payload_units integer;
    selected text;
    policy_group text;
    team_policy text;
    legacy_available numeric := 0;
    payload_available numeric := 0;
    needed integer;
    taken integer;
    remaining integer;
    accounted numeric;
BEGIN
    IF owner_id IS NULL OR expected_target IS NULL OR scoped_project IS NULL
       OR acceptance_id IS NULL OR acceptance_kind IS NULL
       OR acceptance_kind NOT IN ('outbound','inbound','manual_replay')
       OR raw_bytes IS NULL OR raw_bytes NOT BETWEEN 0 AND 262144
       OR request_digest IS NULL OR request_digest !~ '^[a-f0-9]{64}$'
    THEN RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='invalid event plan debit scope';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||owner_id::text,0));
    v_now := clock_timestamp();
    IF expected_target IS DISTINCT FROM (
        SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton
    ) THEN RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan target differs';
    END IF;
    PERFORM 1 FROM hookstride_data.workspace_intake_projects b
    JOIN hookstride_data.projects p ON p.id=b.project_id
    JOIN public.webhooks_project s ON s.id=p.id
    WHERE b.project_id=scoped_project AND b.workspace_id=owner_id
      AND p.active AND p.environment='production' AND p.config_expires_at>v_now
      AND s.account_id=owner_id AND s.is_active AND s.environment='production'
    FOR SHARE OF b,p;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan project outside scope';
    END IF;
    SELECT * INTO prior FROM hookstride_data.event_plan_meter_receipts
     WHERE workspace_id=owner_id AND project_id=scoped_project AND receipt_id=acceptance_id;
    IF FOUND THEN
        SELECT coalesce(sum(parts.units),0) INTO accounted
        FROM hookstride_data.event_plan_meter_parts parts
        WHERE parts.workspace_id=owner_id AND parts.project_id=scoped_project
          AND parts.receipt_id=acceptance_id;
        IF (prior.target_id,prior.kind,prior.payload_bytes,prior.fingerprint_sha256) IS DISTINCT FROM
           (expected_target,acceptance_kind,raw_bytes,request_digest)
           OR accounted<>prior.units
        THEN RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan receipt differs';
        END IF;
        RETURN QUERY SELECT prior.policy,prior.units,true;
        RETURN;
    END IF;
    IF hookstride_data.event_plan_meter_conflicting_grant(owner_id) THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='other grant authority is not sealed';
    END IF;
    payload_units := greatest(1,(raw_bytes+65535)/65536);
    -- A debit needs at most four nonempty lots. Bound examination of stale
    -- projections per policy; exhausted rows never hide later funded lots.
    FOREACH policy_group IN ARRAY ARRAY['event-v1','payload-64kib-v1'] LOOP
    FOR candidate IN SELECT l.* FROM hookstride_data.event_plan_meter_lots l
        JOIN hookstride_data.event_plan_meter_projects scope
          ON scope.lot_id=l.lot_id AND scope.workspace_id=l.workspace_id
        WHERE l.workspace_id=owner_id AND l.target_id=expected_target
          AND scope.project_id=scoped_project AND l.policy=policy_group
          AND l.sealed_at IS NULL AND l.published_at IS NOT NULL
          AND l.activated_at<=v_now AND l.authority_until>v_now
          AND (l.period_ends_at IS NULL OR l.period_ends_at>v_now)
          AND l.consumed<l.allocated
        ORDER BY (l.kind='team') DESC,l.activated_at,l.lot_id LIMIT 64 FOR UPDATE OF l
    LOOP
        IF NOT hookstride_data.event_plan_meter_source_matches(candidate) THEN CONTINUE; END IF;
        IF candidate.policy='event-v1' THEN
            legacy_available := legacy_available+candidate.allocated-candidate.consumed;
        ELSE
            payload_available := payload_available+candidate.allocated-candidate.consumed;
        END IF;
        IF candidate.kind='team' THEN team_policy := candidate.policy; END IF;
    END LOOP;
    END LOOP;
    IF team_policy='payload-64kib-v1' AND payload_available>=payload_units THEN
        selected := team_policy;
    ELSIF legacy_available>=1 THEN
        selected := 'event-v1';
    ELSIF payload_available>=payload_units THEN
        selected := 'payload-64kib-v1';
    ELSE
        RAISE EXCEPTION USING ERRCODE='HS429', MESSAGE='event plan credits exhausted';
    END IF;
    needed := CASE WHEN selected='event-v1' THEN 1 ELSE payload_units END;
    remaining := needed;
    INSERT INTO hookstride_data.event_plan_meter_receipts(
        workspace_id,project_id,receipt_id,target_id,kind,payload_bytes,fingerprint_sha256,policy,units
    ) VALUES(owner_id,scoped_project,acceptance_id,expected_target,acceptance_kind,
             raw_bytes,request_digest,selected,needed);
    FOR candidate IN SELECT l.* FROM hookstride_data.event_plan_meter_lots l
        JOIN hookstride_data.event_plan_meter_projects scope
          ON scope.lot_id=l.lot_id AND scope.workspace_id=l.workspace_id
        WHERE l.workspace_id=owner_id AND l.target_id=expected_target
          AND scope.project_id=scoped_project AND l.policy=selected
          AND l.sealed_at IS NULL AND l.published_at IS NOT NULL
          AND l.activated_at<=v_now AND l.authority_until>clock_timestamp()
          AND (l.period_ends_at IS NULL OR l.period_ends_at>clock_timestamp())
          AND l.consumed<l.allocated
        ORDER BY (l.kind='team') DESC,l.activated_at,l.lot_id LIMIT 64 FOR UPDATE OF l
    LOOP
        IF NOT hookstride_data.event_plan_meter_source_matches(candidate) THEN CONTINUE; END IF;
        taken := least(remaining::bigint,candidate.allocated-candidate.consumed)::integer;
        INSERT INTO hookstride_data.event_plan_meter_parts(
            workspace_id,project_id,receipt_id,lot_id,policy,units
        ) VALUES(owner_id,scoped_project,acceptance_id,candidate.lot_id,selected,taken);
        UPDATE hookstride_data.event_plan_meter_lots SET consumed=consumed+taken
        WHERE lot_id=candidate.lot_id AND consumed=candidate.consumed
          AND sealed_at IS NULL AND authority_until>clock_timestamp();
        IF NOT FOUND THEN
            RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan lot changed';
        END IF;
        remaining := remaining-taken;
        EXIT WHEN remaining=0;
    END LOOP;
    IF remaining<>0 THEN
        RAISE EXCEPTION USING ERRCODE='HS429', MESSAGE='event plan credit group changed';
    END IF;
    RETURN QUERY SELECT selected,needed,false;
END;
$meter$;

REVOKE ALL ON TABLE hookstride_data.event_plan_meter_lots,
    hookstride_data.event_plan_meter_projects,
    hookstride_data.event_plan_meter_receipts,
    hookstride_data.event_plan_meter_parts FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_meter_source_matches(
    hookstride_data.event_plan_meter_lots
) FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_meter_conflicting_grant(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_meter_guard_lot() FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_meter_guard_project() FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_meter_immutable_receipt() FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_meter_guard_commit() FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_meter_debit(
    uuid,uuid,uuid,uuid,text,integer,text
) FROM PUBLIC;
