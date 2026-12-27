import uuid

import django.db.models.deletion
from django.db import migrations, models


def install_guards(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    editor.execute("""
        CREATE FUNCTION hookstride_event_plan_reserve_legacy() RETURNS trigger
        LANGUAGE plpgsql SET search_path TO pg_catalog AS $guard$
        DECLARE
            sub public.controlplane_projectsubscription%ROWTYPE;
            prior public.billing_workspacegoallocation%ROWTYPE;
            value_text text;
            target_row record;
            source_projects text[];
            target_projects text[];
            evidence jsonb;
        BEGIN
            IF TG_OP='DELETE' THEN
                RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='Legacy reservation is protected';
            ELSIF TG_OP='UPDATE' THEN
                IF to_jsonb(OLD) - ARRAY['revoked_at','reconciled_at'] <>
                   to_jsonb(NEW) - ARRAY['revoked_at','reconciled_at']
                   OR (OLD.revoked_at IS NOT NULL
                       AND NEW.revoked_at IS DISTINCT FROM OLD.revoked_at)
                   OR NEW.reconciled_at IS DISTINCT FROM OLD.reconciled_at
                THEN RAISE EXCEPTION USING ERRCODE='23514',
                    MESSAGE='Legacy reservation evidence is immutable';
                END IF;
                RETURN NEW;
            END IF;
            PERFORM pg_advisory_xact_lock(hashtextextended(
                'hookstride-go-escrow:'||NEW.workspace_id::text,0));
            PERFORM 1 FROM public.webhooks_account
            WHERE id=NEW.workspace_id AND is_active FOR UPDATE NOWAIT;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Legacy workspace unavailable';
            END IF;
            SELECT s.* INTO sub FROM public.controlplane_projectsubscription s
            JOIN public.webhooks_project p ON p.id=s.project_id
            WHERE s.id=NEW.subscription_id AND p.account_id=NEW.workspace_id
              AND p.environment='production' AND p.is_active
              AND s.provider IN ('direct','manual') AND s.plan_code='flex' AND s.status='active'
            FOR UPDATE OF s NOWAIT FOR SHARE OF p NOWAIT;
            IF NOT FOUND OR jsonb_typeof(sub.metadata->'flex_credits') IS DISTINCT FROM 'number'
            THEN RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Legacy Flex scope unavailable';
            END IF;
            value_text := sub.metadata->>'flex_credits';
            IF value_text IS NULL OR value_text !~ '^[0-9]{1,19}$'
               OR value_text::numeric <> NEW.units::numeric OR NEW.units<=0
               OR NEW.balance_before<>NEW.units OR NEW.balance_after<>0
               OR NEW.revoked_at IS NOT NULL OR NEW.reconciled_at IS NOT NULL
            THEN RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Legacy Flex balance differs';
            END IF;
            -- Actual same DB pending purchase, not an owner-invented credit copy.
            IF NOT EXISTS(
                SELECT FROM public.billing_eventplanpurchase p
                JOIN public.controlplane_billingrecord r ON r.id=p.record_id
                JOIN public.controlplane_projectsubscription s ON s.id=r.subscription_id
                JOIN public.webhooks_project w ON w.id=s.project_id
                WHERE p.id=NEW.transition_purchase_id AND p.workspace_id=NEW.workspace_id
                  AND w.account_id=NEW.workspace_id AND w.environment='production'
                  AND p.activated_at IS NULL AND p.revoked_at IS NULL
                  AND p.activation_review_at IS NULL AND p.seal_requested_at IS NULL
                  AND p.activation_deadline>clock_timestamp()
                  AND r.provider='direct' AND r.status='succeeded' AND r.provider_status='success'
            ) OR EXISTS(
                SELECT FROM public.billing_workspacegoallocation
                WHERE workspace_id=NEW.workspace_id AND consumed IS NULL
            ) OR EXISTS(
                SELECT FROM public.billing_customworkspaceperiod
                WHERE workspace_id=NEW.workspace_id AND revoked_at IS NULL
                  AND (starts_at IS NULL OR ends_at>clock_timestamp())
            ) THEN RAISE EXCEPTION USING ERRCODE='HSB02',
                MESSAGE='Mixed legacy funding requires a reconciled transition';
            END IF;
            IF to_regclass('hookstride_data.event_plan_meter_lots') IS NULL
               OR NEW.target_id IS DISTINCT FROM (
                    SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton
               ) OR EXISTS(
                    SELECT FROM hookstride_data.workspace_intake_grants
                    WHERE workspace_id=NEW.workspace_id AND sealed_at IS NULL
               )
            THEN RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Exact target unavailable';
            END IF;
            SELECT * INTO prior FROM public.billing_workspacegoallocation
            WHERE workspace_id=NEW.workspace_id AND subscription_id=NEW.subscription_id
              AND source='flex' ORDER BY month DESC,epoch DESC LIMIT 1 FOR UPDATE NOWAIT;
            IF FOUND THEN
                IF NEW.legacy_allocation_id IS DISTINCT FROM prior.id
                   OR prior.target_id IS DISTINCT FROM NEW.target_id
                   OR prior.consumed IS NULL
                   OR NEW.legacy_allocated IS DISTINCT FROM prior.units
                   OR NEW.legacy_consumed IS DISTINCT FROM prior.consumed
                THEN RAISE EXCEPTION USING ERRCODE='HSB02',
                    MESSAGE='Legacy source settlement differs';
                END IF;
                SELECT allocation_epoch,allocated,consumed,month,expires_at,sealed_at
                INTO target_row
                FROM hookstride_data.workspace_intake_grants
                WHERE allocation_id=prior.id AND workspace_id=NEW.workspace_id FOR SHARE NOWAIT;
                IF NOT FOUND OR target_row.sealed_at IS NULL
                   OR target_row.allocation_epoch IS DISTINCT FROM prior.epoch
                   OR target_row.allocated IS DISTINCT FROM prior.units
                   OR target_row.consumed IS DISTINCT FROM prior.consumed
                   OR target_row.month IS DISTINCT FROM prior.month
                   OR target_row.expires_at IS DISTINCT FROM prior.expires_at
                THEN RAISE EXCEPTION USING ERRCODE='HSB02',
                    MESSAGE='Legacy target settlement differs';
                END IF;
                SELECT array_agg(item ORDER BY item) INTO source_projects
                FROM jsonb_array_elements_text(prior.project_ids) AS items(item);
                SELECT array_agg(project_id::text ORDER BY project_id::text) INTO target_projects
                FROM hookstride_data.workspace_intake_grant_projects WHERE allocation_id=prior.id;
                IF source_projects IS NULL OR source_projects IS DISTINCT FROM target_projects
                THEN RAISE EXCEPTION USING ERRCODE='HSB02',
                    MESSAGE='Legacy settlement scope differs';
                END IF;
            ELSIF NEW.legacy_allocation_id IS NOT NULL OR NEW.legacy_allocated IS NOT NULL
               OR NEW.legacy_consumed IS NOT NULL
            THEN RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Unexpected legacy settlement';
            END IF;
            -- Preserve the authoritative old balance and exact historical commercial evidence.
            evidence := jsonb_build_object(
                'subscription',sub.id,'workspace',NEW.workspace_id,'provider',sub.provider,
                'plan',sub.plan_code,'policy','event-v1','balance',NEW.units,
                'paid_records',coalesce((
                    SELECT jsonb_agg(jsonb_build_object(
                        'id',r.id,'amount',r.amount_minor,'currency',r.currency,
                        'credits',r.credits_granted,'terms',r.purchase_terms,
                        'reserved_plan',r.reserved_plan,'paid_status',r.provider_status
                    ) ORDER BY r.id)
                    FROM public.controlplane_billingrecord r
                    WHERE r.subscription_id=sub.id AND r.plan_code='flex'
                      AND r.status='succeeded' AND r.external_id NOT LIKE 'whr-plan-v2-%'
                ),'[]'::jsonb));
            NEW.terms_sha256 := encode(sha256(convert_to(evidence::text,'UTF8')),'hex');
            NEW.reserved_at := clock_timestamp();
            NEW.reservation_digest := encode(sha256(convert_to(jsonb_build_object(
                'reservation',NEW.id,'purchase',NEW.transition_purchase_id,
                'workspace',NEW.workspace_id,'target',NEW.target_id,'subscription',sub.id,
                'terms',NEW.terms_sha256,'units',NEW.units,
                'legacy_allocation',NEW.legacy_allocation_id,
                'legacy_allocated',NEW.legacy_allocated,'legacy_consumed',NEW.legacy_consumed,
                'reserved_at',NEW.reserved_at
            )::text,'UTF8')),'hex');
            UPDATE public.controlplane_projectsubscription
            SET metadata=jsonb_set(metadata,'{flex_credits}','0'::jsonb),
                updated_at=clock_timestamp()
            WHERE id=sub.id AND metadata->>'flex_credits'=value_text;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Legacy balance changed';
            END IF;
            RETURN NEW;
        EXCEPTION WHEN lock_not_available THEN
            RAISE EXCEPTION USING ERRCODE='HSB02', MESSAGE='Legacy source scope busy; retry';
        END;
        $guard$;

        CREATE FUNCTION hookstride_event_plan_legacy_commit()
        RETURNS trigger LANGUAGE plpgsql SET search_path TO pg_catalog AS $guard$
        BEGIN
            -- Never commit a source debit without the exact two published target lots.
            IF to_regclass('hookstride_data.event_plan_meter_lots') IS NULL OR NOT EXISTS(
                SELECT FROM hookstride_data.event_plan_meter_lots l
                JOIN public.billing_eventplanpurchase p ON p.id=NEW.transition_purchase_id
                JOIN hookstride_data.event_plan_meter_lots n ON n.purchase_id=p.id
                WHERE l.source_reservation_id=NEW.id AND l.workspace_id=NEW.workspace_id
                  AND l.target_id=NEW.target_id AND l.policy='event-v1' AND l.allocated=NEW.units
                  AND l.terms_sha256=NEW.terms_sha256
                  AND l.activation_digest=NEW.reservation_digest
                  AND l.published_at=p.activated_at AND l.sealed_at IS NULL
                  AND l.authority_until>clock_timestamp()
                  AND n.workspace_id=NEW.workspace_id AND n.target_id=NEW.target_id
                  AND n.policy='payload-64kib-v1' AND n.published_at=p.activated_at
                  AND n.sealed_at IS NULL AND n.authority_until>clock_timestamp()
                  AND p.workspace_id=NEW.workspace_id AND p.activated_at IS NOT NULL
                  AND p.revoked_at IS NULL
            ) THEN RAISE EXCEPTION USING ERRCODE='HSB02',
                MESSAGE='Legacy source reservation requires atomic target publication';
            END IF;
            RETURN NEW;
        END;
        $guard$;
        CREATE FUNCTION hookstride_event_plan_purchase_commit()
        RETURNS trigger LANGUAGE plpgsql SET search_path TO pg_catalog AS $guard$
        BEGIN
            -- Includes new purchases with no legacy balance: a source clock
            -- alone must never commit without the exact same-DB target lot.
            IF to_regclass('hookstride_data.event_plan_meter_lots') IS NULL OR NOT EXISTS(
                SELECT FROM hookstride_data.event_plan_meter_lots n
                JOIN public.billing_eventplanpurchase p ON p.id=n.purchase_id
                JOIN public.billing_eventplancheckoutquote q ON q.id=p.quote_id
                JOIN public.billing_eventplancheckoutpolicy cp ON cp.id=q.policy_id
                JOIN hookstride_data.workspace_escrow_authority a
                  ON a.singleton AND a.id=n.target_id
                WHERE p.id=NEW.id AND p.workspace_id=NEW.workspace_id
                  AND p.activated_at=NEW.activated_at AND p.revoked_at IS NULL
                  AND p.seal_requested_at IS NULL AND p.activation_review_at IS NULL
                  AND n.workspace_id=p.workspace_id AND n.kind=p.plan_code
                  AND n.policy=p.payload_policy AND n.allocated=p.credit_units
                  AND n.terms_sha256=q.terms_digest
                  AND n.runtime_manifest_digest=cp.runtime_manifest_digest
                  AND n.activation_digest=p.activation_digest
                  AND n.activated_at=p.activated_at
                  AND n.period_ends_at IS NOT DISTINCT FROM p.period_ends_at
                  AND n.published_at=p.activated_at AND n.sealed_at IS NULL
                  AND n.authority_until>clock_timestamp()
            ) THEN RAISE EXCEPTION USING ERRCODE='HSB02',
                MESSAGE='Paid clock requires atomic target activation';
            END IF;
            RETURN NEW;
        END;
        $guard$;
        CREATE TRIGGER wh_event_plan_legacy_immutable
            BEFORE INSERT OR UPDATE OR DELETE ON billing_eventplanlegacyreservation
            FOR EACH ROW EXECUTE FUNCTION hookstride_event_plan_reserve_legacy();
        CREATE CONSTRAINT TRIGGER wh_event_plan_legacy_same_db_commit
            AFTER INSERT ON billing_eventplanlegacyreservation
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
            EXECUTE FUNCTION hookstride_event_plan_legacy_commit();
        CREATE CONSTRAINT TRIGGER wh_event_plan_purchase_same_db_commit
            AFTER UPDATE ON billing_eventplanpurchase
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
            WHEN (OLD.activated_at IS NULL AND NEW.activated_at IS NOT NULL)
            EXECUTE FUNCTION hookstride_event_plan_purchase_commit();
        REVOKE ALL ON FUNCTION hookstride_event_plan_purchase_commit() FROM PUBLIC;
        REVOKE ALL ON TABLE public.billing_eventplanlegacyreservation FROM PUBLIC;
        REVOKE ALL ON FUNCTION hookstride_event_plan_reserve_legacy() FROM PUBLIC;
        REVOKE ALL ON FUNCTION hookstride_event_plan_legacy_commit() FROM PUBLIC;
    """, params=None)


def refuse_loss(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute("LOCK TABLE billing_eventplanlegacyreservation IN ACCESS EXCLUSIVE MODE")
    model = apps.get_model("billing", "EventPlanLegacyReservation")
    purchases = apps.get_model("billing", "EventPlanPurchase")
    if model.objects.using(editor.connection.alias).exists() or purchases.objects.using(
        editor.connection.alias
    ).filter(activated_at__isnull=False).exists():
        raise RuntimeError("Cannot reverse an existing legacy transfer or activated purchase.")
    if editor.connection.vendor == "postgresql":
        editor.execute("""
            DROP TRIGGER wh_event_plan_purchase_same_db_commit ON billing_eventplanpurchase;
            DROP FUNCTION hookstride_event_plan_purchase_commit();
            DROP TRIGGER wh_event_plan_legacy_same_db_commit ON billing_eventplanlegacyreservation;
            DROP TRIGGER wh_event_plan_legacy_immutable ON billing_eventplanlegacyreservation;
            DROP FUNCTION hookstride_event_plan_legacy_commit();
            DROP FUNCTION hookstride_event_plan_reserve_legacy();
        """)


class Migration(migrations.Migration):
    dependencies = [("billing", "0011_event_plan_checkout_authority")]
    operations = [
        migrations.CreateModel(
            name="EventPlanLegacyReservation",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False,
                                        primary_key=True, serialize=False)),
                ("workspace", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, to="webhooks.account")),
                ("subscription", models.OneToOneField(
                    on_delete=django.db.models.deletion.PROTECT,
                    to="controlplane.projectsubscription")),
                ("transition_purchase", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, to="billing.eventplanpurchase")),
                ("legacy_allocation", models.OneToOneField(
                    null=True, on_delete=django.db.models.deletion.PROTECT,
                    to="billing.workspacegoallocation")),
                ("target_id", models.UUIDField()),
                ("units", models.PositiveBigIntegerField()),
                ("balance_before", models.PositiveBigIntegerField()),
                ("balance_after", models.PositiveBigIntegerField()),
                ("legacy_allocated", models.PositiveBigIntegerField(null=True)),
                ("legacy_consumed", models.PositiveBigIntegerField(null=True)),
                ("terms_sha256", models.CharField(max_length=64, blank=True, editable=False)),
                ("reservation_digest", models.CharField(max_length=64, blank=True, editable=False)),
                ("reserved_at", models.DateTimeField()),
                ("revoked_at", models.DateTimeField(null=True)),
                ("reconciled_at", models.DateTimeField(null=True)),
            ],
            options={"constraints": [
                models.CheckConstraint(
                    condition=(
                        models.Q(units__gt=0, balance_before=models.F("units"), balance_after=0)
                        & (
                            models.Q(legacy_allocation__isnull=True, legacy_allocated__isnull=True,
                                     legacy_consumed__isnull=True)
                            | models.Q(legacy_allocation__isnull=False,
                                       legacy_allocated__isnull=False,
                                       legacy_consumed__isnull=False,
                                       legacy_consumed__lte=models.F("legacy_allocated"))
                        )
                    ),
                    name="event_plan_legacy_exact_balance",
                ),
            ]},
        ),
        migrations.RunPython(install_guards, refuse_loss),
    ]
