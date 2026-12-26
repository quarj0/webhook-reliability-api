-- Disposable, credential-free shared database only. Synthetic rows are never production data.
\set ON_ERROR_STOP on
BEGIN ISOLATION LEVEL REPEATABLE READ;
DO $$
BEGIN
    IF current_database() <> 'hookstride_production_fixture'
       OR session_user <> 'ci' OR current_user <> 'ci'
       OR EXISTS (SELECT FROM hookstride_data.projects) THEN
        RAISE EXCEPTION 'Configuration rehearsal requires the empty CI bootstrap database';
    END IF;
    ALTER TABLE public.webhooks_project DROP CONSTRAINT IF EXISTS wh_project_environment_production_only;
    -- Add simulated future columns before inserting rows with deferred FK
    -- trigger events. PostgreSQL correctly prohibits DDL after those writes.
    IF NOT EXISTS (SELECT FROM pg_attribute WHERE attrelid='public.webhooks_project'::regclass
        AND attname='environment' AND NOT attisdropped) THEN
        ALTER TABLE public.webhooks_project ADD COLUMN environment text DEFAULT 'production';
        PERFORM set_config('hookstride.fixture_added_environment','true',true);
    END IF;
    IF NOT EXISTS (SELECT FROM pg_attribute WHERE attrelid='public.webhooks_apikey'::regclass
        AND attname='scopes' AND NOT attisdropped) THEN
        ALTER TABLE public.webhooks_apikey ADD COLUMN scopes jsonb;
        PERFORM set_config('hookstride.fixture_added_scopes','true',true);
    END IF;
END;
$$;
INSERT INTO public.webhooks_account (id, name, slug, is_active, created_at, updated_at) VALUES
 ('10000000-0000-4000-8000-000000000010','Configuration fixture','config-fixture',true,now(),now()),
 ('10000000-0000-4000-8000-000000000011','Foreign fixture','config-foreign',true,now(),now());
INSERT INTO public.webhooks_project
 (id, account_id, name, slug, is_active, django_admission_epoch, created_at, updated_at) VALUES
 ('20000000-0000-4000-8000-000000000010','10000000-0000-4000-8000-000000000010',
  'Commissioned','commissioned',true,'30000000-0000-4000-8000-000000000010',now(),now()),
 ('20000000-0000-4000-8000-000000000011','10000000-0000-4000-8000-000000000011',
  'Foreign','foreign',true,NULL,now(),now());
INSERT INTO public.webhooks_project
 (id, account_id, name, slug, is_active, environment, django_admission_epoch, created_at, updated_at)
VALUES ('20000000-0000-4000-8000-000000000012','10000000-0000-4000-8000-000000000010',
  'Testing','testing',true,'testing',NULL,now(),now());
INSERT INTO public.billing_workspacegoallocation
 (id, workspace_id, epoch, target_id, month, source, expires_at, units, project_ids, consumed)
SELECT '30000000-0000-4000-8000-000000000010'::uuid,
 '10000000-0000-4000-8000-000000000010'::uuid, 1, id,
 date_trunc('month', now() AT TIME ZONE 'UTC')::date,'free',now()+interval '1 day',17,
 '["20000000-0000-4000-8000-000000000010"]'::jsonb,NULL
FROM hookstride_data.workspace_escrow_authority WHERE singleton;
INSERT INTO hookstride_data.projects
 (id, active, config_expires_at, delivery_authority_login, delivery_publisher_login,
  delivery_authority_epoch, delivery_authority_handoff_epoch, delivery_authority_allocation_id,
  delivery_authority_grant_epoch)
VALUES ('20000000-0000-4000-8000-000000000010',true,now(),
 'hookstride_prod_go_worker'::regrole::oid,'hookstride_prod_go_publisher'::regrole::oid,1,
 '30000000-0000-4000-8000-000000000010','30000000-0000-4000-8000-000000000010',1);
INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id)
VALUES ('20000000-0000-4000-8000-000000000010','10000000-0000-4000-8000-000000000010');
INSERT INTO hookstride_data.workspace_intake_grants
 (workspace_id,month,allocation_id,allocation_epoch,allocated,expires_at)
