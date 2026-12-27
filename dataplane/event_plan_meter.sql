-- Review-only same-DB mixed-lot accounting foundation.
-- Not installed by initializeSchema; no public/runtime role grants or routes.
CREATE TABLE IF NOT EXISTS hookstride_data.event_plan_meter_lots (
    lot_id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    target_id uuid NOT NULL,
    purchase_id uuid UNIQUE REFERENCES public.billing_eventplanpurchase(id),
    source_reservation_id uuid UNIQUE REFERENCES public.billing_eventplanlegacyreservation(id),
    free_period_id uuid UNIQUE REFERENCES public.billing_eventplanfreeperiod(id),
    kind text NOT NULL CHECK(kind IN ('free','flex','team')),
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
        (policy='event-v1' AND kind='flex' AND source_reservation_id IS NOT NULL
            AND purchase_id IS NULL AND free_period_id IS NULL)
        OR (policy='payload-64kib-v1' AND kind IN('flex','team') AND purchase_id IS NOT NULL
            AND source_reservation_id IS NULL AND free_period_id IS NULL)
        OR (policy='payload-64kib-v1' AND kind='free' AND free_period_id IS NOT NULL
            AND purchase_id IS NULL AND source_reservation_id IS NULL AND allocated=50000)
    ),
    CHECK(
        (kind='flex' AND period_ends_at IS NULL)
        OR (kind='team' AND period_ends_at IS NOT NULL
            AND extract(epoch FROM period_ends_at-activated_at)=2592000)
        OR (kind='free' AND period_ends_at IS NOT NULL AND period_ends_at>activated_at)
    ),
    CHECK(published_at IS NULL OR published_at=activated_at),
    CHECK(authority_until IS NULL OR (
        published_at IS NOT NULL AND isfinite(authority_until)
        AND (period_ends_at IS NULL OR authority_until<=period_ends_at)
    ))
);
CREATE UNIQUE INDEX IF NOT EXISTS event_plan_meter_one_unsealed_free
    ON hookstride_data.event_plan_meter_lots(workspace_id)
    WHERE kind='free' AND sealed_at IS NULL;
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
-- Current scope is independently refreshable; the historical membership table
-- is append-only because existing receipts/parts retain foreign keys to it.
DO $prior_scope$
BEGIN
    IF to_regclass('hookstride_data.event_plan_meter_current_projects') IS NULL
       AND EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots) THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='historical scope requires reviewed transition';
    END IF;
END;
$prior_scope$;
CREATE TABLE IF NOT EXISTS hookstride_data.event_plan_meter_current_projects (
    lot_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    PRIMARY KEY(lot_id,project_id),
    FOREIGN KEY(lot_id,project_id)
      REFERENCES hookstride_data.event_plan_meter_projects(lot_id,project_id),
    FOREIGN KEY(lot_id,workspace_id)
      REFERENCES hookstride_data.event_plan_meter_lots(lot_id,workspace_id)
);
CREATE TABLE IF NOT EXISTS hookstride_data.event_plan_scope_refresh_witness (
    lot_id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL,
    target_id uuid NOT NULL,
    project_ids uuid[] NOT NULL,
    scope_limit smallint NOT NULL CHECK(scope_limit IN(1,3,10)),
    transaction_id xid8 NOT NULL DEFAULT pg_current_xact_id()
);
REVOKE ALL ON TABLE hookstride_data.event_plan_meter_current_projects,
    hookstride_data.event_plan_scope_refresh_witness FROM PUBLIC;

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
    consumed_before bigint NOT NULL CHECK(consumed_before>=0),
    consumed_after bigint NOT NULL,
    CHECK(consumed_after=consumed_before+units),
    PRIMARY KEY(workspace_id,project_id,receipt_id,lot_id),
    UNIQUE(lot_id,consumed_before),
    UNIQUE(lot_id,consumed_after),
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
    IF candidate.kind='free' THEN
        PERFORM 1 FROM public.billing_eventplanfreeperiod f
        JOIN public.webhooks_account a ON a.id=f.workspace_id AND a.is_active
        WHERE f.id=candidate.free_period_id AND f.workspace_id=candidate.workspace_id
          AND f.target_id=candidate.target_id AND f.runtime_manifest_digest=candidate.runtime_manifest_digest
          AND f.terms_sha256=candidate.terms_sha256 AND f.source_digest=candidate.activation_digest
          AND f.units=candidate.allocated AND f.payload_policy=candidate.policy
          AND f.retention_days=7 AND f.project_limit=1
          AND f.activated_at=candidate.activated_at AND f.period_ends_at=candidate.period_ends_at
          AND f.period_starts_at<=clock_timestamp() AND f.period_ends_at>clock_timestamp()
          AND f.sealed_at IS NULL
          AND NOT EXISTS(SELECT FROM public.billing_eventplanpurchase p
              WHERE p.workspace_id=f.workspace_id AND p.activated_at IS NOT NULL AND p.revoked_at IS NULL
                AND p.seal_requested_at IS NULL AND
                  (p.plan_code='team' AND p.period_ends_at>clock_timestamp()))
        FOR SHARE OF f,a NOWAIT;
    ELSIF candidate.policy='payload-64kib-v1' THEN
        PERFORM 1 FROM public.billing_eventplanpurchase p
        JOIN public.billing_eventplancheckoutquote q ON q.id=p.quote_id
        JOIN public.billing_eventplancheckoutpolicy cp ON cp.id=q.policy_id
        JOIN public.billing_billingcheckoutintent i ON i.id=q.intent_id
        JOIN public.controlplane_billingrecord r ON r.id=p.record_id AND i.charge_id=r.id
        JOIN public.controlplane_projectsubscription s ON s.id=r.subscription_id
        JOIN public.webhooks_project w ON w.id=s.project_id
        JOIN public.webhooks_account a ON a.id=w.account_id
        WHERE p.id=candidate.purchase_id AND p.workspace_id=candidate.workspace_id
          AND q.workspace_id=p.workspace_id AND q.project_id=w.id
          AND w.account_id=p.workspace_id AND w.environment='production'
          AND a.is_active
          AND s.provider IN ('direct','manual')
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
        FOR SHARE OF p,r,s,w,a NOWAIT;
    ELSIF candidate.policy='event-v1' THEN
        -- A later refund of the new purchase cannot erase the separate old lot.
        PERFORM 1 FROM public.billing_eventplanlegacyreservation l
        JOIN public.billing_eventplanpurchase p ON p.id=l.transition_purchase_id
        JOIN public.billing_eventplancheckoutquote q ON q.id=p.quote_id
        JOIN public.billing_eventplancheckoutpolicy cp ON cp.id=q.policy_id
        JOIN public.controlplane_projectsubscription s ON s.id=l.subscription_id
        JOIN public.webhooks_project w ON w.id=s.project_id
        JOIN public.webhooks_account a ON a.id=w.account_id
        WHERE l.id=candidate.source_reservation_id AND l.workspace_id=candidate.workspace_id
          AND l.target_id=candidate.target_id AND p.workspace_id=l.workspace_id
          AND w.account_id=l.workspace_id AND w.environment='production'
          AND a.is_active
          AND s.provider IN ('direct','manual')
          AND l.units=candidate.allocated AND l.balance_before=l.units AND l.balance_after=0
          AND l.terms_sha256=candidate.terms_sha256
          AND l.reservation_digest=candidate.activation_digest
          AND cp.runtime_manifest_digest=candidate.runtime_manifest_digest
          AND p.activated_at=candidate.activated_at AND candidate.kind='flex'
          AND l.revoked_at IS NULL AND l.reconciled_at IS NULL
        FOR SHARE OF l,s,w,a NOWAIT;
    ELSE
        RETURN false;
    END IF;
    RETURN FOUND;
