-- Disposable shared PostgreSQL only. All synthetic rows roll back.
\set ON_ERROR_STOP on
BEGIN;
DO $$
BEGIN
    IF current_database() <> 'hookstride_production_fixture'
       OR session_user <> 'ci' OR current_user <> 'ci'
       OR EXISTS (SELECT FROM hookstride_data.projects) THEN
        RAISE EXCEPTION 'Publisher rehearsal requires the empty CI bootstrap database';
    END IF;
END;
$$;

-- Alter only the disposable rollback fixture before any deferred FK events.
ALTER TABLE public.webhooks_project DROP CONSTRAINT IF EXISTS wh_project_environment_production_only;

-- Source workspace, two fenced projects, and a foreign project.
INSERT INTO public.webhooks_account (id, name, slug, is_active, created_at, updated_at) VALUES
 ('10000000-0000-4000-8000-000000000001', 'Publisher fixture', 'publisher-fixture', true, now(), now()),
 ('10000000-0000-4000-8000-000000000002', 'Foreign fixture', 'foreign-fixture', true, now(), now());
INSERT INTO public.webhooks_project
 (id, account_id, name, slug, is_active, django_admission_epoch, created_at, updated_at) VALUES
 ('20000000-0000-4000-8000-000000000001', '10000000-0000-4000-8000-000000000001',
  'First', 'first', true, '30000000-0000-4000-8000-000000000001', now(), now()),
 ('20000000-0000-4000-8000-000000000002', '10000000-0000-4000-8000-000000000001',
  'Second', 'second', true, '30000000-0000-4000-8000-000000000001', now(), now()),
 ('20000000-0000-4000-8000-000000000003', '10000000-0000-4000-8000-000000000002',
  'Foreign', 'foreign', true, NULL, now(), now());

-- Simulate ordinary source-side reservation and completed prior settlement.
INSERT INTO public.billing_workspacegoallocation
 (id, workspace_id, epoch, target_id, month, source, expires_at, units, project_ids, consumed)
SELECT '30000000-0000-4000-8000-000000000001'::uuid,
  '10000000-0000-4000-8000-000000000001'::uuid,
  1, id, (date_trunc('month', now() AT TIME ZONE 'UTC') - interval '1 month')::date,
  'free', now() - interval '1 day', 10,
  '["20000000-0000-4000-8000-000000000001","20000000-0000-4000-8000-000000000002"]'::jsonb, 2
FROM hookstride_data.workspace_escrow_authority WHERE singleton
UNION ALL
SELECT '30000000-0000-4000-8000-000000000002'::uuid,
  '10000000-0000-4000-8000-000000000001'::uuid,
  2, id, date_trunc('month', now() AT TIME ZONE 'UTC')::date,
  'free', now() + interval '1 day', 17,
  '["20000000-0000-4000-8000-000000000001","20000000-0000-4000-8000-000000000002"]'::jsonb, NULL
FROM hookstride_data.workspace_escrow_authority WHERE singleton;

INSERT INTO hookstride_data.projects
 (id, active, config_expires_at, delivery_authority_login, delivery_publisher_login,
  delivery_authority_epoch, delivery_authority_handoff_epoch, delivery_authority_allocation_id,
  delivery_authority_grant_epoch)
SELECT id, true, now(), 'hookstride_prod_go_worker'::regrole::oid,
  'hookstride_prod_go_publisher'::regrole::oid, 1,
  '30000000-0000-4000-8000-000000000001', '30000000-0000-4000-8000-000000000001', 1
FROM public.webhooks_project WHERE account_id = '10000000-0000-4000-8000-000000000001';
INSERT INTO hookstride_data.projects(id, active)
VALUES ('20000000-0000-4000-8000-000000000003', false);
INSERT INTO hookstride_data.workspace_intake_projects(project_id, workspace_id)
SELECT id, account_id FROM public.webhooks_project WHERE account_id IN (
 '10000000-0000-4000-8000-000000000001', '10000000-0000-4000-8000-000000000002');
INSERT INTO hookstride_data.workspace_intake_grants
 (workspace_id, month, allocation_id, allocation_epoch, allocated, consumed, expires_at, sealed_at)
