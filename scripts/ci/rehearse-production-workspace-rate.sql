-- Disposable hosted fixture only; candidate never grants runtime execution.
\set ON_ERROR_STOP on
BEGIN;
DO $$ BEGIN
 IF current_database()<>'hookstride_production_fixture' OR session_user<>'ci' OR current_user<>'ci'
 THEN RAISE EXCEPTION 'Workspace rate fixture requires isolated CI database'; END IF;
END $$;
-- Previous independent dashboard fixture granted six routines only for its
-- tests. Return to that fixture's pre-grant inventory before rate rehearsal.
REVOKE EXECUTE ON FUNCTION
 hookstride_data.api_actionable_dead_letters_v3(bytea,uuid,integer,bigint),
 hookstride_data.api_dashboard_metrics_v3(bytea,uuid,integer),
 hookstride_data.api_advanced_analytics_v3(bytea,uuid,text),
 hookstride_data.api_dashboard_read_receipt_v3(bytea,uuid,integer,jsonb),
 hookstride_data.api_workspace_allowance_v3(bytea,uuid,uuid,uuid,bigint,uuid,uuid),
 hookstride_data.api_dashboard_security_posture_v3(bytea,uuid,uuid)
 FROM hookstride_prod_go_api;
DO $$ BEGIN
 IF EXISTS (SELECT FROM pg_roles r WHERE r.rolname IN
   ('hookstride_prod_go_api','hookstride_prod_go_worker','hookstride_prod_go_legacy','hookstride_prod_go_publisher')
   AND (has_function_privilege(r.oid,
     'hookstride_data.api_take_workspace_events_v1(bytea,uuid,integer)','EXECUTE')
     OR has_function_privilege(r.oid,
     'hookstride_data.publisher_stamp_workspace_event_rate_v1(uuid,uuid,uuid,uuid)','EXECUTE')
     OR has_table_privilege(r.oid,'hookstride_data.workspace_event_rates','SELECT,INSERT,UPDATE,DELETE')
     OR has_table_privilege(r.oid,'hookstride_data.workspace_event_rate_projects','SELECT,INSERT,UPDATE,DELETE')))
 THEN RAISE EXCEPTION 'Dormant rate authority changed runtime grants'; END IF;
END $$;
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$ BEGIN
 IF NOT hookstride_data.api_contract_ready() THEN
  RAISE EXCEPTION 'Dormant rate authority changed old exact readiness';
 END IF;
END $$;
RESET SESSION AUTHORIZATION;
-- Exactly the existing isolated production-configuration rehearsal's
-- prerequisite: absent operator worker compatibility attestation must fail.
SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
DO $$ BEGIN
 IF hookstride_data.verify_production_publisher(
   (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)) THEN
  RAISE EXCEPTION 'Publisher verified without worker compatibility attestation';
 END IF;
END $$;
RESET SESSION AUTHORIZATION;
INSERT INTO hookstride_data.compatible_delivery_logins(login_oid)
 VALUES ('hookstride_prod_go_worker'::regrole::oid);
SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
DO $$ BEGIN
 IF NOT hookstride_data.verify_production_publisher(
   (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)) THEN
  RAISE EXCEPTION 'Dormant rate authority changed attested publisher readiness';
 END IF;
END $$;
RESET SESSION AUTHORIZATION;
GRANT EXECUTE ON FUNCTION hookstride_data.api_take_workspace_events_v1(bytea,uuid,integer)
 TO hookstride_prod_go_api;
GRANT EXECUTE ON FUNCTION hookstride_data.publisher_stamp_workspace_event_rate_v1(uuid,uuid,uuid,uuid)
 TO hookstride_prod_go_publisher;
ALTER ROLE hookstride_prod_go_publisher PASSWORD 'disposable-workspace-rate-fixture';
COMMIT;
