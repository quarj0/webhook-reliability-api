-- Dormant bearer edge receipt proof. This is not an intake or billing
-- authority: it cannot create an event, receipt, hold, grant or meter debit.
-- A later reviewed restricted acceptance wrapper must run the private bind
-- in its own transaction, after actual canonical receipt creation.
CREATE TABLE hookstride_data.versioned_bearer_proof_runtime (
 singleton boolean PRIMARY KEY CHECK(singleton),
 login_oid oid NOT NULL,
 target_id uuid NOT NULL,
 runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest ~ '^[a-f0-9]{64}$'),
 external_host text NOT NULL CHECK(length(external_host) BETWEEN 1 AND 253 AND
   external_host COLLATE "C" !~ '^[0-9.]+$' AND external_host COLLATE "C" ~ '^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$'),
 edge_profile_sha256 text NOT NULL CHECK(edge_profile_sha256 ~ '^[a-f0-9]{64}$'
   AND edge_profile_sha256<>repeat('0',64)),
 authority_until timestamptz NOT NULL CHECK(isfinite(authority_until))
);

CREATE TABLE hookstride_data.versioned_bearer_receipt_origins (
 receipt_id uuid PRIMARY KEY,
 project_id uuid NOT NULL, source_id uuid NOT NULL,
 external_key text NOT NULL CHECK(octet_length(external_key) BETWEEN 1 AND 255),
 workspace_id uuid NOT NULL, target_id uuid NOT NULL, activation_id uuid NOT NULL,
 runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest ~ '^[a-f0-9]{64}$'),
 edge_profile_sha256 text NOT NULL CHECK(edge_profile_sha256 ~ '^[a-f0-9]{64}$'),
 snapshot_sha256 bytea NOT NULL CHECK(octet_length(snapshot_sha256)=32),
 provider text NOT NULL CHECK(provider IN('telegram','chargebee')),
 event_type text NOT NULL CHECK(event_type COLLATE "C" ~ '^[ -~]{1,160}$'),
 fingerprint bytea NOT NULL CHECK(octet_length(fingerprint)=32),
 raw_bytes integer NOT NULL CHECK(raw_bytes BETWEEN 1 AND 262144),
 first_nonce uuid NOT NULL UNIQUE,
 first_proof_digest bytea NOT NULL CHECK(octet_length(first_proof_digest)=32),
 acceptance_xid xid8 NOT NULL DEFAULT pg_current_xact_id(),
 observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(project_id,source_id,external_key),
 FOREIGN KEY(project_id,source_id,external_key)
   REFERENCES hookstride_data.inbound_receipts(project_id,source_id,external_id)
   ON DELETE CASCADE
);

-- Retain every used nonce independently of the receipt's retention. A
-- previously used proof cannot recreate an expired/deleted receipt.
CREATE TABLE hookstride_data.versioned_bearer_edge_nonces (
 nonce uuid PRIMARY KEY CHECK(nonce::text ~ '^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$'),
 proof_digest bytea NOT NULL UNIQUE CHECK(octet_length(proof_digest)=32),
 receipt_id uuid NOT NULL,
 workspace_id uuid NOT NULL, project_id uuid NOT NULL, source_id uuid NOT NULL,
 target_id uuid NOT NULL, activation_id uuid NOT NULL,
 runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest ~ '^[a-f0-9]{64}$'),
 snapshot_sha256 bytea NOT NULL CHECK(octet_length(snapshot_sha256)=32),
 provider text NOT NULL CHECK(provider IN('telegram','chargebee')),
 edge_profile_sha256 text NOT NULL CHECK(edge_profile_sha256 ~ '^[a-f0-9]{64}$'),
 proof_issued_at timestamptz NOT NULL CHECK(isfinite(proof_issued_at)),
 observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 duplicate boolean NOT NULL,
 proof_xid xid8 NOT NULL DEFAULT pg_current_xact_id()
);
CREATE INDEX versioned_bearer_nonce_expiry
 ON hookstride_data.versioned_bearer_edge_nonces(observed_at,nonce);
REVOKE ALL ON TABLE hookstride_data.versioned_bearer_proof_runtime,
 hookstride_data.versioned_bearer_receipt_origins,hookstride_data.versioned_bearer_edge_nonces FROM PUBLIC;

-- Source-side credential profile proof. The source owner decrypts and
-- validates the exact credential in-process; SQL records only ciphertext
-- binding and protocol profile. No credential, secret digest or provider
-- traffic is emitted. This proof alone does not admit or debit a receipt.
CREATE TABLE hookstride_data.versioned_bearer_source_profiles (
 source_id uuid PRIMARY KEY,
 project_id uuid NOT NULL,
 workspace_id uuid NOT NULL,
 target_id uuid NOT NULL,
 provider text NOT NULL,
 credential_profile text NOT NULL,
 source_revision timestamptz NOT NULL CHECK(isfinite(source_revision)),
 ciphertext_sha256 bytea NOT NULL CHECK(octet_length(ciphertext_sha256)=32),
 validated_xid xid8 NOT NULL DEFAULT pg_current_xact_id(),
 observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK((provider='telegram' AND credential_profile='telegram-secret-token-v1')
    OR (provider='chargebee' AND credential_profile='chargebee-basic-v1'))
);
REVOKE ALL ON TABLE hookstride_data.versioned_bearer_source_profiles FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_versioned_bearer_source_profile()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $profile$
BEGIN
 IF TG_OP='DELETE' THEN
   IF EXISTS(SELECT FROM public.ingress_incomingsource src WHERE src.id=OLD.source_id)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='current bearer credential profile immutable'; END IF;
   RETURN OLD;
 END IF;
 IF TG_OP='UPDATE' THEN
   IF (NEW.source_id,NEW.project_id,NEW.workspace_id,NEW.target_id)
      IS DISTINCT FROM (OLD.source_id,OLD.project_id,OLD.workspace_id,OLD.target_id)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer credential profile scope immutable'; END IF;
 END IF;
 IF current_setting('role',true) IS DISTINCT FROM 'none'
    OR session_user::regrole::oid<>(SELECT relowner FROM pg_class WHERE oid='public.ingress_incomingsource'::regclass)
    OR session_user::regrole::oid<>(SELECT relowner FROM pg_class WHERE oid='public.webhooks_project'::regclass)
    OR session_user::regrole::oid<>(SELECT relowner FROM pg_class WHERE oid='public.webhooks_account'::regclass)
    OR NOT hookstride_data.versioned_mtls_source_physical_pin_matches()
    OR NEW.validated_xid IS DISTINCT FROM pg_current_xact_id()
    OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||NEW.workspace_id::text,0))
    OR NOT EXISTS(SELECT FROM hookstride_data.versioned_billing_connection_pin pin
      WHERE singleton AND pin.target_id=NEW.target_id AND pin.commissioning_until>clock_timestamp())
    OR NOT EXISTS(SELECT FROM public.ingress_incomingsource src
      JOIN public.webhooks_project p ON p.id=src.project_id AND p.account_id=NEW.workspace_id
      JOIN public.webhooks_account a ON a.id=p.account_id
      WHERE src.id=NEW.source_id AND src.project_id=NEW.project_id
        AND src.provider=NEW.provider AND src.updated_at=NEW.source_revision
        AND sha256(convert_to(src.signing_secret,'UTF8'))=NEW.ciphertext_sha256
        AND src.go_managed AND src.routing='rules' AND src.reference_path=''
        AND p.environment='production' AND p.is_active AND a.is_active
      FOR SHARE OF src,p,a NOWAIT)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer credential profile unavailable'; END IF;
 NEW.observed_at:=clock_timestamp();
 RETURN NEW;