EXCEPTION WHEN lock_not_available THEN
    RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan source scope busy; retry';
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

-- Highest actually funded and unexpired scope; not a sum of pack limits.
-- Exhausted Team still owns the period's 10-project entitlement. Legacy
-- grants and pending unactivated purchases never broaden roster authority.
CREATE OR REPLACE FUNCTION hookstride_data.event_plan_effective_project_limit(owner_id uuid,target uuid)
RETURNS integer LANGUAGE plpgsql SET search_path=pg_catalog AS $scope$
DECLARE candidate hookstride_data.event_plan_meter_lots%ROWTYPE;
BEGIN
    SELECT * INTO candidate FROM hookstride_data.event_plan_meter_lots l
    WHERE l.workspace_id=owner_id AND l.target_id=target AND l.kind='team'
      AND l.policy='payload-64kib-v1' AND l.sealed_at IS NULL
      AND l.activated_at<=clock_timestamp() AND l.period_ends_at>clock_timestamp()
    FOR SHARE NOWAIT;
    IF FOUND AND hookstride_data.event_plan_meter_source_matches(candidate) THEN RETURN 10; END IF;
    FOR candidate IN SELECT l.* FROM hookstride_data.event_plan_meter_lots l
        WHERE l.workspace_id=owner_id AND l.target_id=target AND l.kind='flex' AND l.sealed_at IS NULL
          AND l.activated_at<=clock_timestamp() ORDER BY l.lot_id LIMIT 64 FOR SHARE NOWAIT LOOP
        IF hookstride_data.event_plan_meter_source_matches(candidate) THEN RETURN 3; END IF;
    END LOOP;
    RETURN 1;
