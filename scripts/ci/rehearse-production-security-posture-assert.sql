-- Role and API grants remain unchanged until synthetic proof explicitly grants.
DO $$
BEGIN
 IF has_function_privilege('hookstride_prod_go_api',
   'hookstride_data.api_delivery_security_posture(bytea,uuid,uuid)','EXECUTE')
 OR has_function_privilege('hookstride_prod_go_api',
   'hookstride_data.delivery_security_current_authority(uuid)','EXECUTE')
 OR has_function_privilege('hookstride_prod_go_worker',
   'hookstride_data.api_delivery_security_posture(bytea,uuid,uuid)','EXECUTE')
 THEN RAISE EXCEPTION 'Dormant receipt grants leaked'; END IF;
END;
$$;
INSERT INTO hookstride_data.projects(id,active,config_expires_at,environment)
VALUES
 ('11000000-0000-4000-8000-000000000001',true,now()+interval '1 day','production'),
 ('11000000-0000-4000-8000-000000000002',true,now()+interval '1 day','production');
INSERT INTO hookstride_data.destinations(project_id,id)
SELECT id,'22000000-0000-4000-8000-000000000001' FROM hookstride_data.projects;
INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id)
SELECT id,('44000000-0000-4000-8000-00000000000'||right(id::text,1))::uuid
FROM hookstride_data.projects;
INSERT INTO hookstride_data.workspace_intake_grants
(workspace_id,month,allocated,expires_at,allocation_id,allocation_epoch)
SELECT workspace_id,date_trunc('month',now())::date,1000,now()+interval '1 day',
 ('55000000-0000-4000-8000-00000000000'||right(project_id::text,1))::uuid,1
FROM hookstride_data.workspace_intake_projects;
INSERT INTO hookstride_data.workspace_intake_grant_projects(allocation_id,project_id)
SELECT g.allocation_id,wp.project_id FROM hookstride_data.workspace_intake_grants g
JOIN hookstride_data.workspace_intake_projects wp USING(workspace_id);
UPDATE hookstride_data.projects p SET delivery_authority_login='hookstride_prod_go_worker'::regrole::oid,
 delivery_publisher_login='hookstride_prod_go_publisher'::regrole::oid,delivery_authority_epoch=1,
 delivery_authority_allocation_id=('55000000-0000-4000-8000-00000000000'||right(id::text,1))::uuid,
 delivery_authority_grant_epoch=1,
 delivery_authority_handoff_epoch=('66000000-0000-4000-8000-00000000000'||right(id::text,1))::uuid;
INSERT INTO hookstride_data.api_keys(digest,project_id)
VALUES(decode(repeat('01',32),'hex'),'11000000-0000-4000-8000-000000000001');
INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest)
VALUES('11000000-0000-4000-8000-000000000001',decode(repeat('11',32),'hex')),
      ('11000000-0000-4000-8000-000000000002',decode(repeat('22',32),'hex'));
INSERT INTO hookstride_data.events(id,project_id,destination_id,event_type,payload)
VALUES
 ('33000000-0000-4000-8000-000000000001','11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000001','fixture.event','{}'),
 ('33000000-0000-4000-8000-000000000002','11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000001','fixture.event','{}'),
 ('33000000-0000-4000-8000-000000000003','11000000-0000-4000-8000-000000000002','22000000-0000-4000-8000-000000000001','fixture.event','{}'),
 ('33000000-0000-4000-8000-000000000004','11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000001','fixture.event','{}');
INSERT INTO hookstride_data.delivery_outbox(event_id,scope_project,scope_destination,lease_token,available_at)
SELECT id,CASE WHEN right(id::text,1)='4' THEN '11000000-0000-4000-8000-000000000002'::uuid
 ELSE project_id END,destination_id,
 ('77000000-0000-4000-8000-00000000000'||right(id::text,1))::uuid,now()+interval '1 hour'
