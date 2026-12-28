-- Private source identity check for the purpose-scoped signed command.
-- Deliberately not a network entry point or grant; signature verification
-- remains at the dedicated Go listener and exact transaction admission.
CREATE FUNCTION hookstride_data.versioned_saml_commercial_authority_internal(requested_workspace uuid)
RETURNS TABLE(authority_kind text,authority_id uuid,activation_sha256 text,valid_until timestamptz)
LANGUAGE plpgsql SET search_path=pg_catalog AS $saml$
DECLARE pin hookstride_data.versioned_billing_connection_pin%ROWTYPE;
 owner_oid oid; team_count integer; custom_count integer;
 lot hookstride_data.event_plan_meter_lots%ROWTYPE; g record;
BEGIN
 SELECT nspowner INTO owner_oid FROM pg_namespace WHERE nspname='hookstride_data';
 IF current_user::regrole::oid<>owner_oid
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
REVOKE ALL ON FUNCTION hookstride_data.versioned_saml_commercial_authority_internal(uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.versioned_saml_commercial_authority(requested_workspace uuid)
RETURNS TABLE(authority_kind text,authority_id uuid,activation_sha256 text,valid_until timestamptz)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $saml$
DECLARE source_owner oid:=session_user::regrole::oid;
 owner_oid oid;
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
 RETURN QUERY SELECT * FROM hookstride_data.versioned_saml_commercial_authority_internal(requested_workspace);
EXCEPTION WHEN no_data_found OR too_many_rows OR lock_not_available OR SQLSTATE 'HSB02' THEN RETURN;
END;
$saml$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_saml_commercial_authority(uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.versioned_private_control_scope(
 actor_id uuid,requested_token_id uuid,requested_membership_id uuid,requested_workspace uuid,
 tenant uuid,handoff uuid,requested_generation bigint,requested_role text,
 requested_action text,command_expires bigint,approved_deferred_mfa boolean
) RETURNS bigint LANGUAGE plpgsql SET search_path=pg_catalog AS $scope$
DECLARE account_row record; source_project record; token_row record; actor_row record;
        member_row record; current_mfa record; saml record; commercial record;
        target_project record; member_count integer; requires_mfa boolean;
        current_plan text;
BEGIN
 IF current_user::regrole::oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
   OR current_setting('role',true) IS DISTINCT FROM 'none'
   OR actor_id IS NULL OR requested_token_id IS NULL OR requested_membership_id IS NULL OR requested_workspace IS NULL
   OR tenant IS NULL OR handoff IS NULL OR requested_generation IS NULL OR requested_role IS NULL
   OR requested_action IS NULL OR command_expires IS NULL
   OR requested_action NOT IN('studio_capability','studio','quick',
           'replay_capability','replay','bulk_replay')
   OR requested_role NOT IN('owner','admin','developer')
   OR approved_deferred_mfa IS NULL OR requested_generation<0
   OR ((requested_action NOT IN('studio_capability','replay_capability')) AND requested_generation<=0)
   OR command_expires<=extract(epoch FROM clock_timestamp())
   OR command_expires>extract(epoch FROM clock_timestamp())+30
   OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||requested_workspace::text,0))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private command scope unavailable'; END IF;

 SELECT a.id INTO STRICT account_row FROM public.webhooks_account a
 WHERE a.id=requested_workspace AND a.is_active FOR NO KEY UPDATE NOWAIT;
 SELECT p.id,p.django_admission_epoch INTO STRICT source_project FROM public.webhooks_project p
 WHERE p.id=tenant AND p.account_id=requested_workspace AND p.is_active
    AND p.environment='production' AND p.django_admission_epoch=handoff
 FOR SHARE NOWAIT;
 SELECT a.id,a.is_staff,a.is_superuser INTO STRICT actor_row FROM public.auth_user a
 JOIN public.controlplane_userpublicidentity i ON i.user_id=a.id
 WHERE i.public_id=actor_id AND a.is_active FOR UPDATE OF a NOWAIT FOR SHARE OF i NOWAIT;
 -- The user lock prevents new membership FK insertions while the complete
 -- existing membership roster is locked. Re-evaluate the privileged-MFA
 -- requirement after those locks rather than trusting the signed role alone.
 PERFORM m.id FROM public.controlplane_accountmembership m WHERE m.user_id=actor_row.id
   ORDER BY m.id LIMIT 1001 FOR SHARE NOWAIT;
 GET DIAGNOSTICS member_count=ROW_COUNT;
 IF member_count>1000 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private membership scope unavailable'; END IF;
 SELECT m.id,m.role,m.updated_at INTO STRICT member_row FROM public.controlplane_accountmembership m
 WHERE m.id=requested_membership_id AND m.account_id=requested_workspace AND m.user_id=actor_row.id
   AND m.is_active AND m.role=requested_role FOR SHARE NOWAIT;
 SELECT t.id,t.login_method,t.mfa_verified_at,t.dashboard_without_mfa,t.expires_at
 INTO STRICT token_row FROM public.controlplane_controltoken t
 WHERE t.id=requested_token_id AND t.user_id=actor_row.id AND t.name='Dashboard session'
   AND t.purpose='' AND t.is_active AND t.revoked_at IS NULL
   AND t.expires_at>clock_timestamp()
 FOR SHARE NOWAIT;
 IF token_row.dashboard_without_mfa IS DISTINCT FROM approved_deferred_mfa
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private command session changed'; END IF;
 SELECT EXISTS(SELECT FROM public.controlplane_accountmembership m
   WHERE m.user_id=actor_row.id AND m.is_active AND m.role IN('owner','admin')) INTO requires_mfa;
 IF token_row.dashboard_without_mfa THEN
   IF actor_row.is_staff OR actor_row.is_superuser OR token_row.login_method='saml' OR NOT EXISTS(
       SELECT FROM public.controlplane_usermfa m WHERE m.user_id=actor_row.id
       AND m.confirmed_at IS NULL AND m.enrollment_deferred FOR SHARE NOWAIT)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private command MFA changed'; END IF;
 ELSIF requires_mfa OR token_row.login_method='saml' THEN
   SELECT m.confirmed_at INTO STRICT current_mfa FROM public.controlplane_usermfa m
   WHERE m.user_id=actor_row.id AND m.confirmed_at IS NOT NULL
   FOR SHARE NOWAIT;
   IF token_row.mfa_verified_at IS NULL OR
      (token_row.login_method='saml' AND current_mfa.confirmed_at>token_row.mfa_verified_at)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private command MFA changed'; END IF;
 END IF;

 IF token_row.login_method='saml' THEN
   SELECT s.configuration_revision,b.configuration_id,c.enterprise_contract_id,c.team_subscription_id,
     c.team_subscription_epoch,c.versioned_team_purchase_id,c.versioned_team_activation_digest
   INTO STRICT saml
   FROM public.security_workspacesamlsession s
   JOIN public.security_workspacesamlbinding b ON b.id=s.binding_id
   JOIN public.security_workspacesamlconfiguration c ON c.id=b.configuration_id
   WHERE s.token_id=requested_token_id AND b.membership_id=requested_membership_id
     AND c.account_id=requested_workspace AND s.configuration_revision=c.revision
     AND b.configuration_revision=c.revision AND b.trust_updated_at=c.updated_at
     AND b.membership_updated_at=member_row.updated_at AND b.invalidated_at IS NULL
     AND c.certificate_expires_at>clock_timestamp() AND NOT actor_row.is_staff AND NOT actor_row.is_superuser
   FOR SHARE OF s,b,c NOWAIT;
   -- A versioned command cannot borrow a stale legacy subscription or
   -- manually rebind an IdP to a different paid period/contract.
   SELECT * INTO STRICT commercial FROM
     hookstride_data.versioned_saml_commercial_authority_internal(requested_workspace);
   IF commercial.valid_until<=clock_timestamp()
      OR saml.team_subscription_id IS NOT NULL OR saml.team_subscription_epoch IS NOT NULL
      OR (
        (commercial.authority_kind='team' AND saml.enterprise_contract_id IS NULL
          AND saml.versioned_team_purchase_id=commercial.authority_id
          AND saml.versioned_team_activation_digest=commercial.activation_sha256)
        OR (commercial.authority_kind='custom' AND saml.enterprise_contract_id=commercial.authority_id
          AND saml.versioned_team_purchase_id IS NULL AND saml.versioned_team_activation_digest IS NULL)
      ) IS NOT TRUE
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private SAML authority unavailable'; END IF;
 ELSIF EXISTS(SELECT FROM public.security_workspacesamlsession s WHERE s.token_id=requested_token_id)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private command session family differs'; END IF;

 SELECT p.id,p.config_generation,p.config_expires_at INTO STRICT target_project
 FROM hookstride_data.projects p JOIN hookstride_data.workspace_intake_projects b
   ON b.project_id=p.id AND b.workspace_id=requested_workspace
 JOIN hookstride_data.versioned_billing_connection_pin pin ON pin.singleton
   AND pin.target_id=p.versioned_billing_target_id AND pin.target_id=p.versioned_delivery_target_id
 WHERE p.id=tenant AND p.active AND p.environment='production'
   AND p.delivery_authority_handoff_epoch=source_project.django_admission_epoch
   AND p.delivery_authority_epoch>0 AND p.config_generation>0
   AND (requested_generation=0 OR p.config_generation=requested_generation)
   AND p.config_expires_at>clock_timestamp() AND pin.commissioning_until>clock_timestamp()
 FOR SHARE OF p,b,pin NOWAIT;
 IF hookstride_data.versioned_delivery_configuration_fresh(tenant,false) IS NOT TRUE
   OR hookstride_data.versioned_replay_route_kind(tenant) IS DISTINCT FROM 'versioned'
   OR token_row.expires_at<=clock_timestamp()
   OR command_expires<=extract(epoch FROM clock_timestamp()) THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private command scope expired';
 END IF;
 IF requested_action='bulk_replay' THEN
   current_plan:=hookstride_data.versioned_replay_current_plan(tenant);
   IF current_plan NOT IN('flex','team','custom') OR current_plan IS NULL THEN
     RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private bulk replay entitlement unavailable';
   END IF;
 END IF;
 RETURN target_project.config_generation;
