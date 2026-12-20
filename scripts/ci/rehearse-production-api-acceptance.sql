\set ON_ERROR_STOP on
BEGIN;
DO $$
BEGIN
    IF current_database()<>'hookstride_production_fixture' OR session_user<>'ci'
       OR EXISTS(SELECT FROM hookstride_data.projects) THEN RAISE EXCEPTION 'disposable empty fixture required'; END IF;
END;
$$;
ALTER TABLE hookstride_data.api_keys DROP CONSTRAINT go_api_key_legacy_scope_only;
INSERT INTO hookstride_data.projects(id,active,config_expires_at,delivery_authority_login,delivery_publisher_login,delivery_authority_epoch,delivery_authority_handoff_epoch,delivery_authority_allocation_id,delivery_authority_grant_epoch)
VALUES ('11000000-0000-4000-8000-000000000001',true,now()+interval '1 day','hookstride_prod_go_worker'::regrole::oid,'hookstride_prod_go_publisher'::regrole::oid,1,
        '11100000-0000-4000-8000-000000000001','11200000-0000-4000-8000-000000000001',1),
       ('11000000-0000-4000-8000-000000000002',true,now()+interval '1 day','hookstride_prod_go_worker'::regrole::oid,'hookstride_prod_go_publisher'::regrole::oid,1,
        '11100000-0000-4000-8000-000000000002','11200000-0000-4000-8000-000000000002',1);
INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id)
VALUES ('11000000-0000-4000-8000-000000000001','11300000-0000-4000-8000-000000000001'),
       ('11000000-0000-4000-8000-000000000002','11300000-0000-4000-8000-000000000002');
INSERT INTO hookstride_data.workspace_intake_grants(workspace_id,month,allocation_id,allocation_epoch,allocated,expires_at)
VALUES ('11300000-0000-4000-8000-000000000001',date_trunc('month',now() AT TIME ZONE 'UTC')::date,'11200000-0000-4000-8000-000000000001',1,4,now()+interval '1 day'),
       ('11300000-0000-4000-8000-000000000002',date_trunc('month',now() AT TIME ZONE 'UTC')::date,'11200000-0000-4000-8000-000000000002',1,4,now()+interval '1 day');
INSERT INTO hookstride_data.workspace_intake_grant_projects(allocation_id,project_id)
VALUES ('11200000-0000-4000-8000-000000000001','11000000-0000-4000-8000-000000000001'),
       ('11200000-0000-4000-8000-000000000002','11000000-0000-4000-8000-000000000002');
INSERT INTO hookstride_data.destinations(project_id,id)
VALUES ('11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000001'),
       ('11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000002'),
       ('11000000-0000-4000-8000-000000000002','22000000-0000-4000-8000-000000000003');
INSERT INTO hookstride_data.api_keys(digest,project_id,scopes,revoked_at)
VALUES (decode(repeat('01',32),'hex'),'11000000-0000-4000-8000-000000000001',NULL,NULL),
       (decode(repeat('02',32),'hex'),'11000000-0000-4000-8000-000000000001',ARRAY['events:replay'],NULL),
       (decode(repeat('03',32),'hex'),'11000000-0000-4000-8000-000000000001',ARRAY['events:read'],NULL),
       (decode(repeat('04',32),'hex'),'11000000-0000-4000-8000-000000000001',ARRAY['events:write'],NULL),
       (decode(repeat('05',32),'hex'),'11000000-0000-4000-8000-000000000001',NULL,now());
INSERT INTO hookstride_data.events(id,project_id,destination_id,event_type,payload,status)
VALUES ('33000000-0000-4000-8000-000000000001','11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000001','fixture.replay','{"secret":"fixture"}','failed'),
       ('33000000-0000-4000-8000-000000000002','11000000-0000-4000-8000-000000000002','22000000-0000-4000-8000-000000000003','fixture.replay','{"secret":"foreign"}','failed');

SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$
DECLARE
    k bytea:=decode(repeat('01',32),'hex');
    replay_key bytea:=decode(repeat('02',32),'hex');
    write_key bytea:=decode(repeat('04',32),'hex');
    fp bytea:=sha256('fixture'::bytea);
    own jsonb:='[{"endpoint":"22000000-0000-4000-8000-000000000001","event_type":"test","payload":{"a":1}}]';
    second jsonb:='[{"endpoint":"22000000-0000-4000-8000-000000000002","event_type":"test","payload":null}]';
    foreign_items jsonb:='[{"endpoint":"22000000-0000-4000-8000-000000000003","event_type":"test","payload":{}}]';
    identity uuid:='33000000-0000-4000-8000-000000000001';
    foreign_id uuid:='33000000-0000-4000-8000-000000000002';
    r record;
    first_result jsonb;
