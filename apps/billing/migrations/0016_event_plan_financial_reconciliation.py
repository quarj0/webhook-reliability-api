"""Exact review-only paid lot financial source witness; no admission or payments."""

import django.db.models.deletion
from django.db import migrations, models


def install(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    editor.execute(r"""
    REVOKE ALL ON TABLE public.billing_eventplanlotreconciliation FROM PUBLIC;
    CREATE FUNCTION public.hookstride_guard_event_plan_lot_reconciliation()
    RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $finance$
    DECLARE lot record; snapshot record; evidence jsonb; expected_reason text;
    BEGIN
      IF TG_OP<>'INSERT' THEN
         RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='event plan settlement immutable';
      END IF;
      IF to_regclass('hookstride_data.event_plan_financial_seal_witness') IS NULL THEN
         RAISE EXCEPTION USING ERRCODE='HSB02',
          MESSAGE='same-database financial authority unavailable';
      END IF;
      PERFORM pg_advisory_xact_lock(hashtextextended(
          'hookstride-go-escrow:'||NEW.workspace_id::text,0));
      SELECT l.* INTO lot FROM hookstride_data.event_plan_meter_lots l
      JOIN hookstride_data.event_plan_financial_seal_witness w ON w.lot_id=l.lot_id
        AND (w.workspace_id,w.target_id,w.sealed_at,w.consumed)=
            (l.workspace_id,l.target_id,l.sealed_at,l.consumed)
      WHERE l.lot_id=NEW.lot_id AND w.transaction_id=pg_current_xact_id()
        AND l.target_id=(SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
        AND l.published_at=l.activated_at
        AND l.sealed_at<=clock_timestamp()
        AND (NEW.workspace_id,NEW.target_id,NEW.purchase_id,NEW.legacy_reservation_id,
             NEW.policy,NEW.allocated,NEW.consumed,NEW.sealed_at) IS NOT DISTINCT FROM
            (l.workspace_id,l.target_id,l.purchase_id,l.source_reservation_id,
             l.policy,l.allocated,l.consumed,l.sealed_at)
      FOR SHARE OF l,w NOWAIT;
      IF NOT FOUND OR NEW.reconciled_at>clock_timestamp()
      THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='current financial seal unavailable';
          END IF;
      SELECT * INTO snapshot FROM hookstride_data.event_plan_financial_snapshot(NEW.lot_id);
      IF snapshot.consumed<>NEW.consumed OR snapshot.project_usage IS DISTINCT FROM
          NEW.project_usage
      THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='financial usage differs'; END IF;
      IF lot.purchase_id IS NOT NULL THEN
        SELECT CASE WHEN p.revoked_at<=clock_timestamp() AND p.seal_requested_at<=p.revoked_at
          THEN 'revoked'
               WHEN p.plan_code='team' AND p.period_ends_at<=clock_timestamp() THEN 'expired'
               WHEN p.plan_code='flex' AND lot.allocated=lot.consumed THEN 'consumed' END
        INTO expected_reason FROM public.billing_eventplanpurchase p
        JOIN public.billing_eventplancheckoutquote q ON q.id=p.quote_id
        JOIN public.billing_eventplancheckoutpolicy cp ON cp.id=q.policy_id
        JOIN public.controlplane_billingrecord r ON r.id=p.record_id
        JOIN public.controlplane_projectsubscription subscription ON
          subscription.id=r.subscription_id
        JOIN public.webhooks_project project ON project.id=subscription.project_id
        WHERE p.id=lot.purchase_id AND p.workspace_id=lot.workspace_id AND
          q.workspace_id=p.workspace_id
          AND q.project_id=project.id AND project.account_id=p.workspace_id AND
          project.environment='production'
          AND q.terms_digest=lot.terms_sha256 AND
          cp.runtime_manifest_digest=lot.runtime_manifest_digest
          AND p.activation_digest=lot.activation_digest AND p.activated_at=lot.activated_at
          AND p.period_ends_at IS NOT DISTINCT FROM lot.period_ends_at
          AND p.payload_policy=lot.policy AND p.plan_code=lot.kind AND p.credit_units=lot.allocated
          AND r.provider='direct' AND r.plan_code=p.plan_code AND r.amount_minor=q.amount_minor
          AND r.currency=q.currency AND r.purchase_terms->>'version'='2'
          AND r.status IN('succeeded','refunded') AND r.provider_status='success'
          AND r.purchase_terms->>'quote_id'=q.id::text
          AND r.purchase_terms->>'terms_digest'=q.terms_digest
        FOR SHARE OF p,q,cp,r,subscription,project NOWAIT;
      ELSE
        SELECT CASE WHEN r.revoked_at<=clock_timestamp() THEN 'revoked'
                    WHEN lot.allocated=lot.consumed THEN 'consumed' END
        INTO expected_reason FROM public.billing_eventplanlegacyreservation r
        JOIN public.billing_eventplanpurchase p ON p.id=r.transition_purchase_id
        JOIN public.controlplane_projectsubscription s ON s.id=r.subscription_id
        JOIN public.webhooks_project project ON project.id=s.project_id
        JOIN public.billing_eventplancheckoutquote q ON q.id=p.quote_id
        JOIN public.billing_eventplancheckoutpolicy cp ON cp.id=q.policy_id
        WHERE r.id=lot.source_reservation_id AND r.workspace_id=lot.workspace_id
          AND p.workspace_id=r.workspace_id AND r.target_id=lot.target_id
          AND project.account_id=r.workspace_id AND project.environment='production'
          AND lot.policy='event-v1' AND lot.kind='flex'
          AND lot.allocated=r.units AND lot.terms_sha256=r.terms_sha256
          AND lot.activation_digest=r.reservation_digest AND
          lot.runtime_manifest_digest=cp.runtime_manifest_digest
        FOR SHARE OF r,p,s,project,q,cp NOWAIT;
      END IF;
      IF NOT FOUND OR expected_reason IS NULL OR NEW.reason IS DISTINCT FROM expected_reason
      THEN RAISE EXCEPTION USING ERRCODE='HSB02',
          MESSAGE='active credits or period remain protected'; END IF;
      evidence:=jsonb_build_object('lot',lot.lot_id,'workspace',lot.workspace_id,'target',
          lot.target_id,
        'purchase',lot.purchase_id,'reservation',lot.source_reservation_id,'policy',lot.policy,
        'reason',NEW.reason,'allocated',lot.allocated,'consumed',lot.consumed,'usage',
          NEW.project_usage,
        'sealed_at',lot.sealed_at,'terms',lot.terms_sha256,'activation',lot.activation_digest);
      IF NEW.evidence_sha256 IS DISTINCT FROM encode(sha256(convert_to(evidence::text,'UTF8')),
          'hex')
      THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='financial evidence digest differs';
          END IF;
      RETURN NEW;
    END;
    $finance$;
    REVOKE ALL ON FUNCTION public.hookstride_guard_event_plan_lot_reconciliation() FROM PUBLIC;
    CREATE TRIGGER hookstride_event_plan_lot_reconciliation_guard
      BEFORE INSERT OR UPDATE OR DELETE ON public.billing_eventplanlotreconciliation
      FOR EACH ROW EXECUTE FUNCTION public.hookstride_guard_event_plan_lot_reconciliation();
    """,params=None)


def remove(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    editor.execute("LOCK TABLE billing_eventplanlotreconciliation IN ACCESS EXCLUSIVE MODE")
    model=apps.get_model("billing","EventPlanLotReconciliation")
    if model.objects.using(editor.connection.alias).exists():
        raise RuntimeError("Cannot reverse existing financial source evidence.")
    editor.execute("""
        DROP TRIGGER hookstride_event_plan_lot_reconciliation_guard
            ON public.billing_eventplanlotreconciliation;
        DROP FUNCTION public.hookstride_guard_event_plan_lot_reconciliation();
    """)


class Migration(migrations.Migration):
    dependencies = [("billing","0015_event_plan_activation_reconciliation")]
    operations = [
        migrations.CreateModel(
            name="EventPlanLotReconciliation",
            fields=[
                ("lot_id",models.UUIDField(primary_key=True,editable=False,serialize=False)),
                ("target_id",models.UUIDField()),
                ("policy",models.CharField(max_length=32)),
                ("reason",models.CharField(
                    max_length=12,
                    choices=[("consumed","Consumed"),("expired","Expired"),("revoked","Revoked")],
                )),
                ("allocated",models.PositiveBigIntegerField()),
                ("consumed",models.PositiveBigIntegerField()),
                ("project_usage",models.JSONField()),
                ("sealed_at",models.DateTimeField()),
                ("reconciled_at",models.DateTimeField()),
                ("evidence_sha256",models.CharField(max_length=64)),
                ("workspace",models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,to="webhooks.account",
                )),
                ("purchase",models.OneToOneField(
                    null=True,on_delete=django.db.models.deletion.PROTECT,
                    to="billing.eventplanpurchase",
                )),
                ("legacy_reservation",models.OneToOneField(
                    null=True,on_delete=django.db.models.deletion.PROTECT,
                    to="billing.eventplanlegacyreservation",
                )),
            ],
            options={"constraints":[models.CheckConstraint(
                condition=(
                    (models.Q(purchase__isnull=False,legacy_reservation__isnull=True,
                              policy="payload-64kib-v1")
                     | models.Q(purchase__isnull=True,legacy_reservation__isnull=False,
                                policy="event-v1"))
                    & models.Q(allocated__gt=0,consumed__lte=models.F("allocated"))
                    & models.Q(sealed_at__lte=models.F("reconciled_at"))
                    & models.Q(reason__in=["consumed","expired","revoked"])
                    & models.Q(evidence_sha256__regex=r"^[a-f0-9]{64}$")
                ),
                name="event_plan_lot_exact_settlement",
            )]},
        ),
        migrations.RunPython(install,remove),
    ]
