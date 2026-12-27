"""Typed nonbillable versioned hold expiry notices; preserve legacy notice rows."""

import uuid

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


def refuse_live_notice_rollback(apps, schema_editor):
    Notice=apps.get_model("billing","VersionedCreditHoldExpiryNotice")
    alias=schema_editor.connection.alias
    if schema_editor.connection.vendor=="postgresql":
        with schema_editor.connection.cursor() as cursor:
            cursor.execute(
                "LOCK TABLE billing_versionedcreditholdexpirynotice IN ACCESS EXCLUSIVE MODE",
            )
            cursor.execute(
                "SELECT to_regclass('hookstride_data.versioned_hold_expiry_notice') IS NOT NULL",
            )
            if cursor.fetchone()[0]:
                raise RuntimeError(
                    "Versioned target notice authority must be retired before reversal.",
                )
    if Notice.objects.using(alias).exists():
        raise RuntimeError("Cannot reverse existing versioned hold expiry notice evidence.")


class Migration(migrations.Migration):
    dependencies = [("billing", "0020_event_plan_free_custom_transition")]
    operations = [
        migrations.CreateModel(
            name="VersionedCreditHoldExpiryNotice",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid.uuid4,
                                        editable=False, serialize=False)),
                ("workspace", models.ForeignKey(
                    to="webhooks.account", on_delete=django.db.models.deletion.CASCADE,
                )),
                ("target_id", models.UUIDField()),
                ("bucket", models.DateTimeField()),
                ("batch_digest", models.CharField(max_length=64)),
                ("receipt_count", models.PositiveSmallIntegerField()),
                ("recipient_digest", models.CharField(max_length=64, blank=True)),
                ("expired_outbound_events", models.PositiveBigIntegerField()),
                ("expired_inbound_notifications", models.PositiveBigIntegerField()),
                ("expired_routed_items", models.PositiveBigIntegerField()),
                ("attempts", models.PositiveSmallIntegerField(default=0)),
                ("next_attempt_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("claim_token", models.UUIDField(null=True)),
                ("sent_at", models.DateTimeField(null=True)),
                ("abandoned_at", models.DateTimeField(null=True)),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("target_id", "workspace", "batch_digest"),
                        name="unique_versioned_hold_notice",
                    ),
                    models.CheckConstraint(
                        condition=(
                            (models.Q(expired_outbound_events__gt=0)
                             | models.Q(expired_inbound_notifications__gt=0))
                            & models.Q(
                                expired_routed_items__gte=models.F("expired_outbound_events"),
                            )
                            & models.Q(receipt_count__gte=1, receipt_count__lte=250)
                            & models.Q(batch_digest__regex=r"^[a-f0-9]{64}$")
                            & (models.Q(recipient_digest="")
                               | models.Q(recipient_digest__regex=r"^[a-f0-9]{64}$"))
                        ),
                        name="versioned_hold_notice_counts",
                    ),
                ],
                "indexes": [
                    models.Index(
                        fields=["next_attempt_at", "id"], name="versioned_hold_notice_due",
                        condition=models.Q(sent_at__isnull=True, abandoned_at__isnull=True),
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="VersionedHoldNoticeHealth",
            fields=[
                ("id", models.PositiveSmallIntegerField(
                    primary_key=True, default=1, editable=False, serialize=False,
                )),
                ("target_id", models.UUIDField()),
                ("runtime_manifest_digest", models.CharField(max_length=64)),
                ("ready_at", models.DateTimeField()),
            ],
            options={"constraints":[
                models.CheckConstraint(
                    condition=models.Q(id=1, runtime_manifest_digest__regex=r"^[a-f0-9]{64}$"),
                    name="versioned_hold_notice_health_exact",
                ),
            ]},
        ),
        migrations.RunPython(migrations.RunPython.noop,refuse_live_notice_rollback),
    ]
