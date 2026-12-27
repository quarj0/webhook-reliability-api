-- Review-only Custom outbound debit primitive. Never loaded by normal init.
-- Only a credential-verified acceptance wrapper may call this owner primitive,
-- after writing the canonical acceptance receipt and event/outbox in its own
-- transaction. The shared adapter will bind the raw measurement; no customer
-- supplied byte count, new route, checkout readiness or EXECUTE grant here.
CREATE TABLE hookstride_data.custom_funded_events (
    event_id uuid PRIMARY KEY,
    period_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    acceptance_scope text NOT NULL,
    key_digest bytea NOT NULL CHECK(octet_length(key_digest)=32),
    acceptance_fingerprint bytea NOT NULL CHECK(octet_length(acceptance_fingerprint)=32),
    raw_bytes integer NOT NULL CHECK(raw_bytes BETWEEN 1 AND 262144),
    charged_units smallint NOT NULL CHECK(charged_units=greatest(1,(raw_bytes+65535)/65536)),
    accepted_at timestamptz NOT NULL,
    retention_days smallint NOT NULL CHECK(retention_days BETWEEN 7 AND 360),
    delivery_capacity_per_second smallint NOT NULL
        CHECK(delivery_capacity_per_second IN(50,75,100,125,150,175,200)),
    FOREIGN KEY(period_id,workspace_id) REFERENCES
        hookstride_data.custom_period_grants(period_id,workspace_id),
    FOREIGN KEY(period_id,project_id) REFERENCES
        hookstride_data.custom_period_projects(period_id,project_id)
);
CREATE INDEX custom_funded_events_period ON hookstride_data.custom_funded_events(period_id,event_id);

-- The immutable debit witness is independent of the payload row and survives
-- payload retention. No raw payload, idempotency key or provider data kept.
CREATE OR REPLACE FUNCTION hookstride_data.custom_preserve_funded_event()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
BEGIN
    RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom funded receipt is immutable';
END;
$custom$;
CREATE TRIGGER custom_funded_event_immutable BEFORE UPDATE OR DELETE
    ON hookstride_data.custom_funded_events FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.custom_preserve_funded_event();

CREATE OR REPLACE FUNCTION hookstride_data.custom_debit_outbound(
    requested_project uuid, accepted_event uuid, receipt_scope text,
    receipt_key text, receipt_fingerprint bytea, measured_bytes integer
) RETURNS smallint LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
DECLARE
    requested_workspace uuid;
    destination uuid;
    accepted_at timestamptz;
    grant_row hookstride_data.custom_period_grants%ROWTYPE;
    existing hookstride_data.custom_funded_events%ROWTYPE;
    units smallint;
    checked_at timestamptz;
