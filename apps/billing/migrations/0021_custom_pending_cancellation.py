"""A full verified refund before activation is cancellation, not zero settlement."""

import django.db.models.deletion
from django.db import migrations, models


def install(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    editor.execute("""
        CREATE FUNCTION public.hookstride_assert_custom_pending_cancel(
            pid uuid,wid uuid,rid uuid,target uuid,terms text,manifest text,cancelled timestamptz,
            finalized boolean
        ) RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $cancel$
        DECLARE source record; allocation record; other_refunds integer;
        BEGIN
            IF cancelled IS NULL OR cancelled>clock_timestamp()
                OR NOT pg_try_advisory_xact_lock(
                    hashtextextended('hookstride-go-escrow:'||wid::text,0))
                OR to_regclass('hookstride_data.custom_period_grants') IS NULL
                OR to_regclass('hookstride_data.custom_period_preparations') IS NULL
                OR target IS DISTINCT FROM (
                    SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
            THEN RAISE EXCEPTION USING
                    ERRCODE='23514',MESSAGE='Custom cancellation target unavailable'; END IF;

            SELECT p.id,p.record_id,p.revoked_at,p.credit_units,
                f.entitlement_adjusted,f.requires_review
              INTO source
              FROM public.billing_customworkspaceperiod p
              JOIN public.billing_customcheckoutquote q ON q.id=p.quote_id AND
                    q.workspace_id=p.workspace_id
              JOIN public.billing_customcheckoutpolicy policy ON policy.id=q.policy_id
              JOIN public.billing_billingcheckoutintent intent ON intent.id=q.intent_id
              JOIN public.controlplane_billingrecord r ON r.id=p.record_id AND r.id=intent.charge_id
              JOIN public.controlplane_projectsubscription sub ON sub.id=r.subscription_id
              JOIN public.webhooks_project pay ON pay.id=sub.project_id AND
                    pay.account_id=p.workspace_id
              JOIN public.controlplane_billingrefund f ON f.billing_record_id=r.id
              WHERE p.id=pid AND p.workspace_id=wid AND f.id=rid
                AND p.starts_at IS NULL AND p.ends_at IS NULL AND p.contract_id IS NULL
                AND p.activation_digest='' AND p.revoked_at IS NOT NULL AND p.revoked_at<=cancelled
                AND q.terms_digest=terms AND policy.runtime_manifest_digest=manifest
                AND q.project_id=pay.id AND pay.environment='production'
                AND intent.subscription_id=r.subscription_id AND
                    intent.integration_identity=policy.integration_identity
                AND r.status='refunded' AND r.provider_status='success' AND r.plan_code='custom'
                AND r.provider='direct' AND r.amount_minor=q.amount_minor AND r.currency=q.currency
                AND f.status='processed' AND f.reconciled AND f.provider_refund_id<>''
                AND f.amount_minor=r.amount_minor AND f.currency=r.currency
              FOR SHARE OF p,q,policy,intent,r,sub,pay,f NOWAIT;
            IF NOT FOUND OR (finalized AND (NOT source.entitlement_adjusted OR
                    source.requires_review))
                OR (NOT finalized AND (source.entitlement_adjusted OR NOT source.requires_review))
            THEN RAISE EXCEPTION USING
                    ERRCODE='23514',MESSAGE='Exact verified full pending refund unavailable';
                    END IF;
            SELECT count(*) INTO other_refunds FROM public.controlplane_billingrefund
              WHERE billing_record_id=source.record_id AND status<>'failed';
            IF other_refunds<>1 OR EXISTS(SELECT FROM hookstride_data.custom_period_grants WHERE
                    period_id=pid)
              OR EXISTS(SELECT FROM hookstride_data.custom_period_preparations prep
                  WHERE prep.period_id=pid AND (
                    prep.workspace_id<>wid OR prep.target_id<>target OR
                    prep.billing_record_id<>source.record_id
                    OR prep.terms_sha256<>terms OR prep.runtime_manifest_digest<>manifest
                    OR prep.allocated<>source.credit_units))
            THEN RAISE EXCEPTION USING
                    ERRCODE='23514',MESSAGE='Custom cancellation history differs'; END IF;

            SELECT * INTO allocation FROM public.billing_customgoperiodallocation
              WHERE period_id=pid FOR SHARE NOWAIT;
            IF FOUND AND (
                allocation.workspace_id<>wid OR allocation.target_id<>target
                OR allocation.terms_digest<>terms OR allocation.runtime_manifest_digest<>manifest
                OR allocation.units<>source.credit_units OR allocation.activation_confirmed_at
                    IS NOT NULL
                OR allocation.seal_requested_at IS NULL OR allocation.seal_requested_at>cancelled
                OR allocation.reconciled_at IS NOT NULL OR allocation.consumed IS NOT NULL
                OR (finalized AND allocation.cancelled_at IS DISTINCT FROM cancelled)
                OR (NOT finalized AND allocation.cancelled_at IS NOT NULL))
            THEN RAISE EXCEPTION USING
                    ERRCODE='23514',MESSAGE='Custom pending allocation cancellation differs';
                    END IF;
        END;
        $cancel$;
        REVOKE ALL ON FUNCTION public.hookstride_assert_custom_pending_cancel(
            uuid,uuid,uuid,uuid,text,text,timestamptz,boolean) FROM PUBLIC;

        CREATE FUNCTION public.hookstride_guard_custom_pending_cancel()
        RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $cancel$
        BEGIN
            IF TG_OP<>'INSERT' THEN RAISE EXCEPTION USING
                    ERRCODE='23514',MESSAGE='Custom cancellation immutable'; END IF;
            PERFORM public.hookstride_assert_custom_pending_cancel(
                NEW.period_id,NEW.workspace_id,NEW.refund_id,NEW.target_id,NEW.terms_digest,
                NEW.runtime_manifest_digest,NEW.cancelled_at,false);
            RETURN NEW;
        END;
        $cancel$;
        REVOKE ALL ON FUNCTION public.hookstride_guard_custom_pending_cancel() FROM PUBLIC;
        CREATE TRIGGER wh_custom_pending_cancel_guard BEFORE INSERT OR UPDATE OR DELETE
            ON public.billing_custompendingcancellation FOR EACH ROW
            EXECUTE FUNCTION public.hookstride_guard_custom_pending_cancel();

        CREATE FUNCTION public.hookstride_verify_custom_pending_cancel()
        RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $cancel$
        BEGIN
            PERFORM public.hookstride_assert_custom_pending_cancel(
                NEW.period_id,NEW.workspace_id,NEW.refund_id,NEW.target_id,NEW.terms_digest,
                NEW.runtime_manifest_digest,NEW.cancelled_at,true);
            RETURN NULL;
        END;
        $cancel$;
        REVOKE ALL ON FUNCTION public.hookstride_verify_custom_pending_cancel() FROM PUBLIC;
        CREATE CONSTRAINT TRIGGER wh_custom_pending_cancel_final AFTER INSERT
            ON public.billing_custompendingcancellation DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
            EXECUTE FUNCTION public.hookstride_verify_custom_pending_cancel();

        CREATE FUNCTION public.hookstride_guard_custom_allocation_cancelled()
        RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $cancel$
        BEGIN
            IF TG_OP='INSERT' THEN
                IF NEW.cancelled_at IS NOT NULL THEN
                    RAISE EXCEPTION USING
                    ERRCODE='23514',MESSAGE='Initial Custom reservation cannot be cancelled';
                END IF;
            ELSIF OLD.cancelled_at IS NOT NULL THEN
                IF NEW.cancelled_at IS DISTINCT FROM OLD.cancelled_at OR
                    NEW.activation_confirmed_at IS NOT NULL
                    OR NEW.reconciled_at IS NOT NULL THEN
                    RAISE EXCEPTION USING
                    ERRCODE='23514',MESSAGE='Cancelled Custom allocation immutable';
                END IF;
            ELSIF NEW.cancelled_at IS NOT NULL THEN
                IF NEW.activation_confirmed_at IS NOT NULL OR NEW.reconciled_at IS NOT NULL
                    OR NOT EXISTS(SELECT FROM public.billing_custompendingcancellation c
                      WHERE c.period_id=NEW.period_id AND c.workspace_id=NEW.workspace_id
                        AND c.target_id=NEW.target_id AND c.terms_digest=NEW.terms_digest
                        AND c.runtime_manifest_digest=NEW.runtime_manifest_digest
                        AND c.cancelled_at=NEW.cancelled_at)
                THEN RAISE EXCEPTION USING
                    ERRCODE='23514',MESSAGE='Exact Custom cancellation receipt required'; END IF;
            END IF;
            RETURN NEW;
        END;
        $cancel$;
        REVOKE ALL ON FUNCTION public.hookstride_guard_custom_allocation_cancelled() FROM PUBLIC;
        CREATE TRIGGER wh_custom_allocation_cancelled_guard BEFORE INSERT OR UPDATE
            ON public.billing_customgoperiodallocation FOR EACH ROW
            EXECUTE FUNCTION public.hookstride_guard_custom_allocation_cancelled();
    """)


def remove(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    if apps.get_model("billing", "CustomPendingCancellation").objects.exists():
        raise RuntimeError("Custom pending cancellation history prevents rollback.")
    editor.execute("""
        DROP TRIGGER wh_custom_allocation_cancelled_guard ON
                    public.billing_customgoperiodallocation;
        DROP FUNCTION public.hookstride_guard_custom_allocation_cancelled();
        DROP TRIGGER wh_custom_pending_cancel_final ON public.billing_custompendingcancellation;
        DROP FUNCTION public.hookstride_verify_custom_pending_cancel();
        DROP TRIGGER wh_custom_pending_cancel_guard ON public.billing_custompendingcancellation;
        DROP FUNCTION public.hookstride_guard_custom_pending_cancel();
        DROP FUNCTION public.hookstride_assert_custom_pending_cancel(
            uuid,uuid,uuid,uuid,text,text,timestamptz,boolean);
    """)


class Migration(migrations.Migration):
    dependencies = [("billing", "0020_event_plan_free_custom_transition")]
    operations = [
        migrations.RemoveConstraint(
            model_name="customgoperiodallocation",
            name="one_unsettled_custom_escrow",
        ),
        migrations.AddField(
            model_name="customgoperiodallocation",
            name="cancelled_at",
            field=models.DateTimeField(null=True),
        ),
        migrations.AddConstraint(
            model_name="customgoperiodallocation",
            constraint=models.UniqueConstraint(
                fields=["workspace"],
                condition=models.Q(
                    reconciled_at__isnull=True, cancelled_at__isnull=True
                ),
                name="one_unsettled_custom_escrow",
            ),
        ),
        migrations.AddConstraint(
            model_name="customgoperiodallocation",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(cancelled_at__isnull=True)
                    | models.Q(
                        activation_confirmed_at__isnull=True,
                        reconciled_at__isnull=True,
                        seal_requested_at__isnull=False,
                    )
                ),
                name="custom_pending_cancellation_only",
            ),
        ),
        migrations.CreateModel(
            name="CustomPendingCancellation",
            fields=[
                (
                    "period",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        primary_key=True,
                        serialize=False,
                        to="billing.customworkspaceperiod",
                    ),
                ),
                (
                    "workspace",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        to="webhooks.account",
                    ),
                ),
                (
                    "refund",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        to="controlplane.billingrefund",
                    ),
                ),
                ("target_id", models.UUIDField()),
                ("terms_digest", models.CharField(max_length=64)),
                ("runtime_manifest_digest", models.CharField(max_length=64)),
                ("cancelled_at", models.DateTimeField()),
            ],
        ),
        migrations.RunPython(install, remove),
    ]
