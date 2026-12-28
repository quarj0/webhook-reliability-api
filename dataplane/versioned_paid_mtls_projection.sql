-- Existing immutable lineage may be reaffirmed while *this* verified paid
-- transaction refreshes an outdated source snapshot. First-time lineage and
-- every ordinary roster refresh still require current configuration. The
-- source activation's deferred completion guard independently requires the
-- final exact configuration before commit.
CREATE OR REPLACE FUNCTION hookstride_data.guard_versioned_lineage_configuration()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $config$
BEGIN
 IF NEW.versioned_billing_target_id IS NOT NULL AND NEW.versioned_delivery_target_id IS NOT NULL
    AND NOT hookstride_data.versioned_delivery_configuration_fresh(NEW.id,false) THEN
   IF NEW.versioned_billing_target_id IS NOT DISTINCT FROM OLD.versioned_billing_target_id
      AND NEW.versioned_delivery_target_id IS NOT DISTINCT FROM OLD.versioned_delivery_target_id
      AND NEW.versioned_billing_target_id=NEW.versioned_delivery_target_id
      AND session_user::regrole::oid=(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
      AND current_setting('role',true) IS NOT DISTINCT FROM 'none'
      AND EXISTS(SELECT FROM hookstride_data.workspace_intake_projects b
        JOIN public.webhooks_project source ON source.id=b.project_id AND source.account_id=b.workspace_id
        JOIN public.webhooks_account account ON account.id=source.account_id AND account.is_active
        JOIN hookstride_data.versioned_billing_connection_pin pin ON pin.singleton
          AND pin.target_id=NEW.versioned_billing_target_id AND pin.commissioning_until>clock_timestamp()
        WHERE b.project_id=NEW.id AND source.is_active AND source.environment='production'
          AND source.django_admission_epoch=NEW.delivery_authority_handoff_epoch
          AND (EXISTS(SELECT FROM hookstride_data.current_paid_configuration_scope(
                 b.workspace_id,pin.target_id,pin.runtime_manifest_digest) paid
               WHERE paid.activation_xid=pg_current_xact_id())
            OR EXISTS(SELECT FROM public.billing_eventplanpurchase paid
               JOIN hookstride_data.event_plan_meter_lots lot
                 ON lot.purchase_id=paid.id AND lot.workspace_id=paid.workspace_id
               WHERE paid.workspace_id=b.workspace_id
                 AND paid.versioned_activation_xid=pg_current_xact_id()
                 AND paid.activated_at IS NOT NULL AND paid.revoked_at IS NULL
                 AND paid.activation_review_at IS NULL AND paid.seal_requested_at IS NULL
                 AND lot.target_id=pin.target_id AND lot.runtime_manifest_digest=pin.runtime_manifest_digest
                 AND lot.policy='payload-64kib-v1' AND lot.activation_digest=paid.activation_digest
                 AND lot.activated_at=paid.activated_at AND lot.published_at IS NULL
                 AND lot.authority_until IS NULL AND lot.sealed_at IS NULL AND lot.consumed=0
                 AND hookstride_data.event_plan_meter_source_matches(lot))))
   THEN RETURN NEW; END IF;
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned lineage configuration unavailable';
 END IF;
 RETURN NEW;
END;
$config$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_lineage_configuration() FROM PUBLIC;

-- Atomically publish the existing typed mTLS projections during a verified
-- paid transition. publisher_login denotes the commissioned service authority;
-- the actual transition actor is the source owner with current-xid proof.
CREATE FUNCTION hookstride_data.versioned_paid_mtls_projection_identity(
 requested_kind text,tenant uuid,target uuid,manifest text,owner_transition boolean)
RETURNS TABLE(login_oid oid,deadline timestamptz)
LANGUAGE plpgsql SET search_path=pg_catalog AS $authority$
DECLARE d timestamptz; selected_login oid; pin record;
BEGIN
 IF current_user::regrole::oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
   OR requested_kind NOT IN('mtls_publisher','mtls_inbound_publisher')
 THEN RAISE insufficient_privilege USING MESSAGE='mTLS projection owner unavailable'; END IF;
 IF NOT hookstride_data.versioned_mtls_pins_private()
   OR NOT hookstride_data.versioned_mtls_inbound_pins_private()
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS projection authority unavailable'; END IF;
 IF owner_transition THEN
   d:=hookstride_data.versioned_paid_owner_projection_deadline(requested_kind,tenant,target,manifest);
   SELECT q.login_oid INTO STRICT selected_login
   FROM hookstride_data.versioned_paid_owner_projection_witness q
   WHERE q.role_kind=requested_kind AND q.project_id=tenant AND q.target_id=target
      AND q.runtime_manifest_digest=manifest AND q.transaction_id=pg_current_xact_id();
 ELSE
   IF requested_kind='mtls_publisher' THEN
      d:=hookstride_data.versioned_mtls_publisher_pin(target,manifest);
   ELSE
      SELECT * INTO STRICT pin FROM hookstride_data.versioned_mtls_inbound_role_state(requested_kind);
      IF pin.target_id IS DISTINCT FROM target OR pin.runtime_manifest_digest IS DISTINCT FROM manifest
      THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS projection target differs'; END IF;
      d:=pin.commissioning_until;
   END IF;
   selected_login:=session_user::regrole::oid;
 END IF;
 IF d<=clock_timestamp() THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS projection expired'; END IF;
 RETURN QUERY SELECT selected_login,d;
EXCEPTION WHEN no_data_found OR too_many_rows THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS projection authority unavailable';
END;
$authority$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_paid_mtls_projection_identity(text,uuid,uuid,text,boolean) FROM PUBLIC;

CREATE FUNCTION hookstride_data.publish_versioned_mtls_delivery_internal(
 expected_target uuid,manifest text,tenant uuid,expected_generation bigint,owner_transition boolean)
RETURNS integer LANGUAGE plpgsql SET search_path=pg_catalog AS $publish$
DECLARE p hookstride_data.projects%ROWTYPE; workspace uuid; prep record; observed record; deadline timestamptz; published integer:=0; publisher oid;
BEGIN
 SELECT actual.login_oid,actual.deadline INTO STRICT publisher,deadline
 FROM hookstride_data.versioned_paid_mtls_projection_identity(
     'mtls_publisher',tenant,expected_target,manifest,owner_transition) actual;
 SELECT b.workspace_id INTO workspace FROM hookstride_data.workspace_intake_projects b WHERE b.project_id=tenant;
 IF workspace IS NULL OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||workspace::text,0))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS scope busy'; END IF;
 SELECT * INTO p FROM hookstride_data.projects WHERE id=tenant AND active AND environment='production'
   AND versioned_delivery_target_id=expected_target AND versioned_billing_target_id=expected_target
   AND config_generation=expected_generation AND config_expires_at>clock_timestamp() FOR UPDATE NOWAIT;
 IF NOT FOUND OR NOT hookstride_data.versioned_delivery_configuration_fresh(tenant,false)
   OR p.delivery_authority_login=publisher
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS configuration unavailable'; END IF;
 -- Legacy listener authority is explicitly fenced by permanent billing
 -- lineage above. The separate versioned inbound role/table never shares
 -- this outbound authority row or its worker credentials.
 deadline:=least(deadline,p.config_expires_at,clock_timestamp()+interval '90 seconds');
 -- Preserve exact role separation; inbound listener/writer is not enabled
 -- by outbound credential publication.
 INSERT INTO hookstride_data.mtls_runtime_authority(project_id,workspace_id,publisher_login,worker_login,
   listener_login,ingress_writer_login,inbound_enabled,outbound_enabled,expires_at)
 VALUES(tenant,workspace,publisher,p.delivery_authority_login,NULL,NULL,false,true,
        deadline)
 ON CONFLICT(project_id) DO UPDATE SET publisher_login=EXCLUDED.publisher_login,worker_login=EXCLUDED.worker_login,
   listener_login=NULL,ingress_writer_login=NULL,inbound_enabled=false,outbound_enabled=true,expires_at=EXCLUDED.expires_at
 WHERE mtls_runtime_authority.workspace_id=EXCLUDED.workspace_id;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS runtime workspace differs'; END IF;
 FOR prep IN SELECT stage.* FROM hookstride_data.versioned_mtls_delivery_preparation stage
   JOIN hookstride_data.versioned_delivery_configuration_receipt base ON base.project_id=stage.project_id
     AND base.workspace_id=stage.workspace_id AND base.target_id=stage.target_id
     AND base.generation=stage.config_generation AND base.transaction_id=stage.transaction_id
   WHERE stage.project_id=tenant AND stage.workspace_id=workspace AND stage.target_id=expected_target
     AND stage.runtime_manifest_digest=manifest AND stage.config_generation=expected_generation
   ORDER BY stage.destination_id FOR UPDATE OF stage NOWAIT
 LOOP
   IF prep.funded_only THEN
     SELECT * INTO observed FROM hookstride_data.versioned_mtls_historical_terms(
       tenant,prep.destination_id,workspace,expected_target,manifest,NULL);
   ELSE
     SELECT * INTO observed FROM hookstride_data.versioned_mtls_current_terms(
       tenant,prep.destination_id,workspace,expected_target,manifest,true);
   END IF;
   IF NOT FOUND OR prep.authority_id IS NULL OR prep.expires_at<=clock_timestamp()
     OR prep.expires_at>least(observed.authority_until,deadline)
     OR (prep.authority_kind,prep.authority_id,prep.authority_binding,prep.source_generation,prep.source_digest)
       IS DISTINCT FROM (observed.authority_kind,observed.authority_id,observed.authority_binding,observed.source_generation,observed.source_digest)
     OR prep.sealed_digest IS DISTINCT FROM sha256(prep.sealed_blob)
   THEN
     PERFORM hookstride_data.versioned_mtls_tombstone(tenant,prep.destination_id,workspace,prep.source_generation);
     CONTINUE;
   END IF;
   UPDATE hookstride_data.destinations SET active=true WHERE project_id=tenant AND id=prep.destination_id AND transport='http';
   IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS destination target unavailable'; END IF;
   INSERT INTO hookstride_data.destination_delivery(project_id,destination_id,config,expires_at,mtls_required,
      mtls_workspace,mtls_generation,mtls_projection_nonce,mtls_expires_at,auto_replay_policy,
      auto_replay_config_digest,auto_replay_activated_at)
   VALUES(tenant,prep.destination_id,prep.sealed_blob,prep.expires_at,true,workspace,prep.source_generation,
      gen_random_uuid(),prep.expires_at,prep.replay_policy,
      CASE WHEN prep.replay_policy IS NOT NULL THEN prep.sealed_digest END,
      CASE WHEN prep.replay_policy IS NOT NULL THEN clock_timestamp() END)
   ON CONFLICT(project_id,destination_id) DO UPDATE SET config=EXCLUDED.config,expires_at=EXCLUDED.expires_at,
     mtls_required=true,mtls_workspace=EXCLUDED.mtls_workspace,mtls_generation=EXCLUDED.mtls_generation,
     mtls_projection_nonce=EXCLUDED.mtls_projection_nonce,mtls_expires_at=EXCLUDED.mtls_expires_at,
     auto_replay_policy=EXCLUDED.auto_replay_policy,auto_replay_config_digest=EXCLUDED.auto_replay_config_digest,
     auto_replay_activated_at=CASE WHEN EXCLUDED.auto_replay_policy IS NULL THEN NULL
       WHEN destination_delivery.auto_replay_policy=EXCLUDED.auto_replay_policy
         AND destination_delivery.auto_replay_config_digest=sha256(destination_delivery.config)
       THEN coalesce(destination_delivery.auto_replay_activated_at,EXCLUDED.auto_replay_activated_at)
       ELSE EXCLUDED.auto_replay_activated_at END
   WHERE destination_delivery.mtls_required AND destination_delivery.mtls_workspace=workspace;
   IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='required mTLS marker missing'; END IF;
   INSERT INTO hookstride_data.versioned_mtls_delivery_receipt
   VALUES(tenant,prep.destination_id,workspace,expected_target,manifest,prep.source_generation,prep.authority_kind,prep.authority_id,
      prep.authority_binding,prep.source_digest,observed.leaf_fingerprint,prep.sealed_digest,
      publisher,prep.expires_at,prep.funded_only)
   ON CONFLICT(project_id,destination_id) DO UPDATE SET source_generation=EXCLUDED.source_generation,
     authority_kind=EXCLUDED.authority_kind,authority_id=EXCLUDED.authority_id,authority_binding=EXCLUDED.authority_binding,source_digest=EXCLUDED.source_digest,
     leaf_fingerprint=EXCLUDED.leaf_fingerprint,sealed_digest=EXCLUDED.sealed_digest,
     publisher_login=EXCLUDED.publisher_login,expires_at=EXCLUDED.expires_at,funded_only=EXCLUDED.funded_only
   WHERE versioned_mtls_delivery_receipt.workspace_id=EXCLUDED.workspace_id
     AND versioned_mtls_delivery_receipt.target_id=EXCLUDED.target_id
     AND versioned_mtls_delivery_receipt.runtime_manifest_digest=EXCLUDED.runtime_manifest_digest;
   IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS receipt lineage differs'; END IF;
   published:=published+1;
 END LOOP;
 IF published=0 THEN
   UPDATE hookstride_data.mtls_runtime_authority SET outbound_enabled=false,expires_at=clock_timestamp()
      WHERE project_id=tenant AND workspace_id=workspace;
 END IF;
 RETURN published;
