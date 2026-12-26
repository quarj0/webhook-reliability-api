import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def install_guards(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    editor.execute("""
        CREATE FUNCTION hookstride_custom_authority_immutable() RETURNS trigger
        LANGUAGE plpgsql SET search_path TO pg_catalog AS $guard$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='Custom policy is immutable';
            END IF;
            IF TG_OP = 'INSERT' THEN
                IF NEW.contract_id IS NOT NULL OR NEW.starts_at IS NOT NULL
                   OR NEW.ends_at IS NOT NULL OR NEW.activation_digest <> ''
                   OR NEW.activation_review_at IS NOT NULL OR NEW.revoked_at IS NOT NULL
                   OR NEW.activation_deadline IS DISTINCT FROM
                       NEW.verified_at + interval '15 minutes'
                THEN RAISE EXCEPTION USING ERRCODE='23514',
                    MESSAGE='New Custom period must be pending';
                END IF;
                RETURN NEW;
            END IF;
            IF TG_TABLE_NAME = 'billing_customcheckoutquote' THEN
                IF to_jsonb(OLD) - ARRAY['intent_id', 'owner_id'] <>
                   to_jsonb(NEW) - ARRAY['intent_id', 'owner_id']
                   OR (OLD.intent_id IS NOT NULL AND NEW.intent_id IS DISTINCT FROM OLD.intent_id)
                   OR (NEW.owner_id IS NOT NULL AND NEW.owner_id IS DISTINCT FROM OLD.owner_id)
                THEN RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='Custom quote is immutable';
                END IF;
            ELSIF TG_TABLE_NAME = 'billing_customworkspaceperiod' THEN
                IF to_jsonb(OLD) - ARRAY['contract_id','starts_at','ends_at',
                    'activation_digest','activation_review_at','revoked_at'] <>
                   to_jsonb(NEW) - ARRAY['contract_id','starts_at','ends_at',
                    'activation_digest','activation_review_at','revoked_at']
                   OR (OLD.revoked_at IS NOT NULL
                       AND NEW.revoked_at IS DISTINCT FROM OLD.revoked_at)
                   OR (OLD.activation_review_at IS NOT NULL
                       AND NEW.activation_review_at IS DISTINCT FROM OLD.activation_review_at)
                   OR (OLD.starts_at IS NOT NULL AND (
                       NEW.starts_at IS DISTINCT FROM OLD.starts_at
                       OR NEW.ends_at IS DISTINCT FROM OLD.ends_at
                       OR NEW.contract_id IS DISTINCT FROM OLD.contract_id
                       OR NEW.activation_digest IS DISTINCT FROM OLD.activation_digest))
                   OR (OLD.starts_at IS NULL AND NEW.starts_at IS NOT NULL AND (
                       OLD.revoked_at IS NOT NULL OR NEW.revoked_at IS NOT NULL
                       OR OLD.activation_review_at IS NOT NULL
                       OR NEW.activation_review_at IS NOT NULL
                       OR NEW.ends_at IS DISTINCT FROM NEW.starts_at + interval '720 hours'
                       OR NEW.activation_digest !~ '^[a-f0-9]{64}$'))
                THEN RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='Custom period is immutable';
                END IF;
            ELSE
                IF to_jsonb(OLD) - 'revoked_at' <> to_jsonb(NEW) - 'revoked_at'
                   OR (OLD.revoked_at IS NOT NULL
                       AND NEW.revoked_at IS DISTINCT FROM OLD.revoked_at)
                THEN RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='Custom authority is immutable';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $guard$;
        CREATE TRIGGER wh_custom_policy_immutable
            BEFORE UPDATE OR DELETE ON billing_customcheckoutpolicy
            FOR EACH ROW EXECUTE FUNCTION hookstride_custom_authority_immutable();
        CREATE TRIGGER wh_custom_quote_immutable
            BEFORE UPDATE ON billing_customcheckoutquote
            FOR EACH ROW EXECUTE FUNCTION hookstride_custom_authority_immutable();
        CREATE TRIGGER wh_custom_period_immutable
            BEFORE INSERT OR UPDATE ON billing_customworkspaceperiod
            FOR EACH ROW EXECUTE FUNCTION hookstride_custom_authority_immutable();
    """)


def refuse_loss(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute(
            "LOCK TABLE billing_customworkspaceperiod, billing_customcheckoutquote "
            "IN ACCESS EXCLUSIVE MODE"
        )
    quote = apps.get_model("billing", "CustomCheckoutQuote")
    period = apps.get_model("billing", "CustomWorkspacePeriod")
    alias = editor.connection.alias
    if quote.objects.using(alias).filter(intent__isnull=False).exists() or (
        period.objects.using(alias).exists()
    ):
        raise RuntimeError("Cannot reverse Custom checkout with reserved or paid authority.")
    if editor.connection.vendor == "postgresql":
        editor.execute("""
            DROP TRIGGER wh_custom_period_immutable ON billing_customworkspaceperiod;
            DROP TRIGGER wh_custom_quote_immutable ON billing_customcheckoutquote;
            DROP TRIGGER wh_custom_policy_immutable ON billing_customcheckoutpolicy;
            DROP FUNCTION hookstride_custom_authority_immutable();
        """)


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0009_merge_checkout_intents_and_offers"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="CustomCheckoutPolicy",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("revision", models.PositiveIntegerField(unique=True)),
                ("approval_reference", models.CharField(max_length=160)),
                ("approved_at", models.DateTimeField()),
                ("effective_from", models.DateTimeField(unique=True)),
                ("effective_until", models.DateTimeField()),
                ("revoked_at", models.DateTimeField(null=True)),
                ("catalog_revision", models.CharField(max_length=64)),
                ("terms_version", models.CharField(max_length=64)),
                ("settlement_currency", models.CharField(max_length=3)),
                ("fx_source", models.CharField(max_length=64)),
                ("tax_mode", models.CharField(max_length=32)),
                ("integration_identity", models.CharField(max_length=64)),
                ("runtime_manifest_digest", models.CharField(max_length=64)),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=(
                            models.Q(
                                revision__gt=0,
                                settlement_currency="GHS",
                                tax_mode="included_as_quoted",
                            )
                            & models.Q(approved_at__lte=models.F("effective_from"))
                            & models.Q(effective_from__lt=models.F("effective_until"))
                            & ~models.Q(approval_reference="")
                            & ~models.Q(terms_version="")
                        ),
                        name="custom_policy_approval_window",
                    ),
                ]
            },
        ),
        migrations.CreateModel(
            name="CustomCheckoutQuote",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("preview_digest", models.CharField(max_length=64, unique=True)),
                ("owner_identity", models.CharField(max_length=128, editable=False)),
                ("selection", models.JSONField()),
                ("amount_usd_cents", models.PositiveIntegerField()),
                ("amount_minor", models.PositiveIntegerField()),
                ("currency", models.CharField(max_length=3)),
                ("fx_ghs_per_usd", models.DecimalField(max_digits=16, decimal_places=12)),
                ("fx_observed_at", models.DateTimeField()),
                ("terms_digest", models.CharField(max_length=64)),
                ("issued_at", models.DateTimeField()),
                ("expires_at", models.DateTimeField(db_index=True)),
                (
                    "intent",
                    models.OneToOneField(
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        to="billing.billingcheckoutintent",
                    ),
                ),
                (
                    "owner",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "policy",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        to="billing.customcheckoutpolicy",
                    ),
                ),
                (
                    "project",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to="webhooks.project"
                    ),
                ),
                (
                    "workspace",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to="webhooks.account"
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=(
                            models.Q(
                                amount_usd_cents__gte=10000, amount_minor__gte=100, currency="GHS"
                            )
                            & models.Q(fx_ghs_per_usd__gt=0)
                            & models.Q(fx_observed_at__lte=models.F("issued_at"))
                            & models.Q(issued_at__lt=models.F("expires_at"))
                        ),
                        name="custom_quote_exact_bounds",
                    ),
                ]
            },
        ),
        migrations.CreateModel(
            name="CustomWorkspacePeriod",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("starts_at", models.DateTimeField(null=True)),
                ("ends_at", models.DateTimeField(null=True)),
                ("activation_digest", models.CharField(blank=True, max_length=64)),
                ("activation_deadline", models.DateTimeField()),
                ("activation_review_at", models.DateTimeField(null=True)),
                ("credit_units", models.PositiveBigIntegerField()),
                ("project_limit", models.PositiveSmallIntegerField()),
                ("retention_days", models.PositiveSmallIntegerField()),
                ("delivery_capacity_per_second", models.PositiveSmallIntegerField()),
                ("payload_policy", models.CharField(max_length=32)),
                ("provider_paid_at", models.DateTimeField()),
                ("verified_at", models.DateTimeField()),
                ("revoked_at", models.DateTimeField(null=True)),
                (
                    "contract",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        null=True,
                        to="billing.workspaceenterprisecontract",
                    ),
                ),
                (
                    "quote",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        to="billing.customcheckoutquote",
                    ),
                ),
                (
                    "record",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE, to="controlplane.billingrecord"
                    ),
                ),
                (
                    "workspace",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, to="webhooks.account"
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=(
                            models.Q(
                                credit_units__gte=1000000,
                                credit_units__lte=10000000,
                                project_limit__gte=10,
                                project_limit__lte=50,
                                retention_days__gte=7,
                                retention_days__lte=360,
                                delivery_capacity_per_second__gte=50,
                                delivery_capacity_per_second__lte=200,
                                payload_policy="payload-64kib-v1",
                            )
                            & models.Q(provider_paid_at__lte=models.F("verified_at"))
                            & models.Q(verified_at__lt=models.F("activation_deadline"))
                            & (
                                models.Q(
                                    contract__isnull=True,
                                    starts_at__isnull=True,
                                    ends_at__isnull=True,
                                    activation_digest="",
                                )
                                | (
                                    models.Q(
                                        contract__isnull=False,
                                        starts_at__isnull=False,
                                        ends_at__isnull=False,
                                        starts_at__gte=models.F("verified_at"),
                                        starts_at__lte=models.F("activation_deadline"),
                                        starts_at__lt=models.F("ends_at"),
                                    )
                                    & ~models.Q(activation_digest="")
                                )
                            )
                        ),
                        name="custom_period_exact_bounds",
                    ),
                    models.UniqueConstraint(
                        fields=["workspace"],
                        condition=models.Q(starts_at__isnull=True, revoked_at__isnull=True),
                        name="one_pending_custom_period",
                    ),
                ]
            },
        ),
        migrations.RunPython(install_guards, refuse_loss),
    ]
