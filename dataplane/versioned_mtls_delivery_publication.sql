-- Review-only outbound mTLS projection for versioned paid Flex, Team and Custom workspaces.
-- Exact encrypted owner-prepared v4 material, independently authenticated
-- restricted publisher and source-current leaf/contract proof at admission
-- and the actual worker verification. No role, CA, DNS or listener install.
ALTER TABLE hookstride_data.versioned_billing_role_commission
 DROP CONSTRAINT versioned_billing_role_commission_kind_check;
ALTER TABLE hookstride_data.versioned_billing_role_commission
 ADD CONSTRAINT versioned_billing_role_commission_kind_check
 CHECK(kind IN('outbound','inbound','event_scope','custom_scope','replay_worker','replay_publisher',
               'polling_runtime','polling_publisher','polling_control','inbound_scope','mtls_publisher'));

CREATE TABLE hookstride_data.versioned_mtls_delivery_preparation(
 project_id uuid NOT NULL,
 destination_id uuid NOT NULL,
 workspace_id uuid NOT NULL,
 target_id uuid NOT NULL,
 runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest~'^[a-f0-9]{64}$'),
 config_generation bigint NOT NULL CHECK(config_generation>0),
 source_generation uuid NOT NULL,
 authority_kind text,
 authority_id uuid,
 authority_binding text,
 source_digest bytea,
 sealed_blob bytea NOT NULL DEFAULT ''::bytea,
 sealed_digest bytea,
 expires_at timestamptz,
 replay_policy bytea,
 transaction_id xid8 NOT NULL DEFAULT pg_current_xact_id(),
 PRIMARY KEY(project_id,destination_id),
 CHECK((octet_length(sealed_blob)=0 AND num_nonnulls(authority_kind,authority_id,authority_binding,source_digest,sealed_digest,expires_at,replay_policy)=0)
 OR (octet_length(sealed_blob) BETWEEN 29 AND 262144 AND authority_kind IN ('custom','paid_purchase','legacy_flex') AND authority_id IS NOT NULL AND authority_binding IS NOT NULL
   AND octet_length(source_digest)=32 AND sealed_digest=sha256(sealed_blob)
   AND expires_at IS NOT NULL AND isfinite(expires_at)
   AND (replay_policy IS NULL OR octet_length(replay_policy)=32)))
);
CREATE TABLE hookstride_data.versioned_mtls_delivery_receipt(
 project_id uuid NOT NULL,
 destination_id uuid NOT NULL,
 workspace_id uuid NOT NULL,
 target_id uuid NOT NULL,
 runtime_manifest_digest text NOT NULL CHECK(runtime_manifest_digest~'^[a-f0-9]{64}$'),
 source_generation uuid NOT NULL,
 authority_kind text NOT NULL CHECK(authority_kind IN ('custom','paid_purchase','legacy_flex')),
 authority_id uuid NOT NULL,
 authority_binding text NOT NULL,
 source_digest bytea NOT NULL CHECK(octet_length(source_digest)=32),
 leaf_fingerprint text NOT NULL CHECK(leaf_fingerprint~'^[a-f0-9]{64}$'),
 sealed_digest bytea NOT NULL CHECK(octet_length(sealed_digest)=32),
 publisher_login oid NOT NULL,
 expires_at timestamptz NOT NULL CHECK(isfinite(expires_at)),
 PRIMARY KEY(project_id,destination_id)
);
REVOKE ALL ON TABLE hookstride_data.versioned_mtls_delivery_preparation,
 hookstride_data.versioned_mtls_delivery_receipt FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_mtls_pins_private()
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
   'hookstride_data.mtls_runtime_authority'::regclass::oid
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

CREATE FUNCTION hookstride_data.versioned_mtls_publisher_pin(target uuid,manifest text)
RETURNS timestamptz LANGUAGE plpgsql SET search_path=pg_catalog AS $role$
DECLARE pin hookstride_data.versioned_billing_role_commission%ROWTYPE; actual_target uuid;
BEGIN
 SELECT * INTO pin FROM hookstride_data.versioned_billing_role_commission c
 WHERE c.kind='mtls_publisher' AND c.login_oid=session_user::regrole::oid
   AND c.target_id=target AND c.runtime_manifest_digest=manifest
   AND c.commissioning_until>clock_timestamp() FOR SHARE NOWAIT;
 IF NOT FOUND OR current_setting('role',true) IS DISTINCT FROM 'none'
   OR NOT hookstride_data.versioned_mtls_pins_private()
   OR NOT hookstride_data.versioned_billing_exact_role(pin.login_oid,ARRAY[
      to_regprocedure('hookstride_data.publish_versioned_mtls_delivery(uuid,text,uuid,bigint)')::oid,
      to_regprocedure('hookstride_data.versioned_billing_connection_identity()')::oid])
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS publisher unavailable'; END IF;
 SELECT identity.target_id INTO actual_target FROM hookstride_data.versioned_billing_connection_identity() identity;
 IF actual_target IS DISTINCT FROM target THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned mTLS publisher target differs'; END IF;
 RETURN pin.commissioning_until;
END;
$role$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_publisher_pin(uuid,text) FROM PUBLIC;

-- Current paid entitlement comes from the exact source family: a Custom
-- agreement, an independently verified versioned Flex/Team purchase, or the
-- separately reconciled original Flex reservation and its legacy security
-- epoch. No family may manufacture an enterprise contract or legacy grant.
CREATE FUNCTION hookstride_data.versioned_mtls_paid_scope(
 tenant uuid,workspace uuid,target uuid,manifest text,require_current_roster boolean)
