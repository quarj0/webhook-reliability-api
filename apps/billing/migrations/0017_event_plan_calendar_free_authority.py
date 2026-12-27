"""Pristine UTC calendar Free authority; no old month reinterpretation."""

import uuid

import django.db.models.deletion
from django.db import migrations, models


def install(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    editor.execute(r"""
    REVOKE ALL ON TABLE public.billing_eventplanfreeperiod FROM PUBLIC;
    CREATE FUNCTION public.hookstride_event_plan_free_guard()
    RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $free$
    DECLARE scope_id uuid; lot record; evidence jsonb; now_at timestamptz;
    BEGIN
      IF TG_OP='DELETE' THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Free calendar history is protected';
      END IF;
      IF to_regclass('hookstride_data.event_plan_meter_lots') IS NULL THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Free same-database authority unavailable';
      END IF;
      PERFORM pg_advisory_xact_lock(hashtextextended(
          'hookstride-go-escrow:'||NEW.workspace_id::text,0));
      PERFORM 1 FROM public.webhooks_account WHERE id=NEW.workspace_id AND is_active FOR UPDATE
          NOWAIT;
      IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',
          MESSAGE='Free workspace unavailable'; END IF;
      IF TG_OP='UPDATE' THEN
        IF OLD.sealed_at IS NOT NULL OR NEW.sealed_at IS NULL
           OR (to_jsonb(NEW)-ARRAY['sealed_at','consumed','seal_reason','transition_purchase_id'])
                IS DISTINCT FROM
              (to_jsonb(OLD)-ARRAY['sealed_at','consumed','seal_reason','transition_purchase_id'])
        THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Free calendar terms immutable'; END IF;
        SELECT * INTO lot FROM hookstride_data.event_plan_meter_lots l WHERE l.free_period_id=NEW.id
          AND l.workspace_id=NEW.workspace_id AND l.target_id=NEW.target_id FOR SHARE NOWAIT;
        IF NOT FOUND OR lot.kind<>'free' OR lot.sealed_at IS DISTINCT FROM NEW.sealed_at
           OR lot.consumed IS DISTINCT FROM NEW.consumed
           OR lot.sealed_at>clock_timestamp()
           OR NOT hookstride_data.event_plan_meter_verify_lot(NEW.workspace_id,lot.lot_id)
           OR (NEW.seal_reason='expired' AND NEW.period_ends_at>clock_timestamp())
           OR (NEW.seal_reason='paid_transition' AND NOT EXISTS(
                SELECT FROM public.billing_eventplanpurchase p
                JOIN public.controlplane_billingrecord r ON r.id=p.record_id
                WHERE p.id=NEW.transition_purchase_id AND p.workspace_id=NEW.workspace_id
                  AND p.activated_at IS NULL AND p.revoked_at IS NULL AND p.seal_requested_at
          IS NULL
                  AND r.status='succeeded' AND r.provider='direct' AND r.provider_status='success'
                  AND p.activation_deadline>clock_timestamp()))
        THEN RAISE EXCEPTION USING ERRCODE='HSB02',
          MESSAGE='Free terminal source proof unavailable'; END IF;
        RETURN NEW;
      END IF;
      now_at:=clock_timestamp();
      IF NEW.calendar_month IS DISTINCT FROM date_trunc('month',now_at AT TIME ZONE 'UTC')::date
         OR NEW.period_starts_at IS DISTINCT FROM (NEW.calendar_month::timestamp AT TIME ZONE 'UTC')
         OR NEW.period_ends_at IS DISTINCT FROM
             ((NEW.calendar_month::timestamp+interval '1 month') AT TIME ZONE 'UTC')
         OR NEW.activated_at>now_at OR NEW.activated_at<now_at-interval '15 seconds'
         OR NEW.sealed_at IS NOT NULL
         OR NEW.target_id IS DISTINCT FROM (SELECT id FROM
          hookstride_data.workspace_escrow_authority WHERE singleton)
         OR NEW.terms_sha256 IS DISTINCT FROM
              encode(sha256(convert_to('hookstride-free-calendar-50k-payload64-v1','UTF8')),'hex')
      THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Free calendar or target differs'; END IF;
      SELECT s.id INTO scope_id FROM public.webhooks_project s
      JOIN hookstride_data.projects p ON p.id=s.id
      JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND
          b.workspace_id=s.account_id
      WHERE s.id=NEW.activation_project_id AND s.account_id=NEW.workspace_id
        AND p.active AND s.is_active AND s.environment='production' AND p.environment='production'
        AND s.django_admission_epoch IS NOT NULL AND p.config_expires_at>clock_timestamp()
      FOR SHARE OF s,p,b NOWAIT;
      IF NOT FOUND OR (SELECT count(*) FROM public.webhooks_project s
          WHERE s.account_id=NEW.workspace_id AND s.environment='production' AND s.is_active)<>1
      THEN RAISE EXCEPTION USING ERRCODE='HSB02',
          MESSAGE='Free exact single project unavailable'; END IF;
      -- Preserve every old current-calendar source/target record. Previously
      -- admitted old funded deliveries may remain queued; no drain or reset.
      IF EXISTS(SELECT FROM public.billing_workspacegoallocation legacy_source
           WHERE legacy_source.workspace_id=NEW.workspace_id
             AND (legacy_source.month=NEW.calendar_month OR legacy_source.consumed IS NULL))
         OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grants legacy_target
           WHERE legacy_target.workspace_id=NEW.workspace_id
             AND (legacy_target.month=NEW.calendar_month OR legacy_target.sealed_at IS NULL))
         OR EXISTS(SELECT FROM public.webhooks_usagemonthly u
           JOIN public.webhooks_project p ON p.id=u.project_id
           WHERE p.account_id=NEW.workspace_id AND p.environment='production'
             AND u.period_start=NEW.calendar_month AND (u.events_ingested>0 OR
          u.go_events_ingested>0))
         OR EXISTS(SELECT FROM hookstride_data.monthly_usage u
           JOIN hookstride_data.workspace_intake_projects p ON p.project_id=u.project_id
           WHERE p.workspace_id=NEW.workspace_id AND u.month=NEW.calendar_month AND u.accepted>0)
         OR EXISTS(SELECT FROM hookstride_data.credit_holds WHERE workspace_id=NEW.workspace_id
          AND state='held')
      THEN RAISE EXCEPTION USING ERRCODE='HSB02',
          MESSAGE='Current calendar or legacy holds retain previous terms'; END IF;
      IF (
        EXISTS(SELECT FROM public.billing_workspacegoallocation s
          WHERE s.workspace_id=NEW.workspace_id AND (
            s.consumed IS NULL OR s.observed_consumed IS NOT NULL OR s.usage_observed_at IS NULL
            OR (s.target_id IS NOT NULL AND s.target_id IS DISTINCT FROM NEW.target_id)
            OR jsonb_typeof(s.project_ids) IS DISTINCT FROM 'array'
            OR jsonb_array_length(s.project_ids)=0
            OR jsonb_array_length(s.project_ids)<>(SELECT count(DISTINCT item.id)
                FROM jsonb_array_elements_text(s.project_ids) item(id))
            OR EXISTS(SELECT FROM jsonb_array_elements_text(s.project_ids) item(id)
              WHERE NOT EXISTS(SELECT FROM public.webhooks_project wp
               WHERE wp.id::text=item.id AND wp.account_id=NEW.workspace_id
                 AND wp.environment='production'))
            OR (s.target_id IS NULL AND (s.consumed<>0
                OR s.project_usage IS DISTINCT FROM '{}'::jsonb
                OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grants g
                    WHERE g.workspace_id=s.workspace_id AND g.month=s.month)
                OR EXISTS(SELECT FROM hookstride_data.monthly_usage u
                    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=u.project_id
                    WHERE b.workspace_id=s.workspace_id AND u.month=s.month AND u.accepted>0)
                OR EXISTS(SELECT FROM public.webhooks_usagemonthly u
                    JOIN public.webhooks_project wp ON wp.id=u.project_id
                    WHERE wp.account_id=s.workspace_id AND wp.environment='production'
                      AND u.period_start=s.month AND u.go_events_ingested>0)))
          ))
                OR EXISTS(SELECT FROM public.billing_workspacegoallocation s
                    WHERE s.workspace_id=NEW.workspace_id
                      AND s.target_id=NEW.target_id AND NOT EXISTS(
                        SELECT FROM hookstride_data.workspace_intake_grants prior
                        WHERE prior.allocation_id=s.id AND prior.workspace_id=s.workspace_id))
                OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grants prior
                    LEFT JOIN public.billing_workspacegoallocation s ON s.id=prior.allocation_id
                    WHERE prior.workspace_id=NEW.workspace_id AND (
                        prior.sealed_at IS NULL OR s.id IS NULL
                        OR s.workspace_id<>prior.workspace_id
                        OR s.target_id IS DISTINCT FROM NEW.target_id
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
                        OR EXISTS(SELECT FROM public.webhooks_usagemonthly su
                            JOIN public.webhooks_project wp ON wp.id=su.project_id
                            WHERE wp.account_id=prior.workspace_id AND wp.environment='production'
                              AND su.period_start=prior.month AND su.go_events_ingested>0
                              AND NOT EXISTS(SELECT FROM
          hookstride_data.workspace_intake_grant_projects gp
                                JOIN hookstride_data.monthly_usage u ON u.project_id=gp.project_id
                                WHERE gp.allocation_id=prior.allocation_id AND u.month=prior.month
                                  AND gp.project_id=su.project_id AND
          u.accepted=su.go_events_ingested))
                    ))
                OR EXISTS(SELECT FROM public.webhooks_usagemonthly su
                    JOIN public.webhooks_project wp ON wp.id=su.project_id
                    WHERE wp.account_id=NEW.workspace_id AND wp.environment='production'
                      AND su.go_events_ingested>0 AND NOT EXISTS(
                        SELECT FROM hookstride_data.workspace_intake_grants g
                        JOIN hookstride_data.workspace_intake_grant_projects gp ON
          gp.allocation_id=g.allocation_id
                        JOIN hookstride_data.monthly_usage u ON u.project_id=gp.project_id AND
          u.month=g.month
                        WHERE g.workspace_id=NEW.workspace_id AND g.month=su.period_start
                          AND g.sealed_at IS NOT NULL AND gp.project_id=su.project_id
                          AND u.accepted=su.go_events_ingested))
                OR EXISTS(SELECT FROM hookstride_data.monthly_usage u
                    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=u.project_id
                    WHERE b.workspace_id=NEW.workspace_id AND u.accepted>0 AND NOT EXISTS(
                      SELECT FROM hookstride_data.workspace_intake_grants g
                      JOIN hookstride_data.workspace_intake_grant_projects gp ON
          gp.allocation_id=g.allocation_id
                      WHERE g.workspace_id=NEW.workspace_id AND g.month=u.month
                        AND g.sealed_at IS NOT NULL AND gp.project_id=u.project_id))
            ) THEN
                RAISE EXCEPTION USING ERRCODE='23514',
                    MESSAGE='Historical calendar reconciliation differs';
            END IF;

      IF EXISTS(SELECT FROM public.controlplane_projectsubscription s
          JOIN public.webhooks_project p ON p.id=s.project_id
          WHERE p.account_id=NEW.workspace_id AND p.environment='production' AND (
             (s.plan_code='team' AND (s.current_period_end>now_at OR
                 (s.status='active' AND s.current_period_end IS NULL)))
             OR (s.plan_code='flex' AND (coalesce(s.metadata->>'flex_credits','0') !~ '^0$'
                 OR (s.metadata ? 'flex_credits' AND
                     jsonb_typeof(s.metadata->'flex_credits') IS DISTINCT FROM 'number')))
             OR (s.provider NOT IN('direct','manual') AND s.status<>'inactive')))
      THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Prior paid plan retains its terms';
          END IF;
      IF EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots
                 WHERE workspace_id=NEW.workspace_id AND sealed_at IS NULL)
         OR EXISTS(SELECT FROM public.billing_customworkspaceperiod
                    WHERE workspace_id=NEW.workspace_id AND starts_at IS NOT NULL)
      THEN RAISE EXCEPTION USING ERRCODE='HSB02',
          MESSAGE='Prior versioned authority requires reconciliation'; END IF;
      IF EXISTS(SELECT FROM public.billing_eventplanpurchase
                 WHERE workspace_id=NEW.workspace_id AND activated_at IS NOT NULL)
         OR EXISTS(SELECT FROM public.billing_eventplanlegacyreservation WHERE
          workspace_id=NEW.workspace_id)
      THEN
        IF to_regclass('public.billing_eventplanlotreconciliation') IS NULL THEN
           RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Paid lot financial proof unavailable';
        END IF;
        IF EXISTS(SELECT FROM public.billing_eventplanpurchase p
             LEFT JOIN hookstride_data.event_plan_meter_lots l ON l.purchase_id=p.id
                AND l.workspace_id=p.workspace_id AND l.target_id=NEW.target_id
             LEFT JOIN public.billing_eventplanlotreconciliation f ON f.lot_id=l.lot_id
                AND f.purchase_id=p.id AND f.workspace_id=p.workspace_id AND f.target_id=l.target_id
             WHERE p.workspace_id=NEW.workspace_id AND p.activated_at IS NOT NULL
               AND (l.lot_id IS NULL OR l.sealed_at IS NULL OR f.lot_id IS NULL
                    OR f.consumed IS DISTINCT FROM l.consumed OR f.sealed_at IS DISTINCT FROM
          l.sealed_at))
           OR EXISTS(SELECT FROM public.billing_eventplanlegacyreservation p
             LEFT JOIN hookstride_data.event_plan_meter_lots l ON l.source_reservation_id=p.id
                AND l.workspace_id=p.workspace_id AND l.target_id=NEW.target_id
             LEFT JOIN public.billing_eventplanlotreconciliation f ON f.lot_id=l.lot_id
                AND f.legacy_reservation_id=p.id AND f.workspace_id=p.workspace_id AND
          f.target_id=l.target_id
             WHERE p.workspace_id=NEW.workspace_id AND
               (l.lot_id IS NULL OR l.sealed_at IS NULL OR f.lot_id IS NULL
                OR f.consumed IS DISTINCT FROM l.consumed OR f.sealed_at IS DISTINCT FROM
          l.sealed_at))
        THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Paid lot financial proof differs';
          END IF;
      END IF;
      evidence:=jsonb_build_object('workspace',NEW.workspace_id,'target',NEW.target_id,
        'month',NEW.calendar_month,'project',NEW.activation_project_id,
        'manifest',NEW.runtime_manifest_digest,'activated_at',NEW.activated_at,'terms',
          NEW.terms_sha256);
      IF NEW.source_digest IS DISTINCT FROM encode(sha256(convert_to(evidence::text,'UTF8')),'hex')
      THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Free exact source digest differs'; END IF;
      RETURN NEW;
    END;
    $free$;
    REVOKE ALL ON FUNCTION public.hookstride_event_plan_free_guard() FROM PUBLIC;
    CREATE TRIGGER hookstride_event_plan_free_guard BEFORE INSERT OR UPDATE OR DELETE
      ON public.billing_eventplanfreeperiod FOR EACH ROW EXECUTE FUNCTION
          public.hookstride_event_plan_free_guard();

    CREATE FUNCTION public.hookstride_event_plan_free_commit()
    RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $free$
    BEGIN
      IF TG_OP='INSERT' THEN
        IF NOT EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots l
          WHERE l.free_period_id=NEW.id AND l.workspace_id=NEW.workspace_id AND
          l.target_id=NEW.target_id
            AND l.kind='free' AND l.policy=NEW.payload_policy AND l.allocated=NEW.units AND
          l.consumed=0
            AND l.published_at=l.activated_at AND l.activated_at=NEW.activated_at
            AND l.period_ends_at=NEW.period_ends_at AND l.sealed_at IS NULL
            AND l.terms_sha256=NEW.terms_sha256 AND l.activation_digest=NEW.source_digest
            AND l.runtime_manifest_digest=NEW.runtime_manifest_digest
            AND hookstride_data.event_plan_meter_current_scope_matches(l.lot_id,l.workspace_id,
          l.target_id))
        THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Free target publication missing';
          END IF;
      ELSIF NEW.seal_reason='paid_transition' THEN
        IF NOT EXISTS(SELECT FROM public.billing_eventplanpurchase p
          JOIN hookstride_data.event_plan_meter_lots l ON l.purchase_id=p.id
             AND l.workspace_id=p.workspace_id AND l.target_id=NEW.target_id
          WHERE p.id=NEW.transition_purchase_id AND p.workspace_id=NEW.workspace_id
            AND p.activated_at>=NEW.sealed_at AND l.published_at=p.activated_at
            AND l.activation_digest=p.activation_digest AND l.sealed_at IS NULL)
        THEN RAISE EXCEPTION USING ERRCODE='HSB02',
          MESSAGE='Free stop requires committed exact paid activation'; END IF;
      END IF;
      RETURN NULL;
    END;
    $free$;
    REVOKE ALL ON FUNCTION public.hookstride_event_plan_free_commit() FROM PUBLIC;
    CREATE CONSTRAINT TRIGGER hookstride_event_plan_free_commit AFTER INSERT OR UPDATE
      ON public.billing_eventplanfreeperiod DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
      EXECUTE FUNCTION public.hookstride_event_plan_free_commit();
    """,params=None)


def remove(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    editor.execute("LOCK TABLE billing_eventplanfreeperiod IN ACCESS EXCLUSIVE MODE")
    model=apps.get_model("billing","EventPlanFreePeriod")
    if model.objects.using(editor.connection.alias).exists():
        raise RuntimeError("Cannot reverse existing Free calendar authority.")
    editor.execute("""
        DROP TRIGGER hookstride_event_plan_free_commit ON public.billing_eventplanfreeperiod;
        DROP FUNCTION public.hookstride_event_plan_free_commit();
        DROP TRIGGER hookstride_event_plan_free_guard ON public.billing_eventplanfreeperiod;
        DROP FUNCTION public.hookstride_event_plan_free_guard();
    """)


class Migration(migrations.Migration):
    dependencies = [("billing","0016_event_plan_effective_project_scope")]
    operations = [
        migrations.CreateModel(
            name="EventPlanFreePeriod",
            fields=[
                ("id",models.UUIDField(
                    primary_key=True,default=uuid.uuid4,editable=False,serialize=False,
                )),
                ("calendar_month",models.DateField()),
                ("period_starts_at",models.DateTimeField()),
                ("period_ends_at",models.DateTimeField()),
                ("activated_at",models.DateTimeField()),
                ("activation_project_id",models.UUIDField()),
                ("target_id",models.UUIDField()),
                ("runtime_manifest_digest",models.CharField(max_length=64)),
                ("terms_sha256",models.CharField(max_length=64)),
                ("source_digest",models.CharField(max_length=64)),
                ("units",models.PositiveBigIntegerField(default=50000)),
                ("retention_days",models.PositiveSmallIntegerField(default=7)),
                ("project_limit",models.PositiveSmallIntegerField(default=1)),
                ("payload_policy",models.CharField(max_length=32,default="payload-64kib-v1")),
                ("sealed_at",models.DateTimeField(null=True)),
                ("consumed",models.PositiveBigIntegerField(null=True)),
                ("seal_reason",models.CharField(max_length=16,blank=True)),
                ("workspace",models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,to="webhooks.account",
                )),
                ("transition_purchase",models.OneToOneField(
                    null=True,on_delete=django.db.models.deletion.PROTECT,
                    to="billing.eventplanpurchase",
                )),
            ],
            options={"constraints":[
                models.UniqueConstraint(
                    fields=["workspace","calendar_month"],name="one_event_plan_free_month",
                ),
                models.CheckConstraint(
                    condition=(
                        models.Q(units=50000,retention_days=7,project_limit=1,
                                 payload_policy="payload-64kib-v1")
                        & models.Q(period_starts_at__lte=models.F("activated_at"),
                                   activated_at__lt=models.F("period_ends_at"))
                        & models.Q(runtime_manifest_digest__regex=r"^[a-f0-9]{64}$",
                                   terms_sha256__regex=r"^[a-f0-9]{64}$",
                                   source_digest__regex=r"^[a-f0-9]{64}$")
                        & (
                            models.Q(sealed_at__isnull=True,consumed__isnull=True,seal_reason="",
                                     transition_purchase__isnull=True)
                            | (
                                models.Q(sealed_at__isnull=False,consumed__isnull=False,
                                         consumed__lte=50000,
                                         sealed_at__gte=models.F("activated_at"))
                                & (
                                    models.Q(seal_reason="expired",transition_purchase__isnull=True)
                                    | models.Q(seal_reason="paid_transition",
                                               transition_purchase__isnull=False)
                                )
                            )
                        )
                    ),
                    name="event_plan_free_calendar_bounds",
                ),
            ]},
        ),
        migrations.RunPython(install,remove),
    ]