END;
$profile$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_bearer_source_profile() FROM PUBLIC;
CREATE TRIGGER guard_versioned_bearer_source_profile
 BEFORE INSERT OR UPDATE OR DELETE ON hookstride_data.versioned_bearer_source_profiles
 FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_versioned_bearer_source_profile();

-- Source credential profile metadata has no financial retention purpose.
-- Delete it with the actual authorized source; do not retain a ciphertext
-- digest or cross-project link after normal source/account erasure.
CREATE FUNCTION hookstride_data.erase_versioned_bearer_source_profile()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $erase$
BEGIN
 DELETE FROM hookstride_data.versioned_bearer_source_profiles
 WHERE source_id=OLD.id;
 RETURN NULL;
END;
$erase$;
REVOKE ALL ON FUNCTION hookstride_data.erase_versioned_bearer_source_profile() FROM PUBLIC;
CREATE TRIGGER erase_versioned_bearer_source_profile
 AFTER DELETE ON public.ingress_incomingsource FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.erase_versioned_bearer_source_profile();

CREATE FUNCTION hookstride_data.versioned_bearer_source_profile_current(
 requested_source uuid,requested_project uuid,requested_workspace uuid,requested_target uuid
) RETURNS boolean LANGUAGE sql SET search_path=pg_catalog AS $profile$
 SELECT EXISTS(SELECT FROM hookstride_data.versioned_bearer_source_profiles v
     JOIN public.ingress_incomingsource src ON src.id=v.source_id AND src.project_id=v.project_id
     JOIN public.webhooks_project p ON p.id=src.project_id AND p.account_id=v.workspace_id
     JOIN public.webhooks_account a ON a.id=p.account_id
     WHERE v.source_id=requested_source AND v.project_id=requested_project
       AND v.workspace_id=requested_workspace AND v.target_id=requested_target
       AND v.provider=src.provider AND v.source_revision=src.updated_at
       AND v.ciphertext_sha256=sha256(convert_to(src.signing_secret,'UTF8'))
       AND src.go_managed AND src.routing='rules' AND src.reference_path=''
       AND p.environment='production' AND p.is_active AND a.is_active);
$profile$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_bearer_source_profile_current(uuid,uuid,uuid,uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.attest_versioned_bearer_source_profile(
 requested_source uuid,requested_project uuid,requested_workspace uuid,
 requested_provider text,requested_profile text,expected_revision timestamptz,
 expected_ciphertext_sha256 bytea
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $profile$
DECLARE target uuid; src record; proof hookstride_data.versioned_bearer_source_profiles%ROWTYPE;
BEGIN
 -- A current source-table owner is the trusted decryption boundary. A
 -- restricted API, ordinary Go writer, or provider can never attest syntax.
 IF current_setting('role',true) IS DISTINCT FROM 'none'
    OR session_user::regrole::oid<>(SELECT relowner FROM pg_class WHERE oid='public.ingress_incomingsource'::regclass)
    OR session_user::regrole::oid<>(SELECT relowner FROM pg_class WHERE oid='public.webhooks_project'::regclass)
    OR session_user::regrole::oid<>(SELECT relowner FROM pg_class WHERE oid='public.webhooks_account'::regclass)
    OR NOT hookstride_data.versioned_mtls_source_physical_pin_matches()
    OR NOT hookstride_data.versioned_bearer_proof_tables_private()
    OR requested_source IS NULL OR requested_project IS NULL OR requested_workspace IS NULL
    OR expected_revision IS NULL OR octet_length(expected_ciphertext_sha256) IS DISTINCT FROM 32
    OR NOT coalesce((requested_provider='telegram' AND requested_profile='telegram-secret-token-v1')
       OR (requested_provider='chargebee' AND requested_profile='chargebee-basic-v1'),false)
 THEN RETURN false; END IF;
 IF NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||requested_workspace::text,0))
 THEN RETURN false; END IF;
 SELECT pin.target_id INTO target FROM hookstride_data.versioned_billing_connection_pin pin
 WHERE singleton AND pin.commissioning_until>clock_timestamp() FOR SHARE NOWAIT;
 IF NOT FOUND THEN RETURN false; END IF;
 SELECT r.provider,r.updated_at,sha256(convert_to(r.signing_secret,'UTF8')) ciphertext
 INTO src FROM public.ingress_incomingsource r
 JOIN public.webhooks_project p ON p.id=r.project_id AND p.account_id=requested_workspace
 JOIN public.webhooks_account a ON a.id=p.account_id
 WHERE r.id=requested_source AND r.project_id=requested_project
   AND r.go_managed AND r.routing='rules' AND r.reference_path=''
   AND p.environment='production' AND p.is_active AND a.is_active
 FOR SHARE OF r,p,a NOWAIT;
 IF NOT FOUND OR src.provider IS DISTINCT FROM requested_provider
    OR src.updated_at IS DISTINCT FROM expected_revision
    OR src.ciphertext IS DISTINCT FROM expected_ciphertext_sha256
 THEN RETURN false; END IF;
 INSERT INTO hookstride_data.versioned_bearer_source_profiles(
  source_id,project_id,workspace_id,target_id,provider,credential_profile,source_revision,
  ciphertext_sha256,validated_xid,observed_at)
 VALUES(requested_source,requested_project,requested_workspace,target,requested_provider,requested_profile,
   expected_revision,expected_ciphertext_sha256,pg_current_xact_id(),clock_timestamp())
 ON CONFLICT(source_id) DO UPDATE SET
    provider=EXCLUDED.provider,credential_profile=EXCLUDED.credential_profile,
    source_revision=EXCLUDED.source_revision,ciphertext_sha256=EXCLUDED.ciphertext_sha256,
    validated_xid=EXCLUDED.validated_xid,observed_at=EXCLUDED.observed_at
 WHERE versioned_bearer_source_profiles.project_id=EXCLUDED.project_id
   AND versioned_bearer_source_profiles.workspace_id=EXCLUDED.workspace_id
   AND versioned_bearer_source_profiles.target_id=EXCLUDED.target_id
 RETURNING * INTO proof;
 IF NOT FOUND OR NOT hookstride_data.versioned_bearer_source_profile_current(
     requested_source,requested_project,requested_workspace,target)
    OR NOT hookstride_data.versioned_mtls_source_physical_pin_matches()
    OR NOT hookstride_data.versioned_bearer_proof_tables_private()
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer credential profile changed'; END IF;
 RETURN true;