RETURNS TABLE(authority_kind text,authority_id uuid,authority_binding text,authority_until timestamptz)
LANGUAGE plpgsql SET search_path=pg_catalog AS $paid$
DECLARE custom_present boolean; event_present boolean; event_count integer;
BEGIN
 IF NOT EXISTS(SELECT FROM hookstride_data.workspace_escrow_authority a
   WHERE a.singleton AND a.id=target FOR SHARE NOWAIT)
   OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grants g
     WHERE g.workspace_id=workspace AND g.sealed_at IS NULL)
 THEN RETURN; END IF;
 SELECT EXISTS(SELECT FROM hookstride_data.custom_period_grants g
   WHERE g.workspace_id=workspace AND g.sealed_at IS NULL) INTO custom_present;
 SELECT count(*) INTO event_count FROM (
   SELECT 1 FROM hookstride_data.event_plan_meter_lots g
   WHERE g.workspace_id=workspace AND g.sealed_at IS NULL LIMIT 65) scope;
 event_present:=event_count>0;
 IF event_count>64 OR (custom_present AND event_present) THEN RETURN; END IF;
 IF custom_present THEN
   RETURN QUERY SELECT 'custom'::text,g.period_id,g.contract_id::text,
     least(g.authority_until,g.ends_at,c.valid_until)
   FROM hookstride_data.custom_period_grants g
   JOIN public.billing_workspaceenterprisecontract c ON c.id=g.contract_id AND c.workspace_id=g.workspace_id
   WHERE g.workspace_id=workspace AND g.target_id=target AND g.runtime_manifest_digest=manifest
     AND g.published_at=g.starts_at AND g.sealed_at IS NULL AND g.authority_until>clock_timestamp()
     AND c.status='approved' AND c.approved_at<=clock_timestamp()
     AND c.valid_from<=clock_timestamp() AND c.valid_until>clock_timestamp()
     AND hookstride_data.custom_scope_paid_source(g.period_id,g.workspace_id,g.target_id,g.runtime_manifest_digest)
     AND (NOT require_current_roster OR (
       EXISTS(SELECT FROM hookstride_data.custom_period_current_projects cp
          WHERE cp.period_id=g.period_id AND cp.workspace_id=g.workspace_id AND cp.project_id=tenant)
       AND (SELECT array_agg(cp.project_id ORDER BY cp.project_id)
         FROM hookstride_data.custom_period_current_projects cp
         WHERE cp.period_id=g.period_id AND cp.workspace_id=g.workspace_id)
         =hookstride_data.custom_exact_active_roster(g.workspace_id,g.period_id)))
   FOR SHARE OF g,c NOWAIT;
   RETURN;
 END IF;
 IF event_present THEN
   RETURN QUERY SELECT 'paid_purchase'::text,l.purchase_id,l.activation_digest,
     least(l.authority_until,coalesce(l.period_ends_at,'infinity'::timestamptz))
   FROM hookstride_data.event_plan_meter_lots l
   WHERE l.workspace_id=workspace AND l.target_id=target AND l.runtime_manifest_digest=manifest
     AND l.kind IN('flex','team') AND l.policy='payload-64kib-v1' AND l.purchase_id IS NOT NULL
     AND l.sealed_at IS NULL AND l.published_at=l.activated_at AND l.activated_at<=clock_timestamp()
     AND l.authority_until>clock_timestamp()
     AND (l.period_ends_at IS NULL OR l.period_ends_at>clock_timestamp())
     AND hookstride_data.event_plan_meter_source_matches(l)
     AND (NOT require_current_roster OR (
       EXISTS(SELECT FROM hookstride_data.event_plan_meter_current_projects cp
         WHERE cp.lot_id=l.lot_id AND cp.workspace_id=l.workspace_id AND cp.project_id=tenant)
       AND hookstride_data.event_plan_meter_current_scope_matches(l.lot_id,l.workspace_id,l.target_id)))
   ORDER BY l.lot_id LIMIT 65 FOR SHARE OF l NOWAIT;
   RETURN QUERY SELECT 'legacy_flex'::text,l.source_reservation_id,
     sub.id::text||':'||epoch.epoch::text,
     least(l.authority_until,coalesce(sub.current_period_end,'infinity'::timestamptz))
   FROM hookstride_data.event_plan_meter_lots l
   JOIN public.billing_eventplanlegacyreservation reservation ON reservation.id=l.source_reservation_id
     AND reservation.workspace_id=l.workspace_id
   JOIN public.controlplane_projectsubscription sub ON sub.id=reservation.subscription_id
   JOIN public.controlplane_projectsubscriptionsecurityepoch epoch ON epoch.subscription_id=sub.id
   WHERE l.workspace_id=workspace AND l.target_id=target AND l.runtime_manifest_digest=manifest
     AND l.kind='flex' AND l.policy='event-v1' AND l.source_reservation_id IS NOT NULL
     AND l.sealed_at IS NULL AND l.published_at=l.activated_at AND l.activated_at<=clock_timestamp()
     AND l.authority_until>clock_timestamp()
     AND sub.plan_code='flex' AND sub.status='active' AND sub.provider IN('direct','manual')
     AND (sub.current_period_end IS NULL OR sub.current_period_end>clock_timestamp())
     AND hookstride_data.event_plan_meter_source_matches(l)
     AND (NOT require_current_roster OR (
       EXISTS(SELECT FROM hookstride_data.event_plan_meter_current_projects cp
         WHERE cp.lot_id=l.lot_id AND cp.workspace_id=l.workspace_id AND cp.project_id=tenant)
       AND hookstride_data.event_plan_meter_current_scope_matches(l.lot_id,l.workspace_id,l.target_id)))
   ORDER BY l.lot_id LIMIT 65 FOR SHARE OF l,reservation,sub,epoch NOWAIT;
 END IF;