BEGIN
    IF requested_project IS NULL OR accepted_event IS NULL
       OR receipt_scope IS NULL OR receipt_key IS NULL OR receipt_key=''
       OR receipt_fingerprint IS NULL OR octet_length(receipt_fingerprint)<>32
       OR measured_bytes IS NULL OR measured_bytes NOT BETWEEN 1 AND 262144 THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom meter input unavailable';
    END IF;
    SELECT workspace_id INTO requested_workspace
      FROM hookstride_data.workspace_intake_projects WHERE project_id=requested_project;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom project scope unavailable';
    END IF;
    -- Same lock order as source activation. The current commercial workspace
    -- lock revalidates after any competing refund or ownership transition.
    PERFORM pg_advisory_xact_lock(hashtextextended(
        'hookstride-go-escrow:'||requested_workspace::text,0));
    PERFORM 1 FROM public.webhooks_account WHERE id=requested_workspace AND is_active FOR UPDATE;
    IF NOT FOUND OR NOT EXISTS(
        SELECT FROM hookstride_data.workspace_intake_projects b
        JOIN hookstride_data.projects p ON p.id=b.project_id
        JOIN public.webhooks_project sp ON sp.id=p.id
        WHERE b.project_id=requested_project AND b.workspace_id=requested_workspace
          AND p.active AND p.environment='production'
          AND sp.is_active AND sp.environment='production' AND sp.account_id=b.workspace_id
    ) THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom project scope unavailable';
    END IF;

    -- A canonical accepted event must really belong to the exact scoped
    -- receipt, not a preallocated caller-provided ID. Only ordinary outbound
    -- events are allowed here; manual replay and inbound have separate proof.
    SELECT e.destination_id,e.created_at
      INTO destination,accepted_at
      FROM hookstride_data.events e
      JOIN hookstride_data.acceptance_receipts r ON r.project_id=e.project_id
      WHERE e.id=accepted_event AND e.project_id=requested_project
        AND e.source_id IS NULL
        AND e.replayed_from IS NULL
        AND r.scope=receipt_scope AND r.idempotency_key=receipt_key
        AND r.fingerprint=receipt_fingerprint
        AND jsonb_typeof(r.result)='array'
        AND r.result @> jsonb_build_array(jsonb_build_object('id',accepted_event::text))
        AND ((e.idempotency_key=receipt_key AND r.scope IN(e.destination_id::text,'fanout'))
             OR (e.idempotency_key IS NULL AND r.scope='versioned-outbound'
                 AND receipt_key=accepted_event::text));
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom canonical receipt unavailable';
    END IF;
    SELECT * INTO existing FROM hookstride_data.custom_funded_events WHERE event_id=accepted_event;
    IF FOUND THEN
        IF (existing.workspace_id,existing.project_id,existing.destination_id,
            existing.acceptance_scope,existing.key_digest,existing.acceptance_fingerprint)
           IS DISTINCT FROM (requested_workspace,requested_project,destination,receipt_scope,
            sha256(convert_to(receipt_key,'UTF8')),receipt_fingerprint) THEN
            RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom receipt identity differs';
        END IF;
        -- A duplicate may have a different JSON wire formatting. The original
        -- accepted measurement is authoritative; never debit twice.
        RETURN existing.charged_units;
    END IF;
    IF NOT EXISTS(SELECT FROM hookstride_data.delivery_outbox o
        WHERE o.event_id=accepted_event AND o.scope_project=requested_project
          AND o.scope_destination=destination AND o.lease_token IS NULL) THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom funded outbox unavailable';
    END IF;
    SELECT g.* INTO grant_row FROM hookstride_data.custom_period_grants g
    JOIN hookstride_data.custom_period_projects gp ON gp.period_id=g.period_id
      AND gp.workspace_id=g.workspace_id
    WHERE g.workspace_id=requested_workspace AND gp.project_id=requested_project
      AND g.published_at=g.starts_at AND g.sealed_at IS NULL
    FOR UPDATE OF g;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom grant unavailable';
    END IF;
    checked_at:=clock_timestamp();
    IF grant_row.starts_at>checked_at OR grant_row.ends_at<=checked_at
       OR accepted_at<grant_row.starts_at OR accepted_at>checked_at
       OR grant_row.authority_until IS NULL OR grant_row.authority_until<=checked_at
       OR NOT EXISTS(SELECT FROM hookstride_data.workspace_escrow_authority a
          WHERE a.singleton AND a.id=grant_row.target_id)
       OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grants old
          WHERE old.workspace_id=requested_workspace AND old.sealed_at IS NULL)
       OR hookstride_data.custom_conflicting_event_plan_lot(requested_workspace)
       OR NOT EXISTS(
          SELECT FROM public.billing_customworkspaceperiod p
          JOIN public.billing_customgoperiodallocation allocation ON allocation.period_id=p.id
          JOIN public.billing_customcheckoutquote q ON q.id=p.quote_id
          JOIN public.billing_customcheckoutpolicy policy ON policy.id=q.policy_id
          JOIN public.billing_workspaceenterprisecontract c ON c.id=p.contract_id
          JOIN public.controlplane_billingrecord r ON r.id=p.record_id
          WHERE p.id=grant_row.period_id AND p.workspace_id=requested_workspace
            AND p.revoked_at IS NULL AND p.activation_review_at IS NULL
            AND allocation.workspace_id=p.workspace_id
            AND allocation.seal_requested_at IS NULL AND allocation.reconciled_at IS NULL
            AND policy.revoked_at IS NULL
            AND c.workspace_id=p.workspace_id AND c.status='approved'
            AND c.valid_from=grant_row.starts_at AND c.valid_until=grant_row.ends_at
            AND c.reference='self-service-custom:'||p.quote_id::text
            AND r.status='succeeded' AND r.provider_status='success'
            AND r.plan_code='custom' AND r.provider='direct'
            AND r.currency=q.currency AND r.amount_minor=q.amount_minor
       ) THEN
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom grant authority unavailable';
    END IF;
    PERFORM public.hookstride_assert_custom_activation_witness(grant_row.period_id,true,false);
    units:=greatest(1,(measured_bytes+65535)/65536)::smallint;
    UPDATE hookstride_data.custom_period_grants SET consumed=consumed+units
      WHERE period_id=grant_row.period_id AND units<=allocated-consumed
        AND sealed_at IS NULL AND authority_until>clock_timestamp() AND ends_at>clock_timestamp();
    IF NOT FOUND THEN
        IF units>grant_row.allocated-grant_row.consumed THEN
            RAISE EXCEPTION USING ERRCODE='HS429', MESSAGE='Custom period exhausted';
        END IF;
        RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Custom grant authority unavailable';
    END IF;
    INSERT INTO hookstride_data.custom_funded_events(
        event_id,period_id,workspace_id,project_id,destination_id,acceptance_scope,
        key_digest,acceptance_fingerprint,raw_bytes,charged_units,accepted_at,
        retention_days,delivery_capacity_per_second
    ) VALUES(
        accepted_event,grant_row.period_id,requested_workspace,requested_project,destination,
        receipt_scope,sha256(convert_to(receipt_key,'UTF8')),receipt_fingerprint,
        measured_bytes,units,accepted_at,grant_row.retention_days,grant_row.delivery_capacity_per_second
    );
    RETURN units;