EXCEPTION WHEN lock_not_available THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS scope busy';
END;
$publish$;
REVOKE ALL ON FUNCTION hookstride_data.publish_versioned_mtls_delivery_internal(uuid,text,uuid,bigint,boolean) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.publish_versioned_mtls_delivery(
 expected_target uuid,manifest text,tenant uuid,expected_generation bigint)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $normal$
BEGIN
 RETURN hookstride_data.publish_versioned_mtls_delivery_internal(
   expected_target,manifest,tenant,expected_generation,false);
END;
$normal$;
REVOKE ALL ON FUNCTION hookstride_data.publish_versioned_mtls_delivery(uuid,text,uuid,bigint) FROM PUBLIC;

CREATE FUNCTION hookstride_data.publish_versioned_mtls_inbound_internal(
 requested_target uuid,manifest text,tenant uuid,expected_generation bigint,owner_transition boolean)
RETURNS integer LANGUAGE plpgsql SET search_path=pg_catalog AS $publish$
DECLARE pin record; workspace uuid; p hookstride_data.projects%ROWTYPE; observed record;
        count_rows integer:=0; seen uuid[]:='{}'; deadline timestamptz;
BEGIN
 SELECT * INTO STRICT pin FROM hookstride_data.versioned_paid_mtls_projection_identity(
   'mtls_inbound_publisher',tenant,requested_target,manifest,owner_transition);
 SELECT b.workspace_id INTO workspace FROM hookstride_data.workspace_intake_projects b WHERE b.project_id=tenant;
 IF workspace IS NULL OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||workspace::text,0))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS scope busy'; END IF;
 SELECT * INTO p FROM hookstride_data.projects WHERE id=tenant AND active AND environment='production'
   AND versioned_delivery_target_id=requested_target AND versioned_billing_target_id=requested_target
   AND config_generation=expected_generation AND config_expires_at>clock_timestamp() FOR UPDATE NOWAIT;
 IF NOT FOUND OR NOT hookstride_data.versioned_delivery_configuration_fresh(tenant,false)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS source config unavailable'; END IF;
 IF (SELECT count(*) FROM (SELECT 1 FROM public.destinations_inboundmtlscredential c
       WHERE c.project_id=tenant AND c.account_id=workspace AND c.environment='production'
         AND c.revoked_at IS NULL AND c.expires_at>clock_timestamp() LIMIT 11) active_source)>10
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS source inventory exceeds bounds'; END IF;
 FOR observed IN SELECT * FROM hookstride_data.versioned_mtls_inbound_source_terms(
   tenant,workspace,requested_target,manifest,NULL)
 LOOP
   deadline:=least(pin.deadline,observed.authority_until);
   IF deadline<=clock_timestamp() THEN CONTINUE; END IF;
   INSERT INTO hookstride_data.versioned_mtls_inbound_binding
   VALUES(observed.external_digest,observed.internal_digest,observed.certificate_fingerprint,
      observed.credential_id,observed.generation,workspace,tenant,requested_target,manifest,
      observed.authority_kind,observed.authority_id,observed.authority_binding,observed.source_digest,
      pin.login_oid,deadline,NULL)
   ON CONFLICT(external_digest) DO UPDATE SET expires_at=EXCLUDED.expires_at,revoked_at=NULL,publisher_login=EXCLUDED.publisher_login
   WHERE (versioned_mtls_inbound_binding.internal_digest,versioned_mtls_inbound_binding.certificate_fingerprint,
          versioned_mtls_inbound_binding.credential_id,versioned_mtls_inbound_binding.generation,
          versioned_mtls_inbound_binding.workspace_id,versioned_mtls_inbound_binding.project_id,
          versioned_mtls_inbound_binding.target_id,versioned_mtls_inbound_binding.runtime_manifest_digest,
          versioned_mtls_inbound_binding.authority_kind,versioned_mtls_inbound_binding.authority_id,
          versioned_mtls_inbound_binding.authority_binding,versioned_mtls_inbound_binding.source_digest)
      IS NOT DISTINCT FROM (EXCLUDED.internal_digest,EXCLUDED.certificate_fingerprint,EXCLUDED.credential_id,
          EXCLUDED.generation,EXCLUDED.workspace_id,EXCLUDED.project_id,EXCLUDED.target_id,EXCLUDED.runtime_manifest_digest,
          EXCLUDED.authority_kind,EXCLUDED.authority_id,EXCLUDED.authority_binding,EXCLUDED.source_digest);
   IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS audience lineage differs'; END IF;
   seen:=array_append(seen,observed.generation); count_rows:=count_rows+1;
 END LOOP;
 UPDATE hookstride_data.versioned_mtls_inbound_binding SET revoked_at=clock_timestamp()
 WHERE project_id=tenant AND workspace_id=workspace AND target_id=requested_target
   AND runtime_manifest_digest=manifest AND revoked_at IS NULL AND NOT(generation=ANY(seen));
 WITH expired AS (SELECT proof_digest FROM hookstride_data.versioned_mtls_listener_receipt
   WHERE project_id=tenant AND workspace_id=workspace AND target_id=requested_target
     AND expires_at<=clock_timestamp() ORDER BY expires_at LIMIT 100 FOR UPDATE SKIP LOCKED)
 DELETE FROM hookstride_data.versioned_mtls_listener_receipt r USING expired WHERE r.proof_digest=expired.proof_digest;
 RETURN count_rows;