END;
$scope$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_effective_project_limit(uuid,uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_exact_active_roster(owner_id uuid,target uuid)
RETURNS uuid[] LANGUAGE plpgsql SET search_path=pg_catalog AS $scope$
DECLARE roster uuid[]; cap integer; valid_count integer;
BEGIN
    cap:=hookstride_data.event_plan_effective_project_limit(owner_id,target);
    SELECT coalesce(array_agg(id ORDER BY id),'{}'::uuid[]) INTO roster
    FROM (SELECT s.id FROM public.webhooks_project s
          WHERE s.account_id=owner_id AND s.environment='production' AND s.is_active
          ORDER BY s.id LIMIT 11 FOR SHARE NOWAIT) active_scope;
    IF cardinality(roster) NOT BETWEEN 1 AND cap OR EXISTS(
        SELECT FROM public.webhooks_project WHERE id=ANY(roster) AND django_admission_epoch IS NULL
    ) THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='active project roster outside purchased capacity';
    END IF;
    PERFORM 1 FROM hookstride_data.projects p
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=owner_id
    JOIN public.webhooks_account a ON a.id=b.workspace_id AND a.is_active
    WHERE p.id=ANY(roster) AND p.active AND p.environment='production'
      AND p.config_expires_at>clock_timestamp() FOR SHARE OF p,b,a NOWAIT;
    GET DIAGNOSTICS valid_count=ROW_COUNT;
    IF valid_count<>cardinality(roster) THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='active project target projection incomplete';
    END IF;
    RETURN roster;
END;
$scope$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_exact_active_roster(uuid,uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_meter_current_scope_matches(
    checked_lot uuid,owner_id uuid,target uuid
) RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $scope$
DECLARE expected uuid[]; actual uuid[];
BEGIN
    expected:=hookstride_data.event_plan_exact_active_roster(owner_id,target);
    SELECT coalesce(array_agg(project_id ORDER BY project_id),'{}'::uuid[]) INTO actual
    FROM hookstride_data.event_plan_meter_current_projects
    WHERE lot_id=checked_lot AND workspace_id=owner_id;
    RETURN actual=expected;
END;
$scope$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_meter_current_scope_matches(uuid,uuid,uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_scope_witness_guard()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $scope$
DECLARE lot hookstride_data.event_plan_meter_lots%ROWTYPE;
BEGIN
    IF TG_OP='UPDATE' THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='scope refresh evidence immutable'; END IF;
    IF TG_OP='DELETE' THEN
        IF OLD.transaction_id IS DISTINCT FROM pg_current_xact_id()
           OR NOT hookstride_data.event_plan_meter_current_scope_matches(OLD.lot_id,OLD.workspace_id,OLD.target_id)
        THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='scope refresh incomplete'; END IF;
        RETURN OLD;
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||NEW.workspace_id::text,0));
    SELECT * INTO lot FROM hookstride_data.event_plan_meter_lots l
    WHERE l.lot_id=NEW.lot_id AND l.workspace_id=NEW.workspace_id AND l.target_id=NEW.target_id
    FOR UPDATE NOWAIT;
    IF NOT FOUND OR NEW.transaction_id IS DISTINCT FROM pg_current_xact_id()
       OR lot.published_at IS NULL OR lot.sealed_at IS NOT NULL
       OR NEW.target_id IS DISTINCT FROM (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
       OR NEW.scope_limit<>hookstride_data.event_plan_effective_project_limit(NEW.workspace_id,NEW.target_id)
       OR NEW.project_ids IS DISTINCT FROM hookstride_data.event_plan_exact_active_roster(NEW.workspace_id,NEW.target_id)
       OR NOT hookstride_data.event_plan_meter_source_matches(lot)
       OR hookstride_data.event_plan_meter_conflicting_grant(NEW.workspace_id)
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='scope refresh source unavailable'; END IF;
    RETURN NEW;
END;
$scope$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_scope_witness_guard() FROM PUBLIC;
CREATE OR REPLACE TRIGGER event_plan_scope_witness_guard BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.event_plan_scope_refresh_witness FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.event_plan_scope_witness_guard();
CREATE OR REPLACE FUNCTION hookstride_data.event_plan_scope_witness_consumed()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $scope$
BEGIN
 IF EXISTS(SELECT FROM hookstride_data.event_plan_scope_refresh_witness w WHERE w.lot_id=NEW.lot_id) THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='unconsumed scope refresh';
 END IF;
 RETURN NULL;
END;
$scope$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_scope_witness_consumed() FROM PUBLIC;
DROP TRIGGER IF EXISTS event_plan_scope_witness_consumed ON hookstride_data.event_plan_scope_refresh_witness;
CREATE CONSTRAINT TRIGGER event_plan_scope_witness_consumed AFTER INSERT
 ON hookstride_data.event_plan_scope_refresh_witness DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.event_plan_scope_witness_consumed();

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_meter_guard_lot()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $meter$
DECLARE
    project_count integer;
    max_projects integer;
    locked_projects integer;
BEGIN
    IF TG_OP='DELETE' THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan lot identity immutable';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||NEW.workspace_id::text,0));
    IF TG_OP='INSERT' THEN
        IF hookstride_data.event_plan_meter_conflicting_grant(NEW.workspace_id)
           OR EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots x
               WHERE x.workspace_id=NEW.workspace_id AND x.sealed_at IS NULL
                 AND ((NEW.kind='free' AND x.kind<>'free') OR (NEW.kind<>'free' AND x.kind='free')))
        THEN
            RAISE EXCEPTION USING ERRCODE='HSB02',
                MESSAGE='event plan competing grant authority';
        END IF;
        IF NEW.target_id IS DISTINCT FROM (
            SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton
        ) OR NEW.published_at IS NOT NULL OR NEW.authority_until IS NOT NULL
           OR NEW.sealed_at IS NOT NULL OR NEW.consumed<>0
           OR NEW.activated_at>clock_timestamp()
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
        -- One immutable adjacent ledger part, indexed by (lot_id,consumed_before).
        -- Never rescan full lot history on the admission path.
        IF NOT EXISTS(
            SELECT FROM hookstride_data.event_plan_meter_parts parts
            WHERE parts.lot_id=NEW.lot_id AND parts.workspace_id=NEW.workspace_id
              AND parts.policy=NEW.policy AND parts.consumed_before=OLD.consumed
              AND parts.consumed_after=NEW.consumed
        ) OR OLD.published_at IS NULL OR OLD.sealed_at IS NOT NULL
           OR OLD.authority_until IS NULL OR OLD.authority_until<=clock_timestamp()
           OR (OLD.period_ends_at IS NOT NULL AND OLD.period_ends_at<=clock_timestamp())
           OR hookstride_data.event_plan_meter_conflicting_grant(NEW.workspace_id)
           OR NOT hookstride_data.event_plan_meter_source_matches(NEW)
        THEN RAISE EXCEPTION USING ERRCODE='HSB02',
            MESSAGE='event plan debit lacks exact adjacent evidence';
        END IF;
    END IF;
    IF NEW.published_at IS DISTINCT FROM OLD.published_at
       OR NEW.authority_until IS DISTINCT FROM OLD.authority_until
          AND NEW.authority_until IS NOT NULL
    THEN
        SELECT count(*) INTO project_count
        FROM hookstride_data.event_plan_meter_current_projects WHERE lot_id=NEW.lot_id;
        max_projects:=hookstride_data.event_plan_effective_project_limit(NEW.workspace_id,NEW.target_id);
        PERFORM 1 FROM hookstride_data.event_plan_meter_current_projects lp
        JOIN hookstride_data.workspace_intake_projects b ON b.project_id=lp.project_id
        JOIN hookstride_data.projects p ON p.id=b.project_id
        JOIN public.webhooks_project w ON w.id=p.id
        JOIN public.webhooks_account a ON a.id=w.account_id
        WHERE lp.lot_id=NEW.lot_id AND lp.workspace_id=NEW.workspace_id
          AND b.workspace_id=NEW.workspace_id
          AND p.active AND p.environment='production' AND p.config_expires_at>clock_timestamp()
          AND w.account_id=NEW.workspace_id AND w.is_active AND w.environment='production'
          AND a.is_active FOR SHARE OF b,p,w,a NOWAIT;
        GET DIAGNOSTICS locked_projects = ROW_COUNT;
        IF NEW.published_at IS NULL OR NEW.sealed_at IS NOT NULL
           OR NEW.authority_until IS NULL OR NEW.authority_until<=clock_timestamp()
           OR NEW.authority_until>clock_timestamp()+interval '120 seconds'
           OR project_count=0 OR locked_projects<>project_count
           OR max_projects IS NULL OR project_count>max_projects
           OR NOT hookstride_data.event_plan_meter_current_scope_matches(NEW.lot_id,NEW.workspace_id,NEW.target_id)
           OR EXISTS(SELECT FROM hookstride_data.event_plan_meter_current_projects s
                     JOIN hookstride_data.projects p ON p.id=s.project_id
                     JOIN public.webhooks_project wp ON wp.id=p.id
                     JOIN public.webhooks_account wa ON wa.id=wp.account_id
                     WHERE s.lot_id=NEW.lot_id AND (NOT p.active OR p.environment<>'production'
                           OR p.config_expires_at IS NULL OR p.config_expires_at<=clock_timestamp()
                           OR wp.account_id<>NEW.workspace_id OR NOT wp.is_active
                           OR wp.environment<>'production' OR NOT wa.is_active))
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
    WHERE lot_id=NEW.lot_id AND workspace_id=NEW.workspace_id FOR UPDATE NOWAIT;
    IF NOT FOUND OR lot.sealed_at IS NOT NULL
       OR (lot.published_at IS NOT NULL AND NOT EXISTS(
           SELECT FROM hookstride_data.event_plan_scope_refresh_witness w
           WHERE w.lot_id=lot.lot_id AND w.workspace_id=lot.workspace_id
             AND w.target_id=lot.target_id AND w.transaction_id=pg_current_xact_id()
             AND NEW.project_id=ANY(w.project_ids)))
       OR NOT EXISTS(
           SELECT FROM hookstride_data.workspace_intake_projects b
           JOIN hookstride_data.projects p ON p.id=b.project_id
           JOIN public.webhooks_project s ON s.id=p.id
           JOIN public.webhooks_account a ON a.id=s.account_id
           WHERE b.project_id=NEW.project_id AND b.workspace_id=NEW.workspace_id
             AND p.active AND p.environment='production'
             AND p.config_expires_at>clock_timestamp()
             AND s.account_id=NEW.workspace_id AND s.is_active AND s.environment='production'
             AND a.is_active
           FOR SHARE OF b,p,s,a NOWAIT
       )
    THEN RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan project outside scope';
    END IF;
    RETURN NEW;
END;
$meter$;
CREATE OR REPLACE TRIGGER event_plan_meter_project_guard BEFORE INSERT OR UPDATE OR DELETE
    ON hookstride_data.event_plan_meter_projects
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.event_plan_meter_guard_project();

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_current_project_guard()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $scope$
DECLARE lot hookstride_data.event_plan_meter_lots%ROWTYPE; item record; valid boolean;
BEGIN
    IF TG_OP='UPDATE' THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='scope identity immutable'; END IF;
    IF TG_OP='INSERT' THEN item:=NEW; ELSE item:=OLD; END IF;
    SELECT * INTO lot FROM hookstride_data.event_plan_meter_lots l WHERE l.lot_id=item.lot_id
      AND l.workspace_id=item.workspace_id FOR SHARE NOWAIT;
    IF NOT FOUND OR lot.sealed_at IS NOT NULL THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='current scope unavailable';
    END IF;
    IF lot.published_at IS NULL AND TG_OP='INSERT' THEN RETURN NEW; END IF;
    SELECT EXISTS(SELECT FROM hookstride_data.event_plan_scope_refresh_witness w
      WHERE w.lot_id=lot.lot_id AND w.workspace_id=lot.workspace_id
        AND w.transaction_id=pg_current_xact_id()
        AND (CASE TG_OP WHEN 'INSERT' THEN item.project_id=ANY(w.project_ids)
                       ELSE NOT item.project_id=ANY(w.project_ids) END)) INTO valid;
    IF NOT valid THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='current scope refresh proof unavailable'; END IF;
    IF TG_OP='INSERT' THEN RETURN NEW; ELSE RETURN OLD; END IF;
END;
$scope$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_current_project_guard() FROM PUBLIC;
CREATE OR REPLACE TRIGGER event_plan_current_project_guard BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.event_plan_meter_current_projects FOR EACH ROW EXECUTE FUNCTION hookstride_data.event_plan_current_project_guard();

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_initial_current_project()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $scope$
BEGIN
    IF EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots l WHERE l.lot_id=NEW.lot_id
              AND l.published_at IS NULL) THEN
        INSERT INTO hookstride_data.event_plan_meter_current_projects(lot_id,workspace_id,project_id)
        VALUES(NEW.lot_id,NEW.workspace_id,NEW.project_id);
    END IF;
    RETURN NEW;
