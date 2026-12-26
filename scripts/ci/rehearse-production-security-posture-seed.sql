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