SELECT workspace_id, month, id, epoch, units, consumed, expires_at, now()
FROM public.billing_workspacegoallocation WHERE id = '30000000-0000-4000-8000-000000000001';
INSERT INTO hookstride_data.workspace_intake_grant_projects(allocation_id, project_id)
SELECT '30000000-0000-4000-8000-000000000001', id FROM public.webhooks_project
WHERE account_id = '10000000-0000-4000-8000-000000000001';

-- Simulate the future additive execution-environment schema only inside
-- this disposable rollback-only fixture; do not activate Testing in main.
INSERT INTO public.webhooks_project
 (id,account_id,name,slug,is_active,environment,django_admission_epoch,created_at,updated_at) VALUES
 ('20000000-0000-4000-8000-000000000004','10000000-0000-4000-8000-000000000001',
  'Testing sibling','testing-sibling',true,'testing',NULL,now(),now()),
 ('20000000-0000-4000-8000-000000000005','10000000-0000-4000-8000-000000000002',
  'Testing sibling','testing-sibling',true,'testing',NULL,now(),now());

-- A fenced Testing row is inconsistent even when archived. Deny before grant publication.
SAVEPOINT fenced_testing_grant;
UPDATE public.webhooks_project SET django_admission_epoch='30000000-0000-4000-8000-000000000001',
    is_active=false WHERE id='20000000-0000-4000-8000-000000000004';
SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
DO $$
BEGIN
    BEGIN
        PERFORM hookstride_data.publish_commissioned_workspace_grant(
          '10000000-0000-4000-8000-000000000001','30000000-0000-4000-8000-000000000002',
          (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton),
          '30000000-0000-4000-8000-000000000001');
        RAISE EXCEPTION 'Publisher accepted fenced archived Testing sibling';
    EXCEPTION WHEN insufficient_privilege THEN
        IF SQLERRM <> 'Non-Production project has a legacy admission fence' THEN RAISE; END IF;
    END;
END;
$$;
RESET SESSION AUTHORIZATION;
ROLLBACK TO SAVEPOINT fenced_testing_grant;
RELEASE SAVEPOINT fenced_testing_grant;

-- SET ROLE is not a publisher login. Actual session identity is mandatory.
SET ROLE hookstride_prod_go_publisher;
DO $$
BEGIN
    BEGIN
        PERFORM hookstride_data.publish_commissioned_workspace_grant(
          '10000000-0000-4000-8000-000000000001', '30000000-0000-4000-8000-000000000002',
          (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton),
          '30000000-0000-4000-8000-000000000001');
        RAISE EXCEPTION 'SET ROLE impersonated the publisher';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END;
$$;
RESET ROLE;

SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
DO $$
DECLARE
    pin uuid := (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton);
BEGIN
    -- No direct table reads/writes, no source-data access, no scope mutation.
    BEGIN
        PERFORM 1 FROM public.webhooks_project;
        RAISE EXCEPTION 'Publisher read private Django project rows';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        UPDATE hookstride_data.projects SET active = false;
        RAISE EXCEPTION 'Publisher modified operator-owned authority';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        UPDATE hookstride_data.workspace_intake_grants SET allocated = 100000;
        RAISE EXCEPTION 'Publisher modified the balance directly';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        DELETE FROM hookstride_data.workspace_intake_projects;
        RAISE EXCEPTION 'Publisher reassigned workspace bindings';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM hookstride_data.publish_commissioned_workspace_grant(
          '10000000-0000-4000-8000-000000000002', '30000000-0000-4000-8000-000000000002',
          pin, '30000000-0000-4000-8000-000000000001');
        RAISE EXCEPTION 'Publisher crossed a workspace boundary';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM hookstride_data.publish_commissioned_workspace_grant(
          '10000000-0000-4000-8000-000000000001', '30000000-0000-4000-8000-000000000002',
          '00000000-0000-4000-8000-000000000001',
          '30000000-0000-4000-8000-000000000001');
        RAISE EXCEPTION 'Publisher accepted a wrong database pin';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM hookstride_data.publish_commissioned_workspace_grant(
          '10000000-0000-4000-8000-000000000001', '30000000-0000-4000-8000-000000000002',
          pin, '30000000-0000-4000-8000-000000000003');
        RAISE EXCEPTION 'Publisher accepted a stale handoff';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END;
$$;
RESET SESSION AUTHORIZATION;