END;
$scope$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_initial_current_project() FROM PUBLIC;
CREATE OR REPLACE TRIGGER event_plan_initial_current_project AFTER INSERT
 ON hookstride_data.event_plan_meter_projects FOR EACH ROW EXECUTE FUNCTION hookstride_data.event_plan_initial_current_project();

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

-- A part is the only counter-changing operation. Each immutable before/after
-- pair is unique per lot. The lot trigger verifies exactly this adjacent row.
CREATE OR REPLACE FUNCTION hookstride_data.event_plan_meter_apply_part()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $meter$
DECLARE
    receipt hookstride_data.event_plan_meter_receipts%ROWTYPE;
    lot hookstride_data.event_plan_meter_lots%ROWTYPE;
    receipt_total integer;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(
        'hookstride-go-escrow:'||NEW.workspace_id::text,0));
    SELECT * INTO receipt FROM hookstride_data.event_plan_meter_receipts
    WHERE workspace_id=NEW.workspace_id AND project_id=NEW.project_id
      AND receipt_id=NEW.receipt_id FOR UPDATE NOWAIT;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan part has no exact receipt';
    END IF;
    SELECT * INTO lot FROM hookstride_data.event_plan_meter_lots
    WHERE lot_id=NEW.lot_id AND workspace_id=NEW.workspace_id FOR UPDATE NOWAIT;
    IF NOT FOUND OR lot.policy<>NEW.policy OR receipt.policy<>NEW.policy
       OR lot.target_id<>receipt.target_id OR NEW.consumed_before<>lot.consumed
       OR NEW.consumed_after>lot.allocated
       OR lot.published_at IS NULL OR lot.sealed_at IS NOT NULL
       OR lot.authority_until IS NULL OR lot.authority_until<=clock_timestamp()
       OR (lot.period_ends_at IS NOT NULL AND lot.period_ends_at<=clock_timestamp())
       OR receipt.target_id IS DISTINCT FROM (
           SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton
       ) OR hookstride_data.event_plan_meter_conflicting_grant(NEW.workspace_id)
    THEN RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan part authority differs';
    END IF;
    PERFORM 1 FROM hookstride_data.event_plan_meter_current_projects lp
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=lp.project_id
    JOIN hookstride_data.projects p ON p.id=b.project_id
    JOIN public.webhooks_project s ON s.id=p.id
    JOIN public.webhooks_account a ON a.id=s.account_id
    WHERE lp.lot_id=NEW.lot_id AND lp.workspace_id=NEW.workspace_id
      AND lp.project_id=NEW.project_id AND b.workspace_id=NEW.workspace_id
      AND p.active AND p.environment='production' AND p.config_expires_at>clock_timestamp()
      AND s.account_id=NEW.workspace_id AND s.is_active AND s.environment='production'
      AND a.is_active FOR SHARE OF b,p,s,a NOWAIT;
    IF NOT FOUND OR NOT hookstride_data.event_plan_meter_source_matches(lot)
       OR NOT hookstride_data.event_plan_meter_current_scope_matches(lot.lot_id,lot.workspace_id,lot.target_id) THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan part scope unavailable';
    END IF;
    -- At most four parts can fit one accepted receipt. This sum is bounded.
    SELECT coalesce(sum(p.units),0) INTO receipt_total
    FROM hookstride_data.event_plan_meter_parts p
    WHERE p.workspace_id=NEW.workspace_id AND p.project_id=NEW.project_id
      AND p.receipt_id=NEW.receipt_id;
    IF receipt_total>receipt.units THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan receipt overcharged';
    END IF;
    UPDATE hookstride_data.event_plan_meter_lots SET consumed=NEW.consumed_after
    WHERE lot_id=NEW.lot_id AND consumed=NEW.consumed_before
      AND sealed_at IS NULL AND authority_until>clock_timestamp();
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan lot changed';
    END IF;
    RETURN NEW;