END;
$publish$;
REVOKE ALL ON FUNCTION hookstride_data.publish_versioned_mtls_inbound_internal(uuid,text,uuid,bigint,boolean) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.publish_versioned_mtls_inbound(
 requested_target uuid,manifest text,tenant uuid,expected_generation bigint)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $normal$
BEGIN
 RETURN hookstride_data.publish_versioned_mtls_inbound_internal(
   requested_target,manifest,tenant,expected_generation,false);
END;
$normal$;
REVOKE ALL ON FUNCTION hookstride_data.publish_versioned_mtls_inbound(uuid,text,uuid,bigint) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.guard_versioned_mtls_delivery_receipt()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $receipt$
DECLARE observed record; deadline timestamptz; publisher oid;
BEGIN
 SELECT actual.login_oid,actual.deadline INTO STRICT publisher,deadline
 FROM hookstride_data.versioned_paid_mtls_projection_identity('mtls_publisher',
     NEW.project_id,NEW.target_id,NEW.runtime_manifest_digest,current_user=session_user) actual;
 IF NEW.funded_only THEN
   SELECT * INTO observed FROM hookstride_data.versioned_mtls_historical_terms(
     NEW.project_id,NEW.destination_id,NEW.workspace_id,NEW.target_id,NEW.runtime_manifest_digest,NULL);
 ELSE
   SELECT * INTO observed FROM hookstride_data.versioned_mtls_current_terms(
     NEW.project_id,NEW.destination_id,NEW.workspace_id,NEW.target_id,NEW.runtime_manifest_digest,true);
 END IF;
 IF NOT FOUND OR NEW.publisher_login<>publisher
   OR (NEW.authority_kind,NEW.authority_id,NEW.authority_binding,NEW.source_generation,NEW.source_digest,NEW.leaf_fingerprint)
      IS DISTINCT FROM (observed.authority_kind,observed.authority_id,observed.authority_binding,observed.source_generation,observed.source_digest,
                        observed.leaf_fingerprint)
   OR NEW.expires_at<=clock_timestamp() OR NEW.expires_at>least(deadline,observed.authority_until)
   OR NOT EXISTS(SELECT FROM hookstride_data.versioned_mtls_delivery_preparation prep
       JOIN hookstride_data.versioned_delivery_configuration_receipt base ON base.project_id=prep.project_id
        AND base.workspace_id=prep.workspace_id AND base.target_id=prep.target_id
        AND base.generation=prep.config_generation AND base.transaction_id=prep.transaction_id
       JOIN hookstride_data.destination_delivery m ON m.project_id=prep.project_id AND m.destination_id=prep.destination_id
       WHERE prep.project_id=NEW.project_id AND prep.destination_id=NEW.destination_id
         AND prep.workspace_id=NEW.workspace_id AND prep.target_id=NEW.target_id
         AND prep.runtime_manifest_digest=NEW.runtime_manifest_digest
         AND prep.authority_kind=NEW.authority_kind AND prep.authority_id=NEW.authority_id
   AND prep.authority_binding=NEW.authority_binding AND prep.funded_only=NEW.funded_only
         AND prep.source_generation=NEW.source_generation AND prep.source_digest=NEW.source_digest
         AND prep.sealed_digest=NEW.sealed_digest AND prep.expires_at=NEW.expires_at
         AND m.mtls_required AND m.mtls_generation=NEW.source_generation AND m.mtls_workspace=NEW.workspace_id
         AND sha256(m.config)=NEW.sealed_digest AND m.mtls_expires_at=NEW.expires_at)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS delivery receipt evidence differs'; END IF;
 IF TG_OP='UPDATE' AND (NEW.project_id,NEW.destination_id,NEW.workspace_id,NEW.target_id,NEW.runtime_manifest_digest)
    IS DISTINCT FROM (OLD.project_id,OLD.destination_id,OLD.workspace_id,OLD.target_id,OLD.runtime_manifest_digest)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS delivery receipt lineage differs'; END IF;
 RETURN NEW;