END;
$paid$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_paid_scope(uuid,uuid,uuid,text,boolean) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_mtls_workspace_until(workspace uuid,target uuid,manifest text)
RETURNS timestamptz LANGUAGE plpgsql SET search_path=pg_catalog AS $paid$
DECLARE deadline timestamptz; observed_count integer;
BEGIN
 SELECT min(scope.authority_until),count(*) INTO deadline,observed_count
 FROM hookstride_data.versioned_mtls_paid_scope(NULL,workspace,target,manifest,false) scope;
 IF observed_count>64 THEN RETURN NULL; END IF;
 RETURN deadline;
END;
$paid$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_workspace_until(uuid,uuid,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_mtls_current_terms(
 tenant uuid,destination uuid,workspace uuid,target uuid,manifest text,require_current_roster boolean)
RETURNS TABLE(authority_kind text,authority_id uuid,authority_binding text,
 source_generation uuid,source_digest bytea,leaf_fingerprint text,authority_until timestamptz)
LANGUAGE plpgsql SET search_path=pg_catalog SET TimeZone='UTC' AS $terms$
DECLARE leaf record; paid record; deadline timestamptz;
BEGIN
 SELECT e.id,e.url,c.generation,c.enterprise_contract_id,c.paid_subscription_id,c.paid_security_epoch,
        c.versioned_purchase_id,c.versioned_activation_digest,c.certificate_fingerprint,c.receiver_url_digest,
        c.valid_from,c.valid_until,c.revoked_at,c.required_at,c.credential_ciphertext,p.config_expires_at,
        p.versioned_billing_target_id
 INTO leaf FROM public.webhooks_project source
 JOIN public.webhooks_account a ON a.id=source.account_id
 JOIN public.webhooks_endpoint e ON e.project_id=source.id AND e.id=destination
 JOIN public.destinations_endpointmtlscredential c ON c.endpoint_id=e.id
 JOIN hookstride_data.projects p ON p.id=source.id
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=source.account_id
 WHERE source.id=tenant AND source.account_id=workspace AND source.is_active AND a.is_active
   AND source.environment='production' AND p.active AND p.environment='production'
   AND p.versioned_delivery_target_id=target AND p.config_expires_at>clock_timestamp()
   AND source.django_admission_epoch=p.delivery_authority_handoff_epoch
   AND e.is_active AND e.transport='http' AND c.required_at IS NOT NULL
   AND c.revoked_at IS NULL AND c.valid_from<=clock_timestamp() AND c.valid_until>clock_timestamp()
   AND c.credential_ciphertext<>'' AND c.certificate_fingerprint~'^[a-f0-9]{64}$'
   AND c.receiver_url_digest=encode(sha256(convert_to(e.url,'UTF8')),'hex')
 FOR SHARE OF source,a,e,c,p,b NOWAIT;
 IF NOT FOUND OR (require_current_roster AND leaf.versioned_billing_target_id IS DISTINCT FROM target)
 THEN RETURN; END IF;
 SELECT * INTO STRICT paid FROM hookstride_data.versioned_mtls_paid_scope(
   tenant,workspace,target,manifest,require_current_roster) scope
 WHERE (scope.authority_kind='custom' AND scope.authority_binding=leaf.enterprise_contract_id::text
           AND leaf.paid_subscription_id IS NULL AND leaf.paid_security_epoch IS NULL
           AND leaf.versioned_purchase_id IS NULL AND leaf.versioned_activation_digest IS NULL)
    OR (scope.authority_kind='paid_purchase' AND scope.authority_id=leaf.versioned_purchase_id
           AND scope.authority_binding=leaf.versioned_activation_digest
           AND leaf.enterprise_contract_id IS NULL AND leaf.paid_subscription_id IS NULL
           AND leaf.paid_security_epoch IS NULL)
    OR (scope.authority_kind='legacy_flex'
           AND scope.authority_binding=leaf.paid_subscription_id::text||':'||leaf.paid_security_epoch::text
           AND leaf.enterprise_contract_id IS NULL
           AND leaf.versioned_purchase_id IS NULL AND leaf.versioned_activation_digest IS NULL);

 deadline:=least(paid.authority_until,leaf.valid_until,leaf.config_expires_at,clock_timestamp()+interval '5 minutes');
 IF deadline<=clock_timestamp() THEN RETURN; END IF;
 RETURN QUERY SELECT paid.authority_kind,paid.authority_id,paid.authority_binding,leaf.generation,
   sha256(convert_to(jsonb_build_object('workspace',workspace,'project',tenant,'destination',destination,
       'authority_kind',paid.authority_kind,'authority_id',paid.authority_id,'authority_binding',paid.authority_binding,
       'generation',leaf.generation,'leaf_fingerprint',leaf.certificate_fingerprint,
       'receiver_url_digest',leaf.receiver_url_digest,'valid_from',leaf.valid_from,'valid_until',leaf.valid_until,
       'required_at',leaf.required_at,'source_ciphertext_sha256',encode(sha256(convert_to(leaf.credential_ciphertext,'UTF8')),'hex'))::text,'UTF8')),
   leaf.certificate_fingerprint::text,deadline;
EXCEPTION WHEN no_data_found OR too_many_rows THEN RETURN;
END;
$terms$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_current_terms(uuid,uuid,uuid,uuid,text,boolean) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_mtls_delivery_current(tenant uuid,destination uuid)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $current$
DECLARE receipt hookstride_data.versioned_mtls_delivery_receipt%ROWTYPE; observed record;
BEGIN
 IF NOT hookstride_data.versioned_mtls_pins_private() THEN RETURN false; END IF;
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
 IF NOT FOUND THEN RETURN false; END IF;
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

CREATE FUNCTION hookstride_data.versioned_mtls_tombstone(tenant uuid,destination uuid,workspace uuid,source_generation uuid)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $fence$
BEGIN
 UPDATE hookstride_data.destinations SET active=false WHERE project_id=tenant AND id=destination AND transport='http';
 IF NOT FOUND THEN RETURN; END IF;
 INSERT INTO hookstride_data.destination_delivery(project_id,destination_id,config,expires_at,mtls_required,
   mtls_workspace,mtls_generation,mtls_projection_nonce,mtls_expires_at)
 VALUES(tenant,destination,''::bytea,statement_timestamp(),true,workspace,source_generation,gen_random_uuid(),NULL)
 ON CONFLICT(project_id,destination_id) DO UPDATE SET config=''::bytea,expires_at=statement_timestamp(),mtls_required=true,
   mtls_workspace=workspace,mtls_generation=source_generation,mtls_projection_nonce=gen_random_uuid(),mtls_expires_at=NULL,
   auto_replay_policy=NULL,auto_replay_config_digest=NULL,auto_replay_activated_at=NULL
 WHERE NOT destination_delivery.mtls_required OR destination_delivery.mtls_workspace=workspace;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='required mTLS destination scope differs'; END IF;
END;
$fence$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_mtls_tombstone(uuid,uuid,uuid,uuid) FROM PUBLIC;

-- Called only by the owner inside the independently verified source/target
-- project transaction. Ciphertext is generated by the trusted source
-- credential projector; it is never exposed to the restricted publisher.
CREATE FUNCTION hookstride_data.stage_versioned_mtls_delivery(
 tenant uuid,destination uuid,workspace uuid,target uuid,manifest text,generation bigint,
 source_generation uuid,sealed_blob bytea,expires_at timestamptz,replay_policy bytea)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $stage$
DECLARE observed record; active_source boolean; usable boolean;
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
 usable:=FOUND AND sealed_blob IS NOT NULL AND octet_length(sealed_blob) BETWEEN 29 AND 262144
   AND expires_at IS NOT NULL AND expires_at>clock_timestamp() AND expires_at<=observed.authority_until
   AND source_generation=observed.source_generation AND (replay_policy IS NULL OR octet_length(replay_policy)=32);
 IF NOT usable OR NOT hookstride_data.versioned_mtls_delivery_current(tenant,destination) THEN
   PERFORM hookstride_data.versioned_mtls_tombstone(tenant,destination,workspace,source_generation);
 END IF;
 INSERT INTO hookstride_data.versioned_mtls_delivery_preparation
  (project_id,destination_id,workspace_id,target_id,runtime_manifest_digest,config_generation,source_generation,
   authority_kind,authority_id,authority_binding,source_digest,sealed_blob,sealed_digest,expires_at,replay_policy,transaction_id)
 VALUES(tenant,destination,workspace,target,manifest,generation,source_generation,
   CASE WHEN usable THEN observed.authority_kind END,CASE WHEN usable THEN observed.authority_id END,
   CASE WHEN usable THEN observed.authority_binding END,
   CASE WHEN usable THEN observed.source_digest END,CASE WHEN usable THEN sealed_blob ELSE ''::bytea END,
   CASE WHEN usable THEN sha256(sealed_blob) END,CASE WHEN usable THEN expires_at END,
   CASE WHEN usable THEN replay_policy END,pg_current_xact_id())
 ON CONFLICT(project_id,destination_id) DO UPDATE SET config_generation=EXCLUDED.config_generation,
   source_generation=EXCLUDED.source_generation,authority_kind=EXCLUDED.authority_kind,authority_id=EXCLUDED.authority_id,authority_binding=EXCLUDED.authority_binding,
   source_digest=EXCLUDED.source_digest,sealed_blob=EXCLUDED.sealed_blob,sealed_digest=EXCLUDED.sealed_digest,
   expires_at=EXCLUDED.expires_at,replay_policy=EXCLUDED.replay_policy,transaction_id=EXCLUDED.transaction_id
 WHERE versioned_mtls_delivery_preparation.workspace_id=EXCLUDED.workspace_id
   AND versioned_mtls_delivery_preparation.target_id=EXCLUDED.target_id
   AND versioned_mtls_delivery_preparation.runtime_manifest_digest=EXCLUDED.runtime_manifest_digest;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='mTLS stage lineage differs'; END IF;
 RETURN usable;
END;
$stage$;
REVOKE ALL ON FUNCTION hookstride_data.stage_versioned_mtls_delivery(uuid,uuid,uuid,uuid,text,bigint,uuid,bytea,timestamptz,bytea) FROM PUBLIC;

CREATE FUNCTION hookstride_data.publish_versioned_mtls_delivery(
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
   SELECT * INTO observed FROM hookstride_data.versioned_mtls_current_terms(
     tenant,prep.destination_id,workspace,expected_target,manifest,true);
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
      session_user::regrole::oid,prep.expires_at)
   ON CONFLICT(project_id,destination_id) DO UPDATE SET source_generation=EXCLUDED.source_generation,
     authority_kind=EXCLUDED.authority_kind,authority_id=EXCLUDED.authority_id,authority_binding=EXCLUDED.authority_binding,source_digest=EXCLUDED.source_digest,
     leaf_fingerprint=EXCLUDED.leaf_fingerprint,sealed_digest=EXCLUDED.sealed_digest,
     publisher_login=EXCLUDED.publisher_login,expires_at=EXCLUDED.expires_at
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

CREATE FUNCTION hookstride_data.guard_versioned_mtls_delivery_receipt()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $receipt$
DECLARE observed record; deadline timestamptz;
BEGIN
 deadline:=hookstride_data.versioned_mtls_publisher_pin(NEW.target_id,NEW.runtime_manifest_digest);
 SELECT * INTO observed FROM hookstride_data.versioned_mtls_current_terms(
   NEW.project_id,NEW.destination_id,NEW.workspace_id,NEW.target_id,NEW.runtime_manifest_digest,true);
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
   AND prep.authority_binding=NEW.authority_binding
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
CREATE TRIGGER versioned_mtls_delivery_receipt_guard BEFORE INSERT OR UPDATE
 ON hookstride_data.versioned_mtls_delivery_receipt FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_versioned_mtls_delivery_receipt();

-- Normal versioned event insertion and Held->funded transition require the
-- actual current required mTLS source credential. No new budget is admitted
-- while a protected credential is unavailable or revoked. Ordinary already
-- funded retries keep their existing event ID; the worker rechecks before
-- wire and never uses ordinary HTTP for a sticky mTLS destination.
CREATE FUNCTION hookstride_data.guard_versioned_mtls_event_admission()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $admit$
BEGIN
 IF TG_OP='UPDATE' AND NOT(OLD.status='held_for_credits' AND NEW.status='pending') THEN RETURN NEW; END IF;
 IF NOT EXISTS(SELECT FROM hookstride_data.projects p WHERE p.id=NEW.project_id
    AND (p.versioned_billing_target_id IS NOT NULL OR p.versioned_delivery_target_id IS NOT NULL))
 THEN RETURN NEW; END IF;
 IF (EXISTS(SELECT FROM public.destinations_endpointmtlscredential c
         JOIN public.webhooks_endpoint e ON e.id=c.endpoint_id
         WHERE e.project_id=NEW.project_id AND e.id=NEW.destination_id AND c.required_at IS NOT NULL)
     OR EXISTS(SELECT FROM hookstride_data.destination_delivery m
         WHERE m.project_id=NEW.project_id AND m.destination_id=NEW.destination_id AND m.mtls_required))
   AND NOT hookstride_data.versioned_mtls_delivery_current(NEW.project_id,NEW.destination_id)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='required versioned mTLS destination unavailable'; END IF;
 RETURN NEW;
END;
$admit$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_mtls_event_admission() FROM PUBLIC;
CREATE TRIGGER versioned_mtls_event_admission_guard BEFORE INSERT OR UPDATE OF status
 ON hookstride_data.events FOR EACH ROW EXECUTE FUNCTION hookstride_data.guard_versioned_mtls_event_admission();

-- Existing exact worker scope + independent live source leaf. The Go worker
-- passes the actual decoded/validated v4 client leaf fingerprint, not a
-- caller-selected project key. Older 7-argument verifiers cannot authorize
-- a versioned route.
CREATE FUNCTION hookstride_data.verify_versioned_mtls_delivery_claim(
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
 IF NOT FOUND OR NOT hookstride_data.versioned_mtls_delivery_current(tenant,destination) THEN RETURN false; END IF;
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

-- Extend only the required mTLS markers in the already-reviewed source/
-- target project receipt; ordinary projects retain identical digest material.
CREATE OR REPLACE FUNCTION hookstride_data.versioned_delivery_source_fingerprint(tenant uuid)
RETURNS bytea LANGUAGE plpgsql SET search_path=pg_catalog SET TimeZone='UTC' AS $source$
DECLARE snapshot jsonb;
BEGIN
 PERFORM 1 FROM public.webhooks_apikey WHERE project_id=tenant FOR SHARE NOWAIT;
 PERFORM 1 FROM public.webhooks_endpoint WHERE project_id=tenant FOR SHARE NOWAIT;
 PERFORM 1 FROM public.destinations_endpointmtlscredential c
   JOIN public.webhooks_endpoint e ON e.id=c.endpoint_id WHERE e.project_id=tenant FOR SHARE OF c NOWAIT;
 PERFORM 1 FROM public.ingress_incomingsource WHERE project_id=tenant FOR SHARE NOWAIT;
 PERFORM 1 FROM public.ingress_eventroute r JOIN public.ingress_incomingsource s ON s.id=r.source_id
   WHERE s.project_id=tenant FOR SHARE OF r NOWAIT;
 PERFORM 1 FROM public.ingress_endpointdeliverycontract c
   JOIN public.webhooks_endpoint e ON e.id=c.endpoint_id WHERE e.project_id=tenant FOR SHARE OF c NOWAIT;
 SELECT jsonb_build_object(
   'keys',(SELECT coalesce(jsonb_agg(jsonb_build_object('id',k.id,'digest',k.key_hash,'scopes',k.scopes,
           'active',k.is_active,'expiry',k.expires_at,'revoked',k.revoked_at) ORDER BY k.id),'[]')
           FROM public.webhooks_apikey k WHERE k.project_id=tenant),
   'destinations',(SELECT coalesce(jsonb_agg(to_jsonb(e) ORDER BY e.id),'[]')
           FROM public.webhooks_endpoint e WHERE e.project_id=tenant),
   'sources',(SELECT coalesce(jsonb_agg(to_jsonb(s) ORDER BY s.id),'[]')
           FROM public.ingress_incomingsource s WHERE s.project_id=tenant),
   'routes',(SELECT coalesce(jsonb_agg(to_jsonb(r) ORDER BY r.id),'[]')
           FROM public.ingress_eventroute r JOIN public.ingress_incomingsource s ON s.id=r.source_id
           WHERE s.project_id=tenant),
   'contracts',(SELECT coalesce(jsonb_agg(to_jsonb(c) ORDER BY c.endpoint_id),'[]')
           FROM public.ingress_endpointdeliverycontract c JOIN public.webhooks_endpoint e ON e.id=c.endpoint_id
           WHERE e.project_id=tenant)) INTO snapshot;
 IF EXISTS(SELECT FROM public.destinations_endpointmtlscredential c JOIN public.webhooks_endpoint e
      ON e.id=c.endpoint_id WHERE e.project_id=tenant AND c.required_at IS NOT NULL) THEN
   snapshot:=snapshot||jsonb_build_object('mtls_required',(SELECT coalesce(jsonb_agg(
     jsonb_build_array(c.endpoint_id,c.generation,c.required_at) ORDER BY c.endpoint_id),'[]')
     FROM public.destinations_endpointmtlscredential c JOIN public.webhooks_endpoint e ON e.id=c.endpoint_id
     WHERE e.project_id=tenant AND c.required_at IS NOT NULL));
 END IF;
 RETURN sha256(convert_to(snapshot::text,'UTF8'));
END;
$source$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_delivery_source_fingerprint(uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.versioned_delivery_target_snapshot(tenant uuid)
RETURNS TABLE(target_digest bytea,delivery_hashes jsonb,inbound_hashes jsonb)
LANGUAGE plpgsql SET search_path=pg_catalog SET TimeZone='UTC' AS $target$
DECLARE keys jsonb; snapshot jsonb;
BEGIN
 -- Source and target scopes must match exactly, including explicit key
 -- domain separation and bounded expiry. No extra or foreign active key.
 IF EXISTS(SELECT FROM public.webhooks_apikey k
     WHERE k.project_id=tenant AND k.is_active AND k.revoked_at IS NULL
       AND (k.key_hash !~ '^[a-f0-9]{64}$' OR NOT EXISTS(
       SELECT FROM hookstride_data.api_keys g WHERE g.project_id=tenant AND g.revoked_at IS NULL
         AND g.digest=CASE WHEN k.scopes IS NULL THEN decode(k.key_hash,'hex')
             ELSE sha256(convert_to('hookstride:scoped-event-key:v1','UTF8')||decode('00','hex')||decode(k.key_hash,'hex')) END
         AND to_jsonb(g.scopes) IS NOT DISTINCT FROM k.scopes
         AND ((k.scopes IS NULL AND g.expires_at IS NOT DISTINCT FROM k.expires_at)
           OR (k.scopes IS NOT NULL AND k.expires_at IS NOT NULL AND g.expires_at<=k.expires_at
             AND (g.expires_at>clock_timestamp() OR g.expires_at=k.expires_at)
             AND g.expires_at<=clock_timestamp()+interval '2 minutes')))))
 OR (SELECT count(*) FROM hookstride_data.api_keys WHERE project_id=tenant AND revoked_at IS NULL)
      <>(SELECT count(*) FROM public.webhooks_apikey WHERE project_id=tenant AND is_active AND revoked_at IS NULL)
 OR EXISTS(SELECT FROM public.webhooks_endpoint e WHERE e.project_id=tenant AND e.is_active AND e.transport='http'
       AND NOT EXISTS(SELECT FROM public.destinations_endpointmtlscredential required
          WHERE required.endpoint_id=e.id AND required.required_at IS NOT NULL)
       AND NOT EXISTS(SELECT FROM hookstride_data.destinations d
         JOIN hookstride_data.destination_delivery m ON (m.project_id,m.destination_id)=(d.project_id,d.id)
         WHERE d.project_id=tenant AND d.id=e.id AND d.active AND d.transport='http'
           AND d.name=e.name AND NOT m.mtls_required AND octet_length(m.config)>0 AND m.expires_at>clock_timestamp()))
 OR EXISTS(SELECT FROM public.webhooks_endpoint e JOIN public.destinations_endpointmtlscredential required
       ON required.endpoint_id=e.id AND required.required_at IS NOT NULL
       JOIN public.webhooks_project source ON source.id=e.project_id
       WHERE e.project_id=tenant AND e.is_active AND e.transport='http'
         AND NOT EXISTS(SELECT FROM hookstride_data.destinations d JOIN hookstride_data.destination_delivery m
           ON m.project_id=d.project_id AND m.destination_id=d.id
           WHERE d.project_id=tenant AND d.id=e.id AND d.transport='http' AND d.name=e.name
             AND m.mtls_required AND m.mtls_workspace=source.account_id AND m.mtls_generation=required.generation))
 OR EXISTS(SELECT FROM hookstride_data.destinations d WHERE d.project_id=tenant AND d.active AND d.transport='http'
       AND NOT EXISTS(SELECT FROM public.webhooks_endpoint e WHERE e.project_id=tenant AND e.id=d.id
          AND e.is_active AND e.transport='http'))
 OR EXISTS(SELECT FROM public.ingress_incomingsource s WHERE s.project_id=tenant AND s.is_active
      AND NOT EXISTS(SELECT FROM hookstride_data.inbound_source_configs c
        WHERE c.project_id=tenant AND c.id=s.id AND c.control_revision=s.updated_at
           AND octet_length(c.config)>0 AND c.expires_at>clock_timestamp()))
 OR EXISTS(SELECT FROM hookstride_data.inbound_source_configs c WHERE c.project_id=tenant AND c.expires_at>clock_timestamp()
       AND octet_length(c.config)>0 AND NOT EXISTS(SELECT FROM public.ingress_incomingsource s
          WHERE s.project_id=tenant AND s.id=c.id AND s.is_active AND s.updated_at=c.control_revision))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned delivery source configuration differs'; END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object('digest',encode(digest,'hex'),'scopes',scopes,
            'expiry',expires_at) ORDER BY digest),'[]') INTO keys
 FROM hookstride_data.api_keys WHERE project_id=tenant AND revoked_at IS NULL;
 SELECT coalesce(jsonb_object_agg(m.destination_id::text,encode(sha256(m.config),'hex')),'{}')
 INTO delivery_hashes FROM hookstride_data.destination_delivery m
 JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(m.project_id,m.destination_id)
 WHERE m.project_id=tenant AND d.active AND d.transport='http' AND NOT m.mtls_required;
 SELECT coalesce(jsonb_object_agg(c.id::text,encode(sha256(c.config),'hex')),'{}')
 INTO inbound_hashes FROM hookstride_data.inbound_source_configs c
 WHERE c.project_id=tenant AND c.expires_at>clock_timestamp() AND octet_length(c.config)>0;
 snapshot:=jsonb_build_object('keys',keys,'delivery',delivery_hashes,'inbound',inbound_hashes,
    'http_expiry',(SELECT coalesce(jsonb_agg(jsonb_build_array(m.destination_id,m.expires_at)
                        ORDER BY m.destination_id),'[]')
       FROM hookstride_data.destination_delivery m JOIN hookstride_data.destinations d
         ON (d.project_id,d.id)=(m.project_id,m.destination_id)
       WHERE m.project_id=tenant AND d.active AND d.transport='http' AND NOT m.mtls_required),
    'inbound_expiry',(SELECT coalesce(jsonb_agg(jsonb_build_array(c.id,c.expires_at,c.control_revision)
                           ORDER BY c.id),'[]') FROM hookstride_data.inbound_source_configs c
       WHERE c.project_id=tenant AND c.expires_at>clock_timestamp() AND octet_length(c.config)>0));
 IF EXISTS(SELECT FROM public.destinations_endpointmtlscredential c JOIN public.webhooks_endpoint e
    ON e.id=c.endpoint_id WHERE e.project_id=tenant AND c.required_at IS NOT NULL AND e.is_active) THEN
   snapshot:=snapshot||jsonb_build_object('mtls_markers',(SELECT coalesce(jsonb_agg(
     jsonb_build_array(m.destination_id,m.mtls_generation,m.mtls_workspace) ORDER BY m.destination_id),'[]')
     FROM hookstride_data.destination_delivery m JOIN public.webhooks_endpoint e ON e.id=m.destination_id
       AND e.project_id=m.project_id
     JOIN public.destinations_endpointmtlscredential c ON c.endpoint_id=e.id AND c.required_at IS NOT NULL
     WHERE m.project_id=tenant AND m.mtls_required AND e.is_active));
 END IF;
 target_digest:=sha256(convert_to(snapshot::text,'UTF8'));
 RETURN NEXT;