EXCEPTION WHEN lock_not_available THEN
    RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan scope busy; retry';
END;
$meter$;
CREATE OR REPLACE TRIGGER event_plan_meter_part_apply AFTER INSERT
    ON hookstride_data.event_plan_meter_parts
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.event_plan_meter_apply_part();

-- Explicit offline audit/seal proof; never called by request admission.
CREATE OR REPLACE FUNCTION hookstride_data.event_plan_meter_verify_lot(owner_id uuid, checked_lot uuid)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $meter$
DECLARE
    expected bigint;
    actual numeric;
    last_after bigint;
    contiguous boolean;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||owner_id::text,0));
    SELECT consumed INTO expected FROM hookstride_data.event_plan_meter_lots
    WHERE lot_id=checked_lot AND workspace_id=owner_id FOR SHARE NOWAIT;
    IF NOT FOUND THEN RETURN false; END IF;
    SELECT coalesce(sum(units),0),coalesce(max(consumed_after),0),
           coalesce(bool_and(consumed_before=prior_after),true)
    INTO actual,last_after,contiguous
    FROM (
        SELECT units,consumed_before,consumed_after,
               lag(consumed_after,1,0::bigint) OVER (ORDER BY consumed_before) AS prior_after
        FROM hookstride_data.event_plan_meter_parts WHERE lot_id=checked_lot
    ) evidence;
    RETURN contiguous AND actual=expected AND last_after=expected;