SELECT workspace_id,month,id,epoch,units,expires_at FROM public.billing_workspacegoallocation
WHERE id = '30000000-0000-4000-8000-000000000010';
INSERT INTO hookstride_data.workspace_intake_grant_projects(allocation_id,project_id)
VALUES ('30000000-0000-4000-8000-000000000010','20000000-0000-4000-8000-000000000010');
INSERT INTO public.webhooks_apikey
 (id,project_id,name,prefix,key_hash,last_four,is_active,created_at) VALUES
 ('40000000-0000-4000-8000-000000000010','20000000-0000-4000-8000-000000000010',
  'Synthetic','fixturekey01',repeat('a',64),'0001',true,now()),
 ('40000000-0000-4000-8000-000000000011','20000000-0000-4000-8000-000000000011',
  'Foreign','fixturekey02',repeat('b',64),'0002',true,now());
INSERT INTO public.webhooks_endpoint
 (id,project_id,name,url,signing_secret,signing_secret_ciphertext,is_active,created_at,updated_at)
VALUES ('50000000-0000-4000-8000-000000000010','20000000-0000-4000-8000-000000000010',
 'Synthetic receiver','https://receiver.example/','','synthetic-ciphertext',true,now(),now());
INSERT INTO public.ingress_incomingsource
 (id,project_id,name,provider,routing,signing_secret,reference_path,go_managed,is_active,created_at,updated_at)
VALUES ('60000000-0000-4000-8000-000000000010','20000000-0000-4000-8000-000000000010',
 'Synthetic source','custom','rules','synthetic-ciphertext','',true,true,now(),now());

DO $$
DECLARE
    workspace uuid := '10000000-0000-4000-8000-000000000010';
    allocation uuid := '30000000-0000-4000-8000-000000000010';
    pin uuid := (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton);
    config_payload jsonb := jsonb_build_object('version',1,'projects',jsonb_build_array(jsonb_build_object(
      'project_id','20000000-0000-4000-8000-000000000010','retention_days',7,'history_digest',NULL,
      'keys',jsonb_build_array(jsonb_build_object('digest',repeat('a',64),'expires_at',NULL)),
      'destinations',jsonb_build_array(jsonb_build_object('id','50000000-0000-4000-8000-000000000010',
            'name','Synthetic receiver','config',repeat('0',56),'replay_policy',NULL)),
      'inbound',jsonb_build_array(jsonb_build_object('id','60000000-0000-4000-8000-000000000010',
            'config',repeat('0',56),'commit_proof_digest',repeat('b',64))))));
    first_stage uuid;
    second_stage uuid;
    previous_hash bytea;
