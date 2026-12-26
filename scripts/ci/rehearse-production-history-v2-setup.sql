-- Disposable fixture only. Workflow concatenates setup, dormant draft, and
-- assertions into one rollback-only transaction on the exact bootstrap DB.
\set ON_ERROR_STOP on
BEGIN;
DO $$ BEGIN
    IF current_database()<>'hookstride_production_fixture' OR session_user<>'ci'
       OR current_user<>'ci' OR EXISTS(SELECT FROM hookstride_data.projects) THEN
        RAISE EXCEPTION 'v2 history requires empty disposable CI bootstrap';
    END IF;
END; $$;
-- Emulate exact additive DEV column types; deliberately not production DDL.
ALTER TABLE hookstride_data.api_keys DROP CONSTRAINT go_api_key_legacy_scope_only;
ALTER TABLE hookstride_data.projects DROP CONSTRAINT go_project_environment_production_only;
ALTER TABLE hookstride_data.destinations DROP CONSTRAINT go_destination_http_transport_only;
ALTER TABLE hookstride_data.events ADD COLUMN credit_hold_expires_at timestamptz;
ALTER TABLE hookstride_data.delivery_attempts
    ADD COLUMN dispatch_duration_us bigint CHECK(dispatch_duration_us>=0),
    ADD COLUMN observed_dns_us bigint CHECK(observed_dns_us>=0),
    ADD COLUMN observed_connect_us bigint CHECK(observed_connect_us>=0),
    ADD COLUMN observed_tls_us bigint CHECK(observed_tls_us>=0),
    ADD COLUMN request_signing_protocol text CHECK(request_signing_protocol IN ('hookstride_hmac','standard_webhooks')),
    ADD COLUMN request_header_evidence jsonb,
    ADD COLUMN response_header_evidence jsonb;
-- Exact lease identity shape from staged polling_lease_schema.sql; no runtime grant.
CREATE UNIQUE INDEX polling_credential_scope_digest_fixture_idx
    ON hookstride_data.polling_credentials(digest,project_id,destination_id,consumer_id);
CREATE TABLE hookstride_data.polling_group_leases(
    project_id uuid NOT NULL,
    destination_id uuid NOT NULL,
    consumer_id uuid NOT NULL,
    position bigint NOT NULL,
    lease_id uuid NOT NULL,
    lease_epoch uuid NOT NULL,
    credential_digest bytea NOT NULL CHECK(octet_length(credential_digest)=32),
    expires_at timestamptz NOT NULL CHECK(isfinite(expires_at)),
    acknowledged_at timestamptz,
    PRIMARY KEY(project_id,destination_id,consumer_id,position),
    FOREIGN KEY(project_id,destination_id,consumer_id)
        REFERENCES hookstride_data.polling_consumers(project_id,destination_id,id) ON DELETE CASCADE,
    FOREIGN KEY(project_id,destination_id,position)
        REFERENCES hookstride_data.polling_items(project_id,destination_id,position) ON DELETE CASCADE,
    FOREIGN KEY(credential_digest,project_id,destination_id,consumer_id)
        REFERENCES hookstride_data.polling_credentials(digest,project_id,destination_id,consumer_id)
        ON DELETE CASCADE
);
REVOKE ALL ON TABLE hookstride_data.polling_group_leases FROM PUBLIC;
INSERT INTO hookstride_data.projects(id,active,config_expires_at,environment) VALUES
 ('11000000-0000-4000-8000-000000000001',true,now()+interval '1 day','production'),
 ('11000000-0000-4000-8000-000000000002',true,now()+interval '1 day','production'),
 ('11000000-0000-4000-8000-000000000003',true,now()+interval '1 day','testing'),
 ('11000000-0000-4000-8000-000000000004',true,NULL,'production'),
 ('11000000-0000-4000-8000-000000000005',true,now()-interval '1 day','production'),
 ('11000000-0000-4000-8000-000000000006',false,now()+interval '1 day','production');
