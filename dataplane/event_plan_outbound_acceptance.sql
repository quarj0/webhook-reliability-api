-- No prior review-only overload may remain callable beside this exact role
-- profile. Fail before changing any object; use a fresh disposable rehearsal.
DO $prior_wrapper$
BEGIN
    IF to_regprocedure('hookstride_data.event_plan_accept_outbound(bytea,text,text,text,jsonb)') IS NOT NULL
       OR to_regprocedure('hookstride_data.event_plan_accept_outbound(bytea,text,text,text,jsonb,uuid)') IS NOT NULL
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='prior outbound wrapper is installed';
    END IF;
END;
$prior_wrapper$;

-- Review-only restricted outbound adapter for the same-DB versioned meter.
-- Not embedded in initializeSchema; there is no installed role, pin, or GRANT.
CREATE TABLE IF NOT EXISTS hookstride_data.event_plan_outbound_runtime (
    singleton boolean PRIMARY KEY CHECK(singleton),
    login_oid oid NOT NULL,
    target_id uuid NOT NULL,
    runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest ~ '^[a-f0-9]{64}$'),
    authority_until timestamptz NOT NULL CHECK(isfinite(authority_until))
);
REVOKE ALL ON TABLE hookstride_data.event_plan_outbound_runtime FROM PUBLIC;

ALTER TABLE hookstride_data.event_plan_meter_receipts
    ADD COLUMN IF NOT EXISTS versioned_acceptance_xid xid8;
CREATE OR REPLACE TRIGGER versioned_meter_receipt_creation_xact
    BEFORE INSERT OR UPDATE ON hookstride_data.event_plan_meter_receipts FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.stamp_versioned_acceptance_xid();

-- Internal owner-only debit bound to the exact accepted event and current
-- top-level transaction witness. The runtime role cannot call this primitive.
CREATE OR REPLACE FUNCTION hookstride_data.event_plan_debit_outbound(
    requested_project uuid, accepted_event uuid, receipt_scope text, receipt_key text,
    receipt_fingerprint bytea, measured_bytes integer
) RETURNS integer LANGUAGE plpgsql SET search_path=pg_catalog AS $bound$
DECLARE
    witness hookstride_data.versioned_outbound_acceptance_witness%ROWTYPE;
    charged integer;
    repeated boolean;
BEGIN
    SELECT * INTO witness FROM hookstride_data.versioned_outbound_acceptance_witness w
    WHERE w.event_id=accepted_event AND w.project_id=requested_project
      AND w.receipt_scope=event_plan_debit_outbound.receipt_scope
      AND w.receipt_key=event_plan_debit_outbound.receipt_key
      AND w.receipt_fingerprint=event_plan_debit_outbound.receipt_fingerprint
      AND w.raw_payload_bytes=measured_bytes AND w.transaction_id=pg_current_xact_id()
    FOR UPDATE NOWAIT;
    IF NOT FOUND OR NOT hookstride_data.versioned_acceptance_queue_matches(
        witness.event_id,witness.project_id,witness.destination_id,witness.queue_kind,witness.transaction_id
    ) OR NOT EXISTS(
        SELECT FROM hookstride_data.events e
        JOIN hookstride_data.acceptance_receipts r ON r.project_id=e.project_id
        WHERE e.id=witness.event_id AND e.project_id=witness.project_id
          AND e.destination_id=witness.destination_id AND e.status='pending'
          AND e.replayed_from IS NOT DISTINCT FROM witness.replayed_from
          AND e.versioned_acceptance_xid=witness.transaction_id
          AND r.versioned_acceptance_xid=witness.transaction_id
          AND r.scope=witness.receipt_scope AND r.idempotency_key=witness.receipt_key
          AND r.fingerprint=witness.receipt_fingerprint
          AND (SELECT count(*) FROM jsonb_array_elements(r.result) item
               WHERE item->>'id'=e.id::text AND item->>'endpoint'=e.destination_id::text
                 AND item->>'event_type'=e.event_type AND item->>'status'='pending')=1
    ) THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='current acceptance witness unavailable';
    END IF;
    PERFORM hookstride_data.event_plan_lock_retention_plan(witness.workspace_id,witness.target_id);
    SELECT m.charged_units,m.duplicate INTO charged,repeated
    FROM hookstride_data.event_plan_meter_debit(
        witness.workspace_id,witness.target_id,witness.project_id,witness.event_id,
        witness.acceptance_kind,witness.raw_payload_bytes,
        encode(sha256(witness.receipt_fingerprint||convert_to(witness.destination_id::text,'UTF8')),'hex')
    ) m;
    IF NOT FOUND OR repeated OR NOT EXISTS(
        SELECT FROM hookstride_data.event_plan_meter_receipts r
        WHERE r.workspace_id=witness.workspace_id AND r.project_id=witness.project_id
          AND r.receipt_id=witness.event_id AND r.target_id=witness.target_id
          AND r.payload_bytes=witness.raw_payload_bytes AND r.kind=witness.acceptance_kind
          AND r.versioned_acceptance_xid=witness.transaction_id
    ) THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='current meter receipt unavailable';
    END IF;
    PERFORM hookstride_data.record_event_plan_funded_retention(accepted_event);
    RETURN charged;
