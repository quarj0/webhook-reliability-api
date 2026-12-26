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
