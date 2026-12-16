"""Staging bridge from existing typed routes to the legacy-safe sentinel."""

from django.db import migrations, models

from ._typed_route_reconciliation import ReconcileTypedRoutes
from django.db.models import F, Q


def convert_typed_routes(apps, schema_editor):
    Route = apps.get_model("ingress", "EventRoute")
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("LOCK TABLE ingress_eventroute IN SHARE ROW EXCLUSIVE MODE")
    rows = Route.objects.using(schema_editor.connection.alias)
    typed = rows.exclude(conditions={}, condition_signature="")
    if typed.filter(
        Q(event_pattern="") | Q(condition_signature="") | Q(conditions={})
        | ~Q(match_path="") | ~Q(match_value="")
    ).exists():
        raise RuntimeError("Incompatible typed routes require explicit staging review.")
    typed.update(condition_pattern=F("event_pattern"), event_pattern="")


class Migration(migrations.Migration):
    dependencies = [("ingress", "0008_route_conditions")]
    shared_operations = [
        migrations.AddField(
            model_name="eventroute", name="condition_pattern",
            field=models.CharField(blank=True, default="", db_default="", max_length=160),
        ),
        migrations.AlterField(
            model_name="eventroute", name="conditions",
            field=models.JSONField(blank=True, default=dict, db_default={}),
        ),
        migrations.AlterField(
            model_name="eventroute", name="condition_signature",
            field=models.CharField(blank=True, default="", db_default="", max_length=64),
        ),
        migrations.RemoveConstraint(
            model_name="eventroute", name="uniq_ing_route_selector",
        ),
        migrations.RunPython(convert_typed_routes),
        migrations.AddConstraint(
            model_name="eventroute",
            constraint=models.UniqueConstraint(
                fields=[
                    "source", "endpoint", "event_pattern", "match_path", "match_value",
                    "condition_pattern", "condition_signature",
                ],
                name="uniq_ing_route_selector",
            ),
        ),
        migrations.AddConstraint(
            model_name="eventroute",
            constraint=models.CheckConstraint(
                condition=(
                    Q(condition_pattern="", condition_signature="", conditions={})
                    | (
                        Q(event_pattern="", match_path="", match_value="")
                        & ~Q(condition_pattern="")
                        & ~Q(condition_signature="")
                        & ~Q(conditions={})
                    )
                ),
                name="ing_condition_legacy_safe",
            ),
        ),
    ]

    operations = [ReconcileTypedRoutes(
        database_operations=shared_operations, state_operations=shared_operations,
    )]
