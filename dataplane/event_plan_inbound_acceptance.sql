-- Review-only restricted Custom HMAC/plain HTTP inbound acceptance.
-- No normal initializer, role grants, source projection, or live routes.
CREATE TABLE IF NOT EXISTS hookstride_data.event_plan_inbound_runtime (
    singleton boolean PRIMARY KEY CHECK(singleton),
    login_oid oid NOT NULL,
    target_id uuid NOT NULL,
    runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest ~ '^[0-9a-f]{64}$'),
    authority_until timestamptz NOT NULL CHECK(isfinite(authority_until))
);
-- Exact current whole-body single JSON verifier roster. Partial/header-only,
-- form and batch shapes require separate reviewed raw-notification authority.
CREATE OR REPLACE FUNCTION hookstride_data.versioned_full_body_inbound_provider(provider text)
RETURNS boolean LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $provider$
 SELECT provider=ANY(ARRAY[
      'adyen','airtable','alchemy','asana','attio','bigcommerce','bitbucket',
      'buildkite','cal_com','calendly','checkout','circleci','clerk','clickup',
      'cloudinary','coinbase_commerce','custom','customer_io','discord','docusign','dodo_payments',
      'dropbox','elevenlabs','front','gitbucket','gitea','github','grafana',
      'helpscout','heroku','intercom','jira','klaviyo','launchdarkly','lemon_squeezy',
      'linear','loops','mailchimp','medusa_cloud','meta_graph','mollie','mongodb_atlas',
      'monnify','mux','netlify','notion','openai','paddle','pagerduty',
      'paystack','persona','plain','polar','razorpay','recurly','render',
      'replicate','resend','sanity','sendgrid','sentry','shopify','slack',
      'square','standard_webhooks','stripe','sumsub','supabase','tailscale','telnyx',
      'trello','typeform','vercel','webflow','whatsapp','woocommerce','workos',
      'zendesk','zoom'
 ]::text[])
