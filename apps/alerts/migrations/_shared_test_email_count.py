"""Reconcile the two historical alert counter migrations without losing data."""
from django.db import migrations


class AddSharedTestEmailCount(migrations.AddField):
    # Neither historical branch may independently drop the shared counter.
    reversible = False

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        model = to_state.apps.get_model(app_label, self.model_name)
        if not self.allow_migrate_model(schema_editor.connection.alias, model):
            return
        field = model._meta.get_field(self.name)
        table = model._meta.db_table
        introspection = schema_editor.connection.introspection
        with schema_editor.connection.cursor() as cursor:
            columns = {
                column.name: column
                for column in introspection.get_table_description(cursor, table)
            }
            existing = columns.get(field.column)
            if existing is not None:
                actual_type = introspection.get_field_type(existing.type_code, existing)
                allowed_types = {"SmallIntegerField", "PositiveSmallIntegerField"}
                if schema_editor.connection.vendor == "sqlite":
                    allowed_types.add("IntegerField")
                if actual_type not in allowed_types or existing.null_ok:
                    raise RuntimeError(
                        f"Unexpected schema for shared alert counter {table}.{field.column}"
                    )
                return
        super().database_forwards(app_label, schema_editor, from_state, to_state)