-- A prior un-settled source balance must not open a second grant.
UPDATE public.billing_workspacegoallocation SET consumed = NULL
WHERE id = '30000000-0000-4000-8000-000000000001';
SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
DO $$
BEGIN
    BEGIN
        PERFORM hookstride_data.publish_commissioned_workspace_grant(
          '10000000-0000-4000-8000-000000000001', '30000000-0000-4000-8000-000000000002',
          (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton),
          '30000000-0000-4000-8000-000000000001');
        RAISE EXCEPTION 'Publisher opened a grant before prior settlement';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END;
$$;
RESET SESSION AUTHORIZATION;
UPDATE public.billing_workspacegoallocation SET consumed = 2
WHERE id = '30000000-0000-4000-8000-000000000001';

-- Scope checks do not trust the correct login or matching grant ID alone.
UPDATE hookstride_data.workspace_intake_projects
SET workspace_id = '10000000-0000-4000-8000-000000000002'
WHERE project_id = '20000000-0000-4000-8000-000000000002';
SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
DO $$
BEGIN
    BEGIN
        PERFORM hookstride_data.publish_commissioned_workspace_grant(
          '10000000-0000-4000-8000-000000000001', '30000000-0000-4000-8000-000000000002',
          (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton),
          '30000000-0000-4000-8000-000000000001');
        RAISE EXCEPTION 'Publisher accepted a foreign project binding';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END;
$$;
RESET SESSION AUTHORIZATION;
UPDATE hookstride_data.workspace_intake_projects
SET workspace_id = '10000000-0000-4000-8000-000000000001'
WHERE project_id = '20000000-0000-4000-8000-000000000002';

DO $$
BEGIN
    IF EXISTS (SELECT FROM hookstride_data.workspace_intake_grants
               WHERE allocation_id = '30000000-0000-4000-8000-000000000002') THEN
        RAISE EXCEPTION 'A refused publication wrote a grant';
    END IF;
END;
$$;

-- Actual publisher session can now provision exactly the reserved capacity,
-- and retry the same operation without charging again or changing authority.
SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
SELECT hookstride_data.publish_commissioned_workspace_grant(
 '10000000-0000-4000-8000-000000000001', '30000000-0000-4000-8000-000000000002',
 (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton),
 '30000000-0000-4000-8000-000000000001');
SELECT hookstride_data.publish_commissioned_workspace_grant(
 '10000000-0000-4000-8000-000000000001', '30000000-0000-4000-8000-000000000002',
 (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton),
 '30000000-0000-4000-8000-000000000001');
RESET SESSION AUTHORIZATION;
DO $$
BEGIN
    IF (SELECT count(*) FROM hookstride_data.workspace_intake_grants) <> 2
       OR NOT EXISTS (
           SELECT FROM hookstride_data.workspace_intake_grants
           WHERE allocation_id = '30000000-0000-4000-8000-000000000002'
             AND allocated = 17 AND consumed = 0 AND sealed_at IS NULL
       )
       OR (SELECT count(*) FROM hookstride_data.workspace_intake_grant_projects
           WHERE allocation_id = '30000000-0000-4000-8000-000000000002') <> 2
       OR EXISTS (SELECT FROM hookstride_data.projects
          WHERE active AND delivery_authority_allocation_id IS DISTINCT FROM
                '30000000-0000-4000-8000-000000000001'::uuid)
       OR has_function_privilege('hookstride_prod_go_worker',
          'hookstride_data.publish_commissioned_workspace_grant(uuid,uuid,uuid,uuid)', 'EXECUTE')
       OR has_function_privilege('hookstride_prod_go_api',
          'hookstride_data.publish_commissioned_workspace_grant(uuid,uuid,uuid,uuid)', 'EXECUTE') THEN
        RAISE EXCEPTION 'Publisher grant or privilege invariant violated';
    END IF;
END;
$$;

-- A separately commissioned Flex workspace may only extend to the already
-- held source allocation. Consumption and ownership must not move.
UPDATE public.webhooks_project
SET django_admission_epoch = '30000000-0000-4000-8000-000000000003'
WHERE id = '20000000-0000-4000-8000-000000000003';
INSERT INTO public.controlplane_projectsubscription
 (id, project_id, provider, plan_code, status, external_customer_id, external_subscription_id,
  current_period_end, metadata, created_at, updated_at)
