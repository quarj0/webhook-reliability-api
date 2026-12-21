"""Typed conditions whose legacy matcher can never mistake them for plain routes."""

from django.db import migrations, models

from ._typed_route_reconciliation import ReconcileTypedRoutes


def prevent_loss(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("LOCK TABLE ingress_eventroute IN SHARE ROW EXCLUSIVE MODE")
    EventRoute = apps.get_model("ingress", "EventRoute")
    if EventRoute.objects.using(schema_editor.connection.alias).exclude(
        conditions={}, condition_signature="", condition_pattern="",
    ).exists():
        raise RuntimeError("Remove or export typed routes before removing their schema.")


class Migration(migrations.Migration):
    dependencies = [("ingress", "0005_localforwardingsession_localforwardingdelivery")]
    shared_operations = [
        migrations.AddField(
            model_name="eventroute", name="conditions",
            field=models.JSONField(blank=True, default=dict, db_default={}),
        ),
        migrations.AddField(
            model_name="eventroute", name="condition_pattern",
            field=models.CharField(blank=True, default="", db_default="", max_length=160),
        ),
        migrations.AddField(
            model_name="eventroute", name="condition_signature",
            field=models.CharField(blank=True, default="", db_default="", max_length=64),
        ),
        migrations.RemoveConstraint(
            model_name="eventroute", name="uniq_ing_route_selector",
        ),
        migrations.AddConstraint(
            model_name="eventroute",
            constraint=models.UniqueConstraint(
                fields=(
                    "source", "endpoint", "event_pattern", "match_path", "match_value",
                    "condition_pattern", "condition_signature",
                ),
                name="uniq_ing_route_selector",
            ),
        ),
        migrations.AddConstraint(
            model_name="eventroute",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(condition_pattern="", condition_signature="", conditions={})
                    | (
                        models.Q(event_pattern="", match_path="", match_value="")
                        & ~models.Q(condition_pattern="")
                        & ~models.Q(condition_signature="")
                        & ~models.Q(conditions={})
                    )
                ),
                name="ing_condition_legacy_safe",
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, prevent_loss),
    ]

    operations = [ReconcileTypedRoutes(
        database_operations=shared_operations, state_operations=shared_operations,
    )]
