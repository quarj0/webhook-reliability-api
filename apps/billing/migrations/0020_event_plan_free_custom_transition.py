"""Exact same-transaction Free→Custom source transition; no old identity rewrite."""

import django.db.models.deletion
from django.db import migrations, models


def install(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    editor.execute(r"""
    REVOKE ALL ON TABLE public.billing_eventplanfreecustomtransition FROM PUBLIC;
    CREATE FUNCTION public.hookstride_free_custom_link_guard()
    RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $transition$
    DECLARE wid uuid; f public.billing_eventplanfreeperiod%ROWTYPE; lot record;
    BEGIN
      IF TG_OP<>'INSERT' THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Free Custom transition is immutable'; END IF;
      SELECT workspace_id INTO wid FROM public.billing_eventplanfreeperiod WHERE
        id=NEW.free_period_id;
      IF NOT FOUND THEN RAISE EXCEPTION USING
        ERRCODE='HSB02',MESSAGE='Free transition scope unavailable'; END IF;
      PERFORM pg_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||wid::text,0));
      SELECT * INTO f FROM public.billing_eventplanfreeperiod
        WHERE id=NEW.free_period_id AND workspace_id=wid FOR UPDATE NOWAIT;
      IF NOT FOUND OR f.sealed_at IS NOT NULL OR f.target_id<>NEW.target_id
         OR NEW.target_id IS DISTINCT FROM
           (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
      THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Free transition scope unavailable';
        END IF;
      SELECT * INTO lot FROM hookstride_data.event_plan_meter_lots l
      WHERE l.free_period_id=f.id AND l.workspace_id=f.workspace_id AND l.target_id=f.target_id
        AND l.kind='free' AND l.published_at=l.activated_at FOR SHARE NOWAIT;
      IF NOT FOUND OR lot.sealed_at IS DISTINCT FROM NEW.sealed_at OR lot.sealed_at IS NULL
         OR lot.sealed_at>clock_timestamp() OR lot.consumed IS DISTINCT FROM NEW.consumed
         OR NOT hookstride_data.event_plan_meter_verify_lot(f.workspace_id,lot.lot_id)
      THEN RAISE EXCEPTION USING
        ERRCODE='HSB02',MESSAGE='Free transition meter seal unavailable'; END IF;
      PERFORM 1 FROM public.billing_customworkspaceperiod p
      JOIN public.billing_customcheckoutquote q ON q.id=p.quote_id AND q.workspace_id=p.workspace_id
      JOIN public.billing_customcheckoutpolicy policy ON policy.id=q.policy_id
      JOIN public.billing_billingcheckoutintent i ON i.id=q.intent_id
      JOIN public.controlplane_billingrecord r ON r.id=p.record_id AND i.charge_id=r.id
      JOIN public.controlplane_projectsubscription subscription ON subscription.id=r.subscription_id
      JOIN public.webhooks_project project ON project.id=q.project_id AND
        project.id=subscription.project_id
      WHERE p.id=NEW.custom_period_id AND p.workspace_id=f.workspace_id
        AND project.account_id=f.workspace_id AND project.environment='production' AND
          project.is_active
        AND p.starts_at IS NULL AND p.ends_at IS NULL AND p.contract_id IS NULL AND
          p.activation_digest=''
        AND p.revoked_at IS NULL AND p.activation_review_at IS NULL
        AND p.activation_deadline>clock_timestamp() AND policy.revoked_at IS NULL
        AND q.selection->>'plan'='custom' AND q.selection->>'capacity_units'=p.credit_units::text
        AND q.selection->>'workspace_projects'=p.project_limit::text
        AND q.selection->>'retention_days'=p.retention_days::text
        AND q.selection->>'delivery_capacity_per_second'=p.delivery_capacity_per_second::text
        AND q.selection->>'credit_unit_policy_id'=p.payload_policy
        AND q.selection->>'catalog_revision'=policy.catalog_revision
        AND q.terms_digest ~ '^[a-f0-9]{64}$'
        AND r.provider='direct' AND r.status='succeeded' AND r.provider_status='success'
        AND r.plan_code='custom' AND r.external_id ~ '^whr-intent-[0-9a-f]{32}$'
        AND r.amount_minor=q.amount_minor AND r.currency=q.currency
        AND r.reserved_plan->>'monthly_event_quota'=p.credit_units::text
        AND i.subscription_id=r.subscription_id AND
          i.integration_identity=policy.integration_identity
        AND i.owner_id IS NOT DISTINCT FROM q.owner_id AND q.owner_identity<>''
        AND (q.owner_id IS NULL OR q.owner_identity=q.owner_id::text)
        AND q.issued_at<=i.created_at AND i.created_at<=p.provider_paid_at
        AND p.provider_paid_at<q.expires_at AND p.provider_paid_at<=p.verified_at
      FOR SHARE OF p,q,policy,i,r,subscription,project NOWAIT;
      IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',
          MESSAGE='verified pending Custom transition unavailable'; END IF;
      NEW.transaction_id:=pg_current_xact_id()::text;
      RETURN NEW;
    END;
    $transition$;
    REVOKE ALL ON FUNCTION public.hookstride_free_custom_link_guard() FROM PUBLIC;
    CREATE TRIGGER hookstride_free_custom_link_guard BEFORE INSERT OR UPDATE OR DELETE
      ON public.billing_eventplanfreecustomtransition FOR EACH ROW
      EXECUTE FUNCTION public.hookstride_free_custom_link_guard();

    CREATE FUNCTION public.hookstride_free_custom_source_guard()
    RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $transition$
    BEGIN
      IF NEW.seal_reason='custom_transfer' AND (
        NEW.transition_purchase_id IS NOT NULL OR NOT EXISTS(
          SELECT FROM public.billing_eventplanfreecustomtransition link
          JOIN public.billing_customworkspaceperiod p ON p.id=link.custom_period_id
          WHERE link.free_period_id=NEW.id AND link.target_id=NEW.target_id
            AND link.sealed_at=NEW.sealed_at AND link.consumed=NEW.consumed
            AND link.transaction_id=pg_current_xact_id()::text
            AND p.workspace_id=NEW.workspace_id AND p.starts_at IS NULL AND p.revoked_at IS NULL))
      THEN RAISE EXCEPTION USING
        ERRCODE='HSB02',MESSAGE='Free Custom source link unavailable'; END IF;
      RETURN NEW;
    END;
    $transition$;
    REVOKE ALL ON FUNCTION public.hookstride_free_custom_source_guard() FROM PUBLIC;
    CREATE TRIGGER hookstride_free_custom_source_guard BEFORE UPDATE
      ON public.billing_eventplanfreeperiod FOR EACH ROW
      EXECUTE FUNCTION public.hookstride_free_custom_source_guard();

    CREATE FUNCTION public.hookstride_free_custom_link_commit()
    RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $transition$
    BEGIN
      IF NEW.transaction_id IS DISTINCT FROM pg_current_xact_id()::text OR NOT EXISTS(
        SELECT FROM public.billing_eventplanfreeperiod f
        JOIN public.billing_customworkspaceperiod p ON p.id=NEW.custom_period_id AND
          p.workspace_id=f.workspace_id
        JOIN public.billing_customcheckoutquote q ON q.id=p.quote_id
        JOIN public.billing_customcheckoutpolicy policy ON policy.id=q.policy_id
        JOIN public.billing_customgoperiodallocation a ON a.period_id=p.id AND
          a.workspace_id=p.workspace_id
        JOIN public.billing_workspaceenterprisecontract contract ON contract.id=p.contract_id
          AND contract.workspace_id=p.workspace_id
        JOIN hookstride_data.custom_period_grants g ON g.period_id=p.id AND
          g.workspace_id=p.workspace_id
        JOIN hookstride_data.workspace_escrow_authority authority ON authority.singleton AND
          authority.id=g.target_id
        JOIN hookstride_data.event_plan_meter_lots old_lot ON old_lot.free_period_id=f.id AND
          old_lot.workspace_id=f.workspace_id
        WHERE f.id=NEW.free_period_id AND f.seal_reason='custom_transfer'
          AND f.transition_purchase_id IS NULL AND f.sealed_at=NEW.sealed_at AND
            f.consumed=NEW.consumed
          AND (f.target_id,old_lot.target_id,a.target_id,g.target_id)=
              (NEW.target_id,NEW.target_id,NEW.target_id,NEW.target_id)
          AND old_lot.sealed_at=f.sealed_at AND old_lot.consumed=f.consumed AND old_lot.kind='free'
          AND p.starts_at>=f.sealed_at AND p.ends_at=p.starts_at+interval '720 hours'
          AND p.revoked_at IS NULL AND p.activation_review_at IS NULL
          AND contract.status='approved' AND contract.valid_from=p.starts_at AND
            contract.valid_until=p.ends_at
          AND a.activation_confirmed_at=p.starts_at AND a.activation_digest=p.activation_digest
          AND a.terms_digest=q.terms_digest AND
            a.runtime_manifest_digest=policy.runtime_manifest_digest
          AND a.units=p.credit_units AND a.reconciled_at IS NULL AND a.sealed_at IS NULL
          AND g.billing_record_id=p.record_id AND g.contract_id=p.contract_id
          AND g.starts_at=p.starts_at AND g.ends_at=p.ends_at AND g.published_at=g.starts_at
          AND g.allocated=p.credit_units AND g.consumed=0 AND g.project_limit=p.project_limit
          AND g.retention_days=p.retention_days AND
            g.delivery_capacity_per_second=p.delivery_capacity_per_second
          AND g.payload_policy=p.payload_policy AND g.terms_sha256=q.terms_digest
          AND g.runtime_manifest_digest=policy.runtime_manifest_digest AND
            g.activation_digest=p.activation_digest
          AND g.sealed_at IS NULL AND g.authority_until>clock_timestamp())
      THEN RAISE EXCEPTION USING ERRCODE='HSB02',
        MESSAGE='Free stop requires committed exact Custom activation'; END IF;
      RETURN NULL;
    END;
    $transition$;
    REVOKE ALL ON FUNCTION public.hookstride_free_custom_link_commit() FROM PUBLIC;
    CREATE CONSTRAINT TRIGGER hookstride_free_custom_link_commit AFTER INSERT
      ON public.billing_eventplanfreecustomtransition DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
      EXECUTE FUNCTION public.hookstride_free_custom_link_commit();
    """,params=None)


def remove(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    editor.execute(
        "LOCK TABLE billing_eventplanfreeperiod, billing_eventplanfreecustomtransition "
        "IN ACCESS EXCLUSIVE MODE",
    )
    link=apps.get_model("billing","EventPlanFreeCustomTransition")
    free=apps.get_model("billing","EventPlanFreePeriod")
    alias=editor.connection.alias
    if link.objects.using(alias).exists() or free.objects.using(alias).filter(
        seal_reason="custom_transfer",
    ).exists():
        raise RuntimeError("Cannot reverse existing Free Custom transition evidence.")
    editor.execute("""
      DROP TRIGGER hookstride_free_custom_link_commit ON
        public.billing_eventplanfreecustomtransition;
      DROP FUNCTION public.hookstride_free_custom_link_commit();
      DROP TRIGGER hookstride_free_custom_source_guard ON public.billing_eventplanfreeperiod;
      DROP FUNCTION public.hookstride_free_custom_source_guard();
      DROP TRIGGER hookstride_free_custom_link_guard ON
        public.billing_eventplanfreecustomtransition;
      DROP FUNCTION public.hookstride_free_custom_link_guard();
    """)


class Migration(migrations.Migration):
    dependencies = [("billing","0019_merge_event_plan_custom_financial")]
    operations = [
        migrations.RemoveConstraint(
            model_name="eventplanfreeperiod",name="event_plan_free_calendar_bounds",
        ),
        migrations.AddConstraint(
            model_name="eventplanfreeperiod",constraint=models.CheckConstraint(
                condition=(
                    models.Q(units=50000,retention_days=7,project_limit=1,
                             payload_policy="payload-64kib-v1")
                    & models.Q(period_starts_at__lte=models.F("activated_at"),
                               activated_at__lt=models.F("period_ends_at"))
                    & models.Q(runtime_manifest_digest__regex=r"^[a-f0-9]{64}$",
                               terms_sha256__regex=r"^[a-f0-9]{64}$",
                               source_digest__regex=r"^[a-f0-9]{64}$")
                    & (
                        models.Q(sealed_at__isnull=True, consumed__isnull=True, seal_reason="",
                                 transition_purchase__isnull=True)
                        | (
                            models.Q(sealed_at__isnull=False, consumed__isnull=False,
                                     consumed__lte=50000, sealed_at__gte=models.F("activated_at"))
                            & (
                                models.Q(seal_reason="expired", transition_purchase__isnull=True)
                                | models.Q(seal_reason="paid_transition",
                                           transition_purchase__isnull=False)
                                | models.Q(seal_reason="custom_transfer",
                                           transition_purchase__isnull=True)
                            )
                        )
                    )
                ),
                name="event_plan_free_calendar_bounds",
            ),
        ),
        migrations.CreateModel(
            name="EventPlanFreeCustomTransition",
            fields=[
                ("free_period",models.OneToOneField(
                    primary_key=True,on_delete=django.db.models.deletion.PROTECT,
                    serialize=False,to="billing.eventplanfreeperiod",
                )),
                ("custom_period",models.OneToOneField(
                    on_delete=django.db.models.deletion.PROTECT,to="billing.customworkspaceperiod",
                )),
                ("target_id",models.UUIDField()),
                ("sealed_at",models.DateTimeField()),
                ("consumed",models.PositiveBigIntegerField()),
                ("transaction_id",models.CharField(blank=True,editable=False,max_length=32)),
            ],
            options={"constraints":[models.CheckConstraint(
                condition=models.Q(consumed__lte=50000,transaction_id__regex=r"^[0-9]+$"),
                name="free_custom_transition_exact_bounds",
            )]},
        ),
        migrations.RunPython(install,remove),
    ]

