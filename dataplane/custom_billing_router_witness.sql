-- Dormant Custom witness adapter for permanent versioned billing lineage.
-- Install after complete actual Custom event/inbound and shared queue
-- witness schema. No runtime grant or new acceptance path.

CREATE FUNCTION hookstride_data.custom_billing_event_witness(
 event_id uuid,workspace_id uuid,project_id uuid,target_id uuid,requested_xid xid8
) RETURNS boolean LANGUAGE sql SET search_path=pg_catalog AS $witness$
 SELECT requested_xid=pg_current_xact_id() AND (
   EXISTS(SELECT FROM hookstride_data.custom_funded_events d
     JOIN hookstride_data.custom_period_grants g ON g.period_id=d.period_id
       AND g.workspace_id=d.workspace_id
     JOIN hookstride_data.events e ON e.id=d.event_id AND e.project_id=d.project_id
       AND e.destination_id=d.destination_id
     WHERE d.event_id=$1 AND d.workspace_id=$2 AND d.project_id=$3 AND g.target_id=$4
       AND d.versioned_acceptance_xid=$5 AND e.versioned_acceptance_xid=$5
       AND hookstride_data.versioned_acceptance_queue_matches(
         d.event_id,d.project_id,d.destination_id,d.queue_kind,$5))
   OR EXISTS(SELECT FROM hookstride_data.custom_inbound_funded_deliveries mapping
     JOIN hookstride_data.custom_funded_inbound_receipts d ON d.receipt_id=mapping.receipt_id
       AND d.project_id=mapping.project_id
     JOIN hookstride_data.custom_period_grants g ON g.period_id=d.period_id
       AND g.workspace_id=d.workspace_id
     JOIN hookstride_data.events e ON e.id=mapping.event_id AND e.project_id=mapping.project_id
       AND e.destination_id=mapping.destination_id AND e.source_id=d.source_id
     WHERE mapping.event_id=$1 AND d.workspace_id=$2 AND mapping.project_id=$3 AND g.target_id=$4
       AND d.versioned_acceptance_xid=$5 AND e.versioned_acceptance_xid=$5
       AND hookstride_data.versioned_acceptance_queue_matches(
         mapping.event_id,mapping.project_id,mapping.destination_id,mapping.queue_kind,$5))
 )
 AND NOT (
   EXISTS(SELECT FROM hookstride_data.custom_funded_events d WHERE d.event_id=$1)
   AND EXISTS(SELECT FROM hookstride_data.custom_inbound_funded_deliveries d WHERE d.event_id=$1)
 );
$witness$;
REVOKE ALL ON FUNCTION hookstride_data.custom_billing_event_witness(uuid,uuid,uuid,uuid,xid8) FROM PUBLIC;

CREATE FUNCTION hookstride_data.custom_billing_inbound_witness(
 receipt_id uuid,workspace_id uuid,project_id uuid,target_id uuid,requested_xid xid8
) RETURNS boolean LANGUAGE sql SET search_path=pg_catalog AS $witness$
 SELECT requested_xid=pg_current_xact_id() AND EXISTS(
   SELECT FROM hookstride_data.custom_funded_inbound_receipts d
   JOIN hookstride_data.custom_period_grants g ON g.period_id=d.period_id
     AND g.workspace_id=d.workspace_id
   JOIN hookstride_data.inbound_receipts r ON r.id=d.receipt_id
     AND r.project_id=d.project_id AND r.source_id=d.source_id
     AND r.fingerprint=d.body_fingerprint AND r.routed=d.routed
   WHERE d.receipt_id=$1 AND d.workspace_id=$2 AND d.project_id=$3 AND g.target_id=$4
     AND d.versioned_acceptance_xid=$5 AND r.versioned_acceptance_xid=$5
     AND (SELECT count(*) FROM hookstride_data.custom_inbound_funded_deliveries m
            WHERE m.receipt_id=d.receipt_id AND m.project_id=d.project_id)=d.routed
     AND NOT EXISTS(
       SELECT FROM hookstride_data.custom_inbound_funded_deliveries m
       WHERE m.receipt_id=d.receipt_id AND m.project_id=d.project_id
         AND NOT EXISTS(SELECT FROM hookstride_data.events e
           WHERE e.id=m.event_id AND e.project_id=d.project_id
             AND e.destination_id=m.destination_id AND e.source_id=d.source_id
             AND e.versioned_acceptance_xid=$5
             AND hookstride_data.versioned_acceptance_queue_matches(
                 m.event_id,m.project_id,m.destination_id,m.queue_kind,$5)))
 );
$witness$;
REVOKE ALL ON FUNCTION hookstride_data.custom_billing_inbound_witness(uuid,uuid,uuid,uuid,xid8) FROM PUBLIC;

DO $acl$
DECLARE owner_oid oid; object_id oid; candidate record;
BEGIN
 SELECT oid INTO owner_oid FROM pg_roles WHERE rolname=current_user;
 IF current_user<>session_user OR (SELECT nspowner FROM pg_namespace WHERE nspname='hookstride_data')<>owner_oid
 THEN RAISE insufficient_privilege USING MESSAGE='Custom billing witness owner unavailable'; END IF;
 FOREACH object_id IN ARRAY ARRAY[
   'hookstride_data.custom_billing_event_witness(uuid,uuid,uuid,uuid,xid8)'::regprocedure::oid,
   'hookstride_data.custom_billing_inbound_witness(uuid,uuid,uuid,uuid,xid8)'::regprocedure::oid
 ] LOOP
   IF (SELECT proowner FROM pg_proc WHERE oid=object_id)<>owner_oid
      OR EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
        WHERE p.oid=object_id AND a.grantee<>owner_oid)
   THEN RAISE insufficient_privilege USING MESSAGE='Custom billing witness function ACL unavailable'; END IF;
   FOR candidate IN SELECT oid FROM pg_roles WHERE oid<>owner_oid AND NOT rolsuper
     AND rolname NOT IN('pg_read_all_data','pg_write_all_data') LOOP
     IF has_function_privilege(candidate.oid,object_id,'EXECUTE')
       OR pg_has_role(candidate.oid,owner_oid,'MEMBER')
     THEN RAISE insufficient_privilege USING MESSAGE='Custom billing witness role unavailable'; END IF;
   END LOOP;
 END LOOP;
END;
$acl$;
