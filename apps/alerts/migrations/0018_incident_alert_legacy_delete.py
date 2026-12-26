"""Keep old-image parent erasure compatible with the new incident tables.

Django prohibits mixing DB_CASCADE with the existing Project/Endpoint's
Python-level CASCADE chain. Keep ORM CASCADE uniformly, and explicitly
strengthen only the new PostgreSQL FK actions after 0017 creates them.
"""
from django.db import migrations


def _replace_actions(apps, schema_editor, *, cascade):
    if schema_editor.connection.vendor != "postgresql":
        return  # Existing ORM collector covers the SQLite test backend.
    relations = (
        ("IncidentAlertRule", "project"),
        ("IncidentAlertRule", "destination"),
        ("IncidentAlertRule", "owner"),
        ("IncidentAlertState", "rule"),
        ("IncidentAlertOccurrence", "rule"),
    )
    # Values are from the migration's historical model metadata, not request
    # data. Resolve and verify each existing exact FK; preserve its name and
    # deferrability, never remove a foreign key without the replacement.
    quote = schema_editor.quote_name
    connection = schema_editor.connection
    expected_action = "a" if cascade else "c"
    replacement = "CASCADE" if cascade else "NO ACTION"
    for model_name, field_name in relations:
        model = apps.get_model("alerts", model_name)
        field = model._meta.get_field(field_name)
        table = model._meta.db_table
        target = field.target_field.model._meta.db_table
        column, target_column = field.column, field.target_field.column
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT c.conname, c.confdeltype::text, c.confupdtype::text,
                       c.condeferrable, c.condeferred
                FROM pg_catalog.pg_constraint c
                JOIN pg_catalog.pg_attribute a
                  ON a.attrelid=c.conrelid AND c.conkey=ARRAY[a.attnum]
                JOIN pg_catalog.pg_attribute b
                  ON b.attrelid=c.confrelid AND c.confkey=ARRAY[b.attnum]
                WHERE c.contype='f' AND c.conrelid=to_regclass(%s)
                  AND c.confrelid=to_regclass(%s) AND a.attname=%s AND b.attname=%s
                """, [table, target, column, target_column],
            )
            rows = cursor.fetchall()
        if len(rows) != 1 or rows[0][1:] != (expected_action, "a", True, True):
            raise RuntimeError("Unexpected incident foreign-key contract; refusing migration.")
        name = quote(rows[0][0])
        schema_editor.execute(
            f"ALTER TABLE {quote(table)} DROP CONSTRAINT {name}, "
            f"ADD CONSTRAINT {name} FOREIGN KEY ({quote(column)}) "
            f"REFERENCES {quote(target)} ({quote(target_column)}) "
            f"ON DELETE {replacement} DEFERRABLE INITIALLY DEFERRED"
        )


def add_legacy_cascade(apps, schema_editor):
    _replace_actions(apps, schema_editor, cascade=True)


def remove_legacy_cascade(apps, schema_editor):
    _replace_actions(apps, schema_editor, cascade=False)


class Migration(migrations.Migration):
    dependencies = [("alerts", "0017_incident_alert_rules")]
    operations = [migrations.RunPython(add_legacy_cascade, remove_legacy_cascade)]