BEGIN
    IF hookstride_data.api_admission_project(k,'events:write') IS DISTINCT FROM '11000000-0000-4000-8000-000000000001'
       OR hookstride_data.api_admission_project(replay_key,'events:write') IS NOT NULL THEN
        RAISE EXCEPTION 'admission scope failed';
    END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_accept_events(write_key,'single',fp,own,NULL,true);
    first_result:=r.result;
    IF r.duplicate OR r.accepted_payload IS DISTINCT FROM '{"a":1}'::jsonb OR jsonb_array_length(r.result)<>1 THEN
        RAISE EXCEPTION 'single acceptance failed';
    END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_accept_events(write_key,'single',fp,own,NULL,true);
    IF NOT r.duplicate OR r.result<>first_result OR r.detail IS NOT NULL OR r.accepted_payload IS NOT NULL THEN
        RAISE EXCEPTION 'write-only retry exposed history or charged duplicate';
    END IF;
    BEGIN
        PERFORM hookstride_data.api_accept_events(k,'single',sha256('different'::bytea),own,NULL,true);
        RAISE EXCEPTION 'conflicting receipt accepted';
    EXCEPTION WHEN SQLSTATE 'HSA03' THEN NULL; END;
    BEGIN
        PERFORM hookstride_data.api_accept_events(k,'foreign',fp,own||foreign_items,NULL,false);
        RAISE EXCEPTION 'cross-tenant fanout accepted';
    EXCEPTION WHEN SQLSTATE 'HSA02' THEN NULL; END;
    BEGIN
        PERFORM hookstride_data.api_accept_events(decode(repeat('03',32),'hex'),'read-only',fp,own,NULL,true);
        RAISE EXCEPTION 'read-only key wrote';
    EXCEPTION WHEN SQLSTATE 'HSA01' THEN NULL; END;
    BEGIN
        PERFORM hookstride_data.api_accept_events(decode(repeat('05',32),'hex'),'revoked',fp,own,NULL,true);
        RAISE EXCEPTION 'revoked key wrote';
    EXCEPTION WHEN SQLSTATE 'HSA01' THEN NULL; END;
    BEGIN
        PERFORM hookstride_data.api_accept_events(replay_key,'foreign',sha256(convert_to('replay:'||foreign_id,'UTF8')),NULL,foreign_id,true);
        RAISE EXCEPTION 'foreign replay accepted';
    EXCEPTION WHEN SQLSTATE 'HSA04' THEN NULL; END;
    SELECT * INTO STRICT r FROM hookstride_data.api_accept_events(k,'fanout',fp,own||second,NULL,false);
    IF r.duplicate OR jsonb_array_length(r.result)<>2 THEN RAISE EXCEPTION 'fanout failed'; END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_accept_events(replay_key,'replay',sha256(convert_to('replay:'||identity,'UTF8')),NULL,identity,true);
    IF r.duplicate OR r.detail IS NOT NULL OR r.accepted_payload IS NOT NULL OR r.accepted_at IS NOT NULL THEN
        RAISE EXCEPTION 'replay-only credential exposed payload';
    END IF;
    BEGIN
        PERFORM hookstride_data.api_accept_events(k,'over-budget',fp,own,NULL,true);
        RAISE EXCEPTION 'exhausted workspace accepted more';
    EXCEPTION WHEN SQLSTATE 'HS429' THEN NULL; END;
    BEGIN
        PERFORM hookstride_data.api_charge_acceptance('11000000-0000-4000-8000-000000000002',NULL,1);
        RAISE EXCEPTION 'runtime accessed internal metering helper';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END;
$$;
RESET SESSION AUTHORIZATION;
DO $$
BEGIN
    IF (SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id='11300000-0000-4000-8000-000000000001')<>4
       OR (SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id='11300000-0000-4000-8000-000000000002')<>0
       OR (SELECT count(*) FROM hookstride_data.delivery_outbox)<>4
       OR (SELECT count(*) FROM hookstride_data.acceptance_receipts)<>3 THEN
        RAISE EXCEPTION 'acceptance ledger, receipt or outbox drift';
    END IF;
END;
$$;
ROLLBACK;