EXCEPTION WHEN lock_not_available THEN RETURN false;
END;
$profile$;
REVOKE ALL ON FUNCTION hookstride_data.attest_versioned_bearer_source_profile(uuid,uuid,uuid,text,text,timestamptz,bytea) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_bearer_json_unambiguous(value json,depth integer)
RETURNS boolean LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog AS $json$
DECLARE child json;
BEGIN
 IF value IS NULL OR depth NOT BETWEEN 0 AND 128 THEN RETURN false; END IF;
 IF json_typeof(value)='object' THEN
   IF EXISTS(SELECT j.key COLLATE "C" FROM json_each(value) j
             GROUP BY j.key COLLATE "C" HAVING count(*)>1) THEN RETURN false; END IF;
   FOR child IN SELECT j.value FROM json_each(value) j LOOP
     IF NOT hookstride_data.versioned_bearer_json_unambiguous(child,depth+1)
     THEN RETURN false; END IF;
   END LOOP;
 ELSIF json_typeof(value)='array' THEN
   FOR child IN SELECT j.value FROM json_array_elements(value) j LOOP
     IF NOT hookstride_data.versioned_bearer_json_unambiguous(child,depth+1)
     THEN RETURN false; END IF;
   END LOOP;
 END IF;
 RETURN true;
END;
$json$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_bearer_json_unambiguous(json,integer) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_bearer_notification_identity(p_provider text,p_raw text)
RETURNS TABLE(event_key text,event_type text,fingerprint bytea,raw_bytes integer)
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog AS $identity$
DECLARE original json; numeric_id text;
BEGIN
 IF p_provider NOT IN('telegram','chargebee') OR p_provider IS NULL
    OR p_raw IS NULL OR octet_length(p_raw) NOT BETWEEN 1 AND 262144
 THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid bearer notification'; END IF;
 original:=p_raw::json;
 IF json_typeof(original) IS DISTINCT FROM 'object'
    OR NOT hookstride_data.versioned_bearer_json_unambiguous(original,0)
 THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='ambiguous bearer notification'; END IF;
 IF p_provider='telegram' THEN
   numeric_id:=(original->'update_id')::text;
   IF json_typeof(original->'update_id') IS DISTINCT FROM 'number'
      OR numeric_id COLLATE "C" !~ '^[1-9][0-9]{0,18}$'
      OR numeric_id::numeric>9223372036854775807
   THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid Telegram identity'; END IF;
   event_key:=numeric_id; event_type:='telegram.update';
 ELSE
   IF json_typeof(original->'id') IS DISTINCT FROM 'string'
      OR json_typeof(original->'event_type') IS DISTINCT FROM 'string'
   THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid Chargebee identity'; END IF;
   event_key:=original->>'id'; event_type:=original->>'event_type';
   IF event_key COLLATE "C" !~ '^[A-Za-z0-9_-]{1,255}$'
      OR event_type COLLATE "C" !~ '^[ -~]{1,160}$'
   THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid Chargebee identity'; END IF;
 END IF;
 fingerprint:=sha256(convert_to(p_raw,'UTF8')); raw_bytes:=octet_length(p_raw);
 RETURN NEXT;
END;
$identity$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_bearer_notification_identity(text,text) FROM PUBLIC;

