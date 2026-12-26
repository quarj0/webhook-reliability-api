"""Enforce canonical nonempty, sorted, unique public scope sets in both databases."""

from django.db import migrations

_CATALOG = (
    "alerts:read", "alerts:write", "destinations:read", "destinations:write",
    "events:read", "events:replay", "events:write", "metrics:read", "routes:read",
    "routes:write", "sources:read", "sources:write", "usage:read",
)
_ALLOWED = ", ".join("'" + item + "'" for item in _CATALOG)


def add_scope_guard(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute(f"""
            CREATE FUNCTION hookstride_project_scope_set_valid(grants jsonb)
            RETURNS boolean LANGUAGE sql IMMUTABLE SET search_path TO pg_catalog AS $$
                SELECT CASE WHEN grants IS NULL THEN true
                    WHEN jsonb_typeof(grants) IS DISTINCT FROM 'array' THEN false
                    ELSE jsonb_array_length(grants) > 0 AND (
                        SELECT COALESCE(bool_and(jsonb_typeof(value) = 'string'
                            AND value #>> '{{}}' = ANY(ARRAY[{_ALLOWED}]::text[])), false)
                        AND count(*) = count(DISTINCT value)
                        AND array_agg(value #>> '{{}}' ORDER BY position)
                            = array_agg(value #>> '{{}}' ORDER BY (value #>> '{{}}') COLLATE "C")
                        FROM jsonb_array_elements(grants) WITH ORDINALITY AS g(value, position)
                    ) END
            $$;
            ALTER TABLE webhooks_apikey ADD CONSTRAINT wh_api_key_project_scopes_v3
                CHECK (hookstride_project_scope_set_valid(scopes));
        """)
    elif editor.connection.vendor == "sqlite":
        # Django reconstructs the table for the old CHECK removal. Restore the
        # immutable UPDATE trigger and validate every new explicit grant.
        editor.execute("""
            CREATE TRIGGER IF NOT EXISTS wh_immutable_project_key_grants
            BEFORE UPDATE ON webhooks_apikey
            WHEN NEW.project_id IS NOT OLD.project_id OR
                 NEW.key_hash IS NOT OLD.key_hash OR NEW.prefix IS NOT OLD.prefix OR
                 NEW.scopes IS NOT OLD.scopes
            BEGIN SELECT RAISE(ABORT, 'API key identity and explicit grants are immutable'); END
        """)
        editor.execute(f"""
            CREATE TRIGGER wh_api_key_project_scopes_v3
            BEFORE INSERT ON webhooks_apikey
            WHEN NEW.scopes IS NOT NULL AND (
                 json_type(NEW.scopes) <> 'array' OR json_array_length(NEW.scopes) = 0
                 OR EXISTS (SELECT 1 FROM json_each(NEW.scopes) AS g
                    WHERE g.type <> 'text' OR g.value NOT IN ({_ALLOWED}))
                 OR EXISTS (SELECT 1 FROM json_each(NEW.scopes) AS a
                    JOIN json_each(NEW.scopes) AS b ON b.key = a.key + 1
                    WHERE a.value >= b.value COLLATE BINARY)
            )
            BEGIN SELECT RAISE(ABORT, 'Unsupported project scope set'); END
        """)
    else:
        raise RuntimeError("Unsupported database for project key scope guard")


def drop_scope_guard(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute("""
            ALTER TABLE webhooks_apikey DROP CONSTRAINT wh_api_key_project_scopes_v3;
            DROP FUNCTION hookstride_project_scope_set_valid(jsonb);
        """)
    elif editor.connection.vendor == "sqlite":
        editor.execute("DROP TRIGGER IF EXISTS wh_api_key_project_scopes_v3")


def restore_sqlite_immutable(apps, editor):
    if editor.connection.vendor == "sqlite":
        editor.execute("""
            CREATE TRIGGER IF NOT EXISTS wh_immutable_project_key_grants
            BEFORE UPDATE ON webhooks_apikey
            WHEN NEW.project_id IS NOT OLD.project_id OR
                 NEW.key_hash IS NOT OLD.key_hash OR NEW.prefix IS NOT OLD.prefix OR
                 NEW.scopes IS NOT OLD.scopes
            BEGIN SELECT RAISE(ABORT, 'API key identity and explicit grants are immutable'); END
        """)


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0025_scoped_project_key_issuance")]
    operations = [
        migrations.RunPython(migrations.RunPython.noop, restore_sqlite_immutable),
        migrations.RemoveConstraint(model_name="apikey", name="wh_api_key_event_scopes_only"),
        migrations.RunPython(add_scope_guard, drop_scope_guard),
    ]
