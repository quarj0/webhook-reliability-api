-- Dormant source-owned SAML commercial read. No IdP configuration,
-- source data-plane permissions, grants or live product activation.
CREATE FUNCTION hookstride_data.versioned_saml_commercial_authority(requested_workspace uuid)
RETURNS TABLE(authority_kind text,authority_id uuid,activation_sha256 text,valid_until timestamptz)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $saml$
DECLARE pin hookstride_data.versioned_billing_connection_pin%ROWTYPE;
 source_owner oid:=session_user::regrole::oid;
 owner_oid oid; team_count integer; custom_count integer;
 lot hookstride_data.event_plan_meter_lots%ROWTYPE; g record;
BEGIN
 SELECT nspowner INTO owner_oid FROM pg_namespace WHERE nspname='hookstride_data';
 IF current_setting('role',true) IS DISTINCT FROM 'none'
    OR source_owner<>(SELECT relowner FROM pg_class WHERE oid='public.webhooks_account'::regclass)
    OR source_owner<>(SELECT relowner FROM pg_class WHERE oid='public.billing_eventplanpurchase'::regclass)
    OR source_owner<>(SELECT relowner FROM pg_class WHERE oid='public.billing_customworkspaceperiod'::regclass)
    OR source_owner<>(SELECT relowner FROM pg_class WHERE oid='public.security_workspacesamlconfiguration'::regclass)
    OR (source_owner<>owner_oid AND NOT EXISTS(SELECT FROM pg_stat_ssl WHERE pid=pg_backend_pid() AND ssl))
    OR (source_owner<>owner_oid AND has_function_privilege(source_owner,
         'hookstride_data.versioned_saml_commercial_authority(uuid)'::regprocedure::oid,
         'EXECUTE WITH GRANT OPTION'))
    OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
       WHERE p.oid='hookstride_data.versioned_saml_commercial_authority(uuid)'::regprocedure::oid
         AND a.grantee<>owner_oid AND (a.grantee<>source_owner OR a.is_grantable))
    OR NOT hookstride_data.versioned_billing_connection_pins_private() OR pg_is_in_recovery()
 THEN RETURN; END IF;
 SELECT * INTO pin FROM hookstride_data.versioned_billing_connection_pin p WHERE p.singleton
   FOR SHARE NOWAIT;
 IF NOT FOUND OR NOT EXISTS(
   SELECT FROM pg_database d JOIN hookstride_data.workspace_escrow_authority a
     ON a.singleton AND a.id=pin.target_id
   CROSS JOIN pg_control_system() c
   WHERE d.datname=current_database() AND d.oid=pin.database_oid
     AND pin.server_address=inet_server_addr() AND pin.server_port=inet_server_port()
     AND pin.system_identifier_sha256=encode(sha256(convert_to(c.system_identifier::text,'UTF8')),'hex'))
 THEN RETURN; END IF;
 -- Commercial SAML identity is independent of short transport/worker leases.
 -- The physical pin and immutable source/target purchased term must be exact.
 PERFORM 1 FROM public.webhooks_account w WHERE w.id=requested_workspace AND w.is_active FOR SHARE NOWAIT;
 IF NOT FOUND OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grants old
   WHERE old.workspace_id=requested_workspace AND old.sealed_at IS NULL)
 THEN RETURN; END IF;
 SELECT count(*) INTO custom_count FROM (
    SELECT p.id FROM public.billing_customworkspaceperiod p
    WHERE p.workspace_id=requested_workspace AND p.starts_at<=clock_timestamp()
      AND p.ends_at>clock_timestamp() AND p.revoked_at IS NULL LIMIT 2) active_custom;
 SELECT count(*) INTO team_count FROM (
    SELECT p.id FROM public.billing_eventplanpurchase p
    WHERE p.workspace_id=requested_workspace AND p.plan_code='team'
      AND p.activated_at<=clock_timestamp() AND p.period_ends_at>clock_timestamp()
      AND p.revoked_at IS NULL LIMIT 2) active_team;
 IF custom_count+team_count<>1 THEN RETURN; END IF;
 IF custom_count=1 THEN
   SELECT grants.period_id,grants.contract_id,grants.activation_digest,grants.ends_at,
          grants.runtime_manifest_digest INTO STRICT g
   FROM hookstride_data.custom_period_grants grants
   WHERE grants.workspace_id=requested_workspace AND grants.target_id=pin.target_id
     AND grants.sealed_at IS NULL AND grants.published_at=grants.starts_at
     AND grants.starts_at<=clock_timestamp() AND grants.ends_at>clock_timestamp()
     AND grants.activation_digest~'^[a-f0-9]{64}$'
   FOR SHARE NOWAIT;
   IF NOT hookstride_data.custom_scope_paid_source(
      g.period_id,requested_workspace,pin.target_id,g.runtime_manifest_digest)
      OR g.ends_at<=clock_timestamp()
   THEN RETURN; END IF;
   RETURN QUERY SELECT 'custom'::text,g.contract_id,g.activation_digest,g.ends_at;
 ELSE
   SELECT l.* INTO STRICT lot FROM hookstride_data.event_plan_meter_lots l
   WHERE l.workspace_id=requested_workspace AND l.target_id=pin.target_id
     AND l.kind='team' AND l.policy='payload-64kib-v1' AND l.purchase_id IS NOT NULL
     AND l.sealed_at IS NULL AND l.published_at=l.activated_at
     AND l.activated_at<=clock_timestamp() AND l.period_ends_at>clock_timestamp()
     AND l.activation_digest~'^[a-f0-9]{64}$'
   FOR SHARE NOWAIT;
   IF NOT hookstride_data.event_plan_meter_source_matches(lot)
      OR hookstride_data.event_plan_meter_conflicting_grant(requested_workspace)
      OR lot.period_ends_at<=clock_timestamp()
   THEN RETURN; END IF;
   RETURN QUERY SELECT 'team'::text,lot.purchase_id,lot.activation_digest,lot.period_ends_at;
 END IF;
EXCEPTION WHEN no_data_found OR too_many_rows OR lock_not_available OR SQLSTATE 'HSB02' THEN RETURN;
END;
$saml$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_saml_commercial_authority(uuid) FROM PUBLIC;
DO $acl$
DECLARE owner_oid oid; fn oid;
BEGIN
 owner_oid:=current_user::regrole::oid;
 fn:='hookstride_data.versioned_saml_commercial_authority(uuid)'::regprocedure::oid;
 IF current_user<>session_user OR owner_oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
   OR NOT EXISTS(SELECT FROM pg_proc WHERE oid=fn AND proowner=owner_oid AND prosecdef)
   OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
      WHERE p.oid=fn AND a.grantee<>owner_oid)
   OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
      AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
      AND (pg_has_role(r.oid,owner_oid,'MEMBER') OR has_function_privilege(r.oid,fn,'EXECUTE')))
 THEN RAISE insufficient_privilege USING MESSAGE='SAML commercial source owner unavailable'; END IF;
END;
$acl$;