INSERT INTO hookstride_data.destinations(project_id,id,name)
SELECT id,'22000000-0000-4000-8000-000000000001','Fixture receiver'
FROM hookstride_data.projects;
INSERT INTO hookstride_data.destinations(project_id,id,name,transport)
VALUES ('11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000002','Polling','polling'),
       ('11000000-0000-4000-8000-000000000002','22000000-0000-4000-8000-000000000002','Foreign polling','polling');
INSERT INTO hookstride_data.events(id,project_id,destination_id,event_type,payload,status)
SELECT ('33000000-0000-4000-8000-00000000000'||right(id::text,1))::uuid,
    id,'22000000-0000-4000-8000-000000000001','fixture.event',jsonb_build_object('project',id),'delivered'
FROM hookstride_data.projects;
INSERT INTO hookstride_data.events(id,project_id,destination_id,event_type,payload,status,credit_hold_expires_at,source_id,idempotency_key) VALUES
 ('33000000-0000-4000-8000-000000000007','11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000001','fixture.pending','{}','pending',NULL,'44000000-0000-4000-8000-000000000001','idem-fixture'),
 ('33000000-0000-4000-8000-000000000008','11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000001','fixture.failed','{}','failed',NULL,NULL,NULL),
 ('33000000-0000-4000-8000-000000000009','11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000002','fixture.poll','{}','pending',NULL,NULL,NULL),
 ('33000000-0000-4000-8000-000000000010','11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000001','fixture.held','{"held":true}','held_for_credits',now()+interval '1 hour',NULL,NULL),
 ('33000000-0000-4000-8000-000000000011','11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000001','fixture.expired','{"expired_secret":"synthetic"}','held_for_credits',now()-interval '1 hour',NULL,NULL),
 ('33000000-0000-4000-8000-000000000012','11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000001','fixture.expired','{"expired_secret":"synthetic"}','expired_for_credits',now()-interval '1 hour',NULL,NULL),
 ('33000000-0000-4000-8000-000000000013','11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000001','fixture.missing_deadline','{"expired_secret":"synthetic"}','held_for_credits',NULL,NULL,NULL),
 ('33000000-0000-4000-8000-000000000014','11000000-0000-4000-8000-000000000002','22000000-0000-4000-8000-000000000002','fixture.foreign_poll','{}','pending',NULL,NULL,NULL),
 ('33000000-0000-4000-8000-000000000015','11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000001','fixture.valid_queue','{}','pending',NULL,NULL,NULL);
-- A corrupted denormalized outbox tuple must not expose another scope's timing.
INSERT INTO hookstride_data.delivery_outbox(event_id,scope_project,scope_destination,available_at)
VALUES ('33000000-0000-4000-8000-000000000007','11000000-0000-4000-8000-000000000002',
 '22000000-0000-4000-8000-000000000001',now()+interval '1 hour'),
 ('33000000-0000-4000-8000-000000000015','11000000-0000-4000-8000-000000000001',
 '22000000-0000-4000-8000-000000000001',now()+interval '2 hour');
INSERT INTO hookstride_data.api_keys(digest,project_id,scopes,expires_at,revoked_at) VALUES
 (decode(repeat('01',32),'hex'),'11000000-0000-4000-8000-000000000001',ARRAY['events:read','metrics:read'],NULL,NULL),
 (decode(repeat('02',32),'hex'),'11000000-0000-4000-8000-000000000002',NULL,NULL,NULL),
 (decode(repeat('03',32),'hex'),'11000000-0000-4000-8000-000000000003',NULL,NULL,NULL),
 (decode(repeat('04',32),'hex'),'11000000-0000-4000-8000-000000000004',NULL,NULL,NULL),
 (decode(repeat('05',32),'hex'),'11000000-0000-4000-8000-000000000005',NULL,NULL,NULL),
 (decode(repeat('06',32),'hex'),'11000000-0000-4000-8000-000000000001',ARRAY['events:write'],NULL,NULL),
 (decode(repeat('07',32),'hex'),'11000000-0000-4000-8000-000000000001',NULL,NULL,now()),
 (decode(repeat('08',32),'hex'),'11000000-0000-4000-8000-000000000001',NULL,now()-interval '1 day',NULL),
 (decode(repeat('09',32),'hex'),'11000000-0000-4000-8000-000000000001',ARRAY['events:read'],NULL,NULL),
 (decode(repeat('10',32),'hex'),'11000000-0000-4000-8000-000000000001',ARRAY['metrics:read'],NULL,NULL),
 (decode(repeat('12',32),'hex'),'11000000-0000-4000-8000-000000000001',ARRAY['events:export'],NULL,NULL),
 (decode(repeat('13',32),'hex'),'11000000-0000-4000-8000-000000000001',NULL,NULL,NULL),
 (decode(repeat('14',32),'hex'),'11000000-0000-4000-8000-000000000006',NULL,NULL,NULL),
 (decode(repeat('15',32),'hex'),'11000000-0000-4000-8000-000000000001',ARRAY['events:read','events:read'],NULL,NULL),
 (decode(repeat('16',32),'hex'),'11000000-0000-4000-8000-000000000001',ARRAY['events:read','wildcard:*'],NULL,NULL);
INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES
 ('11000000-0000-4000-8000-000000000001',decode(repeat('11',32),'hex')),
 ('11000000-0000-4000-8000-000000000002',decode(repeat('09',32),'hex'));
INSERT INTO hookstride_data.delivery_attempts(event_id,attempt_number,http_status,outcome,event_age_ms,
    internal_pre_dispatch_us,receiver_response_us,due_wait_ms,failure_type,dispatch_duration_us,
    observed_dns_us,observed_connect_us,observed_tls_us,request_signing_protocol,request_header_evidence,response_header_evidence)
VALUES ('33000000-0000-4000-8000-000000000001',1,200,'delivered',10,1000,2500,0,'synthetic-secret',5000,100,200,300,
 'hookstride_hmac','{"Content-Type":"application/json","Authorization":"synthetic-secret","X-Webhook-Id":"33000000-0000-4000-8000-000000000001","User-Agent":"synthetic-secret","Cookie":"synthetic-secret","X-Webhook-Signature":"synthetic-secret"}',
 '{"Content-Type":"application/json","Content-Length":"42","Retry-After":"7","Set-Cookie":"synthetic-secret","X-Other":"synthetic-secret"}'),
 ('33000000-0000-4000-8000-000000000008',1,503,'failed',10,1000,2500,0,'receiver_http',5000,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO hookstride_data.polling_streams(project_id,destination_id,next_position,consumer_group_limit)
VALUES ('11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000002',2,2),
       ('11000000-0000-4000-8000-000000000002','22000000-0000-4000-8000-000000000002',2,1);
INSERT INTO hookstride_data.polling_items(project_id,destination_id,position,event_id)
VALUES ('11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000002',1,'33000000-0000-4000-8000-000000000009'),
       ('11000000-0000-4000-8000-000000000002','22000000-0000-4000-8000-000000000002',1,'33000000-0000-4000-8000-000000000014');
INSERT INTO hookstride_data.polling_consumers(project_id,destination_id,id,name,acknowledged_position,delivered_position)
VALUES ('11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000002','55000000-0000-4000-8000-000000000001','legacy',1,1),
       ('11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000002','55000000-0000-4000-8000-000000000002','leased',0,1),
       ('11000000-0000-4000-8000-000000000002','22000000-0000-4000-8000-000000000002','55000000-0000-4000-8000-000000000002','foreign',0,0);
INSERT INTO hookstride_data.polling_credentials(digest,project_id,destination_id,consumer_id,can_ack,expires_at)
VALUES (decode(repeat('ab',32),'hex'),'11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000002',
 '55000000-0000-4000-8000-000000000002',true,now()+interval '1 day');
INSERT INTO hookstride_data.polling_group_leases(project_id,destination_id,consumer_id,position,lease_id,lease_epoch,credential_digest,expires_at,acknowledged_at)
VALUES ('11000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000002',
 '55000000-0000-4000-8000-000000000002',1,gen_random_uuid(),gen_random_uuid(),decode(repeat('ab',32),'hex'),now()+interval '1 day',now());