$provider$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_full_body_inbound_provider(text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.versioned_full_body_event_path(provider text)
RETURNS text[] LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $provider$
 SELECT CASE provider
      WHEN 'alchemy' THEN ARRAY['type']
      WHEN 'bigcommerce' THEN ARRAY['scope']
      WHEN 'buildkite' THEN ARRAY['event']
      WHEN 'cal_com' THEN ARRAY['triggerEvent']
      WHEN 'calendly' THEN ARRAY['event']
      WHEN 'checkout' THEN ARRAY['type']
      WHEN 'circleci' THEN ARRAY['type']
      WHEN 'clerk' THEN ARRAY['type']
      WHEN 'clickup' THEN ARRAY['event']
      WHEN 'cloudinary' THEN ARRAY['notification_type']
      WHEN 'coinbase_commerce' THEN ARRAY['event','type']
      WHEN 'customer_io' THEN ARRAY['event_type']
      WHEN 'docusign' THEN ARRAY['event']
      WHEN 'dodo_payments' THEN ARRAY['type']
      WHEN 'elevenlabs' THEN ARRAY['type']
      WHEN 'grafana' THEN ARRAY['status']
      WHEN 'heroku' THEN ARRAY['resource']
      WHEN 'intercom' THEN ARRAY['topic']
      WHEN 'jira' THEN ARRAY['webhookEvent']
      WHEN 'lemon_squeezy' THEN ARRAY['meta','event_name']
      WHEN 'linear' THEN ARRAY['type']
      WHEN 'loops' THEN ARRAY['eventName']
      WHEN 'mailchimp' THEN ARRAY['type']
      WHEN 'medusa_cloud' THEN ARRAY['type']
      WHEN 'mollie' THEN ARRAY['type']
      WHEN 'monnify' THEN ARRAY['eventType']
      WHEN 'mux' THEN ARRAY['type']
      WHEN 'notion' THEN ARRAY['type']
      WHEN 'openai' THEN ARRAY['type']
      WHEN 'paddle' THEN ARRAY['event_type']
      WHEN 'pagerduty' THEN ARRAY['event','event_type']
      WHEN 'polar' THEN ARRAY['type']
      WHEN 'razorpay' THEN ARRAY['event']
      WHEN 'recurly' THEN ARRAY['event_type']
      WHEN 'render' THEN ARRAY['type']
      WHEN 'replicate' THEN ARRAY['status']
      WHEN 'resend' THEN ARRAY['type']
      WHEN 'square' THEN ARRAY['type']
      WHEN 'stripe' THEN ARRAY['type']
      WHEN 'sumsub' THEN ARRAY['type']
      WHEN 'supabase' THEN ARRAY['type']
      WHEN 'telnyx' THEN ARRAY['data','event_type']
      WHEN 'trello' THEN ARRAY['action','type']
      WHEN 'typeform' THEN ARRAY['event_type']
      WHEN 'vercel' THEN ARRAY['type']
      WHEN 'webflow' THEN ARRAY['triggerType']
      WHEN 'workos' THEN ARRAY['event']
      WHEN 'zendesk' THEN ARRAY['type']
      WHEN 'zoom' THEN ARRAY['event']
      ELSE ARRAY[]::text[] END
$provider$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_full_body_event_path(text) FROM PUBLIC;

-- The trusted Go verifier authenticated the unchanged body. SQL independently
-- derives identity/type from those same signed fields, never arbitrary
-- unsigned catalog headers or a caller-selected charge length.
CREATE OR REPLACE FUNCTION hookstride_data.versioned_full_body_inbound_identity(
 provider text, original jsonb, body_digest bytea, external_key text
) RETURNS TABLE(event_key text,event_type text)
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog AS $provider$
DECLARE field_path text[]; candidate jsonb;
BEGIN
 IF provider IS NULL OR NOT hookstride_data.versioned_full_body_inbound_provider(provider)
    OR jsonb_typeof(original) IS DISTINCT FROM 'object'
    OR body_digest IS NULL OR octet_length(body_digest)<>32
 THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid verified inbound notification'; END IF;
 event_key:=encode(body_digest,'hex');
 IF provider='shopify' THEN event_type:='shopify.event';
 ELSIF provider='gitbucket' THEN event_type:='gitbucket.event';
 ELSIF provider='github' THEN event_type:='github.event';
 ELSIF provider='paystack' THEN
   event_type:=CASE WHEN jsonb_typeof(original->'event')='string' THEN original->>'event' ELSE '' END;
 ELSIF provider='standard_webhooks' THEN
   -- Only this existing dedicated parser uses the authenticated canonical Webhook-Id.
   IF external_key IS NULL OR octet_length(external_key) NOT BETWEEN 1 AND 255
      OR external_key COLLATE "C" !~ '^[!-~]+$'
      OR position('.' in external_key)>0 OR position(',' in external_key)>0
   THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid signed event identity'; END IF;
   event_key:=external_key;
   event_type:=CASE WHEN jsonb_typeof(original->'type')='string' AND original->>'type'<>''
               THEN original->>'type' ELSE 'standard_webhooks.event' END;
 ELSE
   IF original ? 'id' AND original->'id'<>'null'::jsonb THEN
      IF jsonb_typeof(original->'id') IS DISTINCT FROM 'string'
         OR octet_length(original->>'id') NOT BETWEEN 1 AND 255
      THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid signed event identity'; END IF;
      event_key:=original->>'id';
   END IF;
   field_path:=hookstride_data.versioned_full_body_event_path(provider);
   candidate:=CASE WHEN cardinality(field_path)>0 THEN original#>field_path ELSE NULL END;
   event_type:=CASE WHEN jsonb_typeof(candidate)='string' THEN candidate#>>'{}' ELSE '' END;
   IF event_type='' THEN
      event_type:=CASE WHEN jsonb_typeof(original->'type')='string' THEN original->>'type' ELSE '' END;
   END IF;
   IF event_type='' THEN
      event_type:=CASE WHEN jsonb_typeof(original->'event_type')='string'
                       THEN original->>'event_type' ELSE '' END;
   END IF;
 END IF;
 RETURN NEXT;
END;
$provider$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_full_body_inbound_identity(text,jsonb,bytea,text) FROM PUBLIC;

-- Both batch schemes authenticate the complete envelope. Individual records
-- retain their unchanged raw byte length and the existing Go canonical retry
-- identity. No envelope overhead, attempt counter, or transformed payload
-- is used to select the charge.
CREATE OR REPLACE FUNCTION hookstride_data.versioned_chargeable_inbound_provider(provider text)
RETURNS boolean LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $batch$
 SELECT hookstride_data.versioned_full_body_inbound_provider(provider)
     OR provider IN('gocardless','hubspot','telegram','chargebee')
$batch$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_chargeable_inbound_provider(text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.versioned_go_json_string(value text)
RETURNS text LANGUAGE sql IMMUTABLE STRICT SET search_path=pg_catalog AS $batch$
 SELECT replace(replace(replace(replace(replace(to_json(value)::text,
     '&',chr(92)||'u0026'),'<',chr(92)||'u003c'),'>',chr(92)||'u003e'),
     chr(8232),chr(92)||'u2028'),chr(8233),chr(92)||'u2029')
$batch$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_go_json_string(text) FROM PUBLIC;

-- Match encoding/json with UseNumber: preserve the exact number token,
-- decode/escape strings, use last duplicate object key with sorted UTF8 keys,
-- and keep array ordering. jsonb::text alone is not the existing identity.
CREATE OR REPLACE FUNCTION hookstride_data.versioned_go_canonical_json(source_json json,depth integer)
RETURNS text LANGUAGE plpgsql IMMUTABLE STRICT SET search_path=pg_catalog AS $batch$
DECLARE result text; kind text:=json_typeof(source_json);
BEGIN
 IF depth NOT BETWEEN 0 AND 128
 THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='batch notification nesting exceeds safe bounds'; END IF;
 CASE kind
 WHEN 'object' THEN
   SELECT '{'||coalesce(string_agg(
      hookstride_data.versioned_go_json_string(last_key.key)||':'||
      hookstride_data.versioned_go_canonical_json(last_key.value,depth+1),
      ',' ORDER BY last_key.key COLLATE "C"),'')||'}' INTO result
   FROM (
     SELECT DISTINCT ON(entry.key COLLATE "C") entry.key,entry.value
       FROM json_each(source_json) WITH ORDINALITY entry(key,value,ordinality)
       ORDER BY entry.key COLLATE "C",entry.ordinality DESC
   ) last_key;
 WHEN 'array' THEN
   SELECT '['||coalesce(string_agg(hookstride_data.versioned_go_canonical_json(entry.value,depth+1),
       ',' ORDER BY entry.ordinality),'')||']' INTO result
     FROM json_array_elements(source_json) WITH ORDINALITY entry(value,ordinality);
 WHEN 'string' THEN result:=hookstride_data.versioned_go_json_string(source_json#>>'{}');
 WHEN 'number' THEN result:=btrim(source_json::text,chr(32)||chr(9)||chr(13)||chr(10));
 WHEN 'boolean' THEN result:=source_json::text;
 WHEN 'null' THEN result:='null';
 ELSE RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid batch notification JSON';
 END CASE;
 RETURN result;
END;
$batch$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_go_canonical_json(json,integer) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.versioned_inbound_notification_identity(
 provider text, raw_json text, external_key text
) RETURNS TABLE(event_key text,event_type text,fingerprint bytea)
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog AS $batch$
DECLARE original jsonb:=raw_json::jsonb; lexical json:=raw_json::json; canonical text;
 resource text; action text;
BEGIN
 IF provider IS NULL OR NOT hookstride_data.versioned_chargeable_inbound_provider(provider)
    OR jsonb_typeof(original) IS DISTINCT FROM 'object'
    OR octet_length(raw_json) NOT BETWEEN 1 AND 262144
 THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid measured inbound notification'; END IF;
 IF provider IN('telegram','chargebee') THEN
   IF to_regprocedure('hookstride_data.versioned_bearer_notification_identity(text,text)') IS NULL
   THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='bearer notification authority unavailable'; END IF;
   EXECUTE 'SELECT event_key,event_type,fingerprint FROM hookstride_data.versioned_bearer_notification_identity($1,$2)'
      INTO event_key,event_type,fingerprint USING provider,raw_json;
 ELSIF provider NOT IN('gocardless','hubspot') THEN
   fingerprint:=sha256(convert_to(raw_json,'UTF8'));
   SELECT s.event_key,s.event_type INTO event_key,event_type
     FROM hookstride_data.versioned_full_body_inbound_identity(provider,original,fingerprint,external_key) s;
 ELSE
   IF provider='hubspot' THEN
     -- Remove exactly the top-level retry counter before canonicalizing the
     -- remaining lexical values. Do not normalize their numeric tokens.
     SELECT '{'||coalesce(string_agg(
        hookstride_data.versioned_go_json_string(last_key.key)||':'||
        hookstride_data.versioned_go_canonical_json(last_key.value,1),
        ',' ORDER BY last_key.key COLLATE "C"),'')||'}' INTO canonical
     FROM (
       SELECT DISTINCT ON(entry.key COLLATE "C") entry.key,entry.value
         FROM json_each(lexical) WITH ORDINALITY entry(key,value,ordinality)
         WHERE entry.key<>'attemptNumber'
         ORDER BY entry.key COLLATE "C",entry.ordinality DESC
     ) last_key;
     event_type:=CASE WHEN jsonb_typeof(original->'subscriptionType')='string'
                         THEN original->>'subscriptionType' ELSE '' END;
   ELSE
     canonical:=hookstride_data.versioned_go_canonical_json(lexical,0);
     event_key:=CASE WHEN jsonb_typeof(original->'id')='string' THEN original->>'id' ELSE '' END;
     resource:=CASE WHEN jsonb_typeof(original->'resource_type')='string' THEN original->>'resource_type' ELSE '' END;
     action:=CASE WHEN jsonb_typeof(original->'action')='string' THEN original->>'action' ELSE '' END;
     IF resource='' OR action='' THEN
        RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid batch notification type'; END IF;
     event_type:=resource||'.'||action;
   END IF;
   IF canonical IS NULL OR octet_length(canonical)>1572864
   THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid batch notification identity'; END IF;
   fingerprint:=sha256(convert_to(canonical,'UTF8'));
   IF provider='hubspot' THEN event_key:=encode(fingerprint,'hex'); END IF;
 END IF;
 IF event_key IS NULL OR octet_length(event_key) NOT BETWEEN 1 AND 255
    OR event_type IS NULL OR event_type COLLATE "C" !~ '^[ -~]{1,160}$'
 THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid measured inbound identity'; END IF;
 RETURN NEXT;
END;
$batch$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_inbound_notification_identity(text,text,text) FROM PUBLIC;

DO $provider_roster$
BEGIN
 IF to_regclass('hookstride_data.event_plan_inbound_source_projection') IS NOT NULL
    AND NOT EXISTS(SELECT FROM pg_constraint c
       WHERE c.conrelid=to_regclass('hookstride_data.event_plan_inbound_source_projection')
         AND c.conname='event_plan_inbound_chargeable_provider_check'
         AND c.contype='c' AND c.convalidated
         AND pg_get_expr(c.conbin,c.conrelid) IN(
             'hookstride_data.versioned_chargeable_inbound_provider(provider)',
             'versioned_chargeable_inbound_provider(provider)')
         AND EXISTS(SELECT FROM pg_depend d WHERE d.classid='pg_constraint'::regclass
             AND d.objid=c.oid AND d.refclassid='pg_proc'::regclass
             AND d.refobjid=to_regprocedure('hookstride_data.versioned_chargeable_inbound_provider(text)')))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',
      MESSAGE='prior inbound provider schema requires reviewed migration'; END IF;
END;
$provider_roster$;
CREATE TABLE IF NOT EXISTS hookstride_data.event_plan_inbound_source_projection (
    source_id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    target_id uuid NOT NULL,
    lot_id uuid,
    custom_period_id uuid,
    CHECK(num_nonnulls(lot_id,custom_period_id)=1),
    activation_id uuid NOT NULL,
    provider text NOT NULL CONSTRAINT event_plan_inbound_chargeable_provider_check
        CHECK(hookstride_data.versioned_chargeable_inbound_provider(provider)),
    source_revision timestamptz NOT NULL,
    snapshot_sha256 bytea NOT NULL CHECK(octet_length(snapshot_sha256)=32),
    expires_at timestamptz NOT NULL CHECK(isfinite(expires_at))
);
REVOKE ALL ON TABLE hookstride_data.event_plan_inbound_runtime,
    hookstride_data.event_plan_inbound_source_projection FROM PUBLIC;

-- Existing rows remain NULL. A fresh receipt creation xid is immutable.
ALTER TABLE hookstride_data.inbound_receipts ADD COLUMN IF NOT EXISTS versioned_acceptance_xid xid8;
CREATE OR REPLACE TRIGGER versioned_inbound_receipt_creation_xid
    BEFORE INSERT OR UPDATE ON hookstride_data.inbound_receipts FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.stamp_versioned_acceptance_xid();
ALTER TABLE hookstride_data.event_plan_meter_receipts
    ADD COLUMN IF NOT EXISTS versioned_acceptance_xid xid8;
CREATE OR REPLACE TRIGGER versioned_meter_receipt_creation_xact
    BEFORE INSERT OR UPDATE ON hookstride_data.event_plan_meter_receipts FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.stamp_versioned_acceptance_xid();

CREATE TABLE IF NOT EXISTS hookstride_data.versioned_inbound_acceptance_witness (
    receipt_id uuid PRIMARY KEY,
    source_id uuid NOT NULL,
    project_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    target_id uuid NOT NULL,
    fingerprint bytea NOT NULL CHECK(octet_length(fingerprint)=32),
    raw_payload_bytes integer NOT NULL CHECK(raw_payload_bytes BETWEEN 1 AND 262144),
    routed integer NOT NULL CHECK(routed BETWEEN 0 AND 25),
    transaction_id xid8 NOT NULL DEFAULT pg_current_xact_id()
);
REVOKE ALL ON TABLE hookstride_data.versioned_inbound_acceptance_witness FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.guard_versioned_inbound_witness()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $inbound$
DECLARE event_plan_proof boolean; custom_proof boolean:=false;
BEGIN
    IF TG_OP='UPDATE' THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound acceptance witness immutable';
    ELSIF TG_OP='DELETE' THEN
        SELECT EXISTS(SELECT FROM hookstride_data.event_plan_meter_receipts r
            WHERE r.workspace_id=OLD.workspace_id AND r.project_id=OLD.project_id
              AND r.target_id=OLD.target_id AND r.receipt_id=OLD.receipt_id AND r.kind='inbound'
              AND r.fingerprint_sha256=encode(OLD.fingerprint,'hex')
              AND r.payload_bytes=OLD.raw_payload_bytes
              AND r.versioned_acceptance_xid=OLD.transaction_id)
            AND (SELECT count(*) FROM hookstride_data.event_plan_funded_retention f
                 WHERE f.meter_receipt_id=OLD.receipt_id AND f.workspace_id=OLD.workspace_id
                   AND f.project_id=OLD.project_id AND f.target_id=OLD.target_id
                   AND f.acceptance_xid=OLD.transaction_id)=OLD.routed INTO event_plan_proof;
        IF to_regclass('hookstride_data.custom_funded_inbound_receipts') IS NOT NULL THEN
            EXECUTE 'SELECT EXISTS(SELECT FROM hookstride_data.custom_funded_inbound_receipts r
                JOIN hookstride_data.custom_period_grants g ON g.period_id=r.period_id
                WHERE r.receipt_id=$1 AND r.workspace_id=$2 AND r.project_id=$3 AND r.source_id=$4
                AND r.body_fingerprint=$5 AND r.raw_bytes=$6 AND r.routed=$7
                AND r.versioned_acceptance_xid=$8 AND g.target_id=$9
                AND (SELECT count(*) FROM hookstride_data.custom_inbound_funded_deliveries d
                     WHERE d.receipt_id=r.receipt_id)=r.routed)'
            INTO custom_proof USING OLD.receipt_id,OLD.workspace_id,OLD.project_id,OLD.source_id,
                OLD.fingerprint,OLD.raw_payload_bytes,OLD.routed,OLD.transaction_id,OLD.target_id;
        END IF;
        IF NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||OLD.workspace_id::text,0))
           OR OLD.transaction_id IS DISTINCT FROM pg_current_xact_id()
           OR event_plan_proof IS NOT DISTINCT FROM custom_proof
        THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound witness lacks fresh debit';
        END IF;
        RETURN OLD;
    END IF;
    IF NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||NEW.workspace_id::text,0))
       OR NEW.transaction_id IS DISTINCT FROM pg_current_xact_id()
       OR NEW.target_id IS DISTINCT FROM
          (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
       OR NOT EXISTS(
           SELECT FROM hookstride_data.inbound_receipts r
           JOIN hookstride_data.workspace_intake_projects b ON b.project_id=r.project_id
           WHERE r.id=NEW.receipt_id AND r.source_id=NEW.source_id AND r.project_id=NEW.project_id
             AND b.workspace_id=NEW.workspace_id AND r.fingerprint=NEW.fingerprint AND r.routed=NEW.routed
             AND r.credit_hold_id IS NULL AND r.versioned_acceptance_xid=NEW.transaction_id
           FOR SHARE OF r,b NOWAIT)
       OR (SELECT count(*) FROM hookstride_data.events e
           WHERE e.source_id=NEW.source_id AND e.project_id=NEW.project_id
             AND e.idempotency_key='inbound:'||NEW.receipt_id::text)<>NEW.routed
       OR (SELECT count(*) FROM hookstride_data.events e
           JOIN hookstride_data.destinations d ON d.id=e.destination_id AND d.project_id=e.project_id
           WHERE e.source_id=NEW.source_id AND e.project_id=NEW.project_id
             AND e.idempotency_key='inbound:'||NEW.receipt_id::text AND e.status='pending'
             AND e.replayed_from IS NULL AND e.versioned_acceptance_xid=NEW.transaction_id
             AND hookstride_data.versioned_acceptance_queue_matches(
                 e.id,e.project_id,e.destination_id,d.transport,NEW.transaction_id))<>NEW.routed
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound is not from this acceptance transaction';
    END IF;
    RETURN NEW;
EXCEPTION WHEN lock_not_available THEN
    RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound transaction busy; retry';
END;
$inbound$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_inbound_witness() FROM PUBLIC;
CREATE OR REPLACE TRIGGER versioned_inbound_witness_guard
    BEFORE INSERT OR UPDATE OR DELETE ON hookstride_data.versioned_inbound_acceptance_witness
    FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_versioned_inbound_witness();
CREATE OR REPLACE FUNCTION hookstride_data.require_consumed_versioned_inbound_witness()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $inbound$
BEGIN
    IF EXISTS(SELECT FROM hookstride_data.versioned_inbound_acceptance_witness
              WHERE receipt_id=NEW.receipt_id) THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='unconsumed inbound acceptance witness';
    END IF;
    RETURN NULL;
END;
$inbound$;
REVOKE ALL ON FUNCTION hookstride_data.require_consumed_versioned_inbound_witness() FROM PUBLIC;
DROP TRIGGER IF EXISTS versioned_inbound_witness_consumed
    ON hookstride_data.versioned_inbound_acceptance_witness;
CREATE CONSTRAINT TRIGGER versioned_inbound_witness_consumed
    AFTER INSERT ON hookstride_data.versioned_inbound_acceptance_witness
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION hookstride_data.require_consumed_versioned_inbound_witness();

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_debit_inbound(
    scoped_project uuid, accepted_receipt uuid, body_fingerprint bytea, measured_bytes integer
) RETURNS integer LANGUAGE plpgsql SET search_path=pg_catalog AS $inbound$
DECLARE
    witness hookstride_data.versioned_inbound_acceptance_witness%ROWTYPE;
    charged integer;
    repeated boolean;
BEGIN
    SELECT * INTO witness FROM hookstride_data.versioned_inbound_acceptance_witness w
    WHERE w.project_id=scoped_project AND w.receipt_id=accepted_receipt
      AND w.fingerprint=body_fingerprint AND w.raw_payload_bytes=measured_bytes
      AND w.transaction_id=pg_current_xact_id() FOR UPDATE NOWAIT;
    IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound transaction witness unavailable';
    END IF;
    PERFORM hookstride_data.event_plan_lock_retention_plan(witness.workspace_id,witness.target_id);
    SELECT m.charged_units,m.duplicate INTO charged,repeated
    FROM hookstride_data.event_plan_meter_debit(
        witness.workspace_id,witness.target_id,witness.project_id,witness.receipt_id,
        'inbound',witness.raw_payload_bytes,encode(witness.fingerprint,'hex')
    ) m;
    IF NOT FOUND OR repeated THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound fresh meter receipt unavailable';
    END IF;
    PERFORM hookstride_data.record_event_plan_inbound_funded_retention(accepted_receipt);
    DELETE FROM hookstride_data.versioned_inbound_acceptance_witness WHERE receipt_id=accepted_receipt;
    IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound witness unavailable';
    END IF;
    RETURN charged;
END;
$inbound$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_debit_inbound(uuid,uuid,bytea,integer) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_inbound_pin()
RETURNS hookstride_data.event_plan_inbound_runtime
LANGUAGE plpgsql SET search_path=pg_catalog AS $inbound$
DECLARE caller oid; role_pin hookstride_data.event_plan_inbound_runtime%ROWTYPE;
BEGIN
    SELECT oid INTO caller FROM pg_roles
    WHERE rolname=session_user AND rolcanlogin AND NOT rolsuper AND NOT rolbypassrls
      AND NOT rolinherit AND NOT rolcreaterole AND NOT rolcreatedb AND NOT rolreplication
      AND (rolvaliduntil IS NULL OR rolvaliduntil>clock_timestamp());
    SELECT * INTO role_pin FROM hookstride_data.event_plan_inbound_runtime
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
           AND n.nspname NOT LIKE 'pg\_%' ESCAPE '\'
           AND has_schema_privilege(caller,n.oid,'CREATE,USAGE WITH GRANT OPTION'))
       OR coalesce(has_function_privilege(caller,to_regprocedure('hookstride_data.versioned_billing_connection_identity()')::oid,
           'EXECUTE WITH GRANT OPTION'),false)
       OR coalesce(has_function_privilege(caller,to_regprocedure('hookstride_data.versioned_billing_role_heartbeat(text,uuid,text)')::oid,
           'EXECUTE WITH GRANT OPTION'),false)
       OR EXISTS(SELECT FROM unnest(ARRAY[
           'hookstride_data.event_plan_inbound_snapshot(uuid,uuid)'::regprocedure::oid,
           'hookstride_data.event_plan_accept_inbound(uuid,uuid,uuid,bytea,text,text,text,text[])'::regprocedure::oid
       ]) fn(id) WHERE NOT has_function_privilege(caller,fn.id,'EXECUTE')
                       OR has_function_privilege(caller,fn.id,'EXECUTE WITH GRANT OPTION'))
       OR EXISTS(
           SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
           WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg\_%' ESCAPE '\'
                            AND c.relkind IN('r','p','v','m','f')
             THEN has_table_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                  OR has_any_column_privilege(caller,c.oid,'SELECT,INSERT,UPDATE,REFERENCES')
             ELSE false END
       )
       OR EXISTS(
           SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
           WHERE CASE WHEN n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg\_%' ESCAPE '\' AND c.relkind='S'
               THEN has_sequence_privilege(caller,c.oid,'SELECT,USAGE,UPDATE') ELSE false END
       )
       OR EXISTS(
           SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
           WHERE n.nspname NOT IN('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg\_%' ESCAPE '\'
             AND p.oid IS DISTINCT FROM to_regprocedure('hookstride_data.versioned_billing_role_heartbeat(text,uuid,text)')::oid
             AND p.oid IS DISTINCT FROM to_regprocedure('hookstride_data.versioned_billing_connection_identity()')::oid
             AND p.oid NOT IN(
                 'hookstride_data.event_plan_inbound_snapshot(uuid,uuid)'::regprocedure::oid,
                 'hookstride_data.event_plan_accept_inbound(uuid,uuid,uuid,bytea,text,text,text,text[])'::regprocedure::oid
             )
             AND ((p.prosecdef AND has_function_privilege(caller,p.oid,'EXECUTE'))
                  OR EXISTS(SELECT FROM aclexplode(p.proacl) a WHERE a.grantee=caller))
       )
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned runtime unavailable';
    END IF;
    IF role_pin.target_id IS DISTINCT FROM
        (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound target unavailable';
    END IF;
    IF to_regprocedure('hookstride_data.versioned_billing_connection_identity()') IS NOT NULL THEN
        EXECUTE 'SELECT * FROM hookstride_data.versioned_billing_connection_identity()';
    END IF;
    RETURN role_pin;
END;
$inbound$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_inbound_pin() FROM PUBLIC;

-- The exact authenticated source snapshot is independent of fresh financial
-- admission. Historical verified duplicates cannot spend or recreate a row.
CREATE OR REPLACE FUNCTION hookstride_data.event_plan_inbound_identity_scope(
    requested_source uuid, expected_project uuid, expected_target uuid, expected_manifest text
) RETURNS hookstride_data.event_plan_inbound_source_projection
LANGUAGE plpgsql SET search_path=pg_catalog AS $inbound$
DECLARE workspace uuid; projection hookstride_data.event_plan_inbound_source_projection%ROWTYPE;
    custom_valid boolean:=false;
BEGIN
    SELECT r.workspace_id INTO workspace
    FROM hookstride_data.event_plan_inbound_source_projection r
    WHERE r.source_id=requested_source AND (expected_project IS NULL OR r.project_id=expected_project);
    IF NOT FOUND THEN RETURN NULL; END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||workspace::text,0));
    SELECT r.* INTO projection
    FROM hookstride_data.event_plan_inbound_source_projection r
    JOIN public.ingress_incomingsource src ON src.id=r.source_id AND src.project_id=r.project_id
    JOIN public.webhooks_project s ON s.id=r.project_id AND s.account_id=r.workspace_id
    JOIN public.webhooks_account a ON a.id=s.account_id
    JOIN hookstride_data.projects p ON p.id=r.project_id
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=r.workspace_id
    JOIN hookstride_data.managed_inbound_authority own ON own.project_id=p.id
        AND own.activation_id=r.activation_id AND own.prepared_allocation_id IS NULL
    JOIN hookstride_data.inbound_source_configs c ON c.id=r.source_id AND c.project_id=r.project_id
    WHERE r.source_id=requested_source AND r.workspace_id=workspace
      AND (expected_project IS NULL OR r.project_id=expected_project)
      AND r.target_id=expected_target AND r.expires_at>clock_timestamp()
      AND hookstride_data.versioned_chargeable_inbound_provider(src.provider) AND src.provider=r.provider
      AND ((src.routing='rules' AND src.reference_path='' AND NOT c.trusted_reference_mode)
        OR (src.routing='reference' AND src.provider='custom' AND src.go_managed
            AND (src.reference_path='' OR (length(src.reference_path)<=160
                 AND src.reference_path COLLATE "C" ~ '^[A-Za-z_][A-Za-z0-9_]*([.][A-Za-z_][A-Za-z0-9_]*)*$'))
            AND c.trusted_reference_mode AND c.trusted_reference_published_epoch=r.activation_id))
      AND (src.provider='shopify' OR src.go_managed) AND src.is_active
      AND src.updated_at=r.source_revision AND c.control_revision=r.source_revision
      AND sha256(c.config)=r.snapshot_sha256 AND c.expires_at>clock_timestamp()
      AND s.environment='production' AND p.environment='production'
      AND s.is_active AND a.is_active AND p.active AND p.config_expires_at>clock_timestamp()
      AND own.expires_at>clock_timestamp()
    FOR SHARE OF r,src,s,a,p,b,own,c NOWAIT;
    IF NOT FOUND THEN RETURN NULL; END IF;
    IF projection.lot_id IS NOT NULL THEN
        PERFORM 1 FROM hookstride_data.event_plan_meter_lots l
        JOIN hookstride_data.event_plan_meter_projects lp ON lp.lot_id=l.lot_id
          AND lp.project_id=projection.project_id AND lp.workspace_id=projection.workspace_id
        WHERE l.lot_id=projection.lot_id AND l.workspace_id=projection.workspace_id
          AND l.target_id=projection.target_id
          AND l.policy IN('event-v1','payload-64kib-v1') AND l.published_at=l.activated_at
          AND l.runtime_manifest_digest=expected_manifest AND l.activated_at<=clock_timestamp()
        FOR SHARE OF l,lp NOWAIT;
        IF NOT FOUND THEN RETURN NULL; END IF;
    ELSE
        IF to_regclass('hookstride_data.custom_period_grants') IS NULL THEN RETURN NULL; END IF;
        EXECUTE 'SELECT EXISTS(SELECT FROM hookstride_data.custom_period_grants g
            JOIN hookstride_data.custom_period_project_history cp
              ON cp.period_id=g.period_id AND cp.workspace_id=g.workspace_id
            WHERE g.period_id=$1 AND g.workspace_id=$2 AND g.target_id=$3
              AND g.runtime_manifest_digest=$4 AND cp.project_id=$5 AND g.published_at=g.starts_at
              AND g.starts_at<=clock_timestamp()
            FOR SHARE OF g,cp NOWAIT)'
            INTO custom_valid USING projection.custom_period_id,projection.workspace_id,projection.target_id,
                expected_manifest,projection.project_id;
        IF NOT custom_valid THEN RETURN NULL; END IF;
    END IF;
    RETURN projection;
