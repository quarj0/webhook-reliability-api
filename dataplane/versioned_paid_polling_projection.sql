-- Atomic owner-scoped polling publication, distinct from normal restricted
-- publisher. The actual service role and runtime receipt must both be fresh.
CREATE FUNCTION hookstride_data.versioned_paid_owner_publisher_deadline(
 role_kind text,tenant uuid,requested_target uuid,requested_manifest text)
RETURNS timestamptz LANGUAGE plpgsql SET search_path=pg_catalog AS $owner$
DECLARE pin record;
BEGIN
 IF current_user<>session_user OR current_user::regrole::oid<>
    (SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
   OR role_kind NOT IN('polling_publisher','mtls_publisher','mtls_inbound_publisher','replay_publisher')
   OR NOT hookstride_data.versioned_paid_configuration_private()
   OR NOT hookstride_data.versioned_paid_owner_projection_private()
   OR NOT EXISTS(SELECT FROM hookstride_data.versioned_paid_configuration_witness w
      JOIN public.webhooks_project s ON s.account_id=w.workspace_id AND s.id=tenant
      JOIN hookstride_data.projects p ON p.id=s.id AND p.versioned_billing_target_id=w.target_id
      JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=s.account_id
      WHERE w.target_id=requested_target AND w.runtime_manifest_digest=requested_manifest
        AND w.activation_xid=pg_current_xact_id() AND s.is_active AND p.active
        AND s.environment='production' AND p.environment='production'
        AND s.django_admission_epoch=p.delivery_authority_handoff_epoch
        AND hookstride_data.versioned_delivery_configuration_fresh(tenant,false))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid publisher current witness unavailable'; END IF;
 SELECT c.login_oid,c.commissioning_until INTO STRICT pin
 FROM hookstride_data.versioned_billing_role_commission c
 WHERE c.kind=role_kind AND c.target_id=requested_target
   AND c.runtime_manifest_digest=requested_manifest AND c.commissioning_until>clock_timestamp()
 FOR SHARE NOWAIT;
 IF NOT EXISTS(SELECT FROM hookstride_data.versioned_billing_connection_observations(
        requested_target,requested_manifest) o WHERE o.kind=role_kind AND o.observed)
   OR hookstride_data.versioned_billing_role_readback(role_kind,pin.login_oid,
       requested_target,requested_manifest,pin.commissioning_until) IS NOT TRUE
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='actual paid scope publisher not ready'; END IF;
 RETURN pin.commissioning_until;
EXCEPTION WHEN no_data_found OR too_many_rows OR lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid publisher scope unavailable';
END;
$owner$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_paid_owner_publisher_deadline(text,uuid,uuid,text) FROM PUBLIC;

CREATE TABLE hookstride_data.versioned_paid_owner_projection_witness (
 role_kind text NOT NULL,
 project_id uuid NOT NULL,
 workspace_id uuid NOT NULL,
 target_id uuid NOT NULL,
 runtime_manifest_digest text NOT NULL,
 login_oid oid NOT NULL,
 config_generation bigint NOT NULL,
 deadline timestamptz NOT NULL,
 transaction_id xid8 NOT NULL,
 PRIMARY KEY(role_kind,project_id)
);
REVOKE ALL ON TABLE hookstride_data.versioned_paid_owner_projection_witness FROM PUBLIC;

CREATE FUNCTION hookstride_data.guard_paid_owner_projection_witness()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
DECLARE actual_deadline timestamptz;
BEGIN
 IF TG_OP='UPDATE' THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid owner projection witness immutable';
 END IF;
 IF TG_OP='DELETE' THEN
   IF OLD.transaction_id<>pg_current_xact_id()
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid owner projection transaction differs'; END IF;
   RETURN OLD;
 END IF;
 actual_deadline:=hookstride_data.versioned_paid_owner_publisher_deadline(
   NEW.role_kind,NEW.project_id,NEW.target_id,NEW.runtime_manifest_digest);
 IF NEW.deadline IS DISTINCT FROM actual_deadline OR NEW.transaction_id<>pg_current_xact_id()
   OR NOT EXISTS(SELECT FROM hookstride_data.versioned_paid_configuration_witness w
     JOIN public.webhooks_project s ON s.id=NEW.project_id AND s.account_id=w.workspace_id
     JOIN hookstride_data.projects p ON p.id=s.id AND p.config_generation=NEW.config_generation
     JOIN hookstride_data.versioned_billing_role_commission c ON c.kind=NEW.role_kind
       AND c.login_oid=NEW.login_oid AND c.target_id=NEW.target_id
       AND c.runtime_manifest_digest=NEW.runtime_manifest_digest
     WHERE w.workspace_id=NEW.workspace_id AND w.target_id=NEW.target_id
       AND w.runtime_manifest_digest=NEW.runtime_manifest_digest AND w.activation_xid=NEW.transaction_id)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid owner projection scope differs'; END IF;
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.guard_paid_owner_projection_witness() FROM PUBLIC;
CREATE TRIGGER guard_paid_owner_projection_witness BEFORE INSERT OR UPDATE OR DELETE
 ON hookstride_data.versioned_paid_owner_projection_witness FOR EACH ROW
 EXECUTE FUNCTION hookstride_data.guard_paid_owner_projection_witness();
CREATE FUNCTION hookstride_data.require_consumed_paid_owner_projection_witness()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
BEGIN
 IF EXISTS(SELECT FROM hookstride_data.versioned_paid_owner_projection_witness
    WHERE role_kind=NEW.role_kind AND project_id=NEW.project_id)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid owner projection witness not consumed'; END IF;
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.require_consumed_paid_owner_projection_witness() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER require_consumed_paid_owner_projection_witness
 AFTER INSERT ON hookstride_data.versioned_paid_owner_projection_witness DEFERRABLE INITIALLY DEFERRED
 FOR EACH ROW EXECUTE FUNCTION hookstride_data.require_consumed_paid_owner_projection_witness();

CREATE FUNCTION hookstride_data.begin_paid_owner_projection(requested_kind text,tenant uuid,target uuid,manifest text)
RETURNS timestamptz LANGUAGE plpgsql SET search_path=pg_catalog AS $begin$
DECLARE deadline timestamptz;
BEGIN
 deadline:=hookstride_data.versioned_paid_owner_publisher_deadline(requested_kind,tenant,target,manifest);
 INSERT INTO hookstride_data.versioned_paid_owner_projection_witness
 SELECT c.kind,s.id,s.account_id,target,manifest,c.login_oid,p.config_generation,
        deadline,pg_current_xact_id()
 FROM public.webhooks_project s JOIN hookstride_data.projects p ON p.id=s.id
 JOIN hookstride_data.versioned_billing_role_commission c ON c.kind=requested_kind
   AND c.target_id=target AND c.runtime_manifest_digest=manifest
 WHERE s.id=tenant;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid owner projection unavailable'; END IF;
 RETURN deadline;
END;
$begin$;
REVOKE ALL ON FUNCTION hookstride_data.begin_paid_owner_projection(text,uuid,uuid,text) FROM PUBLIC;

-- Hot adjacent row guards use this bounded current-transaction proof, not
-- an expensive source/resource hash and full effective-ACL scan per group.
CREATE FUNCTION hookstride_data.versioned_paid_owner_projection_deadline(
 requested_kind text,tenant uuid,target uuid,manifest text)
RETURNS timestamptz LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
DECLARE deadline timestamptz;
BEGIN
 IF current_user<>session_user OR current_user::regrole::oid<>
    (SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
 THEN RAISE insufficient_privilege USING MESSAGE='paid owner projection unavailable'; END IF;
 SELECT q.deadline INTO STRICT deadline FROM hookstride_data.versioned_paid_owner_projection_witness q
 JOIN hookstride_data.versioned_paid_configuration_witness w ON w.workspace_id=q.workspace_id
   AND w.target_id=q.target_id AND w.runtime_manifest_digest=q.runtime_manifest_digest
   AND w.activation_xid=q.transaction_id
 JOIN hookstride_data.projects p ON p.id=q.project_id AND p.versioned_billing_target_id=q.target_id
   AND p.config_generation=q.config_generation
 JOIN hookstride_data.versioned_billing_role_commission c ON c.kind=q.role_kind
   AND c.login_oid=q.login_oid AND c.target_id=q.target_id AND c.runtime_manifest_digest=q.runtime_manifest_digest
 WHERE q.role_kind=requested_kind AND q.project_id=tenant AND q.target_id=target
   AND q.runtime_manifest_digest=manifest AND q.transaction_id=pg_current_xact_id()
   AND q.deadline>clock_timestamp() AND q.deadline<=c.commissioning_until;
 RETURN deadline;
EXCEPTION WHEN no_data_found OR too_many_rows THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid owner projection current witness unavailable';
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_paid_owner_projection_deadline(text,uuid,uuid,text) FROM PUBLIC;
CREATE FUNCTION hookstride_data.finish_paid_owner_projection(requested_kind text,tenant uuid,target uuid,manifest text)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $finish$
BEGIN
 IF hookstride_data.versioned_paid_owner_projection_deadline(requested_kind,tenant,target,manifest)
      IS DISTINCT FROM hookstride_data.versioned_paid_owner_publisher_deadline(requested_kind,tenant,target,manifest)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid owner projection authority changed'; END IF;
 DELETE FROM hookstride_data.versioned_paid_owner_projection_witness q WHERE q.role_kind=requested_kind
   AND q.project_id=tenant AND q.target_id=target AND q.runtime_manifest_digest=manifest
   AND q.transaction_id=pg_current_xact_id();
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid owner projection witness unavailable'; END IF;
END;
$finish$;
REVOKE ALL ON FUNCTION hookstride_data.finish_paid_owner_projection(text,uuid,uuid,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.publish_versioned_polling_projection_internal(
 expected_target uuid,manifest text,tenant uuid,expected_generation bigint,
 commissioning_deadline timestamptz,owner_transition boolean)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $publish$
DECLARE p hookstride_data.projects%ROWTYPE; prior hookstride_data.event_plan_polling_projection%ROWTYPE;
 owner_id uuid; runtime_oid oid; worker_expiry timestamptz; deadline timestamptz; funding record; item record;
 selected_lot uuid; selected_custom uuid; capacity smallint; has_current boolean; preserved boolean;
 desired uuid[]; prior_desired uuid[]; next_epoch uuid;
BEGIN
 IF current_user::regrole::oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
   OR commissioning_deadline<=clock_timestamp()
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='polling projection owner unavailable'; END IF;
 deadline:=commissioning_deadline;
 IF EXISTS(SELECT FROM pg_constraint WHERE conrelid='hookstride_data.destinations'::regclass
      AND conname='go_destination_http_transport_only')
    OR NOT EXISTS(SELECT FROM pg_constraint WHERE conrelid='hookstride_data.destinations'::regclass
      AND conname='go_destination_transport_valid' AND convalidated)
 THEN RETURN false; END IF;
 SELECT b.workspace_id INTO owner_id FROM hookstride_data.workspace_intake_projects b WHERE b.project_id=tenant;
 IF owner_id IS NULL OR NOT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||owner_id::text,0))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling scope busy'; END IF;
 SELECT * INTO p FROM hookstride_data.projects WHERE id=tenant AND active AND environment='production'
   AND versioned_billing_target_id=expected_target AND versioned_delivery_target_id=expected_target
   AND config_generation=expected_generation AND config_expires_at>clock_timestamp()
 FOR UPDATE NOWAIT;
 IF NOT FOUND OR NOT hookstride_data.versioned_delivery_configuration_fresh(tenant,false)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling source configuration unavailable'; END IF;
 SELECT e.login_oid,e.expires_at INTO runtime_oid,worker_expiry
 FROM hookstride_data.versioned_polling_runtime_evidence e
 WHERE e.target_id=expected_target AND e.runtime_manifest_digest=manifest
   AND hookstride_data.versioned_polling_runtime_fresh(e.login_oid,expected_target,manifest)
 FOR SHARE NOWAIT;
 IF NOT FOUND THEN RETURN false; END IF;
 SELECT * INTO prior FROM hookstride_data.event_plan_polling_projection WHERE project_id=tenant FOR UPDATE NOWAIT;
 SELECT * INTO funding FROM hookstride_data.versioned_polling_current_funding(tenant,expected_target,manifest);
 has_current:=FOUND;
 IF has_current THEN
   selected_lot:=funding.lot_id; selected_custom:=funding.custom_period_id; capacity:=funding.group_limit;
 ELSE
   IF prior.project_id IS NULL OR prior.workspace_id<>owner_id OR prior.target_id<>expected_target
     OR prior.runtime_manifest_digest<>manifest OR prior.source_fence_epoch<>p.delivery_authority_handoff_epoch
     OR NOT hookstride_data.versioned_polling_historical_funding(prior) THEN RETURN false; END IF;
   selected_lot:=prior.lot_id; selected_custom:=prior.custom_period_id; capacity:=prior.group_limit;
 END IF;
 SELECT coalesce(array_agg(e.id ORDER BY e.id),'{}') INTO desired
 FROM public.webhooks_endpoint e WHERE e.project_id=tenant AND e.is_active AND e.transport='polling'
   AND (has_current OR EXISTS(SELECT FROM hookstride_data.polling_streams s WHERE s.project_id=tenant
         AND s.destination_id=e.id));
 IF cardinality(desired)>256 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='polling destination bound exceeded'; END IF;
 SELECT coalesce(array_agg(d.id ORDER BY d.id),'{}') INTO prior_desired FROM hookstride_data.destinations d
 WHERE d.project_id=tenant AND d.transport='polling' AND d.active;
 preserved:=prior.project_id IS NOT NULL AND prior.source_fence_epoch=p.delivery_authority_handoff_epoch
   AND prior.workspace_id=owner_id AND prior.target_id=expected_target AND prior.runtime_manifest_digest=manifest
   AND prior.runtime_login_oid=runtime_oid
   AND desired=prior_desired AND p.polling_lease_epoch=prior.lease_epoch;
 -- When the exact old legacy runtime handoff was settled by this paid
 -- transition, preserve its current lease epoch for identical streams.
 IF owner_transition AND prior.project_id IS NULL AND desired=prior_desired
    AND p.polling_lease_epoch IS NOT NULL AND p.polling_admission_epoch=p.delivery_authority_handoff_epoch
    AND EXISTS(SELECT FROM hookstride_data.polling_project_projection_receipts old_projection
      JOIN hookstride_data.workspace_intake_grants old_grant
        ON old_grant.workspace_id=old_projection.workspace_id
        AND old_grant.allocation_id=old_projection.allocation_id
        AND old_grant.allocation_epoch=old_projection.grant_epoch
      JOIN public.billing_workspacegoallocation old_source ON old_source.id=old_grant.allocation_id
        AND old_source.workspace_id=old_grant.workspace_id AND old_source.epoch=old_grant.allocation_epoch
      WHERE old_projection.project_id=tenant AND old_projection.workspace_id=owner_id
        AND old_projection.target_id=expected_target
        AND old_projection.handoff_epoch=p.delivery_authority_handoff_epoch
        AND old_projection.allocation_id=p.delivery_authority_allocation_id
        AND old_projection.grant_epoch=p.delivery_authority_grant_epoch
        AND old_projection.config_generation=expected_generation-1
        AND old_grant.sealed_at IS NOT NULL AND old_source.consumed=old_grant.consumed
        AND old_source.target_id=expected_target AND old_source.month=old_grant.month
        AND old_source.units=old_grant.allocated AND old_source.expires_at=old_grant.expires_at
        AND old_source.observed_consumed IS NULL AND old_source.project_usage IS NOT NULL
        AND old_source.usage_observed_at>=old_grant.sealed_at
        AND old_source.project_ids ? tenant::text
        AND EXISTS(SELECT FROM hookstride_data.workspace_intake_grant_projects gp
           WHERE gp.allocation_id=old_grant.allocation_id AND gp.project_id=tenant))
 THEN
   next_epoch:=p.polling_lease_epoch;
 ELSE
   next_epoch:=CASE WHEN preserved THEN prior.lease_epoch ELSE gen_random_uuid() END;
 END IF;
 FOR item IN SELECT e.id,e.name FROM public.webhooks_endpoint e WHERE e.project_id=tenant
    AND e.id=ANY(desired) ORDER BY e.id
 LOOP
   IF NOT has_current AND NOT EXISTS(SELECT FROM hookstride_data.polling_streams s
        WHERE s.project_id=tenant AND s.destination_id=item.id) THEN
     RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='historical polling cannot create stream'; END IF;
   INSERT INTO hookstride_data.destinations(project_id,id,name,active,transport)
   VALUES(tenant,item.id,item.name,true,'polling')
   ON CONFLICT(project_id,id) DO UPDATE SET name=EXCLUDED.name,active=true
     WHERE destinations.transport='polling';
   IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='polling transport differs'; END IF;
   IF has_current THEN
     IF NOT EXISTS(SELECT FROM hookstride_data.polling_streams s WHERE s.project_id=tenant AND s.destination_id=item.id) THEN
       PERFORM hookstride_data.sync_polling_stream(tenant,item.id,capacity);
       PERFORM hookstride_data.create_polling_consumer(tenant,item.id,'default');
     ELSE
       PERFORM hookstride_data.sync_polling_stream(tenant,item.id,capacity);
     END IF;
   END IF;
 END LOOP;
 UPDATE hookstride_data.destinations d SET active=false WHERE d.project_id=tenant AND d.transport='polling'
   AND d.active AND NOT(d.id=ANY(desired));
 -- Keep old lease epoch through an unchanged projection. A renewal/downgrade
 -- changes group ceilings, never resets stream positions or credentials.
 UPDATE hookstride_data.projects SET polling_admission_epoch=p.delivery_authority_handoff_epoch,
   polling_lease_epoch=next_epoch WHERE id=tenant;
 deadline:=least(deadline,worker_expiry,p.config_expires_at,clock_timestamp()+interval '90 seconds');
 IF deadline<=clock_timestamp() THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='polling authority expired'; END IF;
 IF prior.project_id IS NULL THEN
   INSERT INTO hookstride_data.event_plan_polling_projection(project_id,workspace_id,target_id,lot_id,custom_period_id,
     runtime_manifest_digest,config_generation,source_fence_epoch,admission_epoch,lease_epoch,runtime_login_oid,group_limit,expires_at)
   VALUES(tenant,owner_id,expected_target,selected_lot,selected_custom,manifest,expected_generation,
     p.delivery_authority_handoff_epoch,p.delivery_authority_handoff_epoch,next_epoch,runtime_oid,capacity,deadline);
 ELSE
   -- The existing exact row was locked above. Explicit UPDATE avoids the
   -- BEFORE INSERT trigger on an UPSERT misclassifying a historical refresh
   -- as initial admission while current paid funding has stopped.
   UPDATE hookstride_data.event_plan_polling_projection q SET lot_id=selected_lot,custom_period_id=selected_custom,
     config_generation=expected_generation,admission_epoch=p.delivery_authority_handoff_epoch,lease_epoch=next_epoch,
     runtime_login_oid=runtime_oid,group_limit=capacity,expires_at=deadline
   WHERE q.project_id=tenant AND q.workspace_id=owner_id AND q.target_id=expected_target
     AND q.runtime_manifest_digest=manifest AND q.source_fence_epoch=p.delivery_authority_handoff_epoch;
 END IF;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='polling projection lineage differs'; END IF;
 RETURN true;
EXCEPTION WHEN lock_not_available THEN
 RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling scope busy';
END;
$publish$;
REVOKE ALL ON FUNCTION hookstride_data.publish_versioned_polling_projection_internal(uuid,text,uuid,bigint,timestamptz,boolean) FROM PUBLIC;

CREATE OR REPLACE FUNCTION hookstride_data.publish_versioned_polling_projection(
 expected_target uuid,manifest text,tenant uuid,expected_generation bigint)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $publish$
DECLARE deadline timestamptz;
BEGIN
 deadline:=hookstride_data.versioned_polling_role_pin('polling_publisher',expected_target,manifest);
 RETURN hookstride_data.publish_versioned_polling_projection_internal(
   expected_target,manifest,tenant,expected_generation,deadline,false);
END;
$publish$;
REVOKE ALL ON FUNCTION hookstride_data.publish_versioned_polling_projection(uuid,text,uuid,bigint) FROM PUBLIC;
CREATE OR REPLACE FUNCTION hookstride_data.guard_versioned_polling_publication()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
DECLARE funding record; deadline timestamptz;
BEGIN
 IF session_user::regrole::oid=(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data') THEN
   deadline:=hookstride_data.versioned_paid_owner_projection_deadline(
     'polling_publisher',NEW.project_id,NEW.target_id,NEW.runtime_manifest_digest);
 ELSE
   deadline:=hookstride_data.versioned_polling_role_pin('polling_publisher',NEW.target_id,NEW.runtime_manifest_digest);
 END IF;
 IF NEW.expires_at<=clock_timestamp() OR NEW.expires_at>least(deadline,clock_timestamp()+interval '90 seconds')
   OR NOT hookstride_data.versioned_polling_runtime_fresh(NEW.runtime_login_oid,NEW.target_id,NEW.runtime_manifest_digest)
   OR NOT EXISTS(SELECT FROM hookstride_data.versioned_polling_runtime_evidence e
      WHERE e.login_oid=NEW.runtime_login_oid AND e.target_id=NEW.target_id
        AND e.runtime_manifest_digest=NEW.runtime_manifest_digest AND NEW.expires_at<=e.expires_at)
   OR NOT hookstride_data.versioned_delivery_configuration_fresh(NEW.project_id,false)
   OR NOT hookstride_data.versioned_polling_historical_funding(NEW)
   OR NOT EXISTS(SELECT FROM hookstride_data.projects p
      JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND b.workspace_id=NEW.workspace_id
      WHERE p.id=NEW.project_id AND p.versioned_billing_target_id=NEW.target_id
        AND p.polling_versioned_target_id=NEW.target_id AND p.config_generation=NEW.config_generation
        AND p.delivery_authority_handoff_epoch=NEW.source_fence_epoch
        AND p.polling_admission_epoch=NEW.admission_epoch AND p.polling_lease_epoch=NEW.lease_epoch)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling publication evidence differs'; END IF;
 IF TG_OP='INSERT' OR (NEW.lot_id,NEW.custom_period_id,NEW.group_limit)
      IS DISTINCT FROM (OLD.lot_id,OLD.custom_period_id,OLD.group_limit) THEN
   SELECT * INTO funding FROM hookstride_data.versioned_polling_current_funding(NEW.project_id,NEW.target_id,NEW.runtime_manifest_digest);
   IF NOT FOUND OR (funding.lot_id,funding.custom_period_id,funding.group_limit)
      IS DISTINCT FROM (NEW.lot_id,NEW.custom_period_id,NEW.group_limit)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling current funding differs'; END IF;
 END IF;
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_polling_publication() FROM PUBLIC;
CREATE OR REPLACE FUNCTION hookstride_data.guard_versioned_polling_control_insert()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $guard$
DECLARE p record;
BEGIN
 SELECT data.versioned_billing_target_id AS target,b.workspace_id,data.delivery_authority_handoff_epoch AS handoff,
        pin.runtime_manifest_digest AS manifest INTO p
 FROM hookstride_data.projects data
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=data.id
 JOIN hookstride_data.versioned_billing_connection_pin pin ON pin.singleton AND pin.target_id=data.versioned_billing_target_id
 WHERE data.id=NEW.project_id FOR SHARE OF data,b,pin NOWAIT;
 IF NOT FOUND THEN
   IF EXISTS(SELECT FROM hookstride_data.projects WHERE id=NEW.project_id AND versioned_billing_target_id IS NOT NULL)
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling control target unavailable'; END IF;
   RETURN NEW;
 END IF;
 IF TG_TABLE_NAME='polling_consumers'
     AND (EXISTS(SELECT FROM hookstride_data.versioned_billing_role_commission c
       WHERE c.kind='polling_publisher' AND c.login_oid=session_user::regrole::oid)
       OR session_user::regrole::oid=(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')) THEN
   -- Only the actual publisher may create the exact default group when
   -- opening the stream; it must hold current paid/Free funding, never history.
   IF session_user::regrole::oid=(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data') THEN
     PERFORM hookstride_data.versioned_paid_owner_projection_deadline(
        'polling_publisher',NEW.project_id,p.target,p.manifest);
   ELSE
     PERFORM hookstride_data.versioned_polling_role_pin('polling_publisher',p.target,p.manifest);
   END IF;
   IF NEW.name<>'default' OR NOT EXISTS(SELECT FROM hookstride_data.versioned_polling_current_funding(NEW.project_id,p.target,p.manifest))
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling default group unavailable'; END IF;
 ELSE
   PERFORM hookstride_data.assert_polling_control_authority(NEW.project_id,NEW.destination_id,true);
 END IF;
 RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_polling_control_insert() FROM PUBLIC;
CREATE OR REPLACE FUNCTION hookstride_data.guard_versioned_polling_group_scope()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $scope$
DECLARE actual_kind text;
BEGIN
 -- Expensive full effective-ACL and actual physical-connection proof
 -- runs once in the enclosing publisher/control wrapper. The adjacent row
 -- guard independently rejects direct DML grants and non-pinned session users.
 IF session_user::regrole::oid=(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data') THEN
   PERFORM hookstride_data.versioned_paid_owner_projection_deadline(
       'polling_publisher',NEW.project_id,NEW.target_id,NEW.runtime_manifest_digest);
   actual_kind:='polling_publisher';
 ELSE
 SELECT c.kind INTO actual_kind FROM hookstride_data.versioned_billing_role_commission c
 WHERE c.login_oid=session_user::regrole::oid AND c.kind IN('polling_publisher','polling_control')
   AND c.target_id=NEW.target_id AND c.runtime_manifest_digest=NEW.runtime_manifest_digest
   AND c.commissioning_until>clock_timestamp();
 IF NOT FOUND OR current_setting('role',true) IS DISTINCT FROM 'none'
   OR has_table_privilege(session_user,'hookstride_data.versioned_polling_group_scope',
      'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
   OR has_any_column_privilege(session_user,'hookstride_data.versioned_polling_group_scope',
      'SELECT,INSERT,UPDATE,REFERENCES')
 THEN RAISE insufficient_privilege USING MESSAGE='versioned polling group writer unavailable'; END IF;
 END IF;
 IF NOT EXISTS(SELECT FROM hookstride_data.event_plan_polling_projection q
   JOIN hookstride_data.projects p ON p.id=q.project_id AND p.versioned_billing_target_id=q.target_id
   JOIN hookstride_data.polling_consumers group_row ON group_row.project_id=q.project_id
      AND group_row.destination_id=NEW.destination_id AND group_row.id=NEW.consumer_id
   JOIN hookstride_data.polling_streams stream ON stream.project_id=group_row.project_id
      AND stream.destination_id=group_row.destination_id
   WHERE q.project_id=NEW.project_id AND q.target_id=NEW.target_id
     AND q.runtime_manifest_digest=NEW.runtime_manifest_digest AND q.config_generation=NEW.config_generation
     AND q.lease_epoch=NEW.lease_epoch AND q.expires_at>clock_timestamp()
     AND (NEW.read_through_position IS NULL OR NEW.read_through_position<stream.next_position))
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling group scope differs'; END IF;
 IF TG_OP='UPDATE' AND (NEW.project_id,NEW.destination_id,NEW.consumer_id,NEW.target_id,NEW.runtime_manifest_digest)
      IS DISTINCT FROM (OLD.project_id,OLD.destination_id,OLD.consumer_id,OLD.target_id,OLD.runtime_manifest_digest)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling group identity differs'; END IF;
 IF actual_kind='polling_control' AND (TG_OP<>'INSERT' OR NEW.read_through_position IS NOT NULL)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling group publisher required'; END IF;
 RETURN NEW;
END;
$scope$;
REVOKE ALL ON FUNCTION hookstride_data.guard_versioned_polling_group_scope() FROM PUBLIC;
CREATE OR REPLACE FUNCTION hookstride_data.refresh_versioned_polling_group_scope()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $refresh$
DECLARE stream record; funding record; has_current boolean;
BEGIN
 IF session_user::regrole::oid=(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data') THEN
   PERFORM hookstride_data.versioned_paid_owner_projection_deadline(
        'polling_publisher',NEW.project_id,NEW.target_id,NEW.runtime_manifest_digest);
 ELSE
   PERFORM hookstride_data.versioned_polling_role_pin('polling_publisher',NEW.target_id,NEW.runtime_manifest_digest);
 END IF;
 IF NOT hookstride_data.versioned_polling_group_scope_private()
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='versioned polling group scope unavailable'; END IF;
 SELECT * INTO funding FROM hookstride_data.versioned_polling_current_funding(
   NEW.project_id,NEW.target_id,NEW.runtime_manifest_digest);
 has_current:=FOUND;
 IF has_current AND (funding.lot_id,funding.custom_period_id,funding.group_limit)
     IS DISTINCT FROM (NEW.lot_id,NEW.custom_period_id,NEW.group_limit)
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='current polling group scope differs'; END IF;
 FOR stream IN SELECT s.destination_id,s.next_position,s.consumer_group_limit
   FROM hookstride_data.polling_streams s
   JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(s.project_id,s.destination_id)
   JOIN public.webhooks_endpoint e ON e.project_id=d.project_id AND e.id=d.id
   WHERE s.project_id=NEW.project_id AND d.active AND d.transport='polling'
     AND e.is_active AND e.transport='polling'
   ORDER BY s.destination_id FOR UPDATE OF s NOWAIT
 LOOP
   IF stream.consumer_group_limit<>NEW.group_limit
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='polling group stream capacity differs'; END IF;
   IF has_current THEN
     INSERT INTO hookstride_data.versioned_polling_group_scope AS scope
       (project_id,destination_id,consumer_id,target_id,runtime_manifest_digest,config_generation,lease_epoch,read_through_position)
     SELECT NEW.project_id,stream.destination_id,ranked.id,NEW.target_id,NEW.runtime_manifest_digest,
       NEW.config_generation,NEW.lease_epoch,
       CASE WHEN ranked.eligible_rank>NEW.group_limit THEN stream.next_position-1 END
     FROM (SELECT c.id,row_number() OVER(ORDER BY (c.name='default') DESC,c.created_at,c.id) eligible_rank
       FROM hookstride_data.polling_consumers c WHERE c.project_id=NEW.project_id
         AND c.destination_id=stream.destination_id) ranked
     ON CONFLICT(project_id,destination_id,consumer_id) DO UPDATE SET
       config_generation=EXCLUDED.config_generation,lease_epoch=EXCLUDED.lease_epoch,
       read_through_position=CASE WHEN EXCLUDED.read_through_position IS NULL THEN NULL
          ELSE least(scope.read_through_position,EXCLUDED.read_through_position) END
     WHERE scope.target_id=EXCLUDED.target_id AND scope.runtime_manifest_digest=EXCLUDED.runtime_manifest_digest;
   ELSE
     -- A historical-only refresh may preserve existing cutoffs and positions
     -- but never invent a new group entitlement.
     UPDATE hookstride_data.versioned_polling_group_scope scope
       SET config_generation=NEW.config_generation,lease_epoch=NEW.lease_epoch
     WHERE scope.project_id=NEW.project_id AND scope.destination_id=stream.destination_id
       AND scope.target_id=NEW.target_id AND scope.runtime_manifest_digest=NEW.runtime_manifest_digest;
   END IF;
   IF EXISTS(SELECT FROM hookstride_data.polling_consumers c
       WHERE c.project_id=NEW.project_id AND c.destination_id=stream.destination_id
         AND NOT EXISTS(SELECT FROM hookstride_data.versioned_polling_group_scope scope
           WHERE (scope.project_id,scope.destination_id,scope.consumer_id)=(c.project_id,c.destination_id,c.id)
             AND scope.target_id=NEW.target_id AND scope.runtime_manifest_digest=NEW.runtime_manifest_digest
             AND scope.config_generation=NEW.config_generation AND scope.lease_epoch=NEW.lease_epoch))
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='polling group historical scope missing'; END IF;
 END LOOP;
 RETURN NEW;
END;
$refresh$;
REVOKE ALL ON FUNCTION hookstride_data.refresh_versioned_polling_group_scope() FROM PUBLIC;
CREATE OR REPLACE FUNCTION hookstride_data.initialize_versioned_polling_group_scope()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $create$
DECLARE q hookstride_data.event_plan_polling_projection%ROWTYPE; paid record;
BEGIN
 IF NOT EXISTS(SELECT FROM hookstride_data.projects WHERE id=NEW.project_id AND versioned_billing_target_id IS NOT NULL)
 THEN RETURN NEW; END IF;
 IF session_user::regrole::oid=(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data') THEN
   SELECT w.target_id,w.runtime_manifest_digest INTO STRICT paid
   FROM hookstride_data.versioned_paid_configuration_witness w
   JOIN hookstride_data.workspace_intake_projects b ON b.workspace_id=w.workspace_id
   WHERE b.project_id=NEW.project_id AND w.activation_xid=pg_current_xact_id();
   PERFORM hookstride_data.versioned_paid_owner_projection_deadline(
       'polling_publisher',NEW.project_id,paid.target_id,paid.runtime_manifest_digest);
   IF NEW.name<>'default' THEN
     RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='atomic paid polling default group only'; END IF;
   RETURN NEW;
 END IF;
 IF EXISTS(SELECT FROM hookstride_data.versioned_billing_role_commission c
      WHERE c.kind='polling_publisher' AND c.login_oid=session_user::regrole::oid)
 THEN RETURN NEW; END IF;
 SELECT * INTO q FROM hookstride_data.event_plan_polling_projection WHERE project_id=NEW.project_id FOR SHARE NOWAIT;
 IF NOT FOUND OR NOT hookstride_data.versioned_polling_group_scope_private()
    OR hookstride_data.versioned_polling_control_capacity(
   q.project_id,q.workspace_id,q.target_id,q.source_fence_epoch)=0
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='new polling group scope unavailable'; END IF;
 INSERT INTO hookstride_data.versioned_polling_group_scope
 VALUES(NEW.project_id,NEW.destination_id,NEW.id,q.target_id,q.runtime_manifest_digest,
        q.config_generation,q.lease_epoch,NULL);
 RETURN NEW;
END;
$create$;
REVOKE ALL ON FUNCTION hookstride_data.initialize_versioned_polling_group_scope() FROM PUBLIC;

CREATE FUNCTION hookstride_data.publish_atomic_paid_polling(
 requested_workspace uuid,requested_target uuid,requested_manifest text)
RETURNS integer LANGUAGE plpgsql SET search_path=pg_catalog AS $owner$
DECLARE item record; deadline timestamptz; published integer:=0;
BEGIN
 IF current_user<>session_user OR current_user::regrole::oid<>
    (SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
   OR NOT hookstride_data.versioned_paid_configuration_private()
   OR NOT EXISTS(SELECT FROM hookstride_data.versioned_paid_configuration_witness w
      WHERE w.workspace_id=requested_workspace AND w.target_id=requested_target
        AND w.runtime_manifest_digest=requested_manifest AND w.activation_xid=pg_current_xact_id())
 THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid polling configuration witness unavailable'; END IF;
 FOR item IN SELECT p.id,p.config_generation FROM public.webhooks_project s
   JOIN hookstride_data.projects p ON p.id=s.id
   WHERE s.account_id=requested_workspace AND s.is_active AND s.environment='production'
     AND (EXISTS(SELECT FROM public.webhooks_endpoint e WHERE e.project_id=s.id AND e.is_active
          AND e.transport='polling')
       OR EXISTS(SELECT FROM hookstride_data.event_plan_polling_projection q WHERE q.project_id=s.id))
   ORDER BY p.id FOR SHARE OF s,p NOWAIT LOOP
   deadline:=hookstride_data.begin_paid_owner_projection(
      'polling_publisher',item.id,requested_target,requested_manifest);
   IF hookstride_data.publish_versioned_polling_projection_internal(
      requested_target,requested_manifest,item.id,item.config_generation,deadline,true) IS NOT TRUE
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid polling projection unavailable'; END IF;
   PERFORM hookstride_data.finish_paid_owner_projection(
      'polling_publisher',item.id,requested_target,requested_manifest);
   published:=published+1;
 END LOOP;
 RETURN published;
END;
$owner$;
REVOKE ALL ON FUNCTION hookstride_data.publish_atomic_paid_polling(uuid,uuid,text) FROM PUBLIC;
CREATE FUNCTION hookstride_data.versioned_paid_owner_projection_private()
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $private$
DECLARE owner_oid oid; rel oid:='hookstride_data.versioned_paid_owner_projection_witness'::regclass::oid;
BEGIN
 SELECT nspowner INTO owner_oid FROM pg_namespace WHERE nspname='hookstride_data';
 RETURN EXISTS(SELECT FROM pg_class c WHERE c.oid=rel AND c.relowner=owner_oid AND c.relkind='r')
   AND NOT EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL
      aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a WHERE c.oid=rel AND a.grantee<>owner_oid)
   AND NOT EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
      WHERE c.attrelid=rel AND a.grantee<>owner_oid)
   AND NOT EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
      AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
      AND (pg_has_role(r.oid,owner_oid,'MEMBER')
        OR pg_has_role(r.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
        OR pg_has_role(r.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
        OR has_table_privilege(r.oid,rel,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
        OR has_any_column_privilege(r.oid,rel,'SELECT,INSERT,UPDATE,REFERENCES')));
END;
$private$;
REVOKE ALL ON FUNCTION hookstride_data.versioned_paid_owner_projection_private() FROM PUBLIC;
DO $acl$
DECLARE owner_oid oid; f oid;
BEGIN
 owner_oid:=current_user::regrole::oid;
 IF current_user<>session_user OR owner_oid<>(SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')
   OR NOT hookstride_data.versioned_paid_owner_projection_private()
 THEN RAISE insufficient_privilege USING MESSAGE='paid polling owner unavailable'; END IF;
 FOREACH f IN ARRAY ARRAY[
   'hookstride_data.versioned_paid_owner_publisher_deadline(text,uuid,uuid,text)'::regprocedure::oid,
   'hookstride_data.versioned_paid_owner_projection_private()'::regprocedure::oid,
   'hookstride_data.guard_paid_owner_projection_witness()'::regprocedure::oid,
   'hookstride_data.require_consumed_paid_owner_projection_witness()'::regprocedure::oid,
   'hookstride_data.begin_paid_owner_projection(text,uuid,uuid,text)'::regprocedure::oid,
   'hookstride_data.versioned_paid_owner_projection_deadline(text,uuid,uuid,text)'::regprocedure::oid,
   'hookstride_data.finish_paid_owner_projection(text,uuid,uuid,text)'::regprocedure::oid,
   'hookstride_data.publish_versioned_polling_projection_internal(uuid,text,uuid,bigint,timestamptz,boolean)'::regprocedure::oid,
   'hookstride_data.publish_atomic_paid_polling(uuid,uuid,text)'::regprocedure::oid
 ] LOOP
  IF NOT EXISTS(SELECT FROM pg_proc WHERE oid=f AND proowner=owner_oid)
   OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
      WHERE p.oid=f AND a.grantee<>owner_oid)
   OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND NOT r.rolsuper
      AND r.rolname NOT IN('pg_read_all_data','pg_write_all_data')
      AND (pg_has_role(r.oid,owner_oid,'MEMBER') OR has_function_privilege(r.oid,f,'EXECUTE')))
  THEN RAISE insufficient_privilege USING MESSAGE='paid polling owner ACL unavailable'; END IF;
 END LOOP;
END;
$acl$;