-- Exact source/configuration identity only, even for a historical duplicate.
-- It deliberately does not imply an available financial lot or new intake.
CREATE FUNCTION hookstride_data.versioned_bearer_source_scope(
 p_source uuid,p_project uuid,p_activation uuid,p_snapshot bytea,p_target uuid,p_provider text
) RETURNS uuid LANGUAGE plpgsql SET search_path=pg_catalog AS $scope$
DECLARE workspace uuid; current_workspace uuid;
BEGIN
 IF p_provider NOT IN('telegram','chargebee') OR p_provider IS NULL
    OR p_source IS NULL OR p_project IS NULL OR p_activation IS NULL
    OR octet_length(p_snapshot) IS DISTINCT FROM 32
    OR p_target IS NULL OR p_target IS DISTINCT FROM
      (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer source scope unavailable'; END IF;
 SELECT s.account_id INTO workspace FROM public.webhooks_project s
 JOIN public.ingress_incomingsource src ON src.project_id=s.id
 WHERE s.id=p_project AND src.id=p_source;
 IF workspace IS NULL THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer source scope unavailable'; END IF;
 IF NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||workspace::text,0))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer source scope busy'; END IF;
 SELECT s.account_id INTO current_workspace
 FROM public.ingress_incomingsource src
 JOIN public.webhooks_project s ON s.id=src.project_id AND s.account_id=workspace
 JOIN public.webhooks_account a ON a.id=s.account_id
 JOIN hookstride_data.projects p ON p.id=s.id
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=workspace
 JOIN hookstride_data.managed_inbound_authority own ON own.project_id=p.id
 JOIN hookstride_data.inbound_source_configs c ON c.id=src.id AND c.project_id=p.id
 WHERE src.id=p_source AND s.id=p_project AND src.provider=p_provider
   AND src.go_managed AND src.is_active AND src.routing='rules' AND src.reference_path=''
   AND s.is_active AND a.is_active AND p.active AND s.django_admission_epoch IS NOT NULL
   AND s.environment='production' AND p.environment='production'
   AND own.activation_id=p_activation AND own.prepared_allocation_id IS NULL
   AND sha256(c.config)=p_snapshot AND c.control_revision=src.updated_at
   AND NOT c.trusted_reference_mode
   AND p.config_expires_at>clock_timestamp() AND own.expires_at>clock_timestamp()
   AND c.expires_at>clock_timestamp()
 FOR SHARE OF src,s,a,p,b,own,c NOWAIT;
 IF current_workspace IS DISTINCT FROM workspace
    OR NOT hookstride_data.versioned_bearer_source_profile_current(p_source,p_project,workspace,p_target)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer source scope unavailable'; END IF;
 RETURN workspace;