BEGIN
    BEGIN
        UPDATE public.webhooks_project SET django_admission_epoch=allocation
          WHERE id='20000000-0000-4000-8000-000000000012';
        PERFORM hookstride_data.stage_commissioned_workspace_config(workspace,allocation,pin,allocation,config_payload);
        RAISE EXCEPTION 'Source staged a fenced Testing sibling';
    EXCEPTION WHEN insufficient_privilege THEN
        IF SQLERRM <> 'Non-Production project has a legacy admission fence' THEN RAISE; END IF;
    END;
    -- Staging must not install ciphertext-shaped fixture blobs into runtime tables.
    first_stage := hookstride_data.stage_commissioned_workspace_config(
        workspace,allocation,pin,allocation,config_payload);
    IF first_stage IS NULL OR NOT EXISTS (
        SELECT FROM hookstride_data.production_configuration_stage s
        WHERE s.workspace_id=workspace AND s.stage_id=first_stage AND s.payload=config_payload
          AND s.allocation_id=allocation AND s.target_id=pin AND s.handoff_epoch=allocation
          AND s.expires_at <= s.created_at+interval '60 seconds'
    ) THEN
        RAISE EXCEPTION 'Trusted source snapshot was not staged';
    END IF;
    SELECT source_fingerprint INTO previous_hash FROM hookstride_data.production_configuration_stage
      WHERE workspace_id=workspace;
    BEGIN
        PERFORM hookstride_data.stage_commissioned_workspace_config(workspace,allocation,pin,
            allocation,jsonb_set(config_payload,'{projects,0,keys,0,digest}',to_jsonb(repeat('b',64))));
        RAISE EXCEPTION 'Configuration accepted foreign API key';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM hookstride_data.stage_commissioned_workspace_config(workspace,allocation,pin,
            allocation,jsonb_set(config_payload,'{projects,0,destinations}','[]'));
        RAISE EXCEPTION 'Configuration accepted omitted active destination';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM hookstride_data.stage_commissioned_workspace_config(workspace,allocation,pin,
            allocation,jsonb_set(config_payload,'{projects,0,inbound,0,config}',to_jsonb('not-ciphertext'::text)));
        RAISE EXCEPTION 'Configuration accepted a plaintext-shaped credential';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM hookstride_data.stage_commissioned_workspace_config(workspace,allocation,pin,
            allocation,jsonb_set(config_payload,'{projects,0,project_id}',
                to_jsonb('20000000-0000-4000-8000-000000000011'::text)));
        RAISE EXCEPTION 'Configuration accepted foreign project scope';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM hookstride_data.stage_commissioned_workspace_config(workspace,allocation,
            '00000000-0000-4000-8000-000000000001',allocation,config_payload);
        RAISE EXCEPTION 'Configuration accepted wrong database pin';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    -- Source configuration changes must produce a different source witness.
    UPDATE public.webhooks_endpoint SET url='https://changed.example/'
      WHERE id='50000000-0000-4000-8000-000000000010';
    IF previous_hash IS NOT DISTINCT FROM hookstride_data.configuration_source_fingerprint(
        workspace, ARRAY['20000000-0000-4000-8000-000000000010'::uuid], allocation) THEN
        RAISE EXCEPTION 'Configuration source fingerprint ignored a destination change';
    END IF;
    config_payload := jsonb_set(config_payload,'{projects,0,destinations,0,config}',
        to_jsonb(repeat('1',56)));
    second_stage := hookstride_data.stage_commissioned_workspace_config(
        workspace,allocation,pin,allocation,config_payload);
    IF second_stage=first_stage OR (SELECT count(*) FROM hookstride_data.production_configuration_stage)<>1
       OR EXISTS (SELECT FROM hookstride_data.production_configuration_stage
          WHERE stage_id=first_stage OR source_fingerprint=previous_hash)
       OR EXISTS (SELECT FROM hookstride_data.projects WHERE config_generation<>0)
       OR EXISTS (SELECT FROM hookstride_data.destination_delivery) THEN
        RAISE EXCEPTION 'Configuration staging did not replace the witness safely';
    END IF;
END;
$$;

-- Rehearse additive backend-dev columns against this v1 publisher even
-- before those migrations arrive on this release branch. The real newer
-- database may already prevent such values at write time.
DO $$
DECLARE
    workspace uuid := '10000000-0000-4000-8000-000000000010';
    allocation uuid := '30000000-0000-4000-8000-000000000010';
    pin uuid := (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton);
    config_payload jsonb := (SELECT payload FROM hookstride_data.production_configuration_stage
        WHERE workspace_id=workspace);
BEGIN
    IF current_setting('hookstride.fixture_added_environment',true) = 'true' THEN
        UPDATE public.webhooks_project SET environment='testing'
          WHERE id='20000000-0000-4000-8000-000000000010';
        BEGIN
            PERFORM hookstride_data.stage_commissioned_workspace_config(
                workspace,allocation,pin,allocation,config_payload);
            RAISE EXCEPTION 'Configuration accepted a testing environment as production';
        EXCEPTION WHEN insufficient_privilege THEN NULL;
        END;
        UPDATE public.webhooks_project SET environment='production'
          WHERE id='20000000-0000-4000-8000-000000000010';
    END IF;
    IF current_setting('hookstride.fixture_added_scopes',true) = 'true' THEN
        UPDATE public.webhooks_apikey SET scopes='["events:read"]'
          WHERE id='40000000-0000-4000-8000-000000000010';
        BEGIN
            PERFORM hookstride_data.stage_commissioned_workspace_config(
                workspace,allocation,pin,allocation,config_payload);
            RAISE EXCEPTION 'Configuration silently broadened a restricted API key';
        EXCEPTION WHEN insufficient_privilege THEN NULL;
        END;
        UPDATE public.webhooks_apikey SET scopes=NULL
          WHERE id='40000000-0000-4000-8000-000000000010';
    END IF;
END;
$$;

SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
DO $$
BEGIN
    BEGIN
        PERFORM 1 FROM hookstride_data.production_configuration_stage;
        RAISE EXCEPTION 'Publisher read the source mailbox';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        DELETE FROM hookstride_data.production_configuration_stage;
        RAISE EXCEPTION 'Publisher modified the source mailbox';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM hookstride_data.stage_commissioned_workspace_config(
          '10000000-0000-4000-8000-000000000010','30000000-0000-4000-8000-000000000010',
          (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton),
          '30000000-0000-4000-8000-000000000010','{}');
        RAISE EXCEPTION 'Publisher impersonated the source application';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END;
$$;
RESET SESSION AUTHORIZATION;

-- Commit the source snapshot before the authenticated publisher starts a
-- fresh READ COMMITTED transaction. The CI service database is disposable.
INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at)
VALUES ('20000000-0000-4000-8000-000000000010',now()-interval '1 minute');
SELECT set_config('hookstride.fixture_activation',
    (SELECT activation_id::text FROM hookstride_data.managed_inbound_authority),false);
-- Before operator compatibility attestation, no production refresh proof.
SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
DO $$
BEGIN
    IF hookstride_data.verify_production_publisher(
        (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)) THEN
        RAISE EXCEPTION 'Publisher verified without worker compatibility attestation';
    END IF;
END;
$$;
RESET SESSION AUTHORIZATION;
INSERT INTO hookstride_data.compatible_delivery_logins(login_oid)
VALUES ('hookstride_prod_go_worker'::regrole::oid);

SELECT set_config('hookstride.fixture_stage', hookstride_data.stage_commissioned_workspace_config(
    workspace_id, allocation_id, target_id, handoff_epoch, payload)::text,false)
FROM hookstride_data.production_configuration_stage;
COMMIT;

BEGIN ISOLATION LEVEL READ COMMITTED;
-- The same restricted role can prove the exact binding but cannot read
-- the underlying project roster, change ownership, or attest its worker.
SET ROLE hookstride_prod_go_publisher;
DO $$
BEGIN
    IF hookstride_data.verify_production_publisher(
        (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)) THEN
        RAISE EXCEPTION 'SET ROLE claimed verified publisher identity';
    END IF;
END;
$$;
RESET ROLE;
SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
DO $$
DECLARE
    pin uuid := (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton);
    binding record;
BEGIN
    IF NOT hookstride_data.verify_production_publisher(pin)
       OR hookstride_data.verify_production_publisher('00000000-0000-0000-0000-000000000001') THEN
        RAISE EXCEPTION 'Restricted production preflight did not verify exact database pin';
    END IF;
    SELECT * INTO binding FROM hookstride_data.commissioned_workspace_binding(
        '10000000-0000-4000-8000-000000000010',pin);
    IF binding.handoff_epoch IS DISTINCT FROM '30000000-0000-4000-8000-000000000010'::uuid
       OR binding.allocation_id IS DISTINCT FROM '30000000-0000-4000-8000-000000000010'::uuid THEN
        RAISE EXCEPTION 'Commissioned binding did not match the canonical grant';
    END IF;
    SELECT * INTO binding FROM hookstride_data.commissioned_workspace_binding(
        '10000000-0000-4000-8000-000000000011',pin);
    IF binding.handoff_epoch IS NOT NULL OR binding.allocation_id IS NOT NULL THEN
        RAISE EXCEPTION 'Uncommissioned workspace was reported as commissioned';
    END IF;
    BEGIN
        PERFORM 1 FROM hookstride_data.projects;
        RAISE EXCEPTION 'Restricted publisher got direct project access';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        DELETE FROM hookstride_data.compatible_delivery_logins;
        RAISE EXCEPTION 'Restricted publisher can change compatibility attestation';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END;
$$;
RESET SESSION AUTHORIZATION;
-- Both read-only binding and actual publication are denied for an archived
-- Testing sibling with a legacy Production fence; roll back the synthetic corruption.
SAVEPOINT fenced_testing_config;
UPDATE public.webhooks_project SET django_admission_epoch='30000000-0000-4000-8000-000000000010',
    is_active=false WHERE id='20000000-0000-4000-8000-000000000012';
SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
DO $$
DECLARE
    workspace uuid := '10000000-0000-4000-8000-000000000010';
    allocation uuid := '30000000-0000-4000-8000-000000000010';
    pin uuid := (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton);
BEGIN
    BEGIN
        PERFORM hookstride_data.commissioned_workspace_binding(workspace,pin);
        RAISE EXCEPTION 'Binding accepted archived fenced Testing scope';
    EXCEPTION WHEN insufficient_privilege THEN
        IF SQLERRM <> 'Non-Production project has a legacy admission fence' THEN RAISE; END IF;
    END;
    BEGIN
        PERFORM hookstride_data.publish_commissioned_workspace_config(
            workspace,allocation,pin,allocation,current_setting('hookstride.fixture_stage')::uuid);
        RAISE EXCEPTION 'Publication accepted archived fenced Testing scope';
    EXCEPTION WHEN insufficient_privilege THEN
        IF SQLERRM <> 'Non-Production project has a legacy admission fence' THEN RAISE; END IF;
    END;
END;
$$;
RESET SESSION AUTHORIZATION;
ROLLBACK TO SAVEPOINT fenced_testing_config;
RELEASE SAVEPOINT fenced_testing_config;
-- An active Go row without source handoff/binding is an ownership conflict.
INSERT INTO hookstride_data.projects(id,active)
VALUES ('20000000-0000-4000-8000-000000000011',true);
SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
DO $$
BEGIN
    BEGIN
        PERFORM hookstride_data.commissioned_workspace_binding(
            '10000000-0000-4000-8000-000000000011',
            (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton));
        RAISE EXCEPTION 'Partial ownership was reported as uncommissioned';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END;
$$;
RESET SESSION AUTHORIZATION;
DELETE FROM hookstride_data.projects WHERE id='20000000-0000-4000-8000-000000000011';

-- Changing the source after staging must reject the old snapshot.
UPDATE public.webhooks_endpoint SET url='https://stale.example/'
    WHERE id='50000000-0000-4000-8000-000000000010';
SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
DO $$
BEGIN
    BEGIN
        PERFORM hookstride_data.publish_commissioned_workspace_config(
            '10000000-0000-4000-8000-000000000010','30000000-0000-4000-8000-000000000010',
            (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton),
            '30000000-0000-4000-8000-000000000010',current_setting('hookstride.fixture_stage')::uuid);
        RAISE EXCEPTION 'Publisher accepted stale source configuration';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END;
$$;
RESET SESSION AUTHORIZATION;
UPDATE public.webhooks_endpoint SET url='https://changed.example/'
    WHERE id='50000000-0000-4000-8000-000000000010';

-- A destination or key conflict must roll back all prior writes. The
-- foreign project owns the exact digest staged by the trusted source.
INSERT INTO hookstride_data.projects(id,active)
VALUES ('20000000-0000-4000-8000-000000000011',false);
INSERT INTO hookstride_data.api_keys(digest,project_id)
VALUES (decode(repeat('a',64),'hex'),'20000000-0000-4000-8000-000000000011');
SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
DO $$
DECLARE
    workspace uuid := '10000000-0000-4000-8000-000000000010';
    allocation uuid := '30000000-0000-4000-8000-000000000010';
    pin uuid := (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton);
    stage uuid := current_setting('hookstride.fixture_stage')::uuid;
BEGIN
    BEGIN
        PERFORM hookstride_data.publish_commissioned_workspace_config(workspace,allocation,pin,allocation,gen_random_uuid());
        RAISE EXCEPTION 'Publisher accepted a replaced stage ID';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM hookstride_data.publish_commissioned_workspace_config(
            '10000000-0000-4000-8000-000000000011',allocation,pin,allocation,stage);
        RAISE EXCEPTION 'Publisher accepted foreign workspace';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM hookstride_data.publish_commissioned_workspace_config(workspace,allocation,pin,allocation,stage);
        RAISE EXCEPTION 'Publisher stole a foreign API key';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END;