FROM hookstride_data.events;
-- Corrupt denormalized scope above is never evidence despite valid event/lease.
-- Owner has table maintenance authority but cannot manufacture a worker receipt.
INSERT INTO hookstride_data.delivery_attempts
(event_id,attempt_number,outcome,event_age_ms,internal_pre_dispatch_us,security_policy_version,security_observed_at)
VALUES('33000000-0000-4000-8000-000000000003',99,'failed',1,1,1,now());
SET SESSION AUTHORIZATION hookstride_prod_go_worker;
SELECT set_config('hookstride.delivery_epoch','1',true);
-- Previous worker's INSERT remains unchanged and stamps no observation.
INSERT INTO hookstride_data.delivery_attempts(event_id,attempt_number,outcome,event_age_ms,internal_pre_dispatch_us)
VALUES('33000000-0000-4000-8000-000000000001',2,'failed',1,1);
-- Wrong lease cannot attest.
SELECT set_config('hookstride.security_dispatch_lease','77000000-0000-4000-8000-000000000001',true);
INSERT INTO hookstride_data.delivery_attempts(event_id,attempt_number,outcome,event_age_ms,internal_pre_dispatch_us,security_policy_version)
VALUES('33000000-0000-4000-8000-000000000002',1,'failed',1,1,1);
-- Correct lease but wrong denormalized scope cannot attest.
SELECT set_config('hookstride.security_dispatch_lease','77000000-0000-4000-8000-000000000004',true);
INSERT INTO hookstride_data.delivery_attempts(event_id,attempt_number,outcome,event_age_ms,internal_pre_dispatch_us,security_policy_version)
VALUES('33000000-0000-4000-8000-000000000004',1,'failed',1,1,1);
-- Correct exact scope and lease stamps authoritative identities, ignores caller timestamp.
SELECT set_config('hookstride.security_dispatch_lease','77000000-0000-4000-8000-000000000001',true);
INSERT INTO hookstride_data.delivery_attempts(event_id,attempt_number,outcome,event_age_ms,internal_pre_dispatch_us,
 security_policy_version,security_project_id,security_authority_epoch,security_observed_at)
VALUES('33000000-0000-4000-8000-000000000001',1,'failed',1,1,1,'11000000-0000-4000-8000-000000000002',99,now()-interval '1 year');
RESET SESSION AUTHORIZATION;
DO $$
BEGIN
 IF (SELECT count(*) FROM hookstride_data.delivery_attempts WHERE security_policy_version=1)<>1
 OR NOT EXISTS(SELECT FROM hookstride_data.delivery_attempts WHERE security_policy_version=1
 AND security_project_id='11000000-0000-4000-8000-000000000001'
 AND security_authority_epoch=1 AND security_grant_epoch=1
 AND security_allocation_id='55000000-0000-4000-8000-000000000001'
 AND security_handoff_epoch='66000000-0000-4000-8000-000000000001'
 AND security_observed_at>now()-interval '1 minute')
 THEN RAISE EXCEPTION 'Receipt identity, lease or old worker compatibility failed'; END IF;