END;
$custom$;

REVOKE ALL ON TABLE hookstride_data.custom_funded_events FROM PUBLIC;
REVOKE ALL ON FUNCTION hookstride_data.custom_preserve_funded_event(),
    hookstride_data.custom_debit_outbound(uuid,uuid,text,text,bytea,integer) FROM PUBLIC;

-- The destination/source owner is the only installed caller. Any future
-- restricted wrapper must independently verify current credential+scope
-- before invoking this function in the same actual acceptance transaction.
DO $custom_meter_acl$
DECLARE owner_id oid; candidate record;
BEGIN
    SELECT nspowner INTO owner_id FROM pg_namespace WHERE nspname='hookstride_data';
    IF current_user<>session_user OR owner_id<>current_user::regrole::oid
       OR (SELECT relowner FROM pg_class
             WHERE oid='hookstride_data.custom_funded_events'::regclass)<>owner_id
       OR EXISTS(SELECT FROM pg_class c
           CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
           WHERE c.oid='hookstride_data.custom_funded_events'::regclass AND a.grantee<>owner_id)
       OR EXISTS(SELECT FROM pg_proc p
           CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
           WHERE p.oid IN('hookstride_data.custom_preserve_funded_event()'::regprocedure,
                    'hookstride_data.custom_debit_outbound(uuid,uuid,text,text,bytea,integer)'::regprocedure)
             AND a.grantee<>owner_id) THEN
        RAISE insufficient_privilege USING MESSAGE='Custom meter requires exact owner-only ACL';
    END IF;
    FOR candidate IN SELECT oid FROM pg_roles WHERE oid<>owner_id AND NOT rolsuper
       AND rolname NOT IN('pg_read_all_data','pg_write_all_data') LOOP
        IF pg_has_role(candidate.oid,owner_id,'MEMBER')
           OR has_table_privilege(candidate.oid,'hookstride_data.custom_funded_events',
                                  'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
           OR has_any_column_privilege(candidate.oid,'hookstride_data.custom_funded_events',
                                      'SELECT,INSERT,UPDATE,REFERENCES')
           OR has_function_privilege(candidate.oid,
               'hookstride_data.custom_debit_outbound(uuid,uuid,text,text,bytea,integer)','EXECUTE')
           OR has_function_privilege(candidate.oid,
               'hookstride_data.custom_preserve_funded_event()','EXECUTE') THEN
            RAISE insufficient_privilege USING MESSAGE='Custom meter non-owner authority';
        END IF;
    END LOOP;
END;
$custom_meter_acl$;