$$;
RESET SESSION AUTHORIZATION;
DO $$
BEGIN
    IF EXISTS (SELECT FROM hookstride_data.projects WHERE config_generation<>0)
       OR EXISTS (SELECT FROM hookstride_data.destination_delivery)
       OR NOT EXISTS (SELECT FROM hookstride_data.production_configuration_stage
            WHERE stage_id=current_setting('hookstride.fixture_stage')::uuid)
       OR NOT EXISTS (SELECT FROM hookstride_data.api_keys
            WHERE project_id='20000000-0000-4000-8000-000000000011' AND digest=decode(repeat('a',64),'hex')) THEN
        RAISE EXCEPTION 'Failed publication committed partial or foreign changes';
    END IF;
END;
$$;
DELETE FROM hookstride_data.api_keys WHERE project_id='20000000-0000-4000-8000-000000000011';
INSERT INTO hookstride_data.api_keys(digest,project_id)
VALUES (decode(repeat('c',64),'hex'),'20000000-0000-4000-8000-000000000010');
INSERT INTO hookstride_data.destinations(project_id,id,name)
VALUES ('20000000-0000-4000-8000-000000000010','50000000-0000-4000-8000-000000000099','Removed receiver');
INSERT INTO hookstride_data.destination_delivery(project_id,destination_id,config,expires_at)
VALUES ('20000000-0000-4000-8000-000000000010','50000000-0000-4000-8000-000000000099',
    decode(repeat('3',56),'hex'),now()+interval '5 minutes');
SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
DO $$
DECLARE
    workspace uuid := '10000000-0000-4000-8000-000000000010';
    allocation uuid := '30000000-0000-4000-8000-000000000010';
    pin uuid := (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton);
    stage uuid := current_setting('hookstride.fixture_stage')::uuid;
BEGIN
    PERFORM hookstride_data.publish_commissioned_workspace_config(workspace,allocation,pin,allocation,stage);
    BEGIN
        PERFORM hookstride_data.publish_commissioned_workspace_config(workspace,allocation,pin,allocation,stage);
        RAISE EXCEPTION 'Consumed stage renewed the lease twice';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END;
$$;
RESET SESSION AUTHORIZATION;
DO $$
DECLARE project uuid := '20000000-0000-4000-8000-000000000010';
BEGIN
    IF EXISTS (SELECT FROM hookstride_data.production_configuration_stage)
       OR NOT EXISTS (SELECT FROM hookstride_data.projects p
            WHERE p.id=project AND p.active AND p.config_generation=1 AND p.monthly_limit IS NULL
              AND p.config_expires_at>clock_timestamp() AND p.log_retention_days=7)
       OR NOT EXISTS (SELECT FROM hookstride_data.managed_inbound_authority a
            WHERE a.project_id=project AND a.expires_at>clock_timestamp()
              AND a.activation_id<>current_setting('hookstride.fixture_activation')::uuid)
       OR NOT EXISTS (SELECT FROM hookstride_data.api_keys k WHERE k.project_id=project
            AND k.digest=decode(repeat('a',64),'hex') AND k.revoked_at IS NULL)
       OR NOT EXISTS (SELECT FROM hookstride_data.api_keys k WHERE k.project_id=project
            AND k.digest=decode(repeat('c',64),'hex') AND k.revoked_at IS NOT NULL)
       OR NOT EXISTS (SELECT FROM hookstride_data.destination_delivery d WHERE d.project_id=project
            AND d.destination_id='50000000-0000-4000-8000-000000000010'
            AND d.config=decode(repeat('1',56),'hex') AND d.expires_at>clock_timestamp())
       OR NOT EXISTS (SELECT FROM hookstride_data.destinations d WHERE d.project_id=project
            AND d.id='50000000-0000-4000-8000-000000000099' AND NOT d.active)
       OR NOT EXISTS (SELECT FROM hookstride_data.destination_delivery d WHERE d.project_id=project
            AND d.destination_id='50000000-0000-4000-8000-000000000099' AND octet_length(d.config)=0)
       OR NOT EXISTS (SELECT FROM hookstride_data.inbound_source_configs c WHERE c.project_id=project
            AND c.id='60000000-0000-4000-8000-000000000010' AND c.expires_at>clock_timestamp()
            AND c.commit_proof_digest=decode(repeat('b',64),'hex'))
       OR EXISTS (SELECT FROM hookstride_data.projects p WHERE p.id<>project AND p.config_generation<>0) THEN
        RAISE EXCEPTION 'Whole-workspace configuration publication verification failed';
    END IF;
END;
$$;
ROLLBACK;
