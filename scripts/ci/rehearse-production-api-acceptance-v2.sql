\set ON_ERROR_STOP on
BEGIN;
DO $$
BEGIN
    IF current_database()<>'hookstride_production_fixture' OR session_user<>'ci'
       OR EXISTS(SELECT FROM hookstride_data.projects) THEN RAISE EXCEPTION 'disposable empty fixture required'; END IF;
END;
$$;
-- Disposable fixture only: existing production bootstrap stays exact.
-- The staged hold lifecycle requires one future polling admission column;
-- HTTP-only destination fence remains unchanged and column stays NULL.
ALTER TABLE hookstride_data.projects ADD COLUMN IF NOT EXISTS polling_admission_epoch uuid;
\ir ../../dataplane/production_credit_hold_v2_draft.sql
\ir ../../dataplane/production_api_acceptance_v2_draft.sql
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$ BEGIN
    IF NOT hookstride_data.api_contract_ready() THEN RAISE EXCEPTION 'legacy readiness changed by dormant definitions'; END IF;
    BEGIN
      PERFORM hookstride_data.api_admission_project_v2(decode(repeat('01',32),'hex'),'events:write');
      RAISE EXCEPTION 'dormant v2 granted unexpectedly';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END; $$;
RESET SESSION AUTHORIZATION;
GRANT EXECUTE ON FUNCTION hookstride_data.api_admission_project_v2(bytea,text),
    hookstride_data.api_take_admission_v2(bytea,text,uuid),
    hookstride_data.api_accept_events_v2(bytea,text,bytea,jsonb,uuid,boolean,text,boolean)
    TO hookstride_prod_go_api;
GRANT EXECUTE ON FUNCTION hookstride_data.api_outbound_v2_contract_ready_draft() TO hookstride_prod_go_api;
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
VALUES ('11300000-0000-4000-8000-000000000001',date_trunc('month',now() AT TIME ZONE 'UTC')::date,'11200000-0000-4000-8000-000000000001',1,3,now()+interval '1 day'),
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
       (decode(repeat('05',32),'hex'),'11000000-0000-4000-8000-000000000001',NULL,now()),
       (decode(repeat('06',32),'hex'),'11000000-0000-4000-8000-000000000001',ARRAY['destinations:test'],NULL),
       (decode(repeat('07',32),'hex'),'11000000-0000-4000-8000-000000000002',NULL,NULL);
INSERT INTO hookstride_data.events(id,project_id,destination_id,event_type,payload,status)
VALUES ('33000000-0000-4000-8000-000000000001','11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000001','fixture.replay','{"secret":"fixture"}','failed'),
       ('33000000-0000-4000-8000-000000000002','11000000-0000-4000-8000-000000000002','22000000-0000-4000-8000-000000000003','fixture.replay','{"secret":"foreign"}','failed');


SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$
DECLARE
    k bytea:=decode(repeat('01',32),'hex');
    replay_key bytea:=decode(repeat('02',32),'hex');
    write_key bytea:=decode(repeat('04',32),'hex');
    test_key bytea:=decode(repeat('06',32),'hex');
    foreign_key bytea:=decode(repeat('07',32),'hex');
    fp bytea:=sha256('fixture'::bytea);
    own jsonb:='[{"endpoint":"22000000-0000-4000-8000-000000000001","event_type":"test","payload":{"a":1}}]';
    test_item jsonb:='[{"endpoint":"22000000-0000-4000-8000-000000000001","event_type":"webhook.test","payload":{"source":"destination_test"}}]';
    foreign_items jsonb:='[{"endpoint":"22000000-0000-4000-8000-000000000003","event_type":"test","payload":{}}]';
    identity uuid:='33000000-0000-4000-8000-000000000001';
    foreign_id uuid:='33000000-0000-4000-8000-000000000002';
    r record;
    first_result jsonb;
