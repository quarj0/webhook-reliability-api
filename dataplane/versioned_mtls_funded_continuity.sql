-- Owner-only dormant event-specific funded mTLS authority. Install after
-- versioned_mtls_delivery_publication.sql and before any versioned mTLS
-- admission. This does not extend paid intake, publish roles, or rebind a leaf.
ALTER TABLE hookstride_data.versioned_mtls_delivery_preparation
 ADD COLUMN funded_only boolean NOT NULL DEFAULT false;
ALTER TABLE hookstride_data.versioned_mtls_delivery_receipt
 ADD COLUMN funded_only boolean NOT NULL DEFAULT false;

-- Existing protected history must not be retroactively inferred from a
-- project aggregate. Old live records require a separately reviewed bridge.
DO $historical$
BEGIN
 IF EXISTS(SELECT FROM hookstride_data.versioned_mtls_delivery_receipt)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='funded mTLS requires pristine typed publication'; END IF;
END;
$historical$;

CREATE TABLE hookstride_data.versioned_mtls_funded_entitlement(
 event_id uuid PRIMARY KEY REFERENCES hookstride_data.events(id) ON DELETE CASCADE,
 project_id uuid NOT NULL,
 destination_id uuid NOT NULL,
 workspace_id uuid NOT NULL,
 target_id uuid NOT NULL,
 runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest~'^[a-f0-9]{64}$'),
 authority_kind text NOT NULL CHECK(authority_kind IN('custom','paid_purchase','legacy_flex')),
 authority_id uuid NOT NULL,
 authority_binding text NOT NULL,
 source_generation uuid NOT NULL,
 source_digest bytea NOT NULL CHECK(octet_length(source_digest)=32),
 leaf_fingerprint text NOT NULL CHECK(leaf_fingerprint~'^[a-f0-9]{64}$'),
 acceptance_xid xid8 NOT NULL
);
CREATE INDEX versioned_mtls_funded_scope_idx ON hookstride_data.versioned_mtls_funded_entitlement
 (project_id,destination_id,source_generation,event_id);
REVOKE ALL ON TABLE hookstride_data.versioned_mtls_funded_entitlement FROM PUBLIC;

-- Immutable real per-event debit evidence, not a workspace/project aggregate
-- and not inferred from a previously committed orphan event. Inbound fanout
-- may refer to its single actual notification receipt instead of a new debit.
CREATE FUNCTION hookstride_data.versioned_mtls_event_financial_witness(
 accepted uuid,tenant uuid,destination uuid,workspace uuid,target uuid,accepted_xid xid8)
RETURNS boolean LANGUAGE sql SET search_path=pg_catalog AS $funded$
 SELECT
   EXISTS(SELECT FROM hookstride_data.event_plan_funded_retention f
     JOIN hookstride_data.event_plan_meter_receipts m ON m.workspace_id=f.workspace_id
       AND m.project_id=f.project_id AND m.receipt_id=f.meter_receipt_id AND m.target_id=f.target_id
     WHERE f.event_id=$1 AND f.project_id=$2 AND f.destination_id=$3
       AND f.workspace_id=$4 AND f.target_id=$5 AND f.queue_kind='http'
       AND f.acceptance_xid=$6 AND m.versioned_acceptance_xid=$6)
   <>
   (EXISTS(SELECT FROM hookstride_data.custom_funded_events d
     JOIN hookstride_data.custom_period_grants g ON g.period_id=d.period_id AND g.workspace_id=d.workspace_id
     WHERE d.event_id=$1 AND d.project_id=$2 AND d.destination_id=$3 AND d.workspace_id=$4
       AND g.target_id=$5 AND d.queue_kind='http' AND d.versioned_acceptance_xid=$6)
    OR EXISTS(SELECT FROM hookstride_data.custom_inbound_funded_deliveries mapping
      JOIN hookstride_data.custom_funded_inbound_receipts d ON d.receipt_id=mapping.receipt_id
        AND d.project_id=mapping.project_id
      JOIN hookstride_data.custom_period_grants g ON g.period_id=d.period_id AND g.workspace_id=d.workspace_id
      WHERE mapping.event_id=$1 AND mapping.project_id=$2 AND mapping.destination_id=$3
        AND d.workspace_id=$4 AND g.target_id=$5 AND mapping.queue_kind='http'
        AND d.versioned_acceptance_xid=$6))
 AND NOT (EXISTS(SELECT FROM hookstride_data.custom_funded_events d WHERE d.event_id=$1)
          AND EXISTS(SELECT FROM hookstride_data.custom_inbound_funded_deliveries d WHERE d.event_id=$1));