END;
$target$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_delivery_target_snapshot(uuid) FROM PUBLIC;


-- Preserve the existing verifier for genuine legacy lineage only.
CREATE OR REPLACE FUNCTION hookstride_data.verify_mtls_delivery_claim(
    target_project uuid,target_workspace uuid,target_destination uuid,binding_generation uuid,
    target_event uuid,lease uuid,config_digest bytea
) RETURNS boolean LANGUAGE sql SECURITY DEFINER STABLE SET search_path TO pg_catalog AS $function$
    SELECT EXISTS(
        SELECT 1 FROM hookstride_data.delivery_outbox o
        JOIN hookstride_data.destinations d ON d.id=o.scope_destination AND d.project_id=o.scope_project
        JOIN hookstride_data.projects p ON p.id=d.project_id
        JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
        JOIN hookstride_data.destination_delivery m ON m.project_id=d.project_id AND m.destination_id=d.id
        JOIN hookstride_data.mtls_runtime_authority a ON a.project_id=p.id AND a.workspace_id=w.workspace_id
        WHERE p.id=target_project AND d.id=target_destination AND w.workspace_id=target_workspace
            AND p.environment='production' AND p.active AND p.config_expires_at>statement_timestamp()
            AND p.versioned_billing_target_id IS NULL AND p.versioned_delivery_target_id IS NULL
            AND a.worker_login=to_regrole(session_user)::oid AND a.outbound_enabled
            AND a.expires_at>statement_timestamp()
            AND d.active AND d.transport='http' AND m.mtls_required
            AND m.mtls_workspace=target_workspace AND m.mtls_generation=binding_generation
            AND m.mtls_expires_at>statement_timestamp() AND m.expires_at>statement_timestamp()
            AND o.event_id=target_event AND o.lease_token=lease AND o.available_at>statement_timestamp()
            AND sha256(m.config)=config_digest
    )
