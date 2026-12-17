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
SELECT workspace_id, month, id, epoch, 10, 3, expires_at
FROM public.billing_workspacegoallocation WHERE id = '30000000-0000-4000-8000-000000000003';
INSERT INTO hookstride_data.workspace_intake_grant_projects (allocation_id, project_id)
VALUES ('30000000-0000-4000-8000-000000000003', '20000000-0000-4000-8000-000000000003');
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
ROLLBACK;