EXCEPTION WHEN lock_not_available THEN
    RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound scope busy; retry';
END;
$inbound$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_inbound_identity_scope(uuid,uuid,uuid,text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_inbound_scope(
    requested_source uuid, expected_project uuid, expected_target uuid, expected_manifest text
) RETURNS hookstride_data.event_plan_inbound_source_projection
LANGUAGE plpgsql SET search_path=pg_catalog AS $inbound$
DECLARE workspace uuid; projection hookstride_data.event_plan_inbound_source_projection%ROWTYPE;
    custom_valid boolean:=false;
BEGIN
    SELECT r.workspace_id INTO workspace
    FROM hookstride_data.event_plan_inbound_source_projection r
    WHERE r.source_id=requested_source AND (expected_project IS NULL OR r.project_id=expected_project);
    IF NOT FOUND THEN RETURN NULL; END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||workspace::text,0));
    SELECT r.* INTO projection
    FROM hookstride_data.event_plan_inbound_source_projection r
    JOIN public.ingress_incomingsource src ON src.id=r.source_id AND src.project_id=r.project_id
    JOIN public.webhooks_project s ON s.id=r.project_id AND s.account_id=r.workspace_id
    JOIN public.webhooks_account a ON a.id=s.account_id
    JOIN hookstride_data.projects p ON p.id=r.project_id
    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=r.workspace_id
    JOIN hookstride_data.managed_inbound_authority own ON own.project_id=p.id
        AND own.activation_id=r.activation_id AND own.prepared_allocation_id IS NULL
    JOIN hookstride_data.inbound_source_configs c ON c.id=r.source_id AND c.project_id=r.project_id
    WHERE r.source_id=requested_source AND r.workspace_id=workspace
      AND (expected_project IS NULL OR r.project_id=expected_project)
      AND r.target_id=expected_target AND r.expires_at>clock_timestamp()
      AND hookstride_data.versioned_chargeable_inbound_provider(src.provider) AND src.provider=r.provider
      AND ((src.routing='rules' AND src.reference_path='' AND NOT c.trusted_reference_mode)
        OR (src.routing='reference' AND src.provider='custom' AND src.go_managed
            AND (src.reference_path='' OR (length(src.reference_path)<=160
                 AND src.reference_path COLLATE "C" ~ '^[A-Za-z_][A-Za-z0-9_]*([.][A-Za-z_][A-Za-z0-9_]*)*$'))
            AND c.trusted_reference_mode AND c.trusted_reference_published_epoch=r.activation_id))
      AND (src.provider='shopify' OR src.go_managed) AND src.is_active
      AND src.updated_at=r.source_revision AND c.control_revision=r.source_revision
      AND sha256(c.config)=r.snapshot_sha256 AND c.expires_at>clock_timestamp()
      AND s.environment='production' AND p.environment='production'
      AND s.is_active AND a.is_active AND p.active AND p.config_expires_at>clock_timestamp()
      AND own.expires_at>clock_timestamp()
    FOR SHARE OF r,src,s,a,p,b,own,c NOWAIT;
    IF NOT FOUND THEN RETURN NULL; END IF;
    IF projection.lot_id IS NOT NULL THEN
        PERFORM 1 FROM hookstride_data.event_plan_meter_lots l
        JOIN hookstride_data.event_plan_meter_current_projects lp ON lp.lot_id=l.lot_id
          AND lp.project_id=projection.project_id AND lp.workspace_id=projection.workspace_id
        WHERE l.lot_id=projection.lot_id AND l.workspace_id=projection.workspace_id
          AND l.target_id=projection.target_id
          AND l.policy IN('event-v1','payload-64kib-v1') AND l.published_at=l.activated_at
          AND l.sealed_at IS NULL AND l.authority_until>clock_timestamp()
          AND l.activated_at<=clock_timestamp()
          AND (l.period_ends_at IS NULL OR l.period_ends_at>clock_timestamp())
          AND l.runtime_manifest_digest=expected_manifest
          AND hookstride_data.event_plan_meter_source_matches(l)
          AND hookstride_data.event_plan_meter_current_scope_matches(l.lot_id,projection.workspace_id,projection.target_id)
        FOR SHARE OF l,lp NOWAIT;
        IF NOT FOUND THEN RETURN NULL; END IF;
    ELSE
        IF to_regclass('hookstride_data.custom_period_grants') IS NULL THEN RETURN NULL; END IF;
        EXECUTE 'SELECT EXISTS(SELECT FROM hookstride_data.custom_period_grants g
            JOIN hookstride_data.custom_period_current_projects cp
              ON cp.period_id=g.period_id AND cp.workspace_id=g.workspace_id
            WHERE g.period_id=$1 AND g.workspace_id=$2 AND g.target_id=$3
              AND g.runtime_manifest_digest=$4 AND cp.project_id=$5 AND g.published_at=g.starts_at
              AND g.starts_at<=clock_timestamp() AND g.ends_at>clock_timestamp()
             AND g.sealed_at IS NULL AND g.authority_until>clock_timestamp()
             AND hookstride_data.custom_scope_paid_source(g.period_id,g.workspace_id,g.target_id,g.runtime_manifest_digest)
            FOR SHARE OF g,cp NOWAIT)'
            INTO custom_valid USING projection.custom_period_id,projection.workspace_id,projection.target_id,
                expected_manifest,projection.project_id;
        IF NOT custom_valid THEN RETURN NULL; END IF;
    END IF;
    RETURN projection;
