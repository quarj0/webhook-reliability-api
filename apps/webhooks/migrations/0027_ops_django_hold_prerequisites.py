"""Review-only additive Ops hold ownership/fence prerequisites on current DEV.

These identities are new, not replacements for historical migrations. No hold
rows are seeded and no application route or worker consumption is introduced.
"""

import django.db.models.deletion
from django.db import migrations, models


def install_activation_revision(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("""
        CREATE FUNCTION hookstride_account_activation_revision() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
            NEW.activation_revision := OLD.activation_revision + 1;
            RETURN NEW;
        END;
        $$
    """)
    schema_editor.execute("""
        CREATE TRIGGER hookstride_account_activation_revision
        BEFORE UPDATE OF is_active, activation_revision ON webhooks_account
        FOR EACH ROW EXECUTE FUNCTION hookstride_account_activation_revision()
    """)


def remove_activation_revision(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(
            "DROP TRIGGER hookstride_account_activation_revision ON webhooks_account"
        )
        schema_editor.execute("DROP FUNCTION hookstride_account_activation_revision()")


def install_hold_fence(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("""
        CREATE FUNCTION hookstride_django_hold_publication() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
            IF NEW.workspace_id IS NOT NULL THEN
                PERFORM pg_advisory_xact_lock(hashtextextended(
                    'hookstride:django-delivery-hold:workspace:' || NEW.workspace_id::text, 0));
            ELSIF NEW.endpoint_id IS NOT NULL THEN
                PERFORM pg_advisory_xact_lock(hashtextextended(
                    'hookstride:django-delivery-hold:endpoint:' || NEW.endpoint_id::text, 0));
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    schema_editor.execute("""
        CREATE TRIGGER hookstride_django_hold_publication
        BEFORE INSERT OR UPDATE OF workspace_id, endpoint_id ON webhooks_djangodeliveryhold
        FOR EACH ROW EXECUTE FUNCTION hookstride_django_hold_publication()
    """)


def remove_hold_fence(apps, schema_editor):
    # Never rollback away a pending/active fence record. Explicitly reconcile
    # the hold through its authoritative runtime before any schema removal.
    if schema_editor.connection.vendor == "postgresql":
        # Serialize the empty check against all concurrent hold writes, and
        # retain the lock until the atomic reverse drops the table.
        if not schema_editor.connection.in_atomic_block:
            raise RuntimeError("Ops hold rollback requires an atomic migration.")
        schema_editor.execute("LOCK TABLE webhooks_djangodeliveryhold IN ACCESS EXCLUSIVE MODE")
    hold = apps.get_model("webhooks", "DjangoDeliveryHold")
    if hold.objects.using(schema_editor.connection.alias).exists():
        raise RuntimeError("Cannot roll back while Ops delivery holds exist.")
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(
            "DROP TRIGGER hookstride_django_hold_publication ON webhooks_djangodeliveryhold"
        )
        schema_editor.execute("DROP FUNCTION hookstride_django_hold_publication()")


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0026_scoped_project_resource_keys")]
    operations = [
        migrations.AddField(
            model_name="account",
            name="activation_revision",
            field=models.PositiveBigIntegerField(db_default=0, default=0, editable=False),
        ),
        migrations.CreateModel(
            name="DjangoDeliveryHold",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "account_activation_revision",
                    models.PositiveBigIntegerField(null=True, editable=False),
                ),
                (
                    "endpoint",
                    models.OneToOneField(
                        blank=True, null=True, on_delete=django.db.models.deletion.CASCADE,
                        related_name="django_delivery_hold", to="webhooks.endpoint",
                    ),
                ),
                (
                    "workspace",
                    models.OneToOneField(
                        blank=True, null=True, on_delete=django.db.models.deletion.CASCADE,
                        related_name="django_delivery_hold", to="webhooks.account",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=(
                            models.Q(workspace__isnull=False, endpoint__isnull=True)
                            | models.Q(workspace__isnull=True, endpoint__isnull=False)
                        ),
                        name="wh_django_hold_exact_scope",
                    ),
                ],
            },
        ),
        migrations.RunPython(install_activation_revision, remove_activation_revision),
        migrations.RunPython(install_hold_fence, remove_hold_fence),
    ]
