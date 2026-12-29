"""Do not resurrect old CLI grants after membership/workspace/user authority changes."""

from django.conf import settings
from django.db import migrations


def install_fences(apps, editor):
    user_model = apps.get_model(settings.AUTH_USER_MODEL)
    user_table = editor.quote_name(user_model._meta.db_table)
    specs = (
        (
            "member",
            "controlplane_accountmembership",
            "role, is_active, account_id, user_id",
            ("role", "is_active", "account_id", "user_id"),
            "membership_id = NEW.id",
        ),
        ("workspace", "webhooks_account", "is_active", ("is_active",), "workspace_id = NEW.id"),
        (
            "user",
            user_table,
            "is_active",
            ("is_active",),
            "inspected_session_id IN (SELECT id FROM controlplane_controltoken "
            "WHERE user_id = NEW.id)",
        ),
    )
    vendor = editor.connection.vendor
    for name, table, columns, compared, predicate in specs:
        trigger = "hookstride_cli_" + name + "_revocation"
        if vendor == "postgresql":
            function = trigger + "_fn"
            condition = " OR ".join(f"OLD.{col} IS DISTINCT FROM NEW.{col}" for col in compared)
            qualified_predicate = predicate.replace("NEW.id", "$1")
            schemas = "TG_TABLE_SCHEMA"
            if name == "user":
                qualified_predicate = qualified_predicate.replace(
                    "FROM controlplane_controltoken", "FROM %I.controlplane_controltoken"
                )
                schemas += ", TG_TABLE_SCHEMA"
            editor.execute(
                f"""
                CREATE FUNCTION {function}() RETURNS trigger
                LANGUAGE plpgsql SET search_path TO pg_catalog AS $$
                BEGIN
                    EXECUTE format(
                        'UPDATE %I.controlplane_clidevicegrant '
                        'SET denied_at = clock_timestamp() '
                        'WHERE denied_at IS NULL AND {qualified_predicate}',
                        {schemas}
                    ) USING NEW.id;
                    RETURN NEW;
                END;
                $$
            """,
                params=None,
            )
            editor.execute(f"""
                CREATE TRIGGER {trigger} AFTER UPDATE OF {columns} ON {table}
                FOR EACH ROW WHEN ({condition}) EXECUTE FUNCTION {function}()
            """)
        elif vendor == "sqlite":
            condition = " OR ".join(f"OLD.{col} IS NOT NEW.{col}" for col in compared)
            editor.execute(f"""
                CREATE TRIGGER {trigger} AFTER UPDATE OF {columns} ON {table}
                WHEN {condition}
                BEGIN
                    UPDATE controlplane_clidevicegrant SET denied_at = CURRENT_TIMESTAMP
                    WHERE denied_at IS NULL AND {predicate};
                END
            """)
        else:
            raise RuntimeError("Unsupported database for CLI authorization revocation.")


def remove_fences(apps, editor):
    user = editor.quote_name(apps.get_model(settings.AUTH_USER_MODEL)._meta.db_table)
    for name, table in (
        ("member", "controlplane_accountmembership"),
        ("workspace", "webhooks_account"),
        ("user", user),
    ):
        trigger = "hookstride_cli_" + name + "_revocation"
        if editor.connection.vendor == "postgresql":
            editor.execute(f"DROP TRIGGER {trigger} ON {table}")
            editor.execute(f"DROP FUNCTION {trigger}_fn()")
        else:
            editor.execute(f"DROP TRIGGER {trigger}")


class Migration(migrations.Migration):
    dependencies = [
        ("controlplane", "0018_clidevicegrant"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [migrations.RunPython(install_fences, remove_fences)]