$funded$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_event_financial_witness(uuid,uuid,uuid,uuid,uuid,xid8) FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_versioned_mtls_funded_entitlement()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $funded$
DECLARE receipt hookstride_data.versioned_mtls_delivery_receipt%ROWTYPE;
BEGIN
 IF TG_OP='DELETE' THEN
   IF EXISTS(SELECT FROM hookstride_data.events e WHERE e.id=OLD.event_id)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='funded mTLS evidence immutable'; END IF;
   RETURN OLD;
 END IF;
 IF TG_OP='UPDATE' THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='funded mTLS evidence immutable'; END IF;
 IF NEW.acceptance_xid<>pg_current_xact_id()
   OR NOT hookstride_data.versioned_mtls_delivery_current(NEW.project_id,NEW.destination_id)
   OR NOT hookstride_data.versioned_mtls_event_financial_witness(
      NEW.event_id,NEW.project_id,NEW.destination_id,NEW.workspace_id,NEW.target_id,NEW.acceptance_xid)
   OR NOT EXISTS(SELECT FROM hookstride_data.events e
     JOIN hookstride_data.delivery_outbox o ON o.event_id=e.id
       AND o.scope_project=e.project_id AND o.scope_destination=e.destination_id
       AND o.versioned_acceptance_xid=pg_current_xact_id()
     WHERE e.id=NEW.event_id AND e.project_id=NEW.project_id AND e.destination_id=NEW.destination_id
       AND e.status='pending' AND (
          (e.versioned_hold_id IS NULL AND e.versioned_acceptance_xid=pg_current_xact_id())
          OR EXISTS(SELECT FROM hookstride_data.event_plan_holds h
             WHERE h.id=e.versioned_hold_id AND h.workspace_id=NEW.workspace_id
               AND h.project_id=e.project_id AND h.target_id=NEW.target_id
               AND h.state='released' AND h.transition_xid=pg_current_xact_id()
               AND h.creation_xid=e.versioned_acceptance_xid)))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='funded mTLS requires current per-event evidence'; END IF;
 SELECT * INTO receipt FROM hookstride_data.versioned_mtls_delivery_receipt r
 WHERE r.project_id=NEW.project_id AND r.destination_id=NEW.destination_id AND NOT r.funded_only
 FOR SHARE NOWAIT;
 IF NOT FOUND OR (NEW.workspace_id,NEW.target_id,NEW.runtime_manifest_digest,NEW.authority_kind,
      NEW.authority_id,NEW.authority_binding,NEW.source_generation,NEW.source_digest,NEW.leaf_fingerprint)
   IS DISTINCT FROM (receipt.workspace_id,receipt.target_id,receipt.runtime_manifest_digest,receipt.authority_kind,
      receipt.authority_id,receipt.authority_binding,receipt.source_generation,receipt.source_digest,receipt.leaf_fingerprint)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='funded mTLS source binding differs'; END IF;
 RETURN NEW;
END;
$funded$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_mtls_funded_entitlement() FROM PUBLIC;
CREATE TRIGGER versioned_mtls_funded_entitlement_guard
 BEFORE INSERT OR UPDATE OR DELETE ON hookstride_data.versioned_mtls_funded_entitlement
 FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_versioned_mtls_funded_entitlement();

CREATE FUNCTION hookstride_data.record_versioned_mtls_funded_entitlement()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $funded$
DECLARE receipt hookstride_data.versioned_mtls_delivery_receipt%ROWTYPE;
BEGIN
 IF NEW.status<>'pending' THEN RETURN NULL; END IF;
 IF TG_OP='UPDATE' THEN
   IF OLD.status<>'held_for_credits' THEN RETURN NULL; END IF;
 END IF;
 IF NOT EXISTS(SELECT FROM hookstride_data.projects p WHERE p.id=NEW.project_id AND p.versioned_billing_target_id IS NOT NULL)
 THEN RETURN NULL; END IF;
 IF NOT EXISTS(SELECT FROM hookstride_data.destination_delivery m WHERE m.project_id=NEW.project_id
       AND m.destination_id=NEW.destination_id AND m.mtls_required)
   AND NOT EXISTS(SELECT FROM public.destinations_endpointmtlscredential c
      JOIN public.webhooks_endpoint e ON e.id=c.endpoint_id
      WHERE e.project_id=NEW.project_id AND e.id=NEW.destination_id AND c.required_at IS NOT NULL)
 THEN RETURN NULL; END IF;
 SELECT * INTO receipt FROM hookstride_data.versioned_mtls_delivery_receipt r
 WHERE r.project_id=NEW.project_id AND r.destination_id=NEW.destination_id AND NOT r.funded_only
 FOR SHARE NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='funded mTLS current binding missing'; END IF;
 INSERT INTO hookstride_data.versioned_mtls_funded_entitlement VALUES(
   NEW.id,NEW.project_id,NEW.destination_id,receipt.workspace_id,receipt.target_id,receipt.runtime_manifest_digest,
   receipt.authority_kind,receipt.authority_id,receipt.authority_binding,receipt.source_generation,
   receipt.source_digest,receipt.leaf_fingerprint,pg_current_xact_id());
 RETURN NULL;
