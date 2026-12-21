"""Allow only explicit event read/write grants and protect immutable identity."""

from django.db import migrations, models


def protect_grants(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("""
            CREATE FUNCTION hookstride_immutable_project_key_grants()
            RETURNS trigger LANGUAGE plpgsql SET search_path TO pg_catalog AS $$
            BEGIN
                IF NEW.project_id IS DISTINCT FROM OLD.project_id
                   OR NEW.key_hash IS DISTINCT FROM OLD.key_hash
                   OR NEW.prefix IS DISTINCT FROM OLD.prefix
                   OR NEW.scopes IS DISTINCT FROM OLD.scopes THEN
                    RAISE EXCEPTION 'API key identity and explicit grants are immutable'
                      USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END;
            $$;
            CREATE TRIGGER wh_immutable_project_key_grants
              BEFORE UPDATE ON webhooks_apikey FOR EACH ROW
              EXECUTE FUNCTION hookstride_immutable_project_key_grants();
        """)
    elif schema_editor.connection.vendor == "sqlite":
        schema_editor.execute("""
            CREATE TRIGGER wh_immutable_project_key_grants
            BEFORE UPDATE ON webhooks_apikey
            WHEN NEW.project_id IS NOT OLD.project_id OR
                 NEW.key_hash IS NOT OLD.key_hash OR NEW.prefix IS NOT OLD.prefix OR
                 NEW.scopes IS NOT OLD.scopes
            BEGIN SELECT RAISE(ABORT, 'API key identity and explicit grants are immutable'); END
        """)
    else:
        raise RuntimeError("Unsupported database for immutable project API key grants")


def remove_guard(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(
            "DROP TRIGGER IF EXISTS wh_immutable_project_key_grants ON webhooks_apikey;"
            "DROP FUNCTION IF EXISTS hookstride_immutable_project_key_grants();"
        )
    elif schema_editor.connection.vendor == "sqlite":
        schema_editor.execute("DROP TRIGGER IF EXISTS wh_immutable_project_key_grants")


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0020_endpoint_transport_foundation")]
    operations = [
        migrations.RemoveConstraint(
            model_name="apikey", name="wh_api_key_legacy_scope_only",
        ),
        migrations.AddConstraint(
            model_name="apikey",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(scopes__isnull=True)
                    | models.Q(scopes=["events:read"])
                    | models.Q(scopes=["events:write"])
                    | models.Q(scopes=["events:read", "events:write"])
                ),
                name="wh_api_key_event_scopes_only",
            ),
        ),
        migrations.RunPython(protect_grants, remove_guard),
    ]