$function$;
REVOKE ALL ON FUNCTION hookstride_data.verify_mtls_delivery_claim(uuid,uuid,uuid,uuid,uuid,uuid,bytea) FROM PUBLIC;

-- A second exact specialized publisher must not acquire normal destination
-- table authority or impersonate the original project publisher. Reuse the
-- old worker-generation guard intact; the only extra branch is the scoped
-- sticky mTLS row whose immutable preparation and current receipt match.
CREATE FUNCTION hookstride_data.versioned_mtls_claim_publication(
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
 SELECT * INTO observed FROM hookstride_data.versioned_mtls_current_terms(
   tenant,destination,workspace,prep.target_id,prep.runtime_manifest_digest,true);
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

CREATE OR REPLACE FUNCTION hookstride_data.check_delivery_claim_login()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    claimant oid;
    allowed_login oid;
    generation bigint;
    target_project uuid;
    dormant boolean;
BEGIN
    IF TG_TABLE_NAME IN ('destination_delivery','destination_circuits','destination_permits','destination_dispatch_limits') THEN
        IF TG_OP = 'UPDATE' AND (OLD.project_id, OLD.destination_id)
            IS DISTINCT FROM (NEW.project_id, NEW.destination_id) THEN
            RAISE insufficient_privilege USING MESSAGE = 'Destination scope is immutable';
        END IF;
        target_project := CASE WHEN TG_OP = 'DELETE' THEN OLD.project_id ELSE NEW.project_id END;
    ELSIF TG_TABLE_NAME IN ('recovery_notice_sequences','recovery_notices') THEN
        IF TG_OP = 'UPDATE' AND OLD.project_id IS DISTINCT FROM NEW.project_id THEN
            RAISE insufficient_privilege USING MESSAGE = 'Notice scope is immutable';
        END IF;
        target_project := NEW.project_id;
    ELSIF TG_TABLE_NAME = 'events' THEN
        target_project := OLD.project_id;
    ELSIF TG_TABLE_NAME = 'delivery_attempts' THEN
        SELECT project_id INTO STRICT target_project FROM hookstride_data.events
        WHERE id = NEW.event_id;
    ELSIF TG_OP = 'DELETE' THEN
        target_project := OLD.scope_project;
    ELSE
        IF TG_OP = 'UPDATE' THEN
            IF NEW.scope_project IS DISTINCT FROM OLD.scope_project THEN
                RAISE insufficient_privilege USING MESSAGE = 'Delivery project scope is immutable';
            END IF;
        ELSIF NEW.lease_token IS NULL THEN
            -- Intake publishes unleased rows. Workers have no INSERT grant.
            RETURN NEW;
        END IF;
        target_project := NEW.scope_project;
    END IF;

    -- A shared row lock serializes the credential check against commissioning.
    -- Higher transaction isolation rejects a row changed since its snapshot.
    SELECT CASE WHEN TG_TABLE_NAME = 'destination_delivery' THEN delivery_publisher_login
                ELSE delivery_authority_login END, delivery_authority_epoch,
           delivery_authority_handoff_epoch IS NOT NULL AND NOT active
    INTO STRICT allowed_login, generation, dormant
    FROM hookstride_data.projects WHERE id = target_project FOR SHARE;
    IF dormant THEN
        RAISE insufficient_privilege USING MESSAGE = 'Prepared delivery authority is dormant';
    END IF;
    IF allowed_login IS NOT NULL THEN
        SELECT oid INTO STRICT claimant FROM pg_roles WHERE rolname = session_user;
        -- The authenticated table owner already controls this schema and may
        -- perform explicit operator maintenance. Do not use current_user in
        -- this SECURITY DEFINER function to authorize a worker.
        -- The epoch is a freshness check, never a substitute for session_user.
        IF claimant = allowed_login AND TG_TABLE_NAME <> 'destination_delivery'
           AND current_setting('hookstride.delivery_epoch', true) IS DISTINCT FROM generation::text THEN
            RAISE insufficient_privilege USING MESSAGE = 'Stale delivery worker generation';
        END IF;
        IF allowed_login <> claimant AND claimant <> (
            SELECT relowner FROM pg_class
            WHERE oid = 'hookstride_data.delivery_outbox'::regclass
        ) THEN
            -- The separate versioned mTLS publisher has no direct table
            -- privileges; admit only its exact owner-prepared scoped row
            -- through the pre-existing definer publication path.
            IF TG_TABLE_NAME='destination_delivery' AND TG_OP<>'DELETE' THEN
                IF NEW.mtls_required AND hookstride_data.versioned_mtls_claim_publication(
                    NEW.project_id,NEW.destination_id,NEW.mtls_workspace,NEW.mtls_generation,
                    NEW.config,NEW.expires_at,NEW.mtls_expires_at,NEW.auto_replay_policy) THEN
                    RETURN NEW;
                END IF;
            END IF;
            RAISE insufficient_privilege USING MESSAGE = 'Delivery claim authority is unavailable';
        END IF;
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.check_delivery_claim_login() FROM PUBLIC;
