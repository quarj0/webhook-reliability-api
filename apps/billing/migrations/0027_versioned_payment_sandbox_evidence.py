"""Immutable provider sandbox evidence and exact commercial policy binding."""

import uuid

import django.db.models.deletion
from django.db import migrations, models


def immutable_evidence(apps,schema_editor):
    if schema_editor.connection.vendor!="postgresql":
        return
    schema_editor.execute("""
        CREATE FUNCTION public.hookstride_versioned_payment_sandbox_immutable()
        RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
        BEGIN
            RAISE EXCEPTION USING ERRCODE='23514',
                MESSAGE='Versioned payment sandbox evidence is immutable';
        END;
        $guard$;
        REVOKE ALL ON FUNCTION public.hookstride_versioned_payment_sandbox_immutable() FROM PUBLIC;
        CREATE TRIGGER hookstride_versioned_payment_sandbox_immutable
        BEFORE UPDATE OR DELETE ON public.billing_versionedpaymentsandboxevidence
        FOR EACH ROW EXECUTE FUNCTION public.hookstride_versioned_payment_sandbox_immutable();
    """)


def reverse_evidence(apps,schema_editor):
    if schema_editor.connection.vendor!="postgresql":
        return
    schema_editor.execute("""
        LOCK TABLE public.billing_versionedpaymentsandboxevidence IN ACCESS EXCLUSIVE MODE;
        DO $guard$
        BEGIN
          IF EXISTS(SELECT FROM public.billing_versionedpaymentsandboxevidence)
          THEN RAISE EXCEPTION USING ERRCODE='23514',
                 MESSAGE='Verified sandbox history must be retained';
          END IF;
        END;
        $guard$;
        DROP TRIGGER hookstride_versioned_payment_sandbox_immutable
          ON public.billing_versionedpaymentsandboxevidence;
        DROP FUNCTION public.hookstride_versioned_payment_sandbox_immutable();
    """)


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0026_custom_paid_contract_retention"),
    ]
    operations = [
        migrations.CreateModel(
            name="VersionedPaymentSandboxEvidence",
            fields=[
                ("id",models.UUIDField(
                    primary_key=True,default=uuid.uuid4,editable=False,serialize=False,
                )),
                ("catalog_revision",models.CharField(max_length=64)),
                ("runtime_manifest_digest",models.CharField(max_length=64)),
                ("integration_identity",models.CharField(max_length=64)),
                ("reference_digest",models.CharField(max_length=64,unique=True)),
                ("transaction_digest",models.CharField(max_length=64,unique=True)),
                ("amount_minor",models.PositiveIntegerField()),
                ("currency",models.CharField(max_length=3)),
                ("provider_domain",models.CharField(max_length=4)),
                ("provider_paid_at",models.DateTimeField()),
                ("verified_at",models.DateTimeField()),
                ("verification_digest",models.CharField(max_length=64)),
            ],
            options={"constraints":[models.CheckConstraint(
                condition=models.Q(amount_minor__gte=100,currency="GHS",provider_domain="test")
                & models.Q(provider_paid_at__lte=models.F("verified_at")),
                name="versioned_payment_sandbox_evidence_exact",
            )]},
        ),
        migrations.AddField(
            model_name="customcheckoutpolicy",name="gateway_domain",
            field=models.CharField(max_length=4,blank=True,default=""),
        ),
        migrations.AddField(
            model_name="customcheckoutpolicy",name="sandbox_evidence",
            field=models.ForeignKey(null=True,on_delete=django.db.models.deletion.PROTECT,
                                    to="billing.versionedpaymentsandboxevidence"),
        ),
        migrations.AddField(
            model_name="eventplancheckoutpolicy",name="gateway_domain",
            field=models.CharField(max_length=4,blank=True,default=""),
        ),
        migrations.AddField(
            model_name="eventplancheckoutpolicy",name="sandbox_evidence",
            field=models.ForeignKey(null=True,on_delete=django.db.models.deletion.PROTECT,
                                    to="billing.versionedpaymentsandboxevidence"),
        ),
        migrations.RunPython(immutable_evidence,reverse_evidence),
    ]