END;
$funded$;
REVOKE ALL ON FUNCTION hookstride_data.record_versioned_mtls_funded_entitlement() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER versioned_mtls_funded_event_witness AFTER INSERT OR UPDATE
 ON hookstride_data.events DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.record_versioned_mtls_funded_entitlement();

-- A paid clock is deliberately not consulted here: this is the exact
-- original accepted event's independently witnessed mTLS right. Every
-- current security boundary (active source/project/destination, unchanged
-- credential generation and encrypted source, valid leaf, role and live
-- source/target configuration) is still enforced.
CREATE FUNCTION hookstride_data.versioned_mtls_historical_terms(
 tenant uuid,destination uuid,workspace uuid,target uuid,manifest text,requested_event uuid DEFAULT NULL)
RETURNS TABLE(authority_kind text,authority_id uuid,authority_binding text,
 source_generation uuid,source_digest bytea,leaf_fingerprint text,authority_until timestamptz)
LANGUAGE plpgsql SET search_path=pg_catalog SET TimeZone='UTC' AS $history$
DECLARE leaf record; witness hookstride_data.versioned_mtls_funded_entitlement%ROWTYPE; deadline timestamptz;
BEGIN
 SELECT e.url,c.generation,c.enterprise_contract_id,c.paid_subscription_id,c.paid_security_epoch,
        c.versioned_purchase_id,c.versioned_activation_digest,c.certificate_fingerprint,c.receiver_url_digest,
        c.valid_from,c.valid_until,c.required_at,c.credential_ciphertext,p.config_expires_at
 INTO leaf FROM public.webhooks_project source
 JOIN public.webhooks_account a ON a.id=source.account_id
 JOIN public.webhooks_endpoint e ON e.project_id=source.id AND e.id=destination
 JOIN public.destinations_endpointmtlscredential c ON c.endpoint_id=e.id
 JOIN hookstride_data.projects p ON p.id=source.id
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=source.account_id
 WHERE source.id=tenant AND source.account_id=workspace AND source.is_active AND a.is_active
   AND source.environment='production' AND p.active AND p.environment='production'
   AND p.versioned_delivery_target_id=target AND p.versioned_billing_target_id=target
   AND p.config_expires_at>clock_timestamp() AND source.django_admission_epoch=p.delivery_authority_handoff_epoch
   AND e.is_active AND e.transport='http' AND c.required_at IS NOT NULL AND c.revoked_at IS NULL
   AND c.valid_from<=clock_timestamp() AND c.valid_until>clock_timestamp()
   AND c.credential_ciphertext<>'' AND c.certificate_fingerprint~'^[a-f0-9]{64}$'
   AND c.receiver_url_digest=encode(sha256(convert_to(e.url,'UTF8')),'hex')
 FOR SHARE OF source,a,e,c,p,b NOWAIT;
 IF NOT FOUND THEN RETURN; END IF;
 SELECT h.* INTO witness FROM hookstride_data.versioned_mtls_funded_entitlement h
 JOIN hookstride_data.events e ON e.id=h.event_id AND e.project_id=h.project_id AND e.destination_id=h.destination_id
 JOIN hookstride_data.delivery_outbox o ON o.event_id=e.id AND o.scope_project=e.project_id
   AND o.scope_destination=e.destination_id AND o.versioned_acceptance_xid=h.acceptance_xid
 WHERE h.project_id=tenant AND h.destination_id=destination AND h.workspace_id=workspace
   AND h.target_id=target AND h.runtime_manifest_digest=manifest
   AND h.source_generation=leaf.generation AND h.leaf_fingerprint=leaf.certificate_fingerprint
   AND (requested_event IS NULL OR h.event_id=requested_event)
   AND e.status IN('pending','delivering')
   AND ((h.authority_kind='custom' AND h.authority_binding=leaf.enterprise_contract_id::text
          AND leaf.paid_subscription_id IS NULL AND leaf.paid_security_epoch IS NULL
          AND leaf.versioned_purchase_id IS NULL AND leaf.versioned_activation_digest IS NULL)
     OR (h.authority_kind='paid_purchase' AND h.authority_id=leaf.versioned_purchase_id
          AND h.authority_binding=leaf.versioned_activation_digest AND leaf.enterprise_contract_id IS NULL
          AND leaf.paid_subscription_id IS NULL AND leaf.paid_security_epoch IS NULL)
     OR (h.authority_kind='legacy_flex'
          AND h.authority_binding=leaf.paid_subscription_id::text||':'||leaf.paid_security_epoch::text
          AND leaf.enterprise_contract_id IS NULL AND leaf.versioned_purchase_id IS NULL
          AND leaf.versioned_activation_digest IS NULL))
   AND hookstride_data.versioned_mtls_event_financial_witness(
     h.event_id,h.project_id,h.destination_id,h.workspace_id,h.target_id,h.acceptance_xid)
   AND h.source_digest=sha256(convert_to(jsonb_build_object(
       'workspace',workspace,'project',tenant,'destination',destination,
       'authority_kind',h.authority_kind,'authority_id',h.authority_id,'authority_binding',h.authority_binding,
       'generation',leaf.generation,'leaf_fingerprint',leaf.certificate_fingerprint,
       'receiver_url_digest',leaf.receiver_url_digest,'valid_from',leaf.valid_from,'valid_until',leaf.valid_until,
       'required_at',leaf.required_at,'source_ciphertext_sha256',
       encode(sha256(convert_to(leaf.credential_ciphertext,'UTF8')),'hex'))::text,'UTF8'))
 ORDER BY h.event_id LIMIT 1 FOR SHARE OF h,e,o NOWAIT;
 IF NOT FOUND THEN RETURN; END IF;
 deadline:=least(leaf.valid_until,leaf.config_expires_at,clock_timestamp()+interval '90 seconds');
 IF deadline<=clock_timestamp() THEN RETURN; END IF;
 RETURN QUERY SELECT witness.authority_kind,witness.authority_id,witness.authority_binding,
   witness.source_generation,witness.source_digest,witness.leaf_fingerprint,deadline;