END;
$receipt$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_mtls_delivery_receipt() FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.guard_versioned_mtls_inbound_binding()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
DECLARE pin record; source record;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS audience lineage immutable'; END IF;
 SELECT * INTO STRICT pin FROM hookstride_data.versioned_paid_mtls_projection_identity(
   'mtls_inbound_publisher',NEW.project_id,NEW.target_id,NEW.runtime_manifest_digest,current_user=session_user);
 IF TG_OP='UPDATE' AND
    (NEW.external_digest,NEW.internal_digest,NEW.certificate_fingerprint,NEW.credential_id,NEW.generation,
     NEW.workspace_id,NEW.project_id,NEW.target_id,NEW.runtime_manifest_digest,NEW.authority_kind,
     NEW.authority_id,NEW.authority_binding,NEW.source_digest)
    IS DISTINCT FROM (OLD.external_digest,OLD.internal_digest,OLD.certificate_fingerprint,OLD.credential_id,
      OLD.generation,OLD.workspace_id,OLD.project_id,OLD.target_id,OLD.runtime_manifest_digest,
      OLD.authority_kind,OLD.authority_id,OLD.authority_binding,OLD.source_digest)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS audience lineage immutable'; END IF;
 IF NEW.revoked_at IS NOT NULL THEN
   IF TG_OP<>'UPDATE' OR OLD.revoked_at IS NOT NULL OR NEW.revoked_at>clock_timestamp()
      OR NEW.expires_at IS DISTINCT FROM OLD.expires_at OR NEW.publisher_login IS DISTINCT FROM OLD.publisher_login
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS audience revocation differs'; END IF;
   RETURN NEW;
 END IF;
 SELECT * INTO source FROM hookstride_data.versioned_mtls_inbound_source_terms(
   NEW.project_id,NEW.workspace_id,NEW.target_id,NEW.runtime_manifest_digest,NEW.generation);
 IF NOT FOUND OR (NEW.credential_id,NEW.external_digest,NEW.internal_digest,NEW.certificate_fingerprint,
       NEW.generation,NEW.authority_kind,NEW.authority_id,NEW.authority_binding,NEW.source_digest)
   IS DISTINCT FROM (source.credential_id,source.external_digest,source.internal_digest,source.certificate_fingerprint,
       source.generation,source.authority_kind,source.authority_id,source.authority_binding,source.source_digest)
   OR NEW.publisher_login<>pin.login_oid
   OR NEW.expires_at<=clock_timestamp() OR NEW.expires_at>least(pin.deadline,source.authority_until)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS audience source unavailable'; END IF;
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_mtls_inbound_binding() FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.versioned_mtls_claim_publication(
 tenant uuid,destination uuid,workspace uuid,source_generation uuid,sealed_blob bytea,
 expiry timestamptz,mtls_expiry timestamptz,replay_policy bytea)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $claim$