EXCEPTION WHEN lock_not_available THEN
    RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound scope busy; retry';
END;
$inbound$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_inbound_scope(uuid,uuid,uuid,text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_inbound_snapshot(
    requested_source uuid, expected_project uuid
) RETURNS TABLE(project_id text, activation_id text, config bytea)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $inbound$
DECLARE
    pin hookstride_data.event_plan_inbound_runtime%ROWTYPE;
    source_scope hookstride_data.event_plan_inbound_source_projection%ROWTYPE;
BEGIN
    pin:=hookstride_data.event_plan_inbound_pin();
    source_scope:=hookstride_data.event_plan_inbound_identity_scope(
        requested_source,expected_project,pin.target_id,pin.runtime_manifest_digest);
    IF source_scope.source_id IS NULL THEN RETURN; END IF;
    IF source_scope.provider IN('telegram','chargebee') THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='dedicated bearer source authority required';
    END IF;
    IF hookstride_data.event_plan_inbound_pin() IS DISTINCT FROM pin
       OR hookstride_data.event_plan_inbound_identity_scope(
           requested_source,expected_project,pin.target_id,pin.runtime_manifest_digest
       ) IS DISTINCT FROM source_scope
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound authority expired';
    END IF;
    RETURN QUERY SELECT source_scope.project_id::text,source_scope.activation_id::text,c.config
    FROM hookstride_data.inbound_source_configs c
    WHERE c.id=source_scope.source_id AND c.project_id=source_scope.project_id
      AND c.expires_at>clock_timestamp() AND pin.authority_until>clock_timestamp()
      AND sha256(c.config)=source_scope.snapshot_sha256;
END;
$inbound$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_inbound_snapshot(uuid,uuid) FROM PUBLIC;

-- Typed predicates reproduce the existing managed Go route semantics. The
-- protected source snapshot still binds the exact reviewed route config.
CREATE OR REPLACE FUNCTION hookstride_data.versioned_inbound_typed_conditions(
 conditions jsonb, body jsonb
) RETURNS boolean LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog AS $typed$
DECLARE rule jsonb; path text[]; actual jsonb; expected jsonb; matched boolean;
 mode text; matches integer:=0; count_rules integer;
BEGIN
 IF jsonb_typeof(conditions) IS DISTINCT FROM 'object'
    OR (SELECT count(*) FROM jsonb_object_keys(conditions))<>2
    OR NOT conditions ?& ARRAY['mode','rules']
    OR jsonb_typeof(conditions->'mode') IS DISTINCT FROM 'string'
    OR conditions->>'mode' NOT IN('all','any')
    OR jsonb_typeof(conditions->'rules') IS DISTINCT FROM 'array'
    OR octet_length(conditions::text)>8192
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='invalid source typed conditions'; END IF;
 mode:=conditions->>'mode'; count_rules:=jsonb_array_length(conditions->'rules');
 IF count_rules NOT BETWEEN 1 AND 5 OR count_rules<>(
    SELECT count(DISTINCT value::text) FROM jsonb_array_elements(conditions->'rules'))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='invalid source typed conditions'; END IF;
 FOR rule IN SELECT value FROM jsonb_array_elements(conditions->'rules') LOOP
   IF jsonb_typeof(rule) IS DISTINCT FROM 'object'
      OR jsonb_typeof(rule->'path') IS DISTINCT FROM 'string'
      OR length(rule->>'path')>160
      OR (rule->>'path') COLLATE "C" !~ '^[A-Za-z_][A-Za-z0-9_]*([.][A-Za-z_][A-Za-z0-9_]*)*$'
      OR jsonb_typeof(rule->'op') IS DISTINCT FROM 'string'
      OR rule->>'op' NOT IN('exists','eq')
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='invalid source typed condition'; END IF;
   path:=string_to_array(rule->>'path','.');
   IF cardinality(path)>8 OR path && ARRAY['__proto__','constructor','prototype']
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='invalid source typed path'; END IF;
   actual:=body#>path;
   IF rule->>'op'='exists' THEN
     IF (SELECT count(*) FROM jsonb_object_keys(rule))<>2
     THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='invalid source existence predicate'; END IF;
     matched:=actual IS NOT NULL;
   ELSE
     expected:=rule->'value';
     IF (SELECT count(*) FROM jsonb_object_keys(rule))<>3 OR expected IS NULL
        OR jsonb_typeof(expected) NOT IN('null','boolean','number','string')
        OR (jsonb_typeof(expected)='string' AND length(expected#>>'{}')>255)
     THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='invalid source equality predicate'; END IF;
     IF jsonb_typeof(expected)='number' AND abs((expected#>>'{}')::numeric)>9007199254740991
     THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='invalid source equality number'; END IF;
     matched:=false;
     IF actual IS NOT NULL AND jsonb_typeof(actual)=jsonb_typeof(expected) THEN
       IF jsonb_typeof(expected)='number' THEN
         -- Go decoding uses finite binary64 equality, not decimal identity.
         BEGIN matched:=(actual#>>'{}')::double precision=(expected#>>'{}')::double precision;
         EXCEPTION WHEN numeric_value_out_of_range THEN matched:=false; END;
       ELSE matched:=actual=expected; END IF;
     END IF;
   END IF;
   IF matched THEN matches:=matches+1; END IF;
 END LOOP;
 RETURN CASE mode WHEN 'all' THEN matches=count_rules ELSE matches>0 END;
END;
$typed$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_inbound_typed_conditions(jsonb,jsonb) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.versioned_inbound_route_matches(
 source_route public.ingress_eventroute, original jsonb, event_type text, paid boolean
) RETURNS boolean LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog AS $typed$
DECLARE pattern text; matched boolean:=true;
BEGIN
 IF source_route.match_path<>'' OR source_route.match_value<>''
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='unavailable legacy reference route'; END IF;
 IF source_route.conditions='{}'::jsonb AND source_route.condition_signature='' AND source_route.condition_pattern='' THEN
   pattern:=source_route.event_pattern;
 ELSE
   IF NOT paid OR source_route.event_pattern<>'' OR source_route.condition_signature !~ '^[0-9a-f]{64}$'
       OR source_route.condition_pattern=''
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid typed route authority unavailable'; END IF;
   pattern:=source_route.condition_pattern;
   matched:=hookstride_data.versioned_inbound_typed_conditions(source_route.conditions,original);
 END IF;
 IF length(pattern)>160 OR pattern COLLATE "C" !~ '^([A-Za-z0-9._:-]+[*]?|[*])$'
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='invalid source route pattern'; END IF;
 RETURN matched AND (pattern=event_type OR (right(pattern,1)='*'
    AND left(event_type,length(pattern)-1)=left(pattern,length(pattern)-1)));
END;
$typed$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_inbound_route_matches(public.ingress_eventroute,jsonb,text,boolean) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.versioned_inbound_paid_route(
 scope hookstride_data.event_plan_inbound_source_projection
) RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog AS $typed$
 SELECT scope.custom_period_id IS NOT NULL OR EXISTS(
    SELECT FROM hookstride_data.event_plan_meter_lots l
     WHERE l.lot_id=scope.lot_id AND l.workspace_id=scope.workspace_id AND l.target_id=scope.target_id
       AND l.kind IN('flex','team') AND l.sealed_at IS NULL
 )
$typed$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_inbound_paid_route(hookstride_data.event_plan_inbound_source_projection) FROM PUBLIC;

-- Versioned trusted-reference intake shares existing target binding IDs,
-- retirement tombstones and advisory reference fences, additionally proving
-- exact current Django source binding/project and current Go configuration.
CREATE OR REPLACE FUNCTION hookstride_data.versioned_inbound_reference_mode(
 scope hookstride_data.event_plan_inbound_source_projection
) RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog AS $reference$
 SELECT EXISTS(SELECT FROM public.ingress_incomingsource src
   WHERE src.id=(scope).source_id AND src.project_id=(scope).project_id
     AND src.provider='custom' AND src.go_managed AND src.routing='reference'
     AND src.is_active AND src.updated_at=(scope).source_revision)
$reference$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_inbound_reference_mode(
 hookstride_data.event_plan_inbound_source_projection
) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.versioned_signed_reference(body jsonb,path text)
RETURNS text LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog AS $reference$
DECLARE candidate jsonb; value text:='';
BEGIN
 IF path<>'' THEN
   IF length(path)>160 OR path COLLATE "C" !~ '^[A-Za-z_][A-Za-z0-9_]*([.][A-Za-z_][A-Za-z0-9_]*)*$'
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='invalid signed reference path'; END IF;
   candidate:=body#>string_to_array(path,'.');
   value:=CASE WHEN jsonb_typeof(candidate)='string' THEN candidate#>>'{}' ELSE '' END;
 ELSE
   candidate:=body#>ARRAY['data','reference'];
   value:=CASE WHEN jsonb_typeof(candidate)='string' THEN candidate#>>'{}' ELSE '' END;
   IF value='' THEN
     candidate:=body#>ARRAY['data','object','metadata','reference'];
     value:=CASE WHEN jsonb_typeof(candidate)='string' THEN candidate#>>'{}' ELSE '' END;
   END IF;
   IF value='' THEN
     candidate:=body->'reference';
     value:=CASE WHEN jsonb_typeof(candidate)='string' THEN candidate#>>'{}' ELSE '' END;
   END IF;
 END IF;
 IF length(value)>255 THEN RETURN ''; END IF;
 RETURN value;
END;
$reference$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_signed_reference(jsonb,text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.versioned_inbound_reference_destination(
 scope hookstride_data.event_plan_inbound_source_projection, original jsonb
) RETURNS uuid LANGUAGE plpgsql SET search_path=pg_catalog AS $reference$
DECLARE source_path text; signed_ref text; source_binding public.ingress_referencebinding%ROWTYPE;
 binding hookstride_data.inbound_reference_bindings%ROWTYPE; destination uuid;
BEGIN
 IF NOT hookstride_data.versioned_inbound_reference_mode(scope)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='trusted reference source unavailable'; END IF;
 SELECT src.reference_path INTO source_path FROM public.ingress_incomingsource src
 JOIN hookstride_data.inbound_source_configs c ON c.id=src.id AND c.project_id=src.project_id
 WHERE src.id=(scope).source_id AND src.project_id=(scope).project_id
   AND src.updated_at=(scope).source_revision AND c.control_revision=src.updated_at
   AND c.trusted_reference_mode AND c.trusted_reference_published_epoch=(scope).activation_id
   AND sha256(c.config)=(scope).snapshot_sha256 AND c.expires_at>clock_timestamp()
 FOR SHARE OF src,c NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='trusted reference config unavailable'; END IF;
 signed_ref:=hookstride_data.versioned_signed_reference(original,source_path);
 IF signed_ref='' THEN RETURN NULL; END IF;
 IF NOT pg_try_advisory_xact_lock_shared(hashtextextended(
      (scope).project_id::text||':'||(scope).source_id::text||':'||signed_ref,53))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='trusted reference binding busy'; END IF;
 SELECT b.* INTO source_binding FROM public.ingress_referencebinding b
 WHERE b.source_id=(scope).source_id AND b.reference COLLATE "C"=signed_ref COLLATE "C"
 FOR SHARE NOWAIT;
 SELECT b.* INTO binding FROM hookstride_data.inbound_reference_bindings b
 WHERE b.project_id=(scope).project_id AND b.source_id=(scope).source_id
   AND b.reference=signed_ref FOR SHARE NOWAIT;
 IF source_binding.id IS NULL AND binding.binding_id IS NULL THEN RETURN NULL; END IF;
 IF source_binding.id IS NOT NULL AND binding.binding_id IS NULL
    AND EXISTS(SELECT FROM hookstride_data.inbound_reference_tombstones t
       WHERE t.binding_id=source_binding.id AND t.project_id=(scope).project_id
         AND t.source_id=(scope).source_id FOR SHARE NOWAIT)
 THEN RETURN NULL; END IF;
 IF source_binding.id IS NULL OR binding.binding_id IS NULL
    OR binding.binding_id<>source_binding.id OR binding.destination_id<>source_binding.endpoint_id
    OR binding.activation_id<>(scope).activation_id
    OR EXISTS(SELECT FROM hookstride_data.inbound_reference_tombstones t WHERE t.binding_id=binding.binding_id)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='trusted reference publication differs'; END IF;
 SELECT e.id INTO destination FROM public.webhooks_endpoint e
 JOIN hookstride_data.destinations d ON d.id=e.id AND d.project_id=e.project_id
 WHERE e.id=source_binding.endpoint_id AND e.project_id=(scope).project_id
   AND e.transport='http' AND d.transport='http' AND e.is_active AND d.active
 FOR SHARE OF e,d NOWAIT;
 IF destination IS NULL AND NOT EXISTS(
   SELECT FROM public.webhooks_endpoint e JOIN hookstride_data.destinations d
      ON d.id=e.id AND d.project_id=e.project_id
   WHERE e.id=source_binding.endpoint_id AND e.project_id=(scope).project_id
     AND e.transport='http' AND d.transport='http' FOR SHARE OF e,d NOWAIT)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='trusted reference destination differs'; END IF;
 RETURN destination;
END;
$reference$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_inbound_reference_destination(
 hookstride_data.event_plan_inbound_source_projection,jsonb
) FROM PUBLIC;

-- The owner-only common transaction never infers a provider's trust mode
-- from a client-selected field. Existing public signed writer always false.
CREATE FUNCTION hookstride_data.event_plan_inbound_mode_pin(bearer_mode boolean)
RETURNS hookstride_data.event_plan_inbound_runtime LANGUAGE plpgsql SET search_path=pg_catalog AS $inbound$
DECLARE pin hookstride_data.event_plan_inbound_runtime%ROWTYPE;
BEGIN
 IF bearer_mode IS FALSE THEN RETURN hookstride_data.event_plan_inbound_pin(); END IF;
 IF bearer_mode IS DISTINCT FROM true OR
    to_regprocedure('hookstride_data.versioned_bearer_inbound_runtime()') IS NULL
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound mode unavailable'; END IF;
 EXECUTE 'SELECT * FROM hookstride_data.versioned_bearer_inbound_runtime()' INTO pin;
 RETURN pin;
END;
$inbound$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_inbound_mode_pin(boolean) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_accept_inbound_core(
    requested_source uuid, requested_project uuid, requested_activation uuid,
    encrypted_snapshot_digest bytea, raw_json text, external_key text,
    requested_type text, requested_destinations text[], bearer_mode boolean
) RETURNS TABLE(result jsonb)
LANGUAGE plpgsql SET search_path=pg_catalog AS $inbound$
DECLARE
    pin hookstride_data.event_plan_inbound_runtime%ROWTYPE;
    source_scope hookstride_data.event_plan_inbound_source_projection%ROWTYPE;
    original jsonb;
    body_digest bytea;
    verified_key text;
    verified_type text;
    receipt uuid;
    prior hookstride_data.inbound_receipts%ROWTYPE;
    expected_destinations uuid[];
    submitted_destinations uuid[];
    destination uuid;
    accepted_event uuid;
    queue_kind text;
    routed integer;
    older_waiting boolean:=false;
    held_result jsonb;
    reference_mode boolean; reference_destination uuid;
BEGIN
    pin:=hookstride_data.event_plan_inbound_mode_pin(bearer_mode);
    source_scope:=hookstride_data.event_plan_inbound_identity_scope(
        requested_source,requested_project,pin.target_id,pin.runtime_manifest_digest);
    IF source_scope.source_id IS NULL OR bearer_mode IS NULL
       OR (source_scope.provider IN('telegram','chargebee')) IS DISTINCT FROM bearer_mode
       OR source_scope.activation_id IS DISTINCT FROM requested_activation
       OR source_scope.snapshot_sha256 IS DISTINCT FROM encrypted_snapshot_digest
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound source changed';
    END IF;
    IF raw_json IS NULL OR octet_length(raw_json) NOT BETWEEN 1 AND 262144
       OR requested_destinations IS NULL OR cardinality(requested_destinations)>25
       OR EXISTS(SELECT FROM unnest(requested_destinations) item(id)
                 WHERE item.id IS NULL OR item.id !~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$')
       OR cardinality(requested_destinations)<>(SELECT count(DISTINCT id) FROM unnest(requested_destinations) ids(id))
    THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid measured inbound notification';
    END IF;
    original:=raw_json::jsonb;
    IF jsonb_typeof(original) IS DISTINCT FROM 'object' THEN
        RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid inbound object';
    END IF;
    SELECT verified.event_key,verified.event_type,verified.fingerprint
      INTO verified_key,verified_type,body_digest
      FROM hookstride_data.versioned_inbound_notification_identity(
          source_scope.provider,raw_json,external_key) verified;
    IF verified_key IS DISTINCT FROM external_key OR verified_type IS DISTINCT FROM requested_type
       OR verified_type COLLATE "C" !~ '^[ -~]{1,160}$'
    THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='signed event identity differs';
    END IF;
    submitted_destinations:=ARRAY(SELECT id::uuid FROM unnest(requested_destinations) ids(id) ORDER BY id);
    reference_mode:=hookstride_data.versioned_inbound_reference_mode(source_scope);
    IF reference_mode THEN
      IF cardinality(submitted_destinations)<>0
      THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='caller reference destinations forbidden'; END IF;
      -- An authenticated duplicate keeps its original receipt after binding
      -- retirement; resolve current ownership only for a new notification.
      IF NOT EXISTS(SELECT FROM hookstride_data.inbound_receipts r
           WHERE r.project_id=requested_project AND r.source_id=requested_source AND r.external_id=external_key)
      THEN
        IF hookstride_data.event_plan_inbound_scope(
             requested_source,requested_project,pin.target_id,pin.runtime_manifest_digest
           ) IS DISTINCT FROM source_scope
        THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned reference authority unavailable'; END IF;
        reference_destination:=hookstride_data.versioned_inbound_reference_destination(source_scope,original);
        IF reference_destination IS NOT NULL THEN submitted_destinations:=ARRAY[reference_destination]; END IF;
      END IF;
    END IF;
    routed:=cardinality(submitted_destinations);
    INSERT INTO hookstride_data.inbound_receipts(project_id,source_id,external_id,fingerprint,routed)
    VALUES(requested_project,requested_source,external_key,body_digest,routed)
    ON CONFLICT DO NOTHING RETURNING id INTO receipt;
    IF NOT FOUND THEN
        SELECT * INTO prior FROM hookstride_data.inbound_receipts r
        WHERE r.project_id=requested_project AND r.source_id=requested_source AND r.external_id=external_key;
        IF NOT FOUND OR prior.fingerprint IS DISTINCT FROM body_digest THEN
            RAISE EXCEPTION USING ERRCODE='HS409',MESSAGE='inbound receipt differs';
        END IF;
        IF hookstride_data.event_plan_inbound_mode_pin(bearer_mode) IS DISTINCT FROM pin
           OR hookstride_data.event_plan_inbound_identity_scope(
               requested_source,requested_project,pin.target_id,pin.runtime_manifest_digest
           ) IS DISTINCT FROM source_scope
        THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound authority expired';
        END IF;
        RETURN QUERY SELECT jsonb_build_object(
            'id',prior.id,'event_type',verified_type,'routed',prior.routed,'duplicate',true,
            'status',coalesce(CASE WHEN prior.credit_hold_status='held_for_credits'
                AND prior.credit_hold_expires_at<=clock_timestamp() THEN 'expired_for_credits'
                ELSE prior.credit_hold_status END,''),
            'credit_hold_expires_at',prior.credit_hold_expires_at);
        RETURN;
    END IF;
    -- A new receipt still requires exact current lot authority. An expired
    -- projection can authenticate only its historical same-source receipt.
    IF hookstride_data.event_plan_inbound_scope(
         requested_source,requested_project,pin.target_id,pin.runtime_manifest_digest
       ) IS DISTINCT FROM source_scope
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound financial authority unavailable'; END IF;
    IF reference_mode THEN
      reference_destination:=hookstride_data.versioned_inbound_reference_destination(source_scope,original);
      expected_destinations:=CASE WHEN reference_destination IS NULL THEN '{}'::uuid[]
                              ELSE ARRAY[reference_destination] END;
    ELSE
    -- Independently derive current basic and paid typed routes. Reference and
    -- transformed routes still require separately reviewed authority.
    PERFORM 1 FROM public.ingress_eventroute r
    JOIN public.webhooks_endpoint e ON e.id=r.endpoint_id
    WHERE r.source_id=requested_source AND r.is_active FOR SHARE OF r,e NOWAIT;
    IF EXISTS(SELECT FROM public.ingress_eventroute r
              JOIN public.webhooks_endpoint e ON e.id=r.endpoint_id
              WHERE r.source_id=requested_source AND r.is_active
                AND e.project_id<>requested_project)
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned foreign inbound route unavailable';
    END IF;
    SELECT coalesce(array_agg(DISTINCT r.endpoint_id ORDER BY r.endpoint_id),'{}'::uuid[])
    INTO expected_destinations FROM public.ingress_eventroute r
    JOIN public.webhooks_endpoint e ON e.id=r.endpoint_id AND e.project_id=requested_project
    WHERE r.source_id=requested_source AND r.is_active AND e.is_active
      AND hookstride_data.versioned_inbound_route_matches(r,original,verified_type,
          hookstride_data.versioned_inbound_paid_route(source_scope));
    END IF;
    IF expected_destinations IS DISTINCT FROM submitted_destinations
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='source destination set differs';
    END IF;
    BEGIN
    older_waiting:=hookstride_data.event_plan_older_hold_waiting(
       source_scope.workspace_id,pin.target_id,pin.runtime_manifest_digest);
    IF older_waiting THEN RAISE EXCEPTION USING ERRCODE='HS429',MESSAGE='older held events have funding priority'; END IF;
    FOREACH destination IN ARRAY expected_destinations LOOP
        SELECT d.transport INTO queue_kind FROM hookstride_data.destinations d
        JOIN public.webhooks_endpoint e ON e.id=d.id AND e.project_id=d.project_id
        WHERE d.project_id=requested_project AND d.id=destination AND d.active AND e.is_active
          AND d.transport=e.transport AND d.transport IN('http','polling')
        FOR SHARE OF d,e NOWAIT;
        IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound transport unavailable';
        END IF;
        IF queue_kind='polling' THEN
            PERFORM hookstride_data.assert_event_plan_polling(
                requested_project,destination,pin.target_id,pin.runtime_manifest_digest,true);
            PERFORM 1 FROM hookstride_data.polling_streams
            WHERE project_id=requested_project AND destination_id=destination FOR UPDATE NOWAIT;
            IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound polling stream unavailable'; END IF;
        END IF;
        accepted_event:=gen_random_uuid();
        INSERT INTO hookstride_data.events
            (id,project_id,destination_id,event_type,payload,idempotency_key,source_id)
        VALUES (accepted_event,requested_project,destination,verified_type,original,
                'inbound:'||receipt::text,requested_source);
        IF queue_kind='polling' THEN
            IF hookstride_data.publish_polling_item(requested_project,destination,accepted_event)<=0 THEN
                RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound polling position unavailable';
            END IF;
        ELSE
            INSERT INTO hookstride_data.delivery_outbox(event_id,scope_project,scope_destination)
            VALUES(accepted_event,requested_project,destination);
        END IF;
    END LOOP;
    INSERT INTO hookstride_data.versioned_inbound_acceptance_witness
        (receipt_id,source_id,project_id,workspace_id,target_id,fingerprint,raw_payload_bytes,routed)
    VALUES(receipt,requested_source,requested_project,source_scope.workspace_id,pin.target_id,
           body_digest,octet_length(raw_json),routed);
    IF source_scope.custom_period_id IS NOT NULL THEN
        EXECUTE 'SELECT hookstride_data.custom_debit_inbound($1,$2,$3,$4)'
            USING requested_project,receipt,body_digest,octet_length(raw_json);
        DELETE FROM hookstride_data.versioned_inbound_acceptance_witness WHERE receipt_id=receipt;
    ELSE
        PERFORM hookstride_data.event_plan_debit_inbound(
            requested_project,receipt,body_digest,octet_length(raw_json));
    END IF;
    IF hookstride_data.event_plan_inbound_mode_pin(bearer_mode) IS DISTINCT FROM pin
       OR hookstride_data.event_plan_inbound_scope(
           requested_source,requested_project,pin.target_id,pin.runtime_manifest_digest
       ) IS DISTINCT FROM source_scope
    THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound authority expired';
    END IF;
    FOREACH destination IN ARRAY expected_destinations LOOP
        IF EXISTS(SELECT FROM hookstride_data.destinations d
                  WHERE d.project_id=requested_project AND d.id=destination AND d.transport='polling') THEN
            PERFORM hookstride_data.assert_event_plan_polling(
                requested_project,destination,pin.target_id,pin.runtime_manifest_digest,true);
        END IF;
    END LOOP;
    EXCEPTION WHEN SQLSTATE 'HS429' THEN
        held_result:=hookstride_data.event_plan_hold_inbound(
           requested_source,requested_project,pin.target_id,pin.runtime_manifest_digest,receipt,
           body_digest,raw_json,external_key,verified_type,expected_destinations,older_waiting);
        IF hookstride_data.event_plan_inbound_mode_pin(bearer_mode) IS DISTINCT FROM pin
           OR hookstride_data.event_plan_inbound_scope(
               requested_source,requested_project,pin.target_id,pin.runtime_manifest_digest
           ) IS DISTINCT FROM source_scope
        THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='inbound hold authority expired'; END IF;
        RETURN QUERY SELECT held_result;
        RETURN;
    END;
    RETURN QUERY SELECT jsonb_build_object(
        'id',receipt,'event_type',verified_type,'routed',routed,'duplicate',false);
EXCEPTION WHEN lock_not_available THEN
    RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound scope busy; retry';
END;
$inbound$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_accept_inbound_core(uuid,uuid,uuid,bytea,text,text,text,text[],boolean)
    FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.event_plan_accept_inbound(
    requested_source uuid, requested_project uuid, requested_activation uuid,
    encrypted_snapshot_digest bytea, raw_json text, external_key text,
    requested_type text, requested_destinations text[]
) RETURNS TABLE(result jsonb)
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $inbound$
 SELECT * FROM hookstride_data.event_plan_accept_inbound_core(
   requested_source,requested_project,requested_activation,encrypted_snapshot_digest,
   raw_json,external_key,requested_type,requested_destinations,false)
$inbound$;
REVOKE ALL ON FUNCTION hookstride_data.event_plan_accept_inbound(uuid,uuid,uuid,bytea,text,text,text,text[]) FROM PUBLIC;

-- The installer cannot grant or inherit authority accidentally. Exact
-- restricted lookup/accept EXECUTE comes only from later commissioning.
DO $authority$
DECLARE owner_id oid; object_id oid; role_row record;
BEGIN
    SELECT oid INTO owner_id FROM pg_roles WHERE rolname=current_user;
    IF current_user<>session_user
       OR (SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')<>owner_id
       OR EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
                 WHERE d.defaclrole=owner_id
                   AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
                   AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_id)
    THEN RAISE insufficient_privilege USING MESSAGE='versioned inbound ownership unavailable';
    END IF;
    FOREACH object_id IN ARRAY ARRAY[
        'hookstride_data.event_plan_inbound_runtime'::regclass::oid,
        'hookstride_data.event_plan_inbound_source_projection'::regclass::oid,
        'hookstride_data.versioned_inbound_acceptance_witness'::regclass::oid
    ] LOOP
        IF (SELECT relowner FROM pg_class WHERE oid=object_id)<>owner_id
           OR EXISTS(SELECT FROM pg_class c
                     CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
                     WHERE c.oid=object_id AND a.grantee<>owner_id)
           OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
                     WHERE c.attrelid=object_id AND a.grantee<>owner_id)
        THEN RAISE insufficient_privilege USING MESSAGE='versioned inbound ACL unavailable';
        END IF;
        FOR role_row IN SELECT oid,rolname FROM pg_roles WHERE oid<>owner_id AND NOT rolsuper
            AND rolname NOT IN('pg_read_all_data','pg_write_all_data') LOOP
            IF has_table_privilege(role_row.oid,object_id,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER,REFERENCES')
               OR has_any_column_privilege(role_row.oid,object_id,'SELECT,INSERT,UPDATE,REFERENCES')
               OR pg_has_role(role_row.oid,owner_id,'MEMBER')
               OR pg_has_role(role_row.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
               OR pg_has_role(role_row.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
            THEN RAISE insufficient_privilege USING MESSAGE='versioned inbound role access unavailable';
            END IF;
        END LOOP;
    END LOOP;
    FOREACH object_id IN ARRAY ARRAY[
        'hookstride_data.versioned_full_body_inbound_provider(text)'::regprocedure::oid,
        'hookstride_data.versioned_full_body_event_path(text)'::regprocedure::oid,
        'hookstride_data.versioned_full_body_inbound_identity(text,jsonb,bytea,text)'::regprocedure::oid,
        'hookstride_data.versioned_chargeable_inbound_provider(text)'::regprocedure::oid,
        'hookstride_data.versioned_go_json_string(text)'::regprocedure::oid,
        'hookstride_data.versioned_go_canonical_json(json,integer)'::regprocedure::oid,
        'hookstride_data.versioned_inbound_notification_identity(text,text,text)'::regprocedure::oid,
        'hookstride_data.versioned_inbound_typed_conditions(jsonb,jsonb)'::regprocedure::oid,
        'hookstride_data.versioned_inbound_route_matches(public.ingress_eventroute,jsonb,text,boolean)'::regprocedure::oid,
        'hookstride_data.versioned_inbound_paid_route(hookstride_data.event_plan_inbound_source_projection)'::regprocedure::oid,
        'hookstride_data.versioned_inbound_reference_mode(hookstride_data.event_plan_inbound_source_projection)'::regprocedure::oid,
        'hookstride_data.versioned_signed_reference(jsonb,text)'::regprocedure::oid,
        'hookstride_data.versioned_inbound_reference_destination(hookstride_data.event_plan_inbound_source_projection,jsonb)'::regprocedure::oid,
        'hookstride_data.guard_versioned_inbound_witness()'::regprocedure::oid,
        'hookstride_data.require_consumed_versioned_inbound_witness()'::regprocedure::oid,
        'hookstride_data.event_plan_debit_inbound(uuid,uuid,bytea,integer)'::regprocedure::oid,
        'hookstride_data.event_plan_inbound_pin()'::regprocedure::oid,
        'hookstride_data.event_plan_inbound_mode_pin(boolean)'::regprocedure::oid,
        'hookstride_data.event_plan_accept_inbound_core(uuid,uuid,uuid,bytea,text,text,text,text[],boolean)'::regprocedure::oid,
        'hookstride_data.event_plan_inbound_scope(uuid,uuid,uuid,text)'::regprocedure::oid,
        'hookstride_data.event_plan_inbound_identity_scope(uuid,uuid,uuid,text)'::regprocedure::oid,
        'hookstride_data.event_plan_inbound_snapshot(uuid,uuid)'::regprocedure::oid,
        'hookstride_data.event_plan_accept_inbound(uuid,uuid,uuid,bytea,text,text,text,text[])'::regprocedure::oid
    ] LOOP
        IF (SELECT proowner FROM pg_proc WHERE oid=object_id)<>owner_id
           OR (SELECT prosecdef FROM pg_proc WHERE oid=object_id) IS DISTINCT FROM
              (object_id IN(
                'hookstride_data.event_plan_inbound_snapshot(uuid,uuid)'::regprocedure::oid,
                'hookstride_data.event_plan_accept_inbound(uuid,uuid,uuid,bytea,text,text,text,text[])'::regprocedure::oid
              ))
           OR EXISTS(SELECT FROM pg_proc p
                     CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
                     WHERE p.oid=object_id AND a.grantee<>owner_id)
        THEN RAISE insufficient_privilege USING MESSAGE='versioned inbound function access unavailable';
        END IF;
    END LOOP;
END;
$authority$;

