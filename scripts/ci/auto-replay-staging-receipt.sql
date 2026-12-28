-- Synthetic, empty staging-named database owned by the CI fixture only.
\set ON_ERROR_STOP on
BEGIN;
DO $fixture$
BEGIN
    IF current_database()<>'hookstride_go_staging'
       OR EXISTS(SELECT FROM hookstride_data.projects)
       OR EXISTS(SELECT FROM hookstride_data.staging_replay_worker_receipt) THEN
        RAISE EXCEPTION 'Expected empty disposable staging fixture';
    END IF;
END;
$fixture$;
INSERT INTO hookstride_data.projects
    (id,active,config_expires_at,config_generation,delivery_authority_login,
     delivery_publisher_login,delivery_authority_epoch,delivery_authority_allocation_id,
     delivery_authority_grant_epoch,delivery_authority_handoff_epoch)
VALUES ('11111111-1111-1111-1111-111111111111',true,clock_timestamp()+interval '5 minutes',7,
    'hookstride_go_fleet_worker'::regrole::oid,'hookstride_go_fleet_publisher'::regrole::oid,1,
    '22222222-2222-2222-2222-222222222222',1,'33333333-3333-3333-3333-333333333333');
INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id)
VALUES ('11111111-1111-1111-1111-111111111111','44444444-4444-4444-4444-444444444444');
INSERT INTO hookstride_data.workspace_intake_grants
    (workspace_id,month,allocated,consumed,expires_at,allocation_id,allocation_epoch)
VALUES ('44444444-4444-4444-4444-444444444444',date_trunc('month',CURRENT_DATE)::date,
    10,1,clock_timestamp()+interval '5 minutes','22222222-2222-2222-2222-222222222222',1);
INSERT INTO hookstride_data.workspace_intake_grant_projects(allocation_id,project_id)
VALUES ('22222222-2222-2222-2222-222222222222','11111111-1111-1111-1111-111111111111');
INSERT INTO hookstride_data.destinations(project_id,id)
VALUES ('11111111-1111-1111-1111-111111111111','55555555-5555-5555-5555-555555555555');
INSERT INTO hookstride_data.destination_delivery
    (project_id,destination_id,config,expires_at,auto_replay_policy,auto_replay_config_digest,auto_replay_activated_at)
VALUES ('11111111-1111-1111-1111-111111111111','55555555-5555-5555-5555-555555555555',
    decode('aa','hex'),clock_timestamp()+interval '5 minutes',decode(repeat('11',32),'hex'),
    sha256(decode('aa','hex')),clock_timestamp()-interval '3 seconds');
INSERT INTO hookstride_data.events
    (id,project_id,destination_id,event_type,payload,status,recovery_policy,
     recovery_failed_at,recovery_replay_count,recovery_due_at,recovery_replayed_at)
VALUES ('66666666-6666-6666-6666-666666666666','11111111-1111-1111-1111-111111111111',
    '55555555-5555-5555-5555-555555555555','booking.confirmed','{"sequence":1}','delivering',
    decode(repeat('11',32),'hex'),clock_timestamp()-interval '1 second',1,
    clock_timestamp()-interval '1 second',clock_timestamp());
INSERT INTO hookstride_data.delivery_outbox
    (event_id,scope_project,scope_destination,available_at,lease_token,auto_replay_policy,completed_attempts)
VALUES ('66666666-6666-6666-6666-666666666666','11111111-1111-1111-1111-111111111111',
    '55555555-5555-5555-5555-555555555555',clock_timestamp()+interval '2 minutes',
    '77777777-7777-7777-7777-777777777777',decode(repeat('11',32),'hex'),1);

SET SESSION AUTHORIZATION hookstride_go_fleet_publisher;
SELECT hookstride_data.publish_recovery_replay(
    '11111111-1111-1111-1111-111111111111',7,
    jsonb_build_array(jsonb_build_object('destination_id','55555555-5555-5555-5555-555555555555',
        'policy',repeat('11',32),'cap',3,'plan','flex')));
DO $publisher$
BEGIN
    IF has_function_privilege('hookstride_data.refresh_staging_replay_worker()','EXECUTE') THEN
        RAISE EXCEPTION 'Publisher can forge worker receipt';
    END IF;
END;
$publisher$;
RESET SESSION AUTHORIZATION;

\if :{?worker_flow}
-- Separate invocation on this empty fixture for the actual Go worker test.
UPDATE hookstride_data.events SET status='pending'
WHERE id='66666666-6666-6666-6666-666666666666';
UPDATE hookstride_data.delivery_outbox SET available_at=clock_timestamp(),lease_token=NULL
WHERE event_id='66666666-6666-6666-6666-666666666666';
COMMIT;
\else
SET SESSION AUTHORIZATION hookstride_go_fleet_worker;
DO $worker$
BEGIN
    IF hookstride_data.refresh_staging_replay_worker() OR
       has_table_privilege('hookstride_data.delivery_outbox','INSERT') OR
       has_column_privilege('hookstride_data.events','recovery_replay_count','UPDATE') THEN
        RAISE EXCEPTION 'Unpinned worker or direct mutation allowed';
    END IF;
END;
$worker$;
SELECT set_config('hookstride.delivery_epoch','1',true);
DO $worker$
BEGIN
    IF NOT hookstride_data.refresh_staging_replay_worker() THEN
        RAISE EXCEPTION 'Restricted pinned worker did not attest';
    END IF;
    IF NOT hookstride_data.staging_replay_dispatch_allowed(
        '66666666-6666-6666-6666-666666666666','77777777-7777-7777-7777-777777777777')
       OR hookstride_data.staging_replay_dispatch_allowed(
        '66666666-6666-6666-6666-666666666666','88888888-8888-8888-8888-888888888888') THEN
        RAISE EXCEPTION 'Exact dispatch lease scope failed';
    END IF;
END;
$worker$;
RESET SESSION AUTHORIZATION;
UPDATE hookstride_data.workspace_intake_grants SET sealed_at=clock_timestamp()
WHERE allocation_id='22222222-2222-2222-2222-222222222222';
SET SESSION AUTHORIZATION hookstride_go_fleet_worker;
DO $worker$
BEGIN
    IF hookstride_data.staging_replay_dispatch_allowed(
       '66666666-6666-6666-6666-666666666666','77777777-7777-7777-7777-777777777777') THEN
        RAISE EXCEPTION 'Sealed grant replay dispatch accepted';
    END IF;
END;
$worker$;
RESET SESSION AUTHORIZATION;
ROLLBACK;
SELECT 'PASS: actual staging replay install, restricted worker receipt, scoped dispatch, sealed grant';
\endif