END;
$meter$;

-- Receipt sum and the adjacent applied counter are checked on commit.
CREATE OR REPLACE FUNCTION hookstride_data.event_plan_meter_guard_commit()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $meter$
DECLARE
    expected integer;
    actual numeric;
    lot_expected bigint;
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
        IF lot_expected IS NULL OR lot_expected<NEW.consumed_after THEN
            RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan adjacent debit missing';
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
    IF expected_target IS DISTINCT FROM (
        SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton
    ) THEN RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan target differs';
    END IF;
    PERFORM 1 FROM hookstride_data.workspace_intake_projects b
    JOIN hookstride_data.projects p ON p.id=b.project_id
    JOIN public.webhooks_project s ON s.id=p.id
    JOIN public.webhooks_account a ON a.id=s.account_id
    WHERE b.project_id=scoped_project AND b.workspace_id=owner_id
      AND p.active AND p.environment='production' AND p.config_expires_at>clock_timestamp()
      AND s.account_id=owner_id AND s.is_active AND s.environment='production'
      AND a.is_active
    FOR SHARE OF b,p,s,a NOWAIT;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan project outside scope';
    END IF;
    v_now := clock_timestamp();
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
        JOIN hookstride_data.event_plan_meter_current_projects scope
          ON scope.lot_id=l.lot_id AND scope.workspace_id=l.workspace_id
        WHERE l.workspace_id=owner_id AND l.target_id=expected_target
          AND scope.project_id=scoped_project AND l.policy=policy_group
          AND l.sealed_at IS NULL AND l.published_at IS NOT NULL
          AND l.activated_at<=v_now AND l.authority_until>v_now
          AND (l.period_ends_at IS NULL OR l.period_ends_at>v_now)
          AND l.consumed<l.allocated
        ORDER BY (l.kind='team') DESC,l.activated_at,l.lot_id LIMIT 64 FOR UPDATE OF l NOWAIT
    LOOP
        IF NOT hookstride_data.event_plan_meter_source_matches(candidate)
           OR NOT hookstride_data.event_plan_meter_current_scope_matches(candidate.lot_id,owner_id,expected_target)
        THEN CONTINUE; END IF;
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
        JOIN hookstride_data.event_plan_meter_current_projects scope
          ON scope.lot_id=l.lot_id AND scope.workspace_id=l.workspace_id
        WHERE l.workspace_id=owner_id AND l.target_id=expected_target
          AND scope.project_id=scoped_project AND l.policy=selected
          AND l.sealed_at IS NULL AND l.published_at IS NOT NULL
          AND l.activated_at<=v_now AND l.authority_until>clock_timestamp()
          AND (l.period_ends_at IS NULL OR l.period_ends_at>clock_timestamp())
          AND l.consumed<l.allocated
        ORDER BY (l.kind='team') DESC,l.activated_at,l.lot_id LIMIT 64 FOR UPDATE OF l NOWAIT
    LOOP
        IF NOT hookstride_data.event_plan_meter_source_matches(candidate)
           OR NOT hookstride_data.event_plan_meter_current_scope_matches(candidate.lot_id,owner_id,expected_target)
        THEN CONTINUE; END IF;
        taken := least(remaining::bigint,candidate.allocated-candidate.consumed)::integer;
        INSERT INTO hookstride_data.event_plan_meter_parts(
            workspace_id,project_id,receipt_id,lot_id,policy,units,consumed_before,consumed_after
        ) VALUES(owner_id,scoped_project,acceptance_id,candidate.lot_id,selected,taken,
                 candidate.consumed,candidate.consumed+taken);
        remaining := remaining-taken;
        EXIT WHEN remaining=0;
    END LOOP;
    IF remaining<>0 THEN
        RAISE EXCEPTION USING ERRCODE='HS429', MESSAGE='event plan credit group changed';
    END IF;
    RETURN QUERY SELECT selected,needed,false;