DECLARE prep hookstride_data.versioned_mtls_delivery_preparation%ROWTYPE;
        deadline timestamptz; observed record;
BEGIN
 SELECT stage.* INTO prep FROM hookstride_data.versioned_mtls_delivery_preparation stage
 JOIN hookstride_data.projects p ON p.id=stage.project_id AND p.active
   AND p.versioned_delivery_target_id=stage.target_id AND p.versioned_billing_target_id=stage.target_id
   AND p.config_generation=stage.config_generation AND p.config_expires_at>clock_timestamp()
 JOIN hookstride_data.versioned_delivery_configuration_receipt b ON b.project_id=p.id
   AND b.workspace_id=stage.workspace_id AND b.target_id=stage.target_id
   AND b.generation=stage.config_generation AND b.transaction_id=stage.transaction_id
 WHERE stage.project_id=tenant AND stage.destination_id=destination
   AND stage.workspace_id=workspace AND stage.source_generation=versioned_mtls_claim_publication.source_generation
 FOR SHARE OF stage,p,b NOWAIT;
 IF NOT FOUND THEN RETURN false; END IF;
 SELECT actual.deadline INTO STRICT deadline FROM hookstride_data.versioned_paid_mtls_projection_identity(
   'mtls_publisher',tenant,prep.target_id,prep.runtime_manifest_digest,current_user=session_user) actual;
 IF NOT hookstride_data.versioned_delivery_configuration_fresh(tenant,false) THEN RETURN false; END IF;
 IF octet_length(sealed_blob)=0 THEN
   RETURN expiry<=statement_timestamp() AND mtls_expiry IS NULL AND replay_policy IS NULL;
 END IF;
 IF prep.funded_only THEN
   SELECT * INTO observed FROM hookstride_data.versioned_mtls_historical_terms(
     tenant,destination,workspace,prep.target_id,prep.runtime_manifest_digest,NULL);
 ELSE
   SELECT * INTO observed FROM hookstride_data.versioned_mtls_current_terms(
     tenant,destination,workspace,prep.target_id,prep.runtime_manifest_digest,true);
 END IF;
 RETURN FOUND AND prep.authority_id IS NOT NULL
   AND (prep.authority_kind,prep.authority_id,prep.authority_binding,prep.source_generation,prep.source_digest)
     IS NOT DISTINCT FROM (observed.authority_kind,observed.authority_id,observed.authority_binding,observed.source_generation,observed.source_digest)
   AND sealed_blob=prep.sealed_blob AND sha256(sealed_blob)=prep.sealed_digest
   AND replay_policy IS NOT DISTINCT FROM prep.replay_policy
   AND expiry=prep.expires_at AND mtls_expiry=expiry
   AND expiry>clock_timestamp() AND expiry<=least(deadline,observed.authority_until);