END;
$history$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_historical_terms(uuid,uuid,uuid,uuid,text,uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.versioned_mtls_pins_private()
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $private$
DECLARE owner_oid oid; relation_oid oid;
BEGIN
 SELECT nspowner INTO owner_oid FROM pg_namespace WHERE nspname='hookstride_data';
 IF EXISTS(SELECT FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a
   WHERE d.defaclrole=owner_oid AND d.defaclnamespace IN(0,'hookstride_data'::regnamespace::oid)
     AND d.defaclobjtype IN('r','f') AND a.grantee<>owner_oid) THEN RETURN false; END IF;
 FOREACH relation_oid IN ARRAY ARRAY[
   'hookstride_data.versioned_mtls_delivery_preparation'::regclass::oid,
   'hookstride_data.versioned_mtls_delivery_receipt'::regclass::oid,
   'hookstride_data.mtls_runtime_authority'::regclass::oid,
   'hookstride_data.versioned_mtls_funded_entitlement'::regclass::oid
 ] LOOP
 IF NOT EXISTS(SELECT FROM pg_class c WHERE c.oid=relation_oid AND c.relowner=owner_oid AND c.relkind='r')
   OR EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
      WHERE c.oid=relation_oid AND a.grantee<>owner_oid)
   OR EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
      WHERE c.attrelid=relation_oid AND a.grantee<>owner_oid)
   OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
      AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
      AND (pg_has_role(r.oid,owner_oid,'MEMBER') OR pg_has_role(r.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
        OR pg_has_role(r.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
        OR has_table_privilege(r.oid,relation_oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
        OR has_any_column_privilege(r.oid,relation_oid,'SELECT,INSERT,UPDATE,REFERENCES')))
 THEN RETURN false; END IF;
 END LOOP;
 RETURN true;
END;
$private$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_pins_private() FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_mtls_live_receipt(tenant uuid,destination uuid)
RETURNS SETOF hookstride_data.versioned_mtls_delivery_receipt LANGUAGE plpgsql SET search_path=pg_catalog AS $current$
DECLARE receipt hookstride_data.versioned_mtls_delivery_receipt%ROWTYPE;
BEGIN
 IF NOT hookstride_data.versioned_mtls_pins_private() THEN RETURN; END IF;
 SELECT r.* INTO receipt FROM hookstride_data.versioned_mtls_delivery_receipt r
 JOIN hookstride_data.projects p ON p.id=r.project_id AND p.versioned_billing_target_id=r.target_id
 JOIN hookstride_data.destinations d ON d.project_id=p.id AND d.id=r.destination_id
 JOIN hookstride_data.destination_delivery m ON m.project_id=d.project_id AND m.destination_id=d.id
 JOIN hookstride_data.mtls_runtime_authority a ON a.project_id=p.id AND a.workspace_id=r.workspace_id
 JOIN hookstride_data.versioned_billing_role_commission c ON c.kind='mtls_publisher'
   AND c.login_oid=r.publisher_login AND c.target_id=r.target_id AND c.runtime_manifest_digest=r.runtime_manifest_digest
 WHERE r.project_id=tenant AND r.destination_id=destination AND r.expires_at>clock_timestamp()
   AND c.commissioning_until>clock_timestamp() AND p.active AND d.active AND d.transport='http'
   AND hookstride_data.versioned_billing_exact_role(r.publisher_login,ARRAY[
      to_regprocedure('hookstride_data.publish_versioned_mtls_delivery(uuid,text,uuid,bigint)')::oid,
      to_regprocedure('hookstride_data.versioned_billing_connection_identity()')::oid])
   AND a.publisher_login=r.publisher_login AND a.worker_login=p.delivery_authority_login
   AND a.outbound_enabled AND a.expires_at>=r.expires_at AND a.expires_at>clock_timestamp()
   AND m.mtls_required AND m.mtls_workspace=r.workspace_id AND m.mtls_generation=r.source_generation
   AND m.mtls_expires_at=r.expires_at AND m.expires_at=r.expires_at AND sha256(m.config)=r.sealed_digest
 FOR SHARE OF r,p,d,m,a,c NOWAIT;
 IF NOT FOUND THEN RETURN; END IF;
 RETURN NEXT receipt;
EXCEPTION WHEN lock_not_available OR SQLSTATE 'HSB02' THEN RETURN;
END;
$current$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_live_receipt(uuid,uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.versioned_mtls_delivery_current(tenant uuid,destination uuid)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $current$
DECLARE receipt hookstride_data.versioned_mtls_delivery_receipt%ROWTYPE; observed record;
BEGIN
 SELECT * INTO receipt FROM hookstride_data.versioned_mtls_live_receipt(tenant,destination);
 IF NOT FOUND OR receipt.funded_only THEN RETURN false; END IF;
 SELECT * INTO observed FROM hookstride_data.versioned_mtls_current_terms(
   tenant,destination,receipt.workspace_id,receipt.target_id,receipt.runtime_manifest_digest,true);
 RETURN FOUND AND (observed.authority_kind,observed.authority_id,observed.authority_binding,observed.source_generation,observed.source_digest,
                   observed.leaf_fingerprint)
   IS NOT DISTINCT FROM (receipt.authority_kind,receipt.authority_id,receipt.authority_binding,receipt.source_generation,receipt.source_digest,
                         receipt.leaf_fingerprint)
   AND receipt.expires_at<=observed.authority_until AND receipt.expires_at>clock_timestamp();
EXCEPTION WHEN lock_not_available OR SQLSTATE 'HSB02' THEN RETURN false;
END;
$current$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_delivery_current(uuid,uuid) FROM PUBLIC;
CREATE FUNCTION hookstride_data.versioned_mtls_delivery_funded_projection(tenant uuid,destination uuid,requested_event uuid)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $current$
DECLARE receipt hookstride_data.versioned_mtls_delivery_receipt%ROWTYPE; observed record;
BEGIN
 SELECT * INTO receipt FROM hookstride_data.versioned_mtls_live_receipt(tenant,destination);
 IF NOT FOUND THEN RETURN false; END IF;
 SELECT * INTO observed FROM hookstride_data.versioned_mtls_historical_terms(
   tenant,destination,receipt.workspace_id,receipt.target_id,receipt.runtime_manifest_digest,requested_event);
 RETURN FOUND AND (observed.authority_kind,observed.authority_id,observed.authority_binding,observed.source_generation,observed.source_digest,
                   observed.leaf_fingerprint)
   IS NOT DISTINCT FROM (receipt.authority_kind,receipt.authority_id,receipt.authority_binding,receipt.source_generation,receipt.source_digest,
                         receipt.leaf_fingerprint)
   AND receipt.expires_at<=observed.authority_until AND receipt.expires_at>clock_timestamp();
EXCEPTION WHEN lock_not_available OR SQLSTATE 'HSB02' THEN RETURN false;
END;
$current$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_delivery_funded_projection(uuid,uuid,uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.stage_versioned_mtls_delivery(
 tenant uuid,destination uuid,workspace uuid,target uuid,manifest text,generation bigint,
 source_generation uuid,sealed_blob bytea,expires_at timestamptz,replay_policy bytea)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $stage$
DECLARE observed record; active_source boolean; usable boolean; historical_mode boolean:=false;
BEGIN
 IF session_user<>current_user OR current_user::regrole::oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
   OR current_setting('role',true) IS DISTINCT FROM 'none' OR NOT hookstride_data.versioned_mtls_pins_private()
   OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||workspace::text,0))
 THEN RAISE insufficient_privilege USING MESSAGE='versioned mTLS owner stage unavailable'; END IF;
 SELECT e.is_active INTO active_source FROM public.webhooks_endpoint e
 JOIN public.webhooks_project source ON source.id=e.project_id AND source.account_id=workspace
 JOIN public.destinations_endpointmtlscredential c ON c.endpoint_id=e.id
 JOIN hookstride_data.projects p ON p.id=source.id AND p.versioned_delivery_target_id=target
 WHERE source.id=tenant AND e.id=destination AND e.transport='http' AND c.required_at IS NOT NULL
   AND c.generation=stage_versioned_mtls_delivery.source_generation
   AND p.config_generation=stage_versioned_mtls_delivery.generation
   AND source.django_admission_epoch=p.delivery_authority_handoff_epoch
 FOR SHARE OF e,source,c,p NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='required mTLS source marker differs'; END IF;
 IF NOT active_source THEN
   PERFORM hookstride_data.versioned_mtls_tombstone(tenant,destination,workspace,source_generation);
   DELETE FROM hookstride_data.versioned_mtls_delivery_preparation WHERE project_id=tenant AND destination_id=destination;
   RETURN false;
 END IF;
 SELECT * INTO observed FROM hookstride_data.versioned_mtls_current_terms(tenant,destination,workspace,target,manifest,false);
 IF NOT FOUND THEN
   SELECT * INTO observed FROM hookstride_data.versioned_mtls_historical_terms(tenant,destination,workspace,target,manifest,NULL);
   historical_mode:=FOUND;
 END IF;
 usable:=FOUND AND sealed_blob IS NOT NULL AND octet_length(sealed_blob) BETWEEN 29 AND 262144
   AND expires_at IS NOT NULL AND expires_at>clock_timestamp() AND expires_at<=observed.authority_until
   AND source_generation=observed.source_generation AND (replay_policy IS NULL OR octet_length(replay_policy)=32);
 IF NOT usable OR NOT (
     (NOT historical_mode AND hookstride_data.versioned_mtls_delivery_current(tenant,destination))
     OR (historical_mode AND hookstride_data.versioned_mtls_delivery_funded_projection(tenant,destination,NULL))) THEN
   PERFORM hookstride_data.versioned_mtls_tombstone(tenant,destination,workspace,source_generation);
 END IF;
 INSERT INTO hookstride_data.versioned_mtls_delivery_preparation
  (project_id,destination_id,workspace_id,target_id,runtime_manifest_digest,config_generation,source_generation,
   authority_kind,authority_id,authority_binding,source_digest,sealed_blob,sealed_digest,expires_at,replay_policy,transaction_id,funded_only)
 VALUES(tenant,destination,workspace,target,manifest,generation,source_generation,
   CASE WHEN usable THEN observed.authority_kind END,CASE WHEN usable THEN observed.authority_id END,
   CASE WHEN usable THEN observed.authority_binding END,
   CASE WHEN usable THEN observed.source_digest END,CASE WHEN usable THEN sealed_blob ELSE ''::bytea END,
   CASE WHEN usable THEN sha256(sealed_blob) END,CASE WHEN usable THEN expires_at END,
   CASE WHEN usable THEN replay_policy END,pg_current_xact_id(),usable AND historical_mode)
 ON CONFLICT(project_id,destination_id) DO UPDATE SET config_generation=EXCLUDED.config_generation,
   source_generation=EXCLUDED.source_generation,authority_kind=EXCLUDED.authority_kind,authority_id=EXCLUDED.authority_id,authority_binding=EXCLUDED.authority_binding,
   source_digest=EXCLUDED.source_digest,sealed_blob=EXCLUDED.sealed_blob,sealed_digest=EXCLUDED.sealed_digest,
   expires_at=EXCLUDED.expires_at,replay_policy=EXCLUDED.replay_policy,transaction_id=EXCLUDED.transaction_id,funded_only=EXCLUDED.funded_only
 WHERE versioned_mtls_delivery_preparation.workspace_id=EXCLUDED.workspace_id
   AND versioned_mtls_delivery_preparation.target_id=EXCLUDED.target_id
   AND versioned_mtls_delivery_preparation.runtime_manifest_digest=EXCLUDED.runtime_manifest_digest;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS stage lineage differs'; END IF;
 RETURN usable;
END;
$stage$;
REVOKE ALL ON FUNCTION hookstride_data.stage_versioned_mtls_delivery(uuid,uuid,uuid,uuid,text,bigint,uuid,bytea,timestamptz,bytea) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.publish_versioned_mtls_delivery(
 expected_target uuid,manifest text,tenant uuid,expected_generation bigint)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $publish$
DECLARE p hookstride_data.projects%ROWTYPE; workspace uuid; prep record; observed record; deadline timestamptz; published integer:=0;
BEGIN
 deadline:=hookstride_data.versioned_mtls_publisher_pin(expected_target,manifest);
 SELECT b.workspace_id INTO workspace FROM hookstride_data.workspace_intake_projects b WHERE b.project_id=tenant;
 IF workspace IS NULL OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||workspace::text,0))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS scope busy'; END IF;
 SELECT * INTO p FROM hookstride_data.projects WHERE id=tenant AND active AND environment='production'
   AND versioned_delivery_target_id=expected_target AND versioned_billing_target_id=expected_target
   AND config_generation=expected_generation AND config_expires_at>clock_timestamp() FOR UPDATE NOWAIT;
 IF NOT FOUND OR NOT hookstride_data.versioned_delivery_configuration_fresh(tenant,false)
   OR p.delivery_authority_login=session_user::regrole::oid
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS configuration unavailable'; END IF;
 IF EXISTS(SELECT FROM hookstride_data.mtls_runtime_authority a
     WHERE a.project_id=tenant AND a.inbound_enabled)
   OR EXISTS(SELECT FROM public.destinations_inboundmtlscredential credential
     WHERE credential.project_id=tenant AND credential.account_id=workspace
       AND credential.environment='production' AND credential.revoked_at IS NULL
       AND credential.expires_at>clock_timestamp())
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned inbound mTLS authority requires separate projection'; END IF;
 deadline:=least(deadline,p.config_expires_at,clock_timestamp()+interval '90 seconds');
 -- Preserve exact role separation; inbound listener/writer is not enabled
 -- by outbound credential publication.
 INSERT INTO hookstride_data.mtls_runtime_authority(project_id,workspace_id,publisher_login,worker_login,
   listener_login,ingress_writer_login,inbound_enabled,outbound_enabled,expires_at)
 VALUES(tenant,workspace,session_user::regrole::oid,p.delivery_authority_login,NULL,NULL,false,true,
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
      session_user::regrole::oid,prep.expires_at,prep.funded_only)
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
REVOKE ALL ON FUNCTION hookstride_data.publish_versioned_mtls_delivery(uuid,text,uuid,bigint) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.guard_versioned_mtls_delivery_receipt()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $receipt$
DECLARE observed record; deadline timestamptz;
BEGIN
 deadline:=hookstride_data.versioned_mtls_publisher_pin(NEW.target_id,NEW.runtime_manifest_digest);
 IF NEW.funded_only THEN
   SELECT * INTO observed FROM hookstride_data.versioned_mtls_historical_terms(
     NEW.project_id,NEW.destination_id,NEW.workspace_id,NEW.target_id,NEW.runtime_manifest_digest,NULL);
 ELSE
   SELECT * INTO observed FROM hookstride_data.versioned_mtls_current_terms(
     NEW.project_id,NEW.destination_id,NEW.workspace_id,NEW.target_id,NEW.runtime_manifest_digest,true);
 END IF;
 IF NOT FOUND OR NEW.publisher_login<>session_user::regrole::oid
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
 deadline:=hookstride_data.versioned_mtls_publisher_pin(prep.target_id,prep.runtime_manifest_digest);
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

