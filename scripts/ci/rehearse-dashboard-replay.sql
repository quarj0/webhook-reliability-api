-- Disposable PostgreSQL fixture with production acceptance and replay SQL installed.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL search_path=hookstride_data,pg_catalog;
INSERT INTO projects(id,config_expires_at,delivery_authority_epoch,delivery_authority_login,
 delivery_authority_handoff_epoch,delivery_authority_allocation_id,delivery_authority_grant_epoch)
VALUES (md5('project')::uuid,now()+interval '5 minutes',1,'hookstride_prod_go_worker'::regrole,
 md5('handoff')::uuid,md5('grant')::uuid,1);
INSERT INTO workspace_intake_projects VALUES(md5('project')::uuid,md5('workspace')::uuid);
INSERT INTO workspace_intake_grants(workspace_id,month,allocated,expires_at,allocation_id,allocation_epoch)
VALUES(md5('workspace')::uuid,date_trunc('month',now() AT TIME ZONE 'UTC')::date,1,
 now()+interval '5 minutes',md5('grant')::uuid,1);
INSERT INTO workspace_intake_grant_projects VALUES(md5('grant')::uuid,md5('project')::uuid);
INSERT INTO destinations(project_id,id) VALUES(md5('project')::uuid,md5('destination')::uuid);
INSERT INTO events(id,project_id,destination_id,event_type,payload,status)
VALUES(md5('event')::uuid,md5('project')::uuid,md5('destination')::uuid,'test','{}','failed');
INSERT INTO dashboard_replay_keys VALUES(md5('project')::uuid,md5('workspace')::uuid,
 md5('handoff')::uuid,0,sha256('test'),false,now()+interval '5 minutes');
SET LOCAL ROLE hookstride_prod_go_api;
DO $$
DECLARE
 p uuid:=md5('project')::uuid;
 w uuid:=md5('workspace')::uuid;
 h uuid:=md5('handoff')::uuid;
 e uuid:=md5('event')::uuid;
 r uuid:=gen_random_uuid();
 k bytea:=sha256('test');
 first_id uuid;
 retry record;
BEGIN
 IF has_table_privilege('hookstride_data.dashboard_replay_keys','SELECT,INSERT,UPDATE,DELETE') THEN
   RAISE EXCEPTION 'runtime has direct replay key access';
 END IF;
 BEGIN
  PERFORM api_dashboard_replay(k,p,gen_random_uuid(),h,false,e,r);
  RAISE EXCEPTION 'foreign workspace accepted';
 EXCEPTION WHEN SQLSTATE 'HSA01' THEN NULL; END;
 BEGIN
  PERFORM api_dashboard_replay(k,p,w,h,true,e,r);
  RAISE EXCEPTION 'free bulk accepted';
 EXCEPTION WHEN SQLSTATE 'HSA01' THEN NULL; END;
 SELECT result_id INTO STRICT first_id FROM api_dashboard_replay(k,p,w,h,false,e,r);
 SELECT * INTO STRICT retry FROM api_dashboard_replay(k,p,w,h,false,e,r);
 IF NOT retry.duplicate OR retry.result_id IS DISTINCT FROM first_id THEN
  RAISE EXCEPTION 'retry did not reuse receipt';
 END IF;
 BEGIN
  PERFORM api_dashboard_replay(k,p,w,h,false,e,gen_random_uuid());
  RAISE EXCEPTION 'over quota accepted';
 EXCEPTION WHEN SQLSTATE 'HS429' THEN NULL; END;
END $$;
RESET ROLE;
DO $$
BEGIN
 IF (SELECT consumed FROM workspace_intake_grants WHERE allocation_id=md5('grant')::uuid)<>1
 OR (SELECT count(*) FROM acceptance_receipts WHERE project_id=md5('project')::uuid)<>1
 OR (SELECT count(*) FROM delivery_outbox WHERE scope_project=md5('project')::uuid)<>1
 OR (SELECT count(*) FROM events WHERE replayed_from=md5('event')::uuid)<>1
 THEN RAISE EXCEPTION 'incorrect quota, receipt or fan-out'; END IF;
END $$;
UPDATE dashboard_replay_keys SET bulk_allowed=true WHERE project_id=md5('project')::uuid;
UPDATE workspace_intake_grants SET allocated=2 WHERE allocation_id=md5('grant')::uuid;
SET LOCAL ROLE hookstride_prod_go_api;
SELECT * FROM api_dashboard_replay(sha256('test'),md5('project')::uuid,md5('workspace')::uuid,
 md5('handoff')::uuid,true,md5('event')::uuid,gen_random_uuid());
RESET ROLE;
UPDATE projects SET config_generation=config_generation+1 WHERE id=md5('project')::uuid;
SET LOCAL ROLE hookstride_prod_go_api;
DO $$
BEGIN
 PERFORM api_dashboard_replay(sha256('test'),md5('project')::uuid,md5('workspace')::uuid,
   md5('handoff')::uuid,false,NULL,NULL);
 RAISE EXCEPTION 'stale capability accepted';
EXCEPTION WHEN SQLSTATE 'HSA01' THEN NULL;
END $$;
RESET ROLE;
ROLLBACK;