END;
$scope$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_bearer_source_scope(uuid,uuid,uuid,bytea,uuid,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_bearer_proof_fresh(stamp timestamptz)
RETURNS boolean LANGUAGE sql VOLATILE SET search_path=pg_catalog AS $fresh$
 SELECT coalesce(isfinite(stamp) AND stamp=date_trunc('second',stamp)
    AND stamp>=clock_timestamp()-interval '30 seconds'
    AND stamp<=clock_timestamp()+interval '5 seconds',false)
$fresh$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_bearer_proof_fresh(timestamptz) FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_versioned_bearer_origin()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
DECLARE current_workspace uuid;
BEGIN
 IF TG_OP='DELETE' THEN
   IF EXISTS(SELECT FROM hookstride_data.inbound_receipts r
       WHERE r.project_id=OLD.project_id AND r.source_id=OLD.source_id
         AND r.external_id=OLD.external_key)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer origin immutable'; END IF;
   RETURN OLD;
 END IF;
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer origin immutable'; END IF;
 current_workspace:=hookstride_data.versioned_bearer_source_scope(
    NEW.source_id,NEW.project_id,NEW.activation_id,NEW.snapshot_sha256,NEW.target_id,NEW.provider);
 IF NEW.workspace_id IS DISTINCT FROM current_workspace
    OR NEW.acceptance_xid IS DISTINCT FROM pg_current_xact_id()
    OR NOT EXISTS(SELECT FROM hookstride_data.versioned_bearer_proof_runtime p
         WHERE singleton AND p.target_id=NEW.target_id
           AND p.runtime_manifest_digest=NEW.runtime_manifest_digest
           AND p.edge_profile_sha256=NEW.edge_profile_sha256
           AND p.authority_until>clock_timestamp())
    OR NOT EXISTS(SELECT FROM hookstride_data.inbound_receipts r
      WHERE r.project_id=NEW.project_id AND r.source_id=NEW.source_id
        AND r.external_id=NEW.external_key AND r.id=NEW.receipt_id
        AND r.fingerprint=NEW.fingerprint AND r.versioned_acceptance_xid=NEW.acceptance_xid)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='fresh bearer receipt unavailable'; END IF;
 NEW.observed_at:=clock_timestamp();
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_bearer_origin() FROM PUBLIC;
CREATE TRIGGER guard_versioned_bearer_origin BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.versioned_bearer_receipt_origins FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_versioned_bearer_origin();

CREATE FUNCTION hookstride_data.guard_versioned_bearer_nonce()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
DECLARE origin hookstride_data.versioned_bearer_receipt_origins%ROWTYPE;
BEGIN
 IF TG_OP='DELETE' THEN
   IF OLD.observed_at>=clock_timestamp()-interval '24 hours'
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='recent bearer nonce immutable'; END IF;
   RETURN OLD;
 END IF;
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer nonce immutable'; END IF;
 IF NEW.workspace_id IS NULL OR NOT pg_try_advisory_xact_lock(
      hashtextextended('hookstride-go-escrow:'||NEW.workspace_id::text,0))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer source scope busy'; END IF;
 SELECT * INTO origin FROM hookstride_data.versioned_bearer_receipt_origins
 WHERE receipt_id=NEW.receipt_id FOR SHARE NOWAIT;
 IF NOT FOUND OR NEW.proof_xid IS DISTINCT FROM pg_current_xact_id()
    OR NOT hookstride_data.versioned_bearer_proof_fresh(NEW.proof_issued_at)
    OR (NEW.workspace_id,NEW.project_id,NEW.source_id,NEW.target_id,NEW.provider)
       IS DISTINCT FROM (origin.workspace_id,origin.project_id,origin.source_id,origin.target_id,origin.provider)
    OR (NOT NEW.duplicate AND (origin.acceptance_xid<>NEW.proof_xid
         OR origin.first_nonce<>NEW.nonce OR origin.first_proof_digest<>NEW.proof_digest
         OR origin.activation_id<>NEW.activation_id OR origin.snapshot_sha256<>NEW.snapshot_sha256
         OR origin.runtime_manifest_digest<>NEW.runtime_manifest_digest
         OR origin.edge_profile_sha256<>NEW.edge_profile_sha256))
    OR (NEW.duplicate AND (origin.acceptance_xid=NEW.proof_xid OR origin.first_nonce=NEW.nonce))
    OR NOT EXISTS(SELECT FROM hookstride_data.inbound_receipts r
         WHERE r.project_id=origin.project_id AND r.source_id=origin.source_id
           AND r.external_id=origin.external_key AND r.id=origin.receipt_id
           AND r.fingerprint=origin.fingerprint AND r.versioned_acceptance_xid=origin.acceptance_xid)
    OR NOT EXISTS(SELECT FROM hookstride_data.versioned_bearer_proof_runtime p
         WHERE singleton AND p.target_id=NEW.target_id
           AND p.runtime_manifest_digest=NEW.runtime_manifest_digest
           AND p.edge_profile_sha256=NEW.edge_profile_sha256
           AND p.authority_until>clock_timestamp())
    OR hookstride_data.versioned_bearer_source_scope(
         NEW.source_id,NEW.project_id,NEW.activation_id,NEW.snapshot_sha256,NEW.target_id,NEW.provider
       ) IS DISTINCT FROM NEW.workspace_id
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer nonce receipt unavailable'; END IF;
 NEW.observed_at:=clock_timestamp();
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_bearer_nonce() FROM PUBLIC;
CREATE TRIGGER guard_versioned_bearer_nonce BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.versioned_bearer_edge_nonces FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_versioned_bearer_nonce();

-- First receipt origin and first nonce must commit together. A direct owner
-- origin stamp without its matching current-xid nonce is never durable.
CREATE FUNCTION hookstride_data.require_versioned_bearer_origin_nonce()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
BEGIN
 IF NOT EXISTS(SELECT FROM hookstride_data.versioned_bearer_edge_nonces n
    WHERE n.nonce=NEW.first_nonce AND n.proof_digest=NEW.first_proof_digest
      AND n.receipt_id=NEW.receipt_id AND n.proof_xid=NEW.acceptance_xid
      AND n.runtime_manifest_digest=NEW.runtime_manifest_digest
      AND n.edge_profile_sha256=NEW.edge_profile_sha256 AND NOT n.duplicate)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer origin lacks nonce witness'; END IF;
 RETURN NULL;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.require_versioned_bearer_origin_nonce() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER require_versioned_bearer_origin_nonce
 AFTER INSERT ON hookstride_data.versioned_bearer_receipt_origins
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION hookstride_data.require_versioned_bearer_origin_nonce();

-- Reciprocal receipt witness: once a project has versioned lineage, every
-- bearer-provider receipt must commit an exact fresh origin and nonce in
-- the same transaction as its independent funding/hold witness. Capture
-- provider identity at INSERT (not a mutable deferred source lookup).
ALTER TABLE hookstride_data.inbound_receipts
 ADD COLUMN versioned_bearer_provider text
 CHECK(versioned_bearer_provider IN('telegram','chargebee'));

CREATE FUNCTION hookstride_data.stamp_versioned_bearer_receipt_provider()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $guard$
DECLARE project_target uuid; current_target uuid; source_provider text; workspace uuid;
BEGIN
 IF TG_OP='UPDATE' THEN
   IF NEW.versioned_bearer_provider IS DISTINCT FROM OLD.versioned_bearer_provider
      OR (OLD.versioned_bearer_provider IS NOT NULL AND
        (NEW.id,NEW.project_id,NEW.source_id,NEW.external_id,NEW.fingerprint,
         NEW.routed,NEW.accepted_at,NEW.versioned_acceptance_xid)
        IS DISTINCT FROM (OLD.id,OLD.project_id,OLD.source_id,OLD.external_id,OLD.fingerprint,
         OLD.routed,OLD.accepted_at,OLD.versioned_acceptance_xid))
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer receipt provider immutable'; END IF;
   RETURN NEW;
 END IF;
 NEW.versioned_bearer_provider:=NULL;
 SELECT p.versioned_billing_target_id,s.account_id INTO project_target,workspace
 FROM hookstride_data.projects p LEFT JOIN public.webhooks_project s ON s.id=p.id
 WHERE p.id=NEW.project_id;
 IF project_target IS NULL THEN RETURN NEW; END IF;
 IF workspace IS NULL OR NOT pg_try_advisory_xact_lock(
      hashtextextended('hookstride-go-escrow:'||workspace::text,0))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer source scope busy'; END IF;
 SELECT p.versioned_billing_target_id INTO current_target
 FROM hookstride_data.projects p JOIN public.webhooks_project s ON s.id=p.id
 WHERE p.id=NEW.project_id AND s.account_id=workspace FOR SHARE OF p,s NOWAIT;
 IF current_target IS DISTINCT FROM project_target
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer source scope differs'; END IF;
 SELECT src.provider INTO source_provider
 FROM public.ingress_incomingsource src
 WHERE src.id=NEW.source_id AND src.project_id=NEW.project_id FOR SHARE NOWAIT;
 IF source_provider IN('telegram','chargebee')
 THEN NEW.versioned_bearer_provider:=source_provider; END IF;
 RETURN NEW;
EXCEPTION WHEN lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer source scope busy';
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.stamp_versioned_bearer_receipt_provider() FROM PUBLIC;
CREATE TRIGGER stamp_versioned_bearer_receipt_provider
 BEFORE INSERT OR UPDATE ON hookstride_data.inbound_receipts
 FOR EACH ROW EXECUTE FUNCTION hookstride_data.stamp_versioned_bearer_receipt_provider();

CREATE FUNCTION hookstride_data.require_versioned_bearer_receipt_origin()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $guard$
DECLARE project_target uuid; workspace uuid; current_provider text;
BEGIN
 SELECT p.versioned_billing_target_id,s.account_id,src.provider INTO project_target,workspace,current_provider
 FROM hookstride_data.projects p JOIN public.webhooks_project s ON s.id=p.id
 LEFT JOIN public.ingress_incomingsource src ON src.project_id=s.id AND src.id=NEW.source_id
 WHERE p.id=NEW.project_id;
 IF NEW.versioned_bearer_provider IS NULL THEN
   -- A source inserted or reclassified afterwards cannot create an
   -- unstamped bearer receipt in the same transaction either.
   IF project_target IS NOT NULL AND current_provider IN('telegram','chargebee')
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned bearer receipt lacks provider stamp'; END IF;
   RETURN NULL;
 END IF;
 IF project_target IS NULL OR workspace IS NULL
    OR NEW.versioned_acceptance_xid IS DISTINCT FROM pg_current_xact_id()
    OR NOT EXISTS(SELECT FROM hookstride_data.versioned_bearer_receipt_origins o
       JOIN hookstride_data.versioned_bearer_edge_nonces n ON n.nonce=o.first_nonce
       WHERE o.receipt_id=NEW.id AND o.project_id=NEW.project_id AND o.source_id=NEW.source_id
         AND o.external_key=NEW.external_id AND o.fingerprint=NEW.fingerprint
         AND o.workspace_id=workspace AND o.target_id=project_target AND o.provider=NEW.versioned_bearer_provider
         AND o.acceptance_xid=NEW.versioned_acceptance_xid
         AND n.receipt_id=o.receipt_id AND n.proof_digest=o.first_proof_digest
         AND n.proof_xid=o.acceptance_xid AND NOT n.duplicate
         AND n.runtime_manifest_digest=o.runtime_manifest_digest
         AND n.edge_profile_sha256=o.edge_profile_sha256)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned bearer receipt lacks current proof'; END IF;
 RETURN NULL;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.require_versioned_bearer_receipt_origin() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER require_versioned_bearer_receipt_origin
 AFTER INSERT ON hookstride_data.inbound_receipts
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.require_versioned_bearer_receipt_origin();

CREATE FUNCTION hookstride_data.versioned_bearer_proof_tables_private()
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $acl$
DECLARE owner_oid oid; relation oid; fn oid; caller oid; wrapper oid; source_owner oid; attest oid;
BEGIN
 SELECT nspowner INTO owner_oid FROM pg_namespace WHERE nspname='hookstride_data';
 IF owner_oid IS NULL OR NOT hookstride_data.versioned_billing_connection_pins_private()
    OR EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
       WHERE d.defaclrole=owner_oid AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
         AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_oid)
 THEN RETURN false; END IF;
 FOREACH relation IN ARRAY ARRAY[
   'hookstride_data.versioned_bearer_proof_runtime'::regclass::oid,
   'hookstride_data.versioned_bearer_receipt_origins'::regclass::oid,
   'hookstride_data.versioned_bearer_edge_nonces'::regclass::oid,
   'hookstride_data.versioned_bearer_source_profiles'::regclass::oid
 ] LOOP
   IF NOT EXISTS(SELECT FROM pg_class c WHERE c.oid=relation AND c.relowner=owner_oid AND c.relkind='r')
      OR EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL
         aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
         WHERE c.oid=relation AND a.grantee<>owner_oid)
      OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
         WHERE c.attrelid=relation AND a.grantee<>owner_oid)
      OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
         AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data') AND (
           pg_has_role(r.oid,owner_oid,'MEMBER')
           OR pg_has_role(r.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
           OR pg_has_role(r.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
           OR has_table_privilege(r.oid,relation,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
           OR has_any_column_privilege(r.oid,relation,'SELECT,INSERT,UPDATE,REFERENCES')))
   THEN RETURN false; END IF;
 END LOOP;
 SELECT login_oid INTO caller FROM hookstride_data.versioned_bearer_proof_runtime WHERE singleton;
 wrapper:=to_regprocedure('hookstride_data.versioned_bearer_bind_receipt(uuid,uuid,uuid,bytea,text,text,text,text,uuid,boolean,uuid,bytea,timestamptz,text,text)')::oid;
 SELECT relowner INTO source_owner FROM pg_class WHERE oid='public.ingress_incomingsource'::regclass;
 attest:=to_regprocedure('hookstride_data.attest_versioned_bearer_source_profile(uuid,uuid,uuid,text,text,timestamptz,bytea)')::oid;
 IF wrapper IS NULL OR attest IS NULL OR source_owner IS NULL THEN RETURN false; END IF;
 FOREACH fn IN ARRAY ARRAY[
   'hookstride_data.guard_versioned_bearer_source_profile()'::regprocedure::oid,
   'hookstride_data.erase_versioned_bearer_source_profile()'::regprocedure::oid,
   'hookstride_data.versioned_bearer_source_profile_current(uuid,uuid,uuid,uuid)'::regprocedure::oid,
   attest,
   'hookstride_data.versioned_bearer_json_unambiguous(json,integer)'::regprocedure::oid,
   'hookstride_data.versioned_bearer_notification_identity(text,text)'::regprocedure::oid,
   'hookstride_data.versioned_bearer_source_scope(uuid,uuid,uuid,bytea,uuid,text)'::regprocedure::oid,
   'hookstride_data.versioned_bearer_proof_fresh(timestamptz)'::regprocedure::oid,
   'hookstride_data.guard_versioned_bearer_origin()'::regprocedure::oid,
   'hookstride_data.guard_versioned_bearer_nonce()'::regprocedure::oid,
   'hookstride_data.require_versioned_bearer_origin_nonce()'::regprocedure::oid,
   'hookstride_data.require_versioned_bearer_receipt_origin()'::regprocedure::oid,
   'hookstride_data.stamp_versioned_bearer_receipt_provider()'::regprocedure::oid,
   'hookstride_data.versioned_bearer_proof_tables_private()'::regprocedure::oid,
   'hookstride_data.bind_versioned_bearer_receipt(uuid,uuid,uuid,bytea,text,text,text,text,uuid,boolean,uuid,bytea,timestamptz,text,text)'::regprocedure::oid,
   'hookstride_data.versioned_bearer_proof_role()'::regprocedure::oid,
   'hookstride_data.prune_versioned_bearer_nonces(integer)'::regprocedure::oid,
   wrapper
 ] LOOP
   IF NOT EXISTS(SELECT FROM pg_proc p WHERE p.oid=fn AND p.proowner=owner_oid)
      OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL
          aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
          WHERE p.oid=fn AND a.grantee<>owner_oid
            AND (a.is_grantable OR NOT ((fn=wrapper AND a.grantee IS NOT DISTINCT FROM caller)
              OR (fn=attest AND a.grantee=source_owner))))
      OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
        AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
        AND (has_function_privilege(r.oid,fn,'EXECUTE WITH GRANT OPTION')
          OR (has_function_privilege(r.oid,fn,'EXECUTE')
              AND NOT ((fn=wrapper AND r.oid IS NOT DISTINCT FROM caller) OR (fn=attest AND r.oid=source_owner)))))
   THEN RETURN false; END IF;
 END LOOP;
 RETURN true;