CREATE OR REPLACE FUNCTION hookstride_data.verify_versioned_mtls_delivery_claim(
 tenant uuid,workspace uuid,destination uuid,requested_generation uuid,
 requested_event uuid,requested_lease uuid,expected_config_digest bytea,expected_leaf text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $worker$
DECLARE expected record; actual_target uuid;
BEGIN
 IF current_setting('role',true) IS DISTINCT FROM 'none'
   OR expected_leaf IS NULL OR expected_leaf!~'^[a-f0-9]{64}$'
   OR expected_config_digest IS NULL OR octet_length(expected_config_digest)<>32
 THEN RETURN false; END IF;
 SELECT receipt.target_id,receipt.runtime_manifest_digest INTO expected
 FROM hookstride_data.versioned_mtls_delivery_receipt receipt
 JOIN hookstride_data.projects p ON p.id=receipt.project_id AND p.versioned_billing_target_id=receipt.target_id
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=receipt.workspace_id
 JOIN hookstride_data.delivery_outbox o ON o.scope_project=p.id AND o.scope_destination=receipt.destination_id
 JOIN hookstride_data.events e ON e.id=o.event_id AND e.project_id=p.id AND e.destination_id=receipt.destination_id
 JOIN hookstride_data.versioned_billing_role_commission c ON c.kind='replay_worker'
     AND c.login_oid=p.delivery_authority_login AND c.target_id=receipt.target_id
     AND c.runtime_manifest_digest=receipt.runtime_manifest_digest
 JOIN hookstride_data.compatible_delivery_logins worker ON worker.login_oid=p.delivery_authority_login
 WHERE receipt.project_id=tenant AND receipt.destination_id=destination AND receipt.workspace_id=workspace
   AND receipt.source_generation=requested_generation AND receipt.sealed_digest=expected_config_digest
   AND receipt.leaf_fingerprint=expected_leaf AND receipt.expires_at>clock_timestamp()
   AND c.commissioning_until>clock_timestamp() AND p.delivery_authority_login=session_user::regrole::oid
   AND p.delivery_authority_epoch::text=current_setting('hookstride.delivery_epoch',true)
   AND o.event_id=requested_event AND o.lease_token=requested_lease AND o.available_at>clock_timestamp()
   AND e.status='delivering'
 FOR SHARE OF receipt,p,b,o,e,c,worker NOWAIT;
 IF NOT FOUND OR NOT hookstride_data.versioned_mtls_delivery_funded_projection(tenant,destination,requested_event) THEN RETURN false; END IF;
 SELECT identity.target_id INTO actual_target FROM hookstride_data.versioned_billing_connection_identity() identity;
 RETURN actual_target=expected.target_id AND EXISTS(SELECT FROM pg_roles r WHERE r.oid=session_user::regrole::oid
     AND r.rolcanlogin AND NOT r.rolsuper AND NOT r.rolbypassrls AND NOT r.rolcreaterole
     AND NOT r.rolcreatedb AND NOT r.rolreplication
     AND (r.rolvaliduntil IS NULL OR r.rolvaliduntil>clock_timestamp())
     AND NOT pg_has_role(r.oid,(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data'),'MEMBER')
     AND NOT pg_has_role(r.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
     AND NOT pg_has_role(r.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
     AND NOT EXISTS(SELECT FROM pg_auth_members member WHERE member.member=r.oid OR member.roleid=r.oid))
   AND NOT has_function_privilege(session_user,
      'hookstride_data.verify_versioned_mtls_delivery_claim(uuid,uuid,uuid,uuid,uuid,uuid,bytea,text)','EXECUTE WITH GRANT OPTION')
   AND EXISTS(SELECT FROM hookstride_data.delivery_outbox o WHERE o.event_id=requested_event
      AND o.scope_project=tenant AND o.scope_destination=destination AND o.lease_token=requested_lease
      AND o.available_at>clock_timestamp());
EXCEPTION WHEN lock_not_available OR SQLSTATE 'HSB02' THEN RETURN false;
END;
$worker$;
REVOKE ALL ON FUNCTION hookstride_data.verify_versioned_mtls_delivery_claim(uuid,uuid,uuid,uuid,uuid,uuid,bytea,text) FROM PUBLIC;