VALUES ('40000000-0000-4000-8000-000000000001', '20000000-0000-4000-8000-000000000003',
 'direct', 'flex', 'active', '', '', now() + interval '1 day', '{"flex_credits":20}', now(), now());
INSERT INTO public.billing_workspacegoallocation
 (id, workspace_id, epoch, target_id, month, source, expires_at, units, project_ids,
  subscription_id, period_start)
SELECT '30000000-0000-4000-8000-000000000003', '10000000-0000-4000-8000-000000000002',
 1, id, date_trunc('month', now() AT TIME ZONE 'UTC')::date, 'flex', now() + interval '1 day',
 20, '["20000000-0000-4000-8000-000000000003"]'::jsonb,
 '40000000-0000-4000-8000-000000000001', now() - interval '1 day'
FROM hookstride_data.workspace_escrow_authority WHERE singleton;
UPDATE hookstride_data.projects
SET active = true, delivery_authority_login = 'hookstride_prod_go_worker'::regrole::oid,
    delivery_publisher_login = 'hookstride_prod_go_publisher'::regrole::oid,
    delivery_authority_epoch = 1,
    delivery_authority_handoff_epoch = '30000000-0000-4000-8000-000000000003',
    delivery_authority_allocation_id = '30000000-0000-4000-8000-000000000003',
    delivery_authority_grant_epoch = 1
WHERE id = '20000000-0000-4000-8000-000000000003';
INSERT INTO hookstride_data.workspace_intake_grants
 (workspace_id, month, allocation_id, allocation_epoch, allocated, consumed, expires_at)
SELECT workspace_id, month, id, epoch, 10, 0, expires_at
FROM public.billing_workspacegoallocation WHERE id = '30000000-0000-4000-8000-000000000003';
INSERT INTO hookstride_data.workspace_intake_grant_projects (allocation_id, project_id)
VALUES ('30000000-0000-4000-8000-000000000003', '20000000-0000-4000-8000-000000000003');
-- Materialize the metered counter through the same trigger as production.
INSERT INTO hookstride_data.monthly_usage (project_id, month, accepted)
SELECT '20000000-0000-4000-8000-000000000003', month, 3
FROM public.billing_workspacegoallocation WHERE id = '30000000-0000-4000-8000-000000000003';
SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
SELECT hookstride_data.publish_commissioned_workspace_grant(
 '10000000-0000-4000-8000-000000000002', '30000000-0000-4000-8000-000000000003',
 (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton),
 '30000000-0000-4000-8000-000000000003');
SELECT hookstride_data.publish_commissioned_workspace_grant(
 '10000000-0000-4000-8000-000000000002', '30000000-0000-4000-8000-000000000003',
 (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton),
 '30000000-0000-4000-8000-000000000003');
RESET SESSION AUTHORIZATION;
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM hookstride_data.workspace_intake_grants g
        JOIN public.billing_workspacegoallocation a ON a.id = g.allocation_id
        WHERE g.allocation_id = '30000000-0000-4000-8000-000000000003'
          AND g.allocated = 20 AND g.consumed = 3 AND g.expires_at = a.expires_at
          AND g.sealed_at IS NULL
    ) THEN
        RAISE EXCEPTION 'Publisher did not preserve Flex consumption and expiry';
    END IF;
END;
$$;

-- The restricted publisher can observe only verified metering for a complete
-- commissioned workspace, never read the underlying tables or seal live quota.
SET ROLE hookstride_prod_go_publisher;
DO $$
BEGIN
    BEGIN
        PERFORM hookstride_data.snapshot_commissioned_workspace_grant(
          '10000000-0000-4000-8000-000000000002', '30000000-0000-4000-8000-000000000003',
          (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton),
          '30000000-0000-4000-8000-000000000003', false);
        RAISE EXCEPTION 'SET ROLE impersonated the snapshot publisher';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END;
$$;
RESET ROLE;
SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
DO $$
DECLARE
    pin uuid := (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton);
    snap record;