END;
$claim$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_claim_publication(uuid,uuid,uuid,uuid,bytea,timestamptz,timestamptz,bytea) FROM PUBLIC;

CREATE FUNCTION hookstride_data.publish_atomic_paid_mtls(
 requested_workspace uuid,requested_target uuid,requested_manifest text)
RETURNS integer LANGUAGE plpgsql SET search_path=pg_catalog AS $owner$
DECLARE item record; published integer:=0; expected integer; observed integer;
BEGIN
 IF current_user<>session_user OR current_user::regrole::oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
   OR NOT EXISTS(SELECT FROM hookstride_data.versioned_paid_configuration_witness w
     WHERE w.workspace_id=requested_workspace AND w.target_id=requested_target
       AND w.runtime_manifest_digest=requested_manifest AND w.activation_xid=pg_current_xact_id())
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid mTLS configuration witness unavailable'; END IF;
 FOR item IN SELECT p.id,p.config_generation
   FROM public.webhooks_project s JOIN hookstride_data.projects p ON p.id=s.id
   WHERE s.account_id=requested_workspace AND s.environment='production' AND s.is_active
   ORDER BY p.id FOR SHARE OF s,p NOWAIT LOOP
   SELECT count(*) INTO expected FROM public.destinations_endpointmtlscredential c
      JOIN public.webhooks_endpoint e ON e.id=c.endpoint_id
      WHERE e.project_id=item.id AND e.is_active AND c.required_at IS NOT NULL;
   IF expected>0 OR EXISTS(SELECT FROM hookstride_data.versioned_mtls_delivery_receipt r WHERE r.project_id=item.id) THEN
     PERFORM hookstride_data.begin_paid_owner_projection('mtls_publisher',item.id,requested_target,requested_manifest);
     observed:=hookstride_data.publish_versioned_mtls_delivery_internal(
       requested_target,requested_manifest,item.id,item.config_generation,true);
     -- Historical funded-only destinations can coexist with the currently
     -- entitled roster; the independent final guard validates every active
     -- required source credential, not an unscoped count.
     IF observed<expected
     THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid mTLS delivery publication unavailable'; END IF;
     PERFORM hookstride_data.finish_paid_owner_projection('mtls_publisher',item.id,requested_target,requested_manifest);
     published:=published+observed;
   END IF;
   SELECT count(*) INTO expected FROM public.destinations_inboundmtlscredential c
      WHERE c.project_id=item.id AND c.account_id=requested_workspace AND c.environment='production'
       AND c.revoked_at IS NULL AND c.expires_at>clock_timestamp() AND c.certificate_expires_at>clock_timestamp();
   IF expected>0 OR EXISTS(SELECT FROM hookstride_data.versioned_mtls_inbound_binding r
      WHERE r.project_id=item.id AND r.revoked_at IS NULL) THEN
     PERFORM hookstride_data.begin_paid_owner_projection('mtls_inbound_publisher',item.id,requested_target,requested_manifest);
     observed:=hookstride_data.publish_versioned_mtls_inbound_internal(
       requested_target,requested_manifest,item.id,item.config_generation,true);
     IF observed<expected
     THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid mTLS client publication unavailable'; END IF;
     PERFORM hookstride_data.finish_paid_owner_projection('mtls_inbound_publisher',item.id,requested_target,requested_manifest);
     published:=published+observed;
   END IF;
 END LOOP;
 RETURN published;
