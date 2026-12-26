"""Fence Django lease acquisition against hold publication and record restore ownership."""

from django.db import migrations, models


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
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(
            "DROP TRIGGER hookstride_django_hold_publication ON webhooks_djangodeliveryhold"
        )
        schema_editor.execute("DROP FUNCTION hookstride_django_hold_publication()")


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0023_account_activation_revision")]
    operations = [
        migrations.AddField(
            model_name="djangodeliveryhold",
            name="account_activation_revision",
            field=models.PositiveBigIntegerField(null=True, editable=False),
        ),
        migrations.RunPython(install_hold_fence, remove_hold_fence),
    ]