BEGIN
    SELECT * INTO snap FROM hookstride_data.snapshot_commissioned_workspace_grant(
      '10000000-0000-4000-8000-000000000002', '30000000-0000-4000-8000-000000000003',
      pin, '30000000-0000-4000-8000-000000000003', false);
    IF snap.consumed <> 3 OR snap.project_usage IS DISTINCT FROM
      '{"20000000-0000-4000-8000-000000000003":3}'::jsonb
      OR snap.observed_at IS NULL OR snap.sealed_at IS NOT NULL THEN
        RAISE EXCEPTION 'Publisher usage observation did not match actual metering';
    END IF;
    BEGIN
        PERFORM 1 FROM hookstride_data.monthly_usage;
        RAISE EXCEPTION 'Publisher read unscoped usage';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM hookstride_data.snapshot_commissioned_workspace_grant(
          '10000000-0000-4000-8000-000000000001', '30000000-0000-4000-8000-000000000003',
          pin, '30000000-0000-4000-8000-000000000003', false);
        RAISE EXCEPTION 'Publisher observed another workspace allocation';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM hookstride_data.snapshot_commissioned_workspace_grant(
          '10000000-0000-4000-8000-000000000002', '30000000-0000-4000-8000-000000000003',
          '00000000-0000-4000-8000-000000000001', '30000000-0000-4000-8000-000000000003', false);
        RAISE EXCEPTION 'Publisher observed an unpinned target';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM hookstride_data.snapshot_commissioned_workspace_grant(
          '10000000-0000-4000-8000-000000000002', '30000000-0000-4000-8000-000000000003',
          pin, '30000000-0000-4000-8000-000000000001', false);
        RAISE EXCEPTION 'Publisher observed a stale handoff';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM hookstride_data.snapshot_commissioned_workspace_grant(
          '10000000-0000-4000-8000-000000000002', '30000000-0000-4000-8000-000000000003',
          pin, '30000000-0000-4000-8000-000000000003', true);
        RAISE EXCEPTION 'Publisher sealed a live grant';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END;
$$;
RESET SESSION AUTHORIZATION;

-- Exact ordinary restricted snapshot succeeds above; fenced Testing sibling,
-- even active, must stop the same operation via the explicit scope guard.
SAVEPOINT fenced_testing_snapshot;
UPDATE public.webhooks_project SET django_admission_epoch='30000000-0000-4000-8000-000000000003'
 WHERE id='20000000-0000-4000-8000-000000000005';
SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
DO $$
BEGIN
    BEGIN
        PERFORM hookstride_data.snapshot_commissioned_workspace_grant(
          '10000000-0000-4000-8000-000000000002','30000000-0000-4000-8000-000000000003',
          (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton),
          '30000000-0000-4000-8000-000000000003',false);
        RAISE EXCEPTION 'Publisher observed a workspace with fenced Testing sibling';
    EXCEPTION WHEN insufficient_privilege THEN
        IF SQLERRM <> 'Non-Production project has a legacy admission fence' THEN RAISE; END IF;
    END;
END;
$$;
RESET SESSION AUTHORIZATION;
ROLLBACK TO SAVEPOINT fenced_testing_snapshot;
RELEASE SAVEPOINT fenced_testing_snapshot;

-- Correct workspace, allocation and login are insufficient when the actual
-- target grant membership includes an unrelated project.
INSERT INTO hookstride_data.workspace_intake_grant_projects (allocation_id, project_id)
VALUES ('30000000-0000-4000-8000-000000000003', '20000000-0000-4000-8000-000000000001');
SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
DO $$
BEGIN
    BEGIN
        PERFORM hookstride_data.snapshot_commissioned_workspace_grant(
          '10000000-0000-4000-8000-000000000002', '30000000-0000-4000-8000-000000000003',
          (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton),
          '30000000-0000-4000-8000-000000000003', false);
        RAISE EXCEPTION 'Publisher observed a grant with unrelated project membership';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END;
$$;
RESET SESSION AUTHORIZATION;
DELETE FROM hookstride_data.workspace_intake_grant_projects
WHERE allocation_id = '30000000-0000-4000-8000-000000000003'
  AND project_id = '20000000-0000-4000-8000-000000000001';

-- Simulate a counter discrepancy: the publisher must never return a balance
-- that cannot be justified by the complete project ledger.
UPDATE hookstride_data.workspace_intake_grants SET consumed = 4
WHERE allocation_id = '30000000-0000-4000-8000-000000000003';
SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
DO $$
BEGIN
    BEGIN
        PERFORM hookstride_data.snapshot_commissioned_workspace_grant(
          '10000000-0000-4000-8000-000000000002', '30000000-0000-4000-8000-000000000003',
          (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton),
          '30000000-0000-4000-8000-000000000003', false);
        RAISE EXCEPTION 'Publisher returned inconsistent usage';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END;
