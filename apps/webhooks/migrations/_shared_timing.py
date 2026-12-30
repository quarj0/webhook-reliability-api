"""Frozen migration operation for the two historical timing migration branches.

Production and development independently added the same nullable timing columns.
Keep both migration names, preserve any measured values, and validate existing
columns before accepting them. Reversing either branch independently could
remove columns still required by the other branch, so this bridge is irreversible.
"""
from django.db import migrations


class AddSharedTimingField(migrations.AddField):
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
        if existing is None:
            super().database_forwards(app_label, schema_editor, from_state, to_state)
            return
        actual_type = introspection.get_field_type(existing.type_code, existing)
        if actual_type not in {"IntegerField", "PositiveIntegerField"} or not existing.null_ok:
            raise RuntimeError(
                f"Unexpected schema for shared timing column {table}.{field.column}"
            )