END;
$acl$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_bearer_proof_tables_private() FROM PUBLIC;

-- Owner-only binding primitive; does not produce, fund or dispatch a receipt.
-- A trusted Go caller has already checked the HMAC on the edge proof and
-- exact provider secret. SQL independently reconciles original bytes,
-- canonical identity and present source/target scope.
CREATE FUNCTION hookstride_data.bind_versioned_bearer_receipt(
 p_source uuid,p_project uuid,p_activation uuid,p_snapshot bytea,p_provider text,
 p_raw text,p_key text,p_type text,p_receipt uuid,p_duplicate boolean,
 p_nonce uuid,p_proof bytea,p_issued timestamptz,p_host text,p_profile text
) RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $bind$
DECLARE pin hookstride_data.versioned_bearer_proof_runtime%ROWTYPE;
 origin hookstride_data.versioned_bearer_receipt_origins%ROWTYPE;
 canonical record; receipt hookstride_data.inbound_receipts%ROWTYPE; workspace uuid;
BEGIN
 IF current_setting('lock_timeout')='0'
    OR current_setting('lock_timeout')::interval>interval '2 seconds'
 THEN PERFORM set_config('lock_timeout','2s',true); END IF;
 SELECT * INTO pin FROM hookstride_data.versioned_bearer_proof_runtime WHERE singleton FOR SHARE NOWAIT;
 IF NOT FOUND OR pin.authority_until<=clock_timestamp()
    OR pin.authority_until>clock_timestamp()+interval '120 seconds'
    OR pin.external_host IS DISTINCT FROM p_host OR pin.edge_profile_sha256 IS DISTINCT FROM p_profile
    OR NOT hookstride_data.versioned_bearer_proof_fresh(p_issued)
    OR p_nonce IS NULL OR p_receipt IS NULL OR p_receipt='00000000-0000-0000-0000-000000000000'
    OR p_duplicate IS NULL
    OR octet_length(p_proof) IS DISTINCT FROM 32 OR p_proof=decode(repeat('00',32),'hex')
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer proof unavailable'; END IF;
 SELECT * INTO canonical FROM hookstride_data.versioned_bearer_notification_identity(p_provider,p_raw);
 IF canonical.event_key IS DISTINCT FROM p_key OR canonical.event_type IS DISTINCT FROM p_type
 THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='bearer identity differs'; END IF;
 workspace:=hookstride_data.versioned_bearer_source_scope(
     p_source,p_project,p_activation,p_snapshot,pin.target_id,p_provider);
 SELECT * INTO receipt FROM hookstride_data.inbound_receipts r
 WHERE r.project_id=p_project AND r.source_id=p_source AND r.external_id=p_key
   AND r.id=p_receipt AND r.fingerprint=canonical.fingerprint
   AND r.versioned_acceptance_xid IS NOT NULL FOR SHARE NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer receipt unavailable'; END IF;
 IF p_duplicate THEN
   SELECT * INTO origin FROM hookstride_data.versioned_bearer_receipt_origins r
   WHERE r.receipt_id=p_receipt AND r.project_id=p_project AND r.source_id=p_source
     AND r.external_key=p_key AND r.workspace_id=workspace AND r.target_id=pin.target_id
     AND r.provider=p_provider AND r.event_type=p_type AND r.fingerprint=canonical.fingerprint
     AND r.raw_bytes=canonical.raw_bytes AND r.acceptance_xid=receipt.versioned_acceptance_xid
     AND r.acceptance_xid<>pg_current_xact_id()
   FOR SHARE NOWAIT;
   IF NOT FOUND THEN
     RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer historical origin unavailable'; END IF;
 ELSE
   IF receipt.versioned_acceptance_xid IS DISTINCT FROM pg_current_xact_id()
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='fresh bearer receipt unavailable'; END IF;
   INSERT INTO hookstride_data.versioned_bearer_receipt_origins(
     receipt_id,project_id,source_id,external_key,workspace_id,target_id,activation_id,
     runtime_manifest_digest,edge_profile_sha256,snapshot_sha256,
     provider,event_type,fingerprint,raw_bytes,first_nonce,first_proof_digest)
   VALUES(p_receipt,p_project,p_source,p_key,workspace,pin.target_id,p_activation,
          pin.runtime_manifest_digest,pin.edge_profile_sha256,p_snapshot,
          p_provider,p_type,canonical.fingerprint,canonical.raw_bytes,p_nonce,p_proof);
 END IF;
 INSERT INTO hookstride_data.versioned_bearer_edge_nonces(
   nonce,proof_digest,receipt_id,workspace_id,project_id,source_id,target_id,activation_id,
   runtime_manifest_digest,snapshot_sha256,provider,edge_profile_sha256,proof_issued_at,duplicate)
 VALUES(p_nonce,p_proof,p_receipt,workspace,p_project,p_source,pin.target_id,p_activation,
        pin.runtime_manifest_digest,p_snapshot,p_provider,p_profile,p_issued,p_duplicate);
 IF NOT hookstride_data.versioned_bearer_proof_fresh(p_issued)
    OR hookstride_data.versioned_bearer_source_scope(
       p_source,p_project,p_activation,p_snapshot,pin.target_id,p_provider) IS DISTINCT FROM workspace
    OR pin.authority_until<=clock_timestamp()
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer proof expired'; END IF;
 RETURN true;