$$;
RESET SESSION AUTHORIZATION;
UPDATE hookstride_data.workspace_intake_grants SET consumed = 3
WHERE allocation_id = '30000000-0000-4000-8000-000000000003';

-- A committed source Flex extension that never reached the target must
-- not make the smaller published grant impossible to settle after expiry.
UPDATE public.billing_workspacegoallocation SET units = 25
WHERE id = '30000000-0000-4000-8000-000000000003';
SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
DO $$
BEGIN
    BEGIN
        PERFORM hookstride_data.snapshot_commissioned_workspace_grant(
          '10000000-0000-4000-8000-000000000002', '30000000-0000-4000-8000-000000000003',
          (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton),
          '30000000-0000-4000-8000-000000000003', false);
        RAISE EXCEPTION 'Open snapshot accepted unpublished Flex capacity';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END;
$$;
RESET SESSION AUTHORIZATION;

-- Rehearse an expired allocation and idempotent final snapshots. Sealing
-- must not write source-side settlement: that is a subsequent Django commit.
UPDATE public.billing_workspacegoallocation SET expires_at = now() - interval '1 second'
WHERE id = '30000000-0000-4000-8000-000000000003';
UPDATE hookstride_data.workspace_intake_grants SET expires_at = now() - interval '1 second'
WHERE allocation_id = '30000000-0000-4000-8000-000000000003';
SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
DO $$
DECLARE
    pin uuid := (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton);
    first_snap record;
    retry_snap record;
BEGIN
    SELECT * INTO first_snap FROM hookstride_data.snapshot_commissioned_workspace_grant(
      '10000000-0000-4000-8000-000000000002', '30000000-0000-4000-8000-000000000003',
      pin, '30000000-0000-4000-8000-000000000003', true);
    SELECT * INTO retry_snap FROM hookstride_data.snapshot_commissioned_workspace_grant(
      '10000000-0000-4000-8000-000000000002', '30000000-0000-4000-8000-000000000003',
      pin, '30000000-0000-4000-8000-000000000003', true);
    IF first_snap.consumed <> 3 OR retry_snap.consumed <> 3
       OR first_snap.sealed_at IS NULL OR first_snap.sealed_at IS DISTINCT FROM retry_snap.sealed_at
       OR first_snap.project_usage IS DISTINCT FROM retry_snap.project_usage THEN
        RAISE EXCEPTION 'Publisher did not preserve final metering snapshot';
    END IF;
    BEGIN
        PERFORM hookstride_data.snapshot_commissioned_workspace_grant(
          '10000000-0000-4000-8000-000000000002', '30000000-0000-4000-8000-000000000003',
          pin, '30000000-0000-4000-8000-000000000003', false);
        RAISE EXCEPTION 'Publisher observed sealed usage as open';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END;
$$;
RESET SESSION AUTHORIZATION;
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM hookstride_data.workspace_intake_grants g
        JOIN public.billing_workspacegoallocation a ON a.id = g.allocation_id
        WHERE g.allocation_id = '30000000-0000-4000-8000-000000000003'
          AND g.allocated = 20 AND g.consumed = 3 AND g.sealed_at IS NOT NULL
          AND a.consumed IS NULL AND a.units = 25
    ) OR has_function_privilege('hookstride_prod_go_worker',
        'hookstride_data.snapshot_commissioned_workspace_grant(uuid,uuid,uuid,uuid,boolean)', 'EXECUTE')
       OR has_function_privilege('hookstride_prod_go_api',
        'hookstride_data.snapshot_commissioned_workspace_grant(uuid,uuid,uuid,uuid,boolean)', 'EXECUTE') THEN
        RAISE EXCEPTION 'Publisher snapshot modified source settlement or leaked privilege';
    END IF;
    BEGIN
        UPDATE hookstride_data.monthly_usage SET accepted = 4
        WHERE project_id = '20000000-0000-4000-8000-000000000003';
        RAISE EXCEPTION 'Sealed grant accepted more usage';
    EXCEPTION WHEN SQLSTATE 'HSB02' THEN NULL;
    END;
END;
$$;
ROLLBACK;