BEGIN
    IF hookstride_data.api_contract_ready() OR NOT hookstride_data.api_outbound_v2_contract_ready_draft() THEN RAISE EXCEPTION 'outbound candidate role inventory mismatch'; END IF;
    IF hookstride_data.api_admission_project_v2(k,'destinations:test') IS NOT NULL OR
       hookstride_data.api_admission_project_v2(test_key,'events:write') IS NOT NULL OR
       hookstride_data.api_admission_project_v2(test_key,'destinations:test') IS DISTINCT FROM '11000000-0000-4000-8000-000000000001' THEN
        RAISE EXCEPTION 'destination test scope confusion';
    END IF;
    IF NOT hookstride_data.api_take_admission_v2(test_key,'destinations:test','11000000-0000-4000-8000-000000000001') THEN
        RAISE EXCEPTION 'authorized scoped destination test admission refused';
    END IF;
    BEGIN
        PERFORM hookstride_data.api_take_admission_v2(test_key,'destinations:test','11000000-0000-4000-8000-000000000002');
        RAISE EXCEPTION 'foreign project admission allowed';
    EXCEPTION WHEN SQLSTATE 'HSA01' THEN NULL; END;
    SELECT * INTO STRICT r FROM hookstride_data.api_accept_events_v2(write_key,'shared',fp,own,NULL,true,'live',true);
    first_result:=r.result;
    IF r.duplicate OR r.accepted_payload IS DISTINCT FROM '{"a":1}'::jsonb OR r.result->0->>'status'<>'pending' THEN RAISE EXCEPTION 'funded live acceptance failed'; END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_accept_events(write_key,'shared',fp,own,NULL,true);
    IF NOT r.duplicate OR r.result<>first_result OR r.detail IS NOT NULL THEN RAISE EXCEPTION 'legacy retry drift charged/exposed'; END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_accept_events_v2(write_key,'shared',fp,own,NULL,true,'live',false);
    IF NOT r.duplicate OR r.result<>first_result OR r.detail IS NOT NULL OR r.accepted_payload IS NOT NULL THEN RAISE EXCEPTION 'v2 retry drift'; END IF;
    BEGIN
        PERFORM hookstride_data.api_accept_events_v2(k,'shared',sha256('different'::bytea),own,NULL,true,'live',true);
        RAISE EXCEPTION 'conflicting receipt accepted';
    EXCEPTION WHEN SQLSTATE 'HSA03' THEN NULL; END;
    BEGIN
        PERFORM hookstride_data.api_accept_events_v2(k,'foreign',fp,own||foreign_items,NULL,false,'live',true);
        RAISE EXCEPTION 'foreign fanout accepted';
    EXCEPTION WHEN SQLSTATE 'HSA02' THEN NULL; END;
    BEGIN
        PERFORM hookstride_data.api_accept_events_v2(foreign_key,'foreign',fp,own,NULL,false,'live',true);
        RAISE EXCEPTION 'foreign destination accepted';
    EXCEPTION WHEN SQLSTATE 'HSA02' THEN NULL; END;
    BEGIN
        PERFORM hookstride_data.api_accept_events_v2(k,'test-denied',fp,test_item,NULL,false,'destination-test',false);
        RAISE EXCEPTION 'legacy broad key used delegated test scope';
    EXCEPTION WHEN SQLSTATE 'HSA01' THEN NULL; END;
    BEGIN
        PERFORM hookstride_data.api_accept_events_v2(test_key,'fake-test',fp,own,NULL,false,'destination-test',false);
        RAISE EXCEPTION 'arbitrary payload allowed under test scope';
    EXCEPTION WHEN invalid_parameter_value THEN NULL; END;
    SELECT * INTO STRICT r FROM hookstride_data.api_accept_events_v2(test_key,'shared',fp,test_item,NULL,false,'destination-test',false);
    IF r.duplicate OR r.result=first_result OR r.result->0->>'status'<>'pending' OR r.accepted_payload IS NOT NULL THEN RAISE EXCEPTION 'test event scope collided'; END IF;
    BEGIN
        PERFORM hookstride_data.api_accept_events_v2(replay_key,'foreign',sha256(convert_to('replay:'||foreign_id,'UTF8')),NULL,foreign_id,true,'replay',false);
        RAISE EXCEPTION 'foreign replay accepted';
    EXCEPTION WHEN SQLSTATE 'HSA04' THEN NULL; END;
    SELECT * INTO STRICT r FROM hookstride_data.api_accept_events_v2(replay_key,'replay',sha256(convert_to('replay:'||identity,'UTF8')),NULL,identity,true,'replay',false);
    IF r.duplicate OR r.accepted_payload IS NOT NULL OR r.detail IS NOT NULL OR r.accepted_at IS NOT NULL THEN RAISE EXCEPTION 'replay-only disclosed payload'; END IF;
    BEGIN
        PERFORM hookstride_data.api_accept_events_v2(write_key,'unnegotiated',fp,own,NULL,true,'live',false);
        RAISE EXCEPTION 'exhaustion accepted unnegotiated';
    EXCEPTION WHEN SQLSTATE 'HS429' THEN NULL; END;
    BEGIN
        PERFORM hookstride_data.api_accept_events_v2(write_key,'no-worker',fp,own,NULL,true,'live',true);
        RAISE EXCEPTION 'held admission without live worker';
    EXCEPTION WHEN SQLSTATE 'HS429' THEN NULL; END;
    BEGIN
        PERFORM hookstride_data.api_accept_events_v2(replay_key,'held-replay',sha256(convert_to('replay:'||identity,'UTF8')),NULL,identity,true,'replay',true);
        RAISE EXCEPTION 'held replay accepted';
    EXCEPTION WHEN SQLSTATE 'HSA01' THEN NULL; END;
    BEGIN
        PERFORM hookstride_data.api_accept_events_v2(test_key,'held-test',fp,test_item,NULL,false,'destination-test',true);
        RAISE EXCEPTION 'held test accepted';
    EXCEPTION WHEN SQLSTATE 'HSA01' THEN NULL; END;
    BEGIN
        PERFORM hookstride_data.reserve_credit_hold('11000000-0000-4000-8000-000000000001',1,1,1,100,NULL);
        RAISE EXCEPTION 'API direct hold helper allowed';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
    BEGIN
        PERFORM 1 FROM hookstride_data.credit_holds;
        RAISE EXCEPTION 'API direct hold read allowed';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
    BEGIN
        UPDATE hookstride_data.events SET status='pending';
        RAISE EXCEPTION 'API direct event mutation allowed';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END;
