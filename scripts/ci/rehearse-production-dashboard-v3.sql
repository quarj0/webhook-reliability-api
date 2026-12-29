-- Dedicated disposable timing fixture already holds real old and v2 SQL inventory.
\set ON_ERROR_STOP on
BEGIN;
DO $$ BEGIN
 IF current_database()<>'hookstride_production_fixture' OR session_user<>'ci' OR current_user<>'ci'
 THEN RAISE EXCEPTION 'Dashboard read fixture requires isolated CI database'; END IF;
 IF has_function_privilege('hookstride_prod_go_api',
     'hookstride_data.api_actionable_dead_letters_v3(bytea,uuid,integer,bigint)','EXECUTE')
 OR has_function_privilege('hookstride_prod_go_api',
     'hookstride_data.api_dashboard_metrics_v3(bytea,uuid,integer)','EXECUTE')
 OR has_function_privilege('hookstride_prod_go_api',
     'hookstride_data.api_advanced_analytics_v3(bytea,uuid,text)','EXECUTE')
 OR has_function_privilege('hookstride_prod_go_api',
     'hookstride_data.api_dashboard_read_receipt_v3(bytea,uuid,integer,jsonb)','EXECUTE')
 OR has_function_privilege('hookstride_prod_go_api',
     'hookstride_data.api_workspace_allowance_v3(bytea,uuid,uuid,uuid,bigint,uuid,uuid)','EXECUTE')
 OR has_function_privilege('hookstride_prod_go_api',
     'hookstride_data.api_dashboard_security_posture_v3(bytea,uuid,uuid)','EXECUTE')
 THEN RAISE EXCEPTION 'Dormant read SQL granted runtime authority'; END IF;
END $$;
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$ BEGIN
 IF NOT hookstride_data.api_contract_ready() THEN
  RAISE EXCEPTION 'Dormant new functions changed existing exact readiness';
 END IF;
END $$;
RESET SESSION AUTHORIZATION;
-- Test-only grants. Candidate source never grants these or changes readiness.
GRANT EXECUTE ON FUNCTION
 hookstride_data.api_actionable_dead_letters_v3(bytea,uuid,integer,bigint),
 hookstride_data.api_dashboard_metrics_v3(bytea,uuid,integer),
 hookstride_data.api_advanced_analytics_v3(bytea,uuid,text),
 hookstride_data.api_dashboard_read_receipt_v3(bytea,uuid,integer,jsonb),
 hookstride_data.api_workspace_allowance_v3(bytea,uuid,uuid,uuid,bigint,uuid,uuid),
 hookstride_data.api_dashboard_security_posture_v3(bytea,uuid,uuid)
 TO hookstride_prod_go_api;
INSERT INTO hookstride_data.destinations(project_id,id)
VALUES ('11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000002');
INSERT INTO hookstride_data.events
(id,project_id,destination_id,event_type,payload,status,replayed_from,created_at)
SELECT ('77000000-0000-4000-8000-'||lpad(n::text,12,'0'))::uuid,
 ('11000000-0000-4000-8000-00000000000'||CASE WHEN n=11 THEN '2' ELSE '1' END)::uuid,
 ('22000000-0000-4000-8000-00000000000'||CASE WHEN n=9 THEN '2' ELSE '1' END)::uuid,
 'fixture.dashboard',jsonb_build_object('redacted_fixture',n),status,
 CASE WHEN parent IS NOT NULL THEN
 ('77000000-0000-4000-8000-'||lpad(parent::text,12,'0'))::uuid END,
 statement_timestamp()-interval '2 minutes'
FROM (VALUES
 (1,'failed',NULL::integer),(2,'failed',1),(3,'delivered',2),
 (4,'failed',NULL),(5,'pending',4),(6,'failed',NULL),(7,'failed',6),
 (8,'failed',NULL),(9,'delivered',8),(10,'failed',NULL),(11,'delivered',10),
 (12,'failed',NULL),(13,'failed',NULL),(14,'delivered',13),(15,'failed',13)
) fixture(n,status,parent);
INSERT INTO hookstride_data.delivery_attempts
(event_id,attempt_number,http_status,outcome,event_age_ms,internal_pre_dispatch_us,receiver_response_us,due_wait_ms,
 dispatch_duration_us,finished_at,failure_type)
VALUES
 ('77000000-0000-4000-8000-000000000003',1,200,'delivered',1,1000,20000,0,25000,
 statement_timestamp()-interval '119 seconds',NULL),
 ('77000000-0000-4000-8000-000000000009',1,200,'delivered',1,1000,60000,0,75000,
 statement_timestamp()-interval '118 seconds',NULL);
INSERT INTO hookstride_data.delivery_attempts
(event_id,attempt_number,http_status,outcome,event_age_ms,internal_pre_dispatch_us,receiver_response_us,due_wait_ms,
 dispatch_duration_us,finished_at,failure_type)
VALUES ('77000000-0000-4000-8000-000000000012',1,0,'failed',1,1000,NULL,0,NULL,
 statement_timestamp()-interval '117 seconds','unknown_private_text');
-- Corrupt outbox scope is never queue scheduling evidence.
INSERT INTO hookstride_data.delivery_outbox(event_id,scope_project,scope_destination,available_at)
VALUES ('77000000-0000-4000-8000-000000000005',
 '11000000-0000-4000-8000-000000000002','22000000-0000-4000-8000-000000000001',
 statement_timestamp()+interval '1 day');
COMMIT;
