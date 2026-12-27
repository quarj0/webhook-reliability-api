"""Reviewed effective active workspace plan scope; retain original history."""

from importlib import import_module

from django.db import migrations


def install(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    editor.execute("""
        CREATE OR REPLACE FUNCTION public.hookstride_event_plan_legacy_activation_witness()
        RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $event$
        DECLARE expected_target uuid; new_lot_id uuid; expected_projects uuid[];
        BEGIN
            SELECT n.target_id,n.lot_id INTO expected_target,new_lot_id
            FROM hookstride_data.event_plan_meter_lots n
            JOIN hookstride_data.workspace_escrow_authority a ON a.singleton AND a.id=n.target_id
            WHERE n.purchase_id=NEW.id AND n.workspace_id=NEW.workspace_id
              AND n.published_at=NEW.activated_at AND n.sealed_at IS NULL
              AND n.consumed=0;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE='HSB02',
                    MESSAGE='Event plan target witness missing or initially consumed';
            END IF;
            expected_projects:=hookstride_data.event_plan_exact_active_roster(
                NEW.workspace_id,expected_target);
            IF coalesce(cardinality(expected_projects),0) NOT BETWEEN 1 AND
                 hookstride_data.event_plan_effective_project_limit(
                     NEW.workspace_id,expected_target)
               OR (SELECT array_agg(project_id ORDER BY project_id)
                   FROM hookstride_data.event_plan_meter_projects
                   WHERE lot_id=new_lot_id AND workspace_id=NEW.workspace_id)
                    IS DISTINCT FROM expected_projects
               OR (SELECT array_agg(project_id ORDER BY project_id)
                   FROM hookstride_data.event_plan_meter_current_projects
                   WHERE lot_id=new_lot_id AND workspace_id=NEW.workspace_id)
                    IS DISTINCT FROM expected_projects
               OR EXISTS(SELECT FROM public.billing_eventplanlegacyreservation r
                   LEFT JOIN hookstride_data.event_plan_meter_lots l ON l.source_reservation_id=r.id
                   WHERE r.transition_purchase_id=NEW.id AND (
                       l.lot_id IS NULL OR l.workspace_id<>NEW.workspace_id
                       OR l.target_id<>expected_target OR l.consumed<>0 OR l.sealed_at IS NOT NULL
                       OR l.published_at IS DISTINCT FROM NEW.activated_at
                       OR (SELECT array_agg(project_id ORDER BY project_id)
                           FROM hookstride_data.event_plan_meter_projects
                           WHERE lot_id=l.lot_id AND workspace_id=NEW.workspace_id)
                              IS DISTINCT FROM expected_projects
                       OR (SELECT array_agg(project_id ORDER BY project_id)
                           FROM hookstride_data.event_plan_meter_current_projects
                           WHERE lot_id=l.lot_id AND workspace_id=NEW.workspace_id)
                              IS DISTINCT FROM expected_projects))
            THEN
                RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Event plan initial roster differs';
            END IF;
            IF (
                EXISTS(SELECT FROM public.billing_workspacegoallocation s
                    WHERE s.workspace_id=NEW.workspace_id AND (s.consumed IS NULL
                      OR (s.target_id IS NULL AND s.consumed<>0)))
                OR EXISTS(SELECT FROM public.billing_workspacegoallocation s
                    WHERE s.workspace_id=NEW.workspace_id
                      AND s.target_id=expected_target AND NOT EXISTS(
                        SELECT FROM hookstride_data.workspace_intake_grants prior
                        WHERE prior.allocation_id=s.id AND prior.workspace_id=s.workspace_id))
                OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grants prior
                    LEFT JOIN public.billing_workspacegoallocation s ON s.id=prior.allocation_id
                    WHERE prior.workspace_id=NEW.workspace_id AND (
                        prior.sealed_at IS NULL OR s.id IS NULL
                        OR s.workspace_id<>prior.workspace_id
                        OR s.target_id IS DISTINCT FROM expected_target
                        OR s.epoch IS DISTINCT FROM prior.allocation_epoch
                        OR s.month<>prior.month OR s.units<>prior.allocated
                        OR s.expires_at<>prior.expires_at
                        OR s.consumed IS DISTINCT FROM prior.consumed
                        OR s.observed_consumed IS NOT NULL OR s.usage_observed_at IS NULL
                        OR s.usage_observed_at<prior.sealed_at
                        OR jsonb_typeof(s.project_ids) IS DISTINCT FROM 'array'
                        OR jsonb_array_length(s.project_ids)=0
                        OR EXISTS(SELECT FROM jsonb_array_elements_text(s.project_ids) item(id)
                            WHERE NOT EXISTS(SELECT FROM public.webhooks_project wp
                                WHERE wp.id::text=item.id AND wp.account_id=NEW.workspace_id
                                  AND wp.environment='production'))
                        OR (SELECT jsonb_agg(gp.project_id::text ORDER BY gp.project_id::text)
                            FROM hookstride_data.workspace_intake_grant_projects gp
                            WHERE gp.allocation_id=prior.allocation_id) IS DISTINCT FROM
                           (SELECT jsonb_agg(item.id ORDER BY item.id)
                            FROM jsonb_array_elements_text(s.project_ids) item(id))
                        OR s.project_usage IS DISTINCT FROM (SELECT coalesce(
                            jsonb_object_agg(gp.project_id::text,u.accepted),'{}'::jsonb)
                            FROM hookstride_data.workspace_intake_grant_projects gp
                            JOIN hookstride_data.monthly_usage u ON u.project_id=gp.project_id
                            WHERE gp.allocation_id=prior.allocation_id AND u.month=prior.month
                              AND u.accepted>0)
                        OR prior.consumed<>(SELECT coalesce(sum(u.accepted),0)
                            FROM hookstride_data.workspace_intake_grant_projects gp
                            JOIN hookstride_data.monthly_usage u ON u.project_id=gp.project_id
                            WHERE gp.allocation_id=prior.allocation_id AND u.month=prior.month
                              AND u.accepted>0)
                        OR EXISTS(SELECT FROM hookstride_data.workspace_intake_projects b
                            JOIN hookstride_data.monthly_usage u ON u.project_id=b.project_id
                            WHERE b.workspace_id=prior.workspace_id AND u.month=prior.month
                              AND u.accepted>0 AND NOT EXISTS(
                                SELECT FROM hookstride_data.workspace_intake_grant_projects gp
                                WHERE gp.allocation_id=prior.allocation_id
                                  AND gp.project_id=b.project_id))
                        OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grant_projects gp
                            JOIN hookstride_data.monthly_usage u ON u.project_id=gp.project_id
                            WHERE gp.allocation_id=prior.allocation_id AND u.month=prior.month
                              AND u.accepted>0 AND NOT EXISTS(
                                SELECT FROM public.webhooks_usagemonthly source_usage
                                WHERE source_usage.project_id=gp.project_id
                                  AND source_usage.period_start=prior.month
                                  AND source_usage.go_events_ingested=u.accepted))
                    ))
            ) THEN
                RAISE EXCEPTION USING ERRCODE='23514',
                    MESSAGE='Event plan legacy reconciliation differs';
            END IF;

            IF EXISTS(
                SELECT FROM hookstride_data.credit_holds
                WHERE workspace_id=NEW.workspace_id AND state='held'
            ) OR EXISTS(
                SELECT FROM public.controlplane_projectsubscription s
                JOIN public.webhooks_project p ON p.id=s.project_id
                WHERE p.account_id=NEW.workspace_id AND p.environment='production'
                  AND s.plan_code='flex'
                  AND (coalesce(s.metadata->>'flex_credits','0') !~ '^0$'
                       OR (s.metadata ? 'flex_credits'
                           AND jsonb_typeof(s.metadata->'flex_credits') IS DISTINCT FROM 'number'))
            ) OR EXISTS(
                SELECT FROM public.controlplane_projectsubscription s
                JOIN public.webhooks_project p ON p.id=s.project_id
                WHERE p.account_id=NEW.workspace_id AND p.environment='production'
                  AND s.plan_code='team'
                  AND (s.current_period_end>clock_timestamp()
                       OR (s.status='active' AND s.current_period_end IS NULL))
            ) THEN
                RAISE EXCEPTION USING ERRCODE='HSB02',
                    MESSAGE='Event plan legacy funding and holds require exact reconciliation';
            END IF;
            RETURN NULL;
        END;
        $event$;
        REVOKE ALL ON FUNCTION public.hookstride_event_plan_legacy_activation_witness() FROM PUBLIC;
    """, params=None)


def remove(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    # The immutable old migration owns its original SQL and rollback guard.
    original = import_module("apps.billing.migrations.0015_event_plan_activation_reconciliation")
    original.remove(apps, editor)
    original.install(apps, editor)


class Migration(migrations.Migration):
    dependencies = [("billing", "0015_event_plan_activation_reconciliation")]
    operations = [migrations.RunPython(install, remove)]