EXCEPTION WHEN lock_not_available THEN
    RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan scope busy; retry';
END;
$meter$;

-- The old grant publisher may not see the owner-only lot inventory. A
-- narrowly scoped trigger enforces exclusivity in the reverse direction.
-- Only grant opening/rebinding takes this lock; ordinary legacy debits remain
-- on their existing row lock path and old sealed grants remain immutable.
CREATE OR REPLACE FUNCTION hookstride_data.event_plan_meter_guard_legacy_grant()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $meter$
BEGIN
    IF NEW.sealed_at IS NULL THEN
        IF NOT pg_try_advisory_xact_lock(hashtextextended(
            'hookstride-go-escrow:'||NEW.workspace_id::text,0))
        THEN RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='workspace finance authority busy; retry';
        END IF;
        IF EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots
                  WHERE workspace_id=NEW.workspace_id AND sealed_at IS NULL)
           OR EXISTS(SELECT FROM public.billing_eventplanfreeperiod WHERE workspace_id=NEW.workspace_id)
           OR EXISTS(SELECT FROM public.billing_eventplanpurchase
                     WHERE workspace_id=NEW.workspace_id AND activated_at IS NOT NULL)
        THEN RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='event plan meter authority still open';
        END IF;
    END IF;
    RETURN NEW;