END;
$bound$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_debit_outbound(uuid,uuid,text,text,bytea,integer)
    FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_accept_outbound(
    key_digest bytea, request_scope text, request_key text,
    canonical_json text, raw_payloads jsonb, requested_replay uuid, allow_hold boolean DEFAULT false
) RETURNS TABLE(result jsonb, duplicate boolean, accepted_at timestamptz, replay_payload jsonb)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $outbound$
DECLARE
    role_pin hookstride_data.event_plan_outbound_runtime%ROWTYPE;
    caller oid;
    tenant uuid;
    workspace uuid;
    target uuid;
    input jsonb;
    item jsonb;
    endpoint uuid;
    original text;
    fingerprint bytea;
    prior_fingerprint bytea;
    new_event uuid;
    transport text;
    queue_kind text;
    locked_item jsonb;
    can_read boolean;
    replay_body jsonb;
    replay_type text;
    replay_status text;
    acceptance_kind text := 'outbound';
    expected_count integer;
    older_waiting boolean:=false;
    has_event_plan boolean; has_custom boolean:=false; custom_pin_valid boolean:=false;
    internal_scope text;
    internal_key text;
    output jsonb := '[]'::jsonb;
BEGIN
    SELECT oid INTO caller FROM pg_roles
    WHERE rolname=session_user AND rolcanlogin AND NOT rolsuper AND NOT rolbypassrls
      AND NOT rolinherit AND NOT rolcreaterole AND NOT rolcreatedb AND NOT rolreplication
      AND (rolvaliduntil IS NULL OR rolvaliduntil>clock_timestamp());
    SELECT * INTO role_pin FROM hookstride_data.event_plan_outbound_runtime
    WHERE singleton AND login_oid=caller FOR SHARE NOWAIT;
    IF NOT FOUND OR caller IS NULL OR current_setting('role',true) IS DISTINCT FROM 'none'
       OR role_pin.authority_until<=clock_timestamp()
       OR role_pin.authority_until>clock_timestamp()+interval '120 seconds'
       OR pg_has_role(caller,current_user::regrole::oid,'MEMBER')
       OR pg_has_role(caller,'pg_read_all_data'::regrole::oid,'MEMBER')
       OR pg_has_role(caller,'pg_write_all_data'::regrole::oid,'MEMBER')
       OR EXISTS(SELECT FROM pg_auth_members WHERE member=caller OR roleid=caller)
       OR has_database_privilege(caller,current_database(),'CREATE,CONNECT WITH GRANT OPTION,TEMP WITH GRANT OPTION')
       OR EXISTS(SELECT FROM pg_namespace n WHERE n.nspname NOT IN('pg_catalog','information_schema')
           AND n.nspname !~ '^pg_(toast|temp)(_|$)'
           AND has_schema_privilege(caller,n.oid,'CREATE,USAGE WITH GRANT OPTION'))
       OR coalesce(has_function_privilege(caller,to_regprocedure('hookstride_data.versioned_billing_connection_identity()')::oid,
           'EXECUTE WITH GRANT OPTION'),false)
       OR coalesce(has_function_privilege(caller,to_regprocedure('hookstride_data.versioned_billing_role_heartbeat(text,uuid,text)')::oid,
           'EXECUTE WITH GRANT OPTION'),false)
       OR has_function_privilege(caller,
           'hookstride_data.event_plan_accept_outbound(bytea,text,text,text,jsonb,uuid,boolean)'::regprocedure::oid,
           'EXECUTE WITH GRANT OPTION')
       OR EXISTS(
           SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
           WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname !~ '^pg_(toast|temp)(_|$)'
                            AND c.relkind IN('r','p','v','m','f')
             THEN has_table_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                  OR has_any_column_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,REFERENCES')
             ELSE false END
       )
       OR EXISTS(
           SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
           WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname !~ '^pg_(toast|temp)(_|$)' AND c.relkind='S'
               THEN has_sequence_privilege(caller,c.oid,'SELECT,USAGE,UPDATE') ELSE false END
       )
       OR EXISTS(
           SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
           WHERE n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname !~ '^pg_(toast|temp)(_|$)'
             AND p.oid<>'hookstride_data.event_plan_accept_outbound(bytea,text,text,text,jsonb,uuid,boolean)'::regprocedure::oid
             AND p.oid IS DISTINCT FROM to_regprocedure('hookstride_data.versioned_billing_role_heartbeat(text,uuid,text)')::oid
             AND p.oid IS DISTINCT FROM to_regprocedure('hookstride_data.versioned_billing_connection_identity()')::oid
             AND ((p.prosecdef AND has_function_privilege(caller,p.oid,'EXECUTE'))
                  OR EXISTS(SELECT FROM aclexplode(p.proacl) a WHERE a.grantee=caller))
       )
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned runtime unavailable';
    END IF;
    IF to_regprocedure('hookstride_data.versioned_billing_connection_identity()') IS NOT NULL THEN
        EXECUTE 'SELECT * FROM hookstride_data.versioned_billing_connection_identity()';
    END IF;
    SELECT id INTO target FROM hookstride_data.workspace_escrow_authority WHERE singleton;
    IF target IS DISTINCT FROM role_pin.target_id THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned target unavailable';
    END IF;
    IF key_digest IS NULL OR octet_length(key_digest)<>32 THEN
        RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid event scope';
    END IF;
    -- Discover, acquire the common lock, then independently recheck exact
    -- identity and scope under source and target locks using the real clock.
    SELECT k.project_id,b.workspace_id INTO tenant,workspace
    FROM hookstride_data.api_keys k
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=k.project_id
    WHERE k.digest=key_digest;
    IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid event scope';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||workspace::text,0));
    SELECT hookstride_data.key_scope_allowed(k.scopes,'events:read') INTO can_read
    FROM hookstride_data.api_keys k
    JOIN hookstride_data.projects p ON p.id=k.project_id
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
    JOIN public.webhooks_project s ON s.id=p.id
    JOIN public.webhooks_account a ON a.id=s.account_id
    WHERE k.digest=key_digest AND k.project_id=tenant AND b.workspace_id=workspace
      AND s.account_id=workspace AND p.environment='production' AND s.environment='production'
      AND p.active AND s.is_active AND a.is_active AND k.revoked_at IS NULL
      AND hookstride_data.key_scope_allowed(k.scopes,
          CASE WHEN requested_replay IS NULL THEN 'events:write' ELSE 'events:replay' END)
      AND p.config_expires_at>clock_timestamp()
      AND (k.expires_at IS NULL OR k.expires_at>clock_timestamp())
    FOR SHARE OF k,p,b,s,a NOWAIT;
    IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HS401',MESSAGE='invalid event scope';
    END IF;
    IF to_regclass('hookstride_data.versioned_billing_router_runtime') IS NOT NULL THEN
        PERFORM hookstride_data.versioned_billing_assert_source_key(key_digest,tenant,
            CASE WHEN requested_replay IS NULL THEN 'events:write' ELSE 'events:replay' END);
    END IF;
    IF role_pin.authority_until<=clock_timestamp() THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned runtime unavailable';
    END IF;
    IF requested_replay IS NOT NULL THEN
        IF canonical_json IS NOT NULL OR raw_payloads IS NOT NULL
           OR request_scope IS DISTINCT FROM 'replay:'||requested_replay::text
           OR request_key IS NULL OR char_length(request_key)>255 OR request_key<>btrim(request_key)
        THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid replay request';
        END IF;
        acceptance_kind:='manual_replay';
        fingerprint:=sha256(convert_to(request_scope,'UTF8'));
    ELSE
        IF canonical_json IS NULL OR octet_length(canonical_json)>25*(262144+1024)
           OR jsonb_typeof(raw_payloads) IS DISTINCT FROM 'object'
           OR request_scope IS NULL OR request_key IS NULL OR char_length(request_key)>255
           OR request_key<>btrim(request_key)
        THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid event request';
        END IF;
        input:=canonical_json::jsonb;
        IF jsonb_typeof(input) IS DISTINCT FROM 'array' THEN
            RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid event request';
        END IF;
        expected_count:=jsonb_array_length(input);
        IF expected_count NOT BETWEEN 1 AND 25
           OR (request_scope='fanout' AND (expected_count<2 OR request_key=''))
           OR (request_scope<>'fanout' AND (
               expected_count<>1 OR request_scope IS DISTINCT FROM input->0->>'endpoint'))
           OR (SELECT count(*) FROM jsonb_object_keys(raw_payloads))<>expected_count
           OR (SELECT count(DISTINCT value->>'endpoint') FROM jsonb_array_elements(input))
              <>expected_count
        THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid event destination set';
        END IF;
        -- The canonical digest is precisely the existing Go receipt fingerprint.
        -- Original UTF-8 body strings are transient: compute bytes in PostgreSQL,
        -- reject mismatches, and retain only canonical payload + numeric evidence.
        FOR item IN SELECT value FROM jsonb_array_elements(input) ORDER BY value->>'endpoint' LOOP
            IF jsonb_typeof(item) IS DISTINCT FROM 'object'
               OR item->>'endpoint' IS NULL
               OR item->>'endpoint' !~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
               OR jsonb_typeof(item->'event_type') IS DISTINCT FROM 'string'
               OR (item->>'event_type') COLLATE "C" !~ '^[ -~]{1,160}$'
               OR (SELECT count(*) FROM jsonb_object_keys(item))<>3
               OR NOT item ? 'payload'
               OR jsonb_typeof(raw_payloads->(item->>'endpoint')) IS DISTINCT FROM 'string'
            THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid event request';
            END IF;
            original:=raw_payloads->>(item->>'endpoint');
            IF octet_length(original) NOT BETWEEN 1 AND 262144
               OR original::jsonb IS DISTINCT FROM item->'payload'
            THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid measured event payload';
            END IF;
        END LOOP;
        fingerprint:=sha256(convert_to(canonical_json,'UTF8'));
    END IF;
    -- Return an existing exact receipt before any new meter or destination
    -- action. Legacy-funded historical receipts are never charged again.
    IF request_key<>'' THEN
        INSERT INTO hookstride_data.acceptance_receipts
            (project_id,scope,idempotency_key,fingerprint)
        VALUES (tenant,request_scope,request_key,fingerprint)
        ON CONFLICT DO NOTHING;
        IF NOT FOUND THEN
            SELECT r.fingerprint,r.result INTO prior_fingerprint,output
            FROM hookstride_data.acceptance_receipts r
            WHERE r.project_id=tenant AND r.scope=request_scope AND r.idempotency_key=request_key;
            IF prior_fingerprint IS DISTINCT FROM fingerprint THEN
                RAISE EXCEPTION USING ERRCODE='HS409',MESSAGE='idempotency differs';
            END IF;
            IF jsonb_typeof(output) IS DISTINCT FROM 'array' OR jsonb_array_length(output)=0 THEN
                RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='receipt unavailable';
            END IF;
            IF role_pin.authority_until<=clock_timestamp()
               OR NOT EXISTS(SELECT FROM hookstride_data.api_keys k
                   WHERE k.digest=key_digest AND k.project_id=tenant AND k.revoked_at IS NULL
                     AND (k.expires_at IS NULL OR k.expires_at>clock_timestamp()))
               OR NOT EXISTS(SELECT FROM hookstride_data.projects p
                   WHERE p.id=tenant AND p.active AND p.config_expires_at>clock_timestamp())
            THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned authority expired';
            END IF;
            IF to_regclass('hookstride_data.versioned_billing_router_runtime') IS NOT NULL THEN
                PERFORM hookstride_data.versioned_billing_assert_source_key(key_digest,tenant,
                    CASE WHEN requested_replay IS NULL THEN 'events:write' ELSE 'events:replay' END);
            END IF;
            RETURN QUERY SELECT output,true,clock_timestamp(),NULL::jsonb;
            RETURN;
        END IF;
    END IF;
    IF requested_replay IS NOT NULL THEN
        -- Existing manual replay contract: exact original project/HTTP
        -- destination and terminal status. A replay-only key receives no
        -- original payload; SQL works from the retained canonical event.
        SELECT e.payload,e.destination_id,e.event_type,e.status,d.transport
        INTO replay_body,endpoint,replay_type,replay_status,transport
        FROM hookstride_data.events e JOIN hookstride_data.destinations d
          ON d.project_id=e.project_id AND d.id=e.destination_id
        WHERE e.project_id=tenant AND e.id=requested_replay
        FOR SHARE OF e,d NOWAIT;
        IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HS404',MESSAGE='event unavailable';
        END IF;
        IF transport<>'http' OR replay_status NOT IN('delivered','failed') THEN
            RAISE EXCEPTION USING ERRCODE='HSR09',MESSAGE='event not replayable';
        END IF;
        IF octet_length(replay_body::text)>262144 THEN
            RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='stored replay payload exceeds limit';
        END IF;
        input:=jsonb_build_array(jsonb_build_object(
            'endpoint',endpoint,'event_type',replay_type,'payload',replay_body));
        raw_payloads:=jsonb_build_object(endpoint::text,replay_body::text);
    END IF;
    -- Select exactly one existing versioned financial authority, never a
    -- workspace flag or fallback to the legacy monthly meter. An unsealed
    -- Custom preparation/period excludes EventPlan, even if stale.
    SELECT EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots l
                  WHERE l.workspace_id=workspace AND l.sealed_at IS NULL)
      INTO has_event_plan;
    IF to_regclass('hookstride_data.custom_period_grants') IS NOT NULL THEN
        EXECUTE 'SELECT EXISTS(SELECT FROM hookstride_data.custom_period_grants g
                     WHERE g.workspace_id=$1 AND g.sealed_at IS NULL),
                 EXISTS(SELECT FROM hookstride_data.custom_period_grants g
                     JOIN hookstride_data.custom_period_current_projects gp ON gp.period_id=g.period_id
                       AND gp.workspace_id=g.workspace_id
                     WHERE g.workspace_id=$1 AND g.target_id=$2 AND gp.project_id=$3
                       AND g.runtime_manifest_digest=$4 AND g.sealed_at IS NULL
                       AND g.published_at=g.starts_at AND g.starts_at<=clock_timestamp()
                       AND g.ends_at>clock_timestamp() AND g.authority_until>clock_timestamp())'
          INTO has_custom,custom_pin_valid USING workspace,target,tenant,role_pin.runtime_manifest_digest;
    END IF;
    IF has_custom=has_event_plan THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned exclusive authority unavailable';
    END IF;
    IF has_custom THEN
        IF NOT custom_pin_valid OR
           to_regprocedure('hookstride_data.custom_debit_outbound(uuid,uuid,text,text,bytea,integer)') IS NULL THEN
            RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Custom authority unavailable';
        END IF;
    ELSIF NOT EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots l
                  WHERE l.workspace_id=workspace AND l.target_id=target AND l.sealed_at IS NULL)
       OR EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots l
                 WHERE l.workspace_id=workspace AND l.sealed_at IS NULL
                   AND (l.target_id<>target OR l.runtime_manifest_digest<>role_pin.runtime_manifest_digest))
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned authority unavailable';
    END IF;
    -- Lock each destination in deterministic order before accepting any event.
    FOR item IN SELECT value FROM jsonb_array_elements(input) ORDER BY value->>'endpoint' LOOP
        endpoint:=(item->>'endpoint')::uuid;
        SELECT d.transport INTO transport FROM hookstride_data.destinations d
        WHERE d.project_id=tenant AND d.id=endpoint AND d.active FOR SHARE NOWAIT;
        IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HS400',MESSAGE='destination unavailable';
        END IF;
        IF transport='polling' AND requested_replay IS NULL THEN
            PERFORM hookstride_data.assert_event_plan_polling(
                tenant,endpoint,target,role_pin.runtime_manifest_digest,true);
            PERFORM 1 FROM hookstride_data.polling_streams
            WHERE project_id=tenant AND destination_id=endpoint FOR UPDATE NOWAIT;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='polling stream unavailable';
            END IF;
        ELSIF transport<>'http' THEN
            RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned transport unavailable';
        END IF;
    END LOOP;
    -- Event/outbox and canonical acceptance receipt precede the meter;
    -- every change is still part of one indivisible statement transaction.
    BEGIN
    older_waiting:=hookstride_data.event_plan_older_hold_waiting(
        workspace,target,role_pin.runtime_manifest_digest);
    IF older_waiting THEN
        RAISE EXCEPTION USING ERRCODE='HS429',MESSAGE='older held events have funding priority';
    END IF;
    accepted_at:=clock_timestamp();
    FOR item IN SELECT value FROM jsonb_array_elements(input) ORDER BY value->>'endpoint' LOOP
        endpoint:=(item->>'endpoint')::uuid;
        new_event:=gen_random_uuid();
        INSERT INTO hookstride_data.events
            (id,project_id,destination_id,event_type,payload,idempotency_key,created_at,replayed_from)
        VALUES(new_event,tenant,endpoint,item->>'event_type',item->'payload',
               nullif(request_key,''),accepted_at,requested_replay);
        SELECT d.transport INTO queue_kind FROM hookstride_data.destinations d
        WHERE d.project_id=tenant AND d.id=endpoint;
        IF queue_kind='polling' THEN
            IF hookstride_data.publish_polling_item(tenant,endpoint,new_event)<=0 THEN
                RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='polling position unavailable';
            END IF;
        ELSE
            INSERT INTO hookstride_data.delivery_outbox(event_id,scope_project,scope_destination)
            VALUES(new_event,tenant,endpoint);
        END IF;
        output:=output||jsonb_build_array(jsonb_build_object(
            'id',new_event,'endpoint',endpoint,'event_type',item->>'event_type','status','pending',
            'replayed_from',requested_replay
        ));
    END LOOP;
    IF request_key<>'' THEN
        UPDATE hookstride_data.acceptance_receipts r SET result=output
        WHERE r.project_id=tenant AND r.scope=request_scope AND r.idempotency_key=request_key;
        IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='receipt unavailable';
        END IF;
    ELSE
        -- The ordinary single endpoint allows no client idempotency key.
        -- Preserve that behavior while tying its internal receipt to the
        -- server-generated event. This scope is never accepted from HTTP.
        INSERT INTO hookstride_data.acceptance_receipts
            (project_id,scope,idempotency_key,fingerprint,result)
        VALUES (tenant,CASE WHEN requested_replay IS NULL THEN 'versioned-outbound'
                            ELSE 'versioned-replay' END,new_event::text,fingerprint,output);
    END IF;
    IF to_regclass('hookstride_data.versioned_billing_router_runtime') IS NOT NULL THEN
        PERFORM hookstride_data.versioned_billing_assert_source_key(key_digest,tenant,
            CASE WHEN requested_replay IS NULL THEN 'events:write' ELSE 'events:replay' END);
    END IF;
    FOR locked_item IN SELECT value FROM jsonb_array_elements(output) LOOP
        endpoint:=(locked_item->>'endpoint')::uuid;
        new_event:=(locked_item->>'id')::uuid;
        original:=raw_payloads->>endpoint::text;
        IF role_pin.authority_until<=clock_timestamp() THEN
            RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned runtime unavailable';
        END IF;
        internal_scope:=CASE WHEN request_key<>'' THEN request_scope
                             WHEN requested_replay IS NULL THEN 'versioned-outbound'
                             ELSE 'versioned-replay' END;
        internal_key:=CASE WHEN request_key='' THEN new_event::text ELSE request_key END;
        SELECT d.transport INTO queue_kind FROM hookstride_data.destinations d
        WHERE d.project_id=tenant AND d.id=endpoint;
        INSERT INTO hookstride_data.versioned_outbound_acceptance_witness
            (event_id,workspace_id,project_id,destination_id,target_id,queue_kind,receipt_scope,
             receipt_key,receipt_fingerprint,raw_payload_bytes,acceptance_kind,replayed_from)
        VALUES(new_event,workspace,tenant,endpoint,target,queue_kind,internal_scope,internal_key,
               fingerprint,octet_length(original),acceptance_kind,requested_replay);
        IF has_custom THEN
            EXECUTE 'SELECT hookstride_data.custom_debit_outbound($1,$2,$3,$4,$5,$6)'
                USING tenant,new_event,internal_scope,internal_key,fingerprint,octet_length(original);
        ELSE
            PERFORM hookstride_data.event_plan_debit_outbound(
                tenant,new_event,internal_scope,internal_key,fingerprint,octet_length(original));
        END IF;
        DELETE FROM hookstride_data.versioned_outbound_acceptance_witness WHERE event_id=new_event;
        IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='meter witness unavailable';
        END IF;
    END LOOP;
    EXCEPTION WHEN SQLSTATE 'HS429' THEN
        IF allow_hold IS DISTINCT FROM true OR requested_replay IS NOT NULL THEN RAISE; END IF;
        SELECT h.result,h.accepted_at INTO output,accepted_at
        FROM hookstride_data.event_plan_hold_outbound(
            workspace,tenant,target,role_pin.runtime_manifest_digest,request_scope,request_key,
            canonical_json,raw_payloads,older_waiting) h;
    END;
    IF role_pin.authority_until<=clock_timestamp()
       OR NOT EXISTS(SELECT FROM hookstride_data.api_keys k
                     WHERE k.digest=key_digest AND k.project_id=tenant AND k.revoked_at IS NULL
                       AND (k.expires_at IS NULL OR k.expires_at>clock_timestamp()))
       OR NOT EXISTS(SELECT FROM hookstride_data.projects p
                     WHERE p.id=tenant AND p.active AND p.config_expires_at>clock_timestamp())
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned authority expired';
    END IF;
    FOR locked_item IN SELECT value FROM jsonb_array_elements(output) LOOP
        endpoint:=(locked_item->>'endpoint')::uuid;
        IF EXISTS(SELECT FROM hookstride_data.destinations d WHERE d.project_id=tenant
                  AND d.id=endpoint AND d.transport='polling') THEN
            PERFORM hookstride_data.assert_event_plan_polling(
                tenant,endpoint,target,role_pin.runtime_manifest_digest,true);
        END IF;
    END LOOP;
    IF to_regclass('hookstride_data.versioned_billing_router_runtime') IS NOT NULL THEN
        PERFORM hookstride_data.versioned_billing_assert_source_key(key_digest,tenant,
            CASE WHEN requested_replay IS NULL THEN 'events:write' ELSE 'events:replay' END);
    END IF;
    RETURN QUERY SELECT output,false,accepted_at,
        CASE WHEN requested_replay IS NOT NULL AND can_read THEN replay_body ELSE NULL::jsonb END;