END;
$owner$;
REVOKE ALL ON FUNCTION hookstride_data.publish_atomic_paid_mtls(uuid,uuid,text) FROM PUBLIC;

DO $acl$
DECLARE owner_oid oid; f oid;
BEGIN
 owner_oid:=current_user::regrole::oid;
 IF current_user<>session_user OR owner_oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
   OR NOT hookstride_data.versioned_paid_owner_projection_private()
 THEN RAISE insufficient_privilege USING MESSAGE='paid mTLS owner unavailable'; END IF;
 FOREACH f IN ARRAY ARRAY[
   'hookstride_data.versioned_paid_mtls_projection_identity(text,uuid,uuid,text,boolean)'::regprocedure::oid,
   'hookstride_data.publish_versioned_mtls_delivery_internal(uuid,text,uuid,bigint,boolean)'::regprocedure::oid,
   'hookstride_data.publish_versioned_mtls_inbound_internal(uuid,text,uuid,bigint,boolean)'::regprocedure::oid,
   'hookstride_data.publish_atomic_paid_mtls(uuid,uuid,text)'::regprocedure::oid
 ] LOOP
  IF NOT EXISTS(SELECT FROM pg_proc WHERE oid=f AND proowner=owner_oid)
   OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
      WHERE p.oid=f AND a.grantee<>owner_oid)
   OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
      AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
      AND (pg_has_role(r.oid,owner_oid,'MEMBER') OR has_function_privilege(r.oid,f,'EXECUTE')))
  THEN RAISE insufficient_privilege USING MESSAGE='paid mTLS owner ACL unavailable'; END IF;
 END LOOP;
END;
$acl$;