$$;
RESET SESSION AUTHORIZATION;
DO $$ BEGIN
    IF (SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id='11300000-0000-4000-8000-000000000001')<>3
       OR (SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id='11300000-0000-4000-8000-000000000002')<>0
       OR (SELECT count(*) FROM hookstride_data.delivery_outbox)<>3
       OR (SELECT count(*) FROM hookstride_data.acceptance_receipts)<>3 OR EXISTS(SELECT FROM hookstride_data.credit_holds)
    THEN RAISE EXCEPTION 'funded/failed ledger drift'; END IF;
END; $$;
-- Synthetic worker-contract lease only in disposable rollback fixture.
UPDATE hookstride_data.credit_hold_runtime SET admission_contract_version=1,worker_until=now()+interval '1 hour' WHERE singleton;
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$
DECLARE
    k bytea:=decode(repeat('04',32),'hex');
    fp bytea:=sha256('held'::bytea);
    own jsonb:='[{"endpoint":"22000000-0000-4000-8000-000000000001","event_type":"test","payload":{"a":1}}]';
    r record;
    original jsonb;
BEGIN
    SELECT * INTO STRICT r FROM hookstride_data.api_accept_events_v2(k,'held',fp,own,NULL,true,'live',true);
    original:=r.result;
    IF r.duplicate OR r.result->0->>'status'<>'held_for_credits' OR r.result->0->>'credit_hold_expires_at' IS NULL THEN RAISE EXCEPTION 'held receipt absent'; END IF;
    SELECT * INTO STRICT r FROM hookstride_data.api_accept_events_v2(k,'held',fp,own,NULL,true,'live',true);
    IF NOT r.duplicate OR r.result<>original OR r.accepted_payload IS NOT NULL THEN RAISE EXCEPTION 'held retry identity drift'; END IF;
END; $$;
RESET SESSION AUTHORIZATION;
DO $$ BEGIN
    IF (SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id='11300000-0000-4000-8000-000000000001')<>3
       OR (SELECT count(*) FROM hookstride_data.delivery_outbox)<>3 OR (SELECT count(*) FROM hookstride_data.credit_holds WHERE state='held')<>1
       OR (SELECT count(*) FROM hookstride_data.events WHERE status='held_for_credits')<>1
       OR (SELECT count(*) FROM hookstride_data.acceptance_receipts)<>4
    THEN RAISE EXCEPTION 'held charged/queued/duplicated'; END IF;
END; $$;
UPDATE hookstride_data.workspace_intake_grants SET allocated=4 WHERE workspace_id='11300000-0000-4000-8000-000000000001';
DO $$
DECLARE h uuid;
BEGIN
    SELECT id INTO STRICT h FROM hookstride_data.credit_holds WHERE state='held';
    IF NOT hookstride_data.fund_credit_hold(h) OR hookstride_data.fund_credit_hold(h) THEN RAISE EXCEPTION 'hold funded more than once or failed'; END IF;
    IF (SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id='11300000-0000-4000-8000-000000000001')<>4
       OR (SELECT count(*) FROM hookstride_data.delivery_outbox)<>4
       OR (SELECT state FROM hookstride_data.credit_holds WHERE id=h)<>'released'
       OR (SELECT active_items FROM hookstride_data.credit_hold_runtime WHERE singleton)<>0
    THEN RAISE EXCEPTION 'funding ledger or outbox drift'; END IF;
END; $$;
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$
DECLARE r record;
BEGIN
    SELECT * INTO STRICT r FROM hookstride_data.api_accept_events_v2(decode(repeat('04',32),'hex'),'held',sha256('held'::bytea),
      '[{"endpoint":"22000000-0000-4000-8000-000000000001","event_type":"test","payload":{"a":1}}]',NULL,true,'live',true);
    IF NOT r.duplicate OR r.result->0->>'status'<>'pending' THEN RAISE EXCEPTION 'funded receipt did not retain identity'; END IF;
END; $$;
RESET SESSION AUTHORIZATION;
REVOKE EXECUTE ON FUNCTION hookstride_data.api_admission_project_v2(bytea,text),
    hookstride_data.api_take_admission_v2(bytea,text,uuid),
    hookstride_data.api_accept_events_v2(bytea,text,bytea,jsonb,uuid,boolean,text,boolean)
    FROM hookstride_prod_go_api;
REVOKE EXECUTE ON FUNCTION hookstride_data.api_outbound_v2_contract_ready_draft() FROM hookstride_prod_go_api;
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$ BEGIN IF NOT hookstride_data.api_contract_ready() THEN RAISE EXCEPTION 'legacy readiness not restored'; END IF; END; $$;
RESET SESSION AUTHORIZATION;
ROLLBACK;
\echo 'Dormant outbound v2 restricted acceptance, realm scope and held funding verified'