EXCEPTION WHEN lock_not_available THEN
    RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned scope busy; retry';
END;
$outbound$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_accept_outbound(bytea,text,text,text,jsonb,uuid,boolean)
    FROM PUBLIC;

-- Fail installation on a permissive default ACL or exposed pin table. Exact
-- runtime EXECUTE is a later reviewed commissioning action, never this file.
DO $authority$
DECLARE owner_id oid; object_id oid; role_row record;
BEGIN
    SELECT oid INTO owner_id FROM pg_roles WHERE rolname=current_user;
    object_id:='hookstride_data.event_plan_outbound_runtime'::regclass::oid;
    IF current_user<>session_user
       OR (SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')<>owner_id
       OR (SELECT relowner FROM pg_class WHERE oid=object_id)<>owner_id
       OR EXISTS(SELECT FROM pg_class c
                 CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
                 WHERE c.oid=object_id AND a.grantee<>owner_id)
       OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
                 WHERE c.attrelid=object_id AND a.grantee<>owner_id)
       OR EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
                 WHERE d.defaclrole=owner_id
                   AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
                   AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_id)
    THEN RAISE insufficient_privilege USING MESSAGE='versioned pin ownership unavailable';
    END IF;
    FOR role_row IN SELECT oid,rolname FROM pg_roles WHERE oid<>owner_id AND NOT rolsuper
        AND rolname NOT IN('pg_read_all_data','pg_write_all_data') LOOP
        IF has_table_privilege(role_row.oid,object_id,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER')
           OR has_any_column_privilege(role_row.oid,object_id,'SELECT,INSERT,UPDATE,REFERENCES')
           OR pg_has_role(role_row.oid,owner_id,'MEMBER')
           OR pg_has_role(role_row.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
           OR pg_has_role(role_row.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
        THEN RAISE insufficient_privilege USING MESSAGE='versioned pin role access unavailable';
        END IF;
    END LOOP;
    FOREACH object_id IN ARRAY ARRAY[
        'hookstride_data.event_plan_accept_outbound(bytea,text,text,text,jsonb,uuid,boolean)'::regprocedure::oid,
        'hookstride_data.event_plan_debit_outbound(uuid,uuid,text,text,bytea,integer)'::regprocedure::oid
    ] LOOP
    IF (SELECT proowner FROM pg_proc WHERE oid=object_id)<>owner_id
       OR (SELECT prosecdef FROM pg_proc WHERE oid=object_id) IS DISTINCT FROM
          (object_id='hookstride_data.event_plan_accept_outbound(bytea,text,text,text,jsonb,uuid,boolean)'::regprocedure::oid)
       OR EXISTS(SELECT FROM pg_proc p
                 CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
                 WHERE p.oid=object_id AND a.grantee<>owner_id)
    THEN RAISE insufficient_privilege USING MESSAGE='versioned function ownership unavailable';
    END IF;
    END LOOP;
END;
$authority$;