EXCEPTION WHEN unique_violation THEN
 RAISE EXCEPTION USING ERRCODE='HS409',MESSAGE='bearer proof already used';
WHEN lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer proof busy; retry';
END;
$bind$;
REVOKE ALL ON FUNCTION hookstride_data.bind_versioned_bearer_receipt(
 uuid,uuid,uuid,bytea,text,text,text,text,uuid,boolean,uuid,bytea,timestamptz,text,text) FROM PUBLIC;

-- Independent restricted proof login: same actual pinned TLS database, no
-- table, sequence, delegation or other executable authority. This entrypoint
-- cannot create a fresh receipt by itself. The existing general inbound
-- writer does not gain this authority or a new provider shape.
CREATE FUNCTION hookstride_data.versioned_bearer_proof_role()
RETURNS hookstride_data.versioned_bearer_proof_runtime
LANGUAGE plpgsql SET search_path=pg_catalog AS $role$
DECLARE role_pin hookstride_data.versioned_bearer_proof_runtime%ROWTYPE;
 physical hookstride_data.versioned_billing_connection_pin%ROWTYPE;
 caller oid:=session_user::regrole::oid; actual_system text; actual_oid oid;
BEGIN
 SELECT * INTO role_pin FROM hookstride_data.versioned_bearer_proof_runtime WHERE singleton FOR SHARE NOWAIT;
 SELECT * INTO physical FROM hookstride_data.versioned_billing_connection_pin WHERE singleton FOR SHARE NOWAIT;
 IF role_pin.login_oid IS DISTINCT FROM caller OR physical.singleton IS DISTINCT FROM true
    OR current_setting('role',true) IS DISTINCT FROM 'none'
    OR role_pin.authority_until<=clock_timestamp()
    OR role_pin.authority_until>clock_timestamp()+interval '120 seconds'
    OR physical.commissioning_until<=clock_timestamp()
    OR (role_pin.target_id,role_pin.runtime_manifest_digest)
       IS DISTINCT FROM (physical.target_id,physical.runtime_manifest_digest)
    OR role_pin.target_id IS DISTINCT FROM
       (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
    OR NOT hookstride_data.versioned_bearer_proof_tables_private()
    OR NOT hookstride_data.versioned_billing_exact_role(caller,ARRAY[
       'hookstride_data.versioned_bearer_bind_receipt(uuid,uuid,uuid,bytea,text,text,text,text,uuid,boolean,uuid,bytea,timestamptz,text,text)'::regprocedure::oid])
    OR pg_is_in_recovery()
    OR NOT EXISTS(SELECT FROM pg_stat_ssl WHERE pid=pg_backend_pid() AND ssl)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer proof role unavailable'; END IF;
 SELECT d.oid INTO actual_oid FROM pg_database d WHERE d.datname=current_database();
 SELECT encode(sha256(convert_to(c.system_identifier::text,'UTF8')),'hex')
 INTO actual_system FROM pg_control_system() c;
 IF actual_oid IS DISTINCT FROM physical.database_oid
    OR actual_system IS DISTINCT FROM physical.system_identifier_sha256
    OR inet_server_addr() IS DISTINCT FROM physical.server_address
    OR inet_server_port() IS DISTINCT FROM physical.server_port
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer physical authority differs'; END IF;
 RETURN role_pin;
END;
$role$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_bearer_proof_role() FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_bearer_bind_receipt(
 p_source uuid,p_project uuid,p_activation uuid,p_snapshot bytea,p_provider text,
 p_raw text,p_key text,p_type text,p_receipt uuid,p_duplicate boolean,
 p_nonce uuid,p_proof bytea,p_issued timestamptz,p_host text,p_profile text
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $bind$
DECLARE role_pin hookstride_data.versioned_bearer_proof_runtime%ROWTYPE;
BEGIN
 role_pin:=hookstride_data.versioned_bearer_proof_role();
 IF NOT hookstride_data.bind_versioned_bearer_receipt(
    p_source,p_project,p_activation,p_snapshot,p_provider,p_raw,p_key,p_type,p_receipt,p_duplicate,
    p_nonce,p_proof,p_issued,p_host,p_profile)
    OR hookstride_data.versioned_bearer_proof_role() IS DISTINCT FROM role_pin
    OR NOT hookstride_data.versioned_bearer_proof_fresh(p_issued)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='bearer proof unavailable'; END IF;
 RETURN true;
END;
$bind$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_bearer_bind_receipt(
 uuid,uuid,uuid,bytea,text,text,text,text,uuid,boolean,uuid,bytea,timestamptz,text,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.prune_versioned_bearer_nonces(batch_size integer)
RETURNS integer LANGUAGE plpgsql SET search_path=pg_catalog AS $prune$
DECLARE changed integer;
BEGIN
 IF batch_size IS NULL OR batch_size NOT BETWEEN 1 AND 1000
 THEN RAISE EXCEPTION USING ERRCODE='22023',MESSAGE='invalid bearer nonce batch'; END IF;
 DELETE FROM hookstride_data.versioned_bearer_edge_nonces n USING (
   SELECT nonce FROM hookstride_data.versioned_bearer_edge_nonces
   WHERE observed_at<clock_timestamp()-interval '24 hours'
   ORDER BY observed_at,nonce LIMIT batch_size FOR UPDATE SKIP LOCKED
 ) expired WHERE n.nonce=expired.nonce;
 GET DIAGNOSTICS changed=ROW_COUNT;
 RETURN changed;
END;
$prune$;
REVOKE ALL ON FUNCTION hookstride_data.prune_versioned_bearer_nonces(integer) FROM PUBLIC;

DO $acl$
DECLARE owner_oid oid;
BEGIN
 SELECT nspowner INTO owner_oid FROM pg_namespace WHERE nspname='hookstride_data';
 IF current_user<>session_user OR current_user::regrole::oid<>owner_oid
    OR EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
       WHERE d.defaclrole=owner_oid AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
         AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_oid)
    OR NOT hookstride_data.versioned_bearer_proof_tables_private()
 THEN RAISE insufficient_privilege USING MESSAGE='bearer proof ACL unavailable'; END IF;
END;
$acl$;