END;
$meter$;
CREATE OR REPLACE TRIGGER event_plan_meter_legacy_grant_guard
    BEFORE INSERT OR UPDATE OF workspace_id,sealed_at ON hookstride_data.workspace_intake_grants
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.event_plan_meter_guard_legacy_grant();
REVOKE ALL ON FUNCTION hookstride_data.event_plan_meter_guard_legacy_grant() FROM PUBLIC;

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
REVOKE ALL ON FUNCTION hookstride_data.event_plan_meter_apply_part() FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_meter_verify_lot(uuid,uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_meter_debit(
    uuid,uuid,uuid,uuid,text,integer,text
) FROM PUBLIC;

-- Exact owner-only installation proof; no assumptions based only on PUBLIC.
CREATE OR REPLACE FUNCTION hookstride_data.event_plan_meter_assert_owner_only()
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $meter$
DECLARE
    schema_owner oid;
    operator_oid oid;
    object_oid oid;
    candidate record;
BEGIN
    SELECT nspowner INTO schema_owner FROM pg_namespace WHERE nspname='hookstride_data';
    SELECT oid INTO operator_oid FROM pg_roles WHERE rolname=current_user;
    IF current_user<>session_user OR operator_oid IS DISTINCT FROM schema_owner THEN
        RAISE insufficient_privilege USING MESSAGE='Event plan foundation requires schema owner';
    END IF;
    IF EXISTS(
        SELECT FROM pg_default_acl d
        CROSS JOIN LATERAL aclexplode(d.defaclacl) grant_row
        WHERE d.defaclrole=operator_oid
          AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid,'public'::regnamespace::oid)
          AND d.defaclobjtype IN('r','f') AND grant_row.grantee<>operator_oid
    ) THEN
        RAISE insufficient_privilege USING MESSAGE='Event plan default ACL is not owner-only';
    END IF;
    -- Predefined NOLOGIN broad roles intrinsically see tables; exempt only
    -- those role identities themselves, never actual members or SET ROLE paths.
    IF EXISTS(
        SELECT FROM pg_roles r WHERE r.oid<>operator_oid AND NOT r.rolsuper
          AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
          AND (pg_has_role(r.oid,operator_oid,'MEMBER')
            OR pg_has_role(r.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
            OR pg_has_role(r.oid,'pg_write_all_data'::regrole::oid,'MEMBER'))
    ) THEN
        RAISE insufficient_privilege USING MESSAGE='Event plan broad role membership';
    END IF;
    FOREACH object_oid IN ARRAY ARRAY[
        'public.billing_eventplanlegacyreservation'::regclass::oid,
        'public.billing_eventplanfreeperiod'::regclass::oid,
        'hookstride_data.event_plan_meter_lots'::regclass::oid,
        'hookstride_data.event_plan_meter_projects'::regclass::oid,
        'hookstride_data.event_plan_meter_current_projects'::regclass::oid,
        'hookstride_data.event_plan_scope_refresh_witness'::regclass::oid,
        'hookstride_data.event_plan_meter_receipts'::regclass::oid,
        'hookstride_data.event_plan_meter_parts'::regclass::oid
    ] LOOP
        IF (SELECT relowner FROM pg_class WHERE oid=object_oid) IS DISTINCT FROM operator_oid THEN
            RAISE insufficient_privilege USING MESSAGE='Event plan table owner differs';
        END IF;
        IF EXISTS(SELECT FROM pg_class c
            CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
            WHERE c.oid=object_oid AND a.grantee<>operator_oid)
            OR EXISTS(SELECT FROM pg_attribute c
                CROSS JOIN LATERAL aclexplode(c.attacl) a
                WHERE c.attrelid=object_oid AND a.grantee<>operator_oid) THEN
            RAISE insufficient_privilege USING MESSAGE='Event plan explicit table ACL';
        END IF;
        FOR candidate IN SELECT oid FROM pg_roles WHERE oid<>operator_oid AND NOT rolsuper
            AND rolname NOT IN('pg_read_all_data','pg_write_all_data') LOOP
            IF has_table_privilege(candidate.oid,object_oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
               OR has_any_column_privilege(candidate.oid,object_oid,'SELECT,INSERT,UPDATE,REFERENCES')
            THEN RAISE insufficient_privilege USING MESSAGE='Event plan non-owner table access';
            END IF;
        END LOOP;
    END LOOP;
    FOREACH object_oid IN ARRAY ARRAY[
        'public.hookstride_event_plan_reserve_legacy()'::regprocedure::oid,
        'public.hookstride_event_plan_legacy_commit()'::regprocedure::oid,
        'public.hookstride_event_plan_purchase_commit()'::regprocedure::oid,
        'public.hookstride_event_plan_legacy_activation_witness()'::regprocedure::oid,
        'hookstride_data.event_plan_meter_source_matches(hookstride_data.event_plan_meter_lots)'::regprocedure::oid,
        'hookstride_data.event_plan_meter_conflicting_grant(uuid)'::regprocedure::oid,
        'hookstride_data.event_plan_meter_guard_lot()'::regprocedure::oid,
        'hookstride_data.event_plan_effective_project_limit(uuid,uuid)'::regprocedure::oid,
        'hookstride_data.event_plan_exact_active_roster(uuid,uuid)'::regprocedure::oid,
        'hookstride_data.event_plan_meter_current_scope_matches(uuid,uuid,uuid)'::regprocedure::oid,
        'hookstride_data.event_plan_scope_witness_guard()'::regprocedure::oid,
        'hookstride_data.event_plan_scope_witness_consumed()'::regprocedure::oid,
        'hookstride_data.event_plan_current_project_guard()'::regprocedure::oid,
        'hookstride_data.event_plan_initial_current_project()'::regprocedure::oid,
        'hookstride_data.event_plan_meter_guard_project()'::regprocedure::oid,
        'hookstride_data.event_plan_meter_immutable_receipt()'::regprocedure::oid,
        'hookstride_data.event_plan_meter_apply_part()'::regprocedure::oid,
        'hookstride_data.event_plan_meter_guard_commit()'::regprocedure::oid,
        'hookstride_data.event_plan_meter_verify_lot(uuid,uuid)'::regprocedure::oid,
        'hookstride_data.event_plan_meter_debit(uuid,uuid,uuid,uuid,text,integer,text)'::regprocedure::oid,
        'hookstride_data.event_plan_meter_guard_legacy_grant()'::regprocedure::oid,
        'hookstride_data.event_plan_free_target_seal_commit()'::regprocedure::oid,
        'hookstride_data.event_plan_meter_assert_owner_only()'::regprocedure::oid
    ] LOOP
        IF (SELECT proowner FROM pg_proc WHERE oid=object_oid) IS DISTINCT FROM operator_oid
           OR (SELECT prosecdef FROM pg_proc WHERE oid=object_oid) IS DISTINCT FROM
              (object_oid='hookstride_data.event_plan_meter_guard_legacy_grant()'::regprocedure::oid)
        THEN RAISE insufficient_privilege USING MESSAGE='Event plan function authority differs';
        END IF;
        IF EXISTS(SELECT FROM pg_proc p
            CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
            WHERE p.oid=object_oid AND a.grantee<>operator_oid) THEN
            RAISE insufficient_privilege USING MESSAGE='Event plan explicit function ACL';
        END IF;
        FOR candidate IN SELECT oid FROM pg_roles WHERE oid<>operator_oid AND NOT rolsuper LOOP
            IF has_function_privilege(candidate.oid,object_oid,'EXECUTE') THEN
                RAISE insufficient_privilege USING MESSAGE='Event plan non-owner function access';
            END IF;
        END LOOP;
    END LOOP;
END;
$meter$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_meter_assert_owner_only() FROM PUBLIC;


-- A Free target cannot be silently stopped outside its exact calendar source
-- settlement. An actual paid change is proven by the deferred source trigger.
CREATE OR REPLACE FUNCTION hookstride_data.event_plan_free_target_seal_commit()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $free$
BEGIN
 IF NOT EXISTS(SELECT FROM public.billing_eventplanfreeperiod f WHERE f.id=NEW.free_period_id
      AND (f.workspace_id,f.target_id,f.sealed_at,f.consumed)=
          (NEW.workspace_id,NEW.target_id,NEW.sealed_at,NEW.consumed))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Free target seal requires exact source settlement'; END IF;
 RETURN NULL;
END;
$free$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_free_target_seal_commit() FROM PUBLIC;
DROP TRIGGER IF EXISTS event_plan_free_target_seal_commit ON hookstride_data.event_plan_meter_lots;
CREATE CONSTRAINT TRIGGER event_plan_free_target_seal_commit AFTER UPDATE
 ON hookstride_data.event_plan_meter_lots DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
 WHEN(OLD.kind='free' AND OLD.sealed_at IS NULL AND NEW.sealed_at IS NOT NULL)
 EXECUTE FUNCTION hookstride_data.event_plan_free_target_seal_commit();

SELECT hookstride_data.event_plan_meter_assert_owner_only();