EXCEPTION WHEN no_data_found OR too_many_rows OR lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='private command scope unavailable';
END;
$scope$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_private_control_scope(
 uuid,uuid,uuid,uuid,uuid,uuid,bigint,text,text,bigint,boolean) FROM PUBLIC;

DO $acl$
DECLARE owner_oid oid; f oid;
BEGIN
 owner_oid:=current_user::regrole::oid;
 IF current_user<>session_user OR owner_oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
 THEN RAISE insufficient_privilege USING MESSAGE='private control source owner unavailable'; END IF;
 FOREACH f IN ARRAY ARRAY[
   'hookstride_data.versioned_saml_commercial_authority_internal(uuid)'::regprocedure::oid,
   'hookstride_data.versioned_private_control_scope(uuid,uuid,uuid,uuid,uuid,uuid,bigint,text,text,bigint,boolean)'::regprocedure::oid
 ] LOOP
   IF NOT EXISTS(SELECT FROM pg_proc WHERE oid=f AND proowner=owner_oid)
     OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
         WHERE p.oid=f AND a.grantee<>owner_oid)
     OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
         AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
         AND (pg_has_role(r.oid,owner_oid,'MEMBER') OR has_function_privilege(r.oid,f,'EXECUTE')))
   THEN RAISE insufficient_privilege USING MESSAGE='private control source function ACL unavailable'; END IF;
 END LOOP;
END;
$acl$;
