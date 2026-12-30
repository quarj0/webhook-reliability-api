"""Join historical typed-route migrations without weakening the legacy fence."""
from django.db import migrations

_FIELDS = {"conditions", "condition_pattern", "condition_signature"}
_UNIQUE_COLUMNS = {
    "source_id", "endpoint_id", "event_pattern", "match_path", "match_value",
    "condition_pattern", "condition_signature",
}


def final_state(state, app_label):
    model = state.models[app_label, "eventroute"]
    return model.fields.keys() >= _FIELDS and any(
        constraint.name == "ing_condition_legacy_safe"
        for constraint in model.options.get("constraints", [])
    )


class ReconcileTypedRoutes(migrations.SeparateDatabaseAndState):
    # Reversing one history independently would remove the other history's
    # fence or customer data. Restore a verified pre-upgrade backup instead.
    reversible = False

    def state_forwards(self, app_label, state):
        if not final_state(state, app_label):
            super().state_forwards(app_label, state)

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        model = from_state.apps.get_model(app_label, "EventRoute")
        if not self.allow_migrate_model(schema_editor.connection.alias, model):
            return
        table = model._meta.db_table
        introspection = schema_editor.connection.introspection
        with schema_editor.connection.cursor() as cursor:
            columns = {
                column.name: column
                for column in introspection.get_table_description(cursor, table)
            }
            if "condition_pattern" in columns:
                constraints = introspection.get_constraints(cursor, table)
                selector = constraints.get("uniq_ing_route_selector", {})
                fence = constraints.get("ing_condition_legacy_safe", {})
                if (
                    not columns.keys() >= _FIELDS
                    or any(columns[name].null_ok for name in _FIELDS)
                    or not selector.get("unique")
                    or set(selector.get("columns", [])) != _UNIQUE_COLUMNS
                    or not fence.get("check")
                ):
                    raise RuntimeError(
                        "Existing typed-route schema is incompatible with the legacy fence."
                    )
                return
        if final_state(from_state, app_label):
            raise RuntimeError("Typed-route migration state does not match its database schema.")
        super().database_forwards(app_label, schema_editor, from_state, to_state)
