"""Prepare immutable polling destinations; runtime authority still independently gated."""
from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError


def add_transport_guard(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("""
        CREATE FUNCTION wh_endpoint_transport_guard() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
            IF TG_OP='UPDATE' AND (
                NEW.transport IS DISTINCT FROM OLD.transport
                OR (NEW.transport='polling' AND NEW.project_id IS DISTINCT FROM OLD.project_id)
            ) THEN
                RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='destination transport is immutable';
            END IF;
            IF NEW.transport='polling' AND NOT EXISTS(
                SELECT FROM public.webhooks_project
                WHERE id=NEW.project_id AND environment='production'
                   AND django_admission_epoch IS NOT NULL
            ) THEN
                RAISE EXCEPTION USING ERRCODE='23514',
                    MESSAGE='polling requires commissioned project';
            END IF;
            RETURN NEW;
        END;
        $$;
        CREATE TRIGGER wh_endpoint_transport_guard
        BEFORE INSERT OR UPDATE OF transport,project_id ON webhooks_endpoint
        FOR EACH ROW EXECUTE FUNCTION wh_endpoint_transport_guard();
    """)


def remove_transport_guard(apps, schema_editor):
    endpoint = apps.get_model("webhooks", "Endpoint")
    if endpoint.objects.using(schema_editor.connection.alias).exclude(transport="http").exists():
        raise IrreversibleError("Polling destinations would be lost by rollback.")
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("DROP TRIGGER wh_endpoint_transport_guard ON webhooks_endpoint;")
        schema_editor.execute("DROP FUNCTION wh_endpoint_transport_guard();")


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0023_endpoint_signing_protocol")]
    operations = [
        migrations.RemoveConstraint(
            model_name="endpoint", name="wh_endpoint_http_transport_only",
        ),
        migrations.AddConstraint(
            model_name="endpoint",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(transport="http")
                    | models.Q(
                        transport="polling", url="", signing_protocol="hookstride_hmac",
                        signing_secret_legacy="", signing_secret_ciphertext="",
                        standard_signing_secret_ciphertext="", auto_replay_epoch__isnull=True,
                        auto_replay_preference=False, auto_replay_preference__isnull=False,
                    )
                ),
                name="wh_endpoint_transport_fields_valid",
            ),
        ),
        migrations.RunPython(add_transport_guard, remove_transport_guard),
    ]