END;
$$;
-- Future role permission is exercised only within this rolled back fixture.
GRANT EXECUTE ON FUNCTION hookstride_data.api_delivery_security_posture(bytea,uuid,uuid)
 TO hookstride_prod_go_api;
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$
BEGIN
 IF hookstride_data.api_contract_ready() THEN RAISE EXCEPTION 'Old inventory accepted extra authority'; END IF;
 IF NOT EXISTS(SELECT FROM hookstride_data.api_delivery_security_posture(decode(repeat('11',32),'hex'),
  '11000000-0000-4000-8000-000000000001','66000000-0000-4000-8000-000000000001')
  WHERE runtime_verification='recent_worker_observation' AND observed_at IS NOT NULL)
 THEN RAISE EXCEPTION 'Own receipt unavailable'; END IF;
 IF NOT EXISTS(SELECT FROM hookstride_data.api_delivery_security_posture(decode(repeat('22',32),'hex'),
  '11000000-0000-4000-8000-000000000002','66000000-0000-4000-8000-000000000002')
  WHERE runtime_verification='not_attested' AND observed_at IS NULL)
 THEN RAISE EXCEPTION 'Owner fake receipt leaked'; END IF;
 IF EXISTS(SELECT FROM hookstride_data.api_delivery_security_posture(decode(repeat('11',32),'hex'),
  '11000000-0000-4000-8000-000000000002','66000000-0000-4000-8000-000000000002'))
 OR EXISTS(SELECT FROM hookstride_data.api_delivery_security_posture(decode(repeat('11',32),'hex'),
  '11000000-0000-4000-8000-000000000001','66000000-0000-4000-8000-000000000002'))
 OR EXISTS(SELECT FROM hookstride_data.api_delivery_security_posture(decode(repeat('01',32),'hex'),
  '11000000-0000-4000-8000-000000000001','66000000-0000-4000-8000-000000000001'))
 THEN RAISE EXCEPTION 'Foreign, wrong handoff, ordinary or duplicate key authorized'; END IF;
 BEGIN
   PERFORM * FROM hookstride_data.delivery_attempts;
   RAISE EXCEPTION 'API direct receipt table read allowed';
 EXCEPTION WHEN insufficient_privilege THEN NULL; END;
 BEGIN
   PERFORM * FROM hookstride_data.delivery_security_current_authority('11000000-0000-4000-8000-000000000001');
   RAISE EXCEPTION 'API internal authority helper callable';
 EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END;
$$;
RESET SESSION AUTHORIZATION;
INSERT INTO hookstride_data.api_keys(digest,project_id)
VALUES(decode(repeat('22',32),'hex'),'11000000-0000-4000-8000-000000000001');
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$ BEGIN
 IF EXISTS(SELECT FROM hookstride_data.api_delivery_security_posture(decode(repeat('22',32),'hex'),
  '11000000-0000-4000-8000-000000000002','66000000-0000-4000-8000-000000000002'))
 THEN RAISE EXCEPTION 'Cross-family duplicate digest authorized'; END IF;
END; $$;
RESET SESSION AUTHORIZATION;
UPDATE hookstride_data.delivery_attempts SET security_observed_at=now()-interval '16 minutes'
WHERE security_policy_version=1;
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$
BEGIN
 IF NOT EXISTS(SELECT FROM hookstride_data.api_delivery_security_posture(decode(repeat('11',32),'hex'),
  '11000000-0000-4000-8000-000000000001','66000000-0000-4000-8000-000000000001')
  WHERE runtime_verification='not_attested' AND observed_at IS NULL)
 THEN RAISE EXCEPTION 'Stale receipt disclosed'; END IF;
END;
$$;
RESET SESSION AUTHORIZATION;
-- Renewed timestamp cannot revive stale grant generation.
UPDATE hookstride_data.delivery_attempts SET security_observed_at=now() WHERE security_policy_version=1;
UPDATE hookstride_data.workspace_intake_grants SET allocation_epoch=2
WHERE allocation_id='55000000-0000-4000-8000-000000000001';
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$
BEGIN
 IF EXISTS(SELECT FROM hookstride_data.api_delivery_security_posture(decode(repeat('11',32),'hex'),
  '11000000-0000-4000-8000-000000000001','66000000-0000-4000-8000-000000000001'))
 THEN RAISE EXCEPTION 'Stale grant authority disclosed'; END IF;
END;
$$;
RESET SESSION AUTHORIZATION;
ROLLBACK;
-- Old role/schemas still exactly usable after synthetic fixture.
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$ BEGIN
 IF NOT hookstride_data.api_contract_ready() THEN
   RAISE EXCEPTION 'Legacy readiness changed';
 END IF;
END; $$;
RESET SESSION AUTHORIZATION;
