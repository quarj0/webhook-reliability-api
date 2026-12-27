import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def install_guards(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    editor.execute("""
        CREATE FUNCTION hookstride_event_plan_immutable() RETURNS trigger
        LANGUAGE plpgsql SET search_path TO pg_catalog AS $guard$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='Event plan policy is immutable';
            END IF;
            IF TG_OP = 'INSERT' THEN
                IF NEW.activated_at IS NOT NULL OR NEW.period_starts_at IS NOT NULL
                   OR NEW.period_ends_at IS NOT NULL OR NEW.activation_digest <> ''
                   OR NEW.activation_review_at IS NOT NULL OR NEW.revoked_at IS NOT NULL
                   OR NEW.seal_requested_at IS NOT NULL
                   OR NEW.activation_deadline IS DISTINCT FROM
                       NEW.verified_at + interval '15 minutes'
                THEN RAISE EXCEPTION USING ERRCODE='23514',
                    MESSAGE='New event plan purchase must be pending';
                END IF;
                RETURN NEW;
            END IF;
            IF TG_TABLE_NAME = 'billing_eventplancheckoutquote' THEN
                IF to_jsonb(OLD) - ARRAY['intent_id','owner_id'] <>
                   to_jsonb(NEW) - ARRAY['intent_id','owner_id']
                   OR (OLD.intent_id IS NOT NULL AND NEW.intent_id IS DISTINCT FROM OLD.intent_id)
                   OR (NEW.owner_id IS NOT NULL AND NEW.owner_id IS DISTINCT FROM OLD.owner_id)
                THEN RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='Event plan quote is immutable';
                END IF;
            ELSIF TG_TABLE_NAME = 'billing_eventplanpurchase' THEN
                IF to_jsonb(OLD) - ARRAY['activated_at','period_starts_at','period_ends_at',
                    'activation_digest','activation_review_at','revoked_at','seal_requested_at'] <>
                   to_jsonb(NEW) - ARRAY['activated_at','period_starts_at','period_ends_at',
                    'activation_digest','activation_review_at','revoked_at','seal_requested_at']
                   OR (OLD.revoked_at IS NOT NULL
                       AND NEW.revoked_at IS DISTINCT FROM OLD.revoked_at)
                   OR (OLD.seal_requested_at IS NOT NULL
                       AND NEW.seal_requested_at IS DISTINCT FROM OLD.seal_requested_at)
                   OR (OLD.activation_review_at IS NOT NULL
                       AND NEW.activation_review_at IS DISTINCT FROM OLD.activation_review_at)
                   OR (OLD.activated_at IS NOT NULL AND (
                       NEW.activated_at IS DISTINCT FROM OLD.activated_at
                       OR NEW.period_starts_at IS DISTINCT FROM OLD.period_starts_at
                       OR NEW.period_ends_at IS DISTINCT FROM OLD.period_ends_at
                       OR NEW.activation_digest IS DISTINCT FROM OLD.activation_digest))
                   OR (OLD.activated_at IS NULL AND NEW.activated_at IS NOT NULL AND (
                       OLD.revoked_at IS NOT NULL OR NEW.revoked_at IS NOT NULL
                       OR OLD.seal_requested_at IS NOT NULL OR NEW.seal_requested_at IS NOT NULL
                       OR OLD.activation_review_at IS NOT NULL
                       OR NEW.activation_review_at IS NOT NULL
                       OR NEW.activation_digest !~ '^[a-f0-9]{64}$'
                       OR (NEW.plan_code = 'team' AND NEW.period_ends_at IS DISTINCT FROM
                           NEW.activated_at + interval '720 hours')))
                THEN RAISE EXCEPTION USING ERRCODE='23514',
                    MESSAGE='Event plan purchase is immutable';
                END IF;
            ELSE
                IF to_jsonb(OLD) - 'revoked_at' <> to_jsonb(NEW) - 'revoked_at'
                   OR (OLD.revoked_at IS NOT NULL
                       AND NEW.revoked_at IS DISTINCT FROM OLD.revoked_at)
                THEN RAISE EXCEPTION USING ERRCODE='23514',
                    MESSAGE='Event plan policy is immutable';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $guard$;
        CREATE TRIGGER wh_event_plan_policy_immutable
            BEFORE UPDATE OR DELETE ON billing_eventplancheckoutpolicy
            FOR EACH ROW EXECUTE FUNCTION hookstride_event_plan_immutable();
        CREATE TRIGGER wh_event_plan_quote_immutable
            BEFORE UPDATE ON billing_eventplancheckoutquote
            FOR EACH ROW EXECUTE FUNCTION hookstride_event_plan_immutable();
        CREATE TRIGGER wh_event_plan_purchase_immutable
            BEFORE INSERT OR UPDATE ON billing_eventplanpurchase
            FOR EACH ROW EXECUTE FUNCTION hookstride_event_plan_immutable();
    """)


def refuse_loss(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute(
            "LOCK TABLE billing_eventplanpurchase, billing_eventplancheckoutquote "
            "IN ACCESS EXCLUSIVE MODE"
        )
    alias = editor.connection.alias
    if (
        apps.get_model("billing", "EventPlanCheckoutQuote").objects.using(alias)
        .filter(intent__isnull=False).exists()
        or apps.get_model("billing", "EventPlanPurchase").objects.using(alias).exists()
    ):
        raise RuntimeError("Cannot reverse reserved or paid event plan authority.")
    if editor.connection.vendor == "postgresql":
        editor.execute("""
            DROP TRIGGER wh_event_plan_purchase_immutable ON billing_eventplanpurchase;
            DROP TRIGGER wh_event_plan_quote_immutable ON billing_eventplancheckoutquote;
            DROP TRIGGER wh_event_plan_policy_immutable ON billing_eventplancheckoutpolicy;
            DROP FUNCTION hookstride_event_plan_immutable();
        """)


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0010_custom_checkout_authority"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="EventPlanCheckoutPolicy",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("plan_code", models.CharField(
                    max_length=4, choices=[("flex", "Flex"), ("team", "Team")])),
                ("revision", models.PositiveIntegerField()),
                ("approval_reference", models.CharField(max_length=160)),
                ("approved_at", models.DateTimeField()),
                ("effective_from", models.DateTimeField()),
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
                    models.UniqueConstraint(
                        fields=["plan_code", "revision"], name="unique_event_plan_policy_revision",
                    ),
                    models.UniqueConstraint(
                        fields=["plan_code", "effective_from"],
                        name="unique_event_plan_policy_start",
                    ),
                    models.CheckConstraint(
                        condition=(
                            models.Q(
                                plan_code__in=["flex", "team"],
                                revision__gt=0,
                                settlement_currency="GHS",
                                tax_mode="included_as_quoted",
                            )
                            & models.Q(approved_at__lte=models.F("effective_from"))
                            & models.Q(effective_from__lt=models.F("effective_until"))
                            & ~models.Q(approval_reference="")
                            & ~models.Q(terms_version="")
                        ),
                        name="event_plan_policy_window",
                    ),
                ]
            },
        ),
        migrations.CreateModel(
            name="EventPlanCheckoutQuote",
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
                        to="billing.eventplancheckoutpolicy",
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
                                amount_usd_cents__gte=500, amount_minor__gte=100, currency="GHS"
                            )
                            & models.Q(fx_ghs_per_usd__gt=0)
                            & models.Q(fx_observed_at__lte=models.F("issued_at"))
                            & models.Q(issued_at__lt=models.F("expires_at"))
                        ),
                        name="event_plan_quote_bounds",
                    ),
                ]
            },
        ),
        migrations.CreateModel(
            name="EventPlanPurchase",
            fields=[
                ("id", models.UUIDField(
                    default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("workspace", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, to="webhooks.account")),
                ("quote", models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE,
                    to="billing.eventplancheckoutquote")),
                ("record", models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE,
                    to="controlplane.billingrecord")),
                ("plan_code", models.CharField(
                    max_length=4, choices=[("flex", "Flex"), ("team", "Team")])),
                ("credit_units", models.PositiveBigIntegerField()),
                ("project_limit", models.PositiveSmallIntegerField()),
                ("retention_days", models.PositiveSmallIntegerField()),
                ("payload_policy", models.CharField(max_length=32)),
                ("provider_paid_at", models.DateTimeField()),
                ("verified_at", models.DateTimeField()),
                ("activation_deadline", models.DateTimeField()),
                ("activated_at", models.DateTimeField(null=True)),
                ("period_starts_at", models.DateTimeField(null=True)),
                ("period_ends_at", models.DateTimeField(null=True)),
                ("activation_digest", models.CharField(max_length=64, blank=True)),
                ("activation_review_at", models.DateTimeField(null=True)),
                ("revoked_at", models.DateTimeField(null=True)),
                ("seal_requested_at", models.DateTimeField(null=True)),
            ],
            options={"constraints": [
            models.CheckConstraint(
                condition=(
                    (
                        models.Q(plan_code="flex",
                                 credit_units__in=[25000, 100000, 250000, 1000000],
                                 project_limit=3, retention_days=30)
                        | models.Q(plan_code="team", credit_units__gte=250000,
                                   credit_units__lte=10000000, project_limit=10, retention_days=90)
                    )
                    & models.Q(payload_policy="payload-64kib-v1")
                    & models.Q(provider_paid_at__lte=models.F("verified_at"))
                    & models.Q(verified_at__lt=models.F("activation_deadline"))
                    & (
                        models.Q(revoked_at__isnull=True)
                        | models.Q(seal_requested_at__isnull=False,
                                   seal_requested_at__lte=models.F("revoked_at"))
                    )
                    & (
                        models.Q(activated_at__isnull=True, period_starts_at__isnull=True,
                                 period_ends_at__isnull=True, activation_digest="")
                        | (
                            models.Q(activated_at__isnull=False,
                                     activated_at__gte=models.F("verified_at"),
                                     activated_at__lte=models.F("activation_deadline"))
                            & ~models.Q(activation_digest="")
                            & (
                                models.Q(plan_code="flex", period_starts_at__isnull=True,
                                         period_ends_at__isnull=True)
                                | models.Q(plan_code="team",
                                           period_starts_at=models.F("activated_at"),
                                           period_starts_at__isnull=False,
                                           period_ends_at__isnull=False,
                                           period_ends_at__gt=models.F("period_starts_at"))
                            )
                        )
                    )
                ),
                name="event_plan_purchase_bounds",
            ),
            models.UniqueConstraint(
                fields=["workspace"],
                condition=models.Q(activated_at__isnull=True, revoked_at__isnull=True),
                name="one_pending_event_plan_purchase",
            ),
        ]},
        ),
        migrations.RunPython(install_guards, refuse_loss),
    ]
