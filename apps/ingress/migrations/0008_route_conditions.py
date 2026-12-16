from django.db import migrations, models

from ._typed_route_reconciliation import ReconcileTypedRoutes


def guard_reverse(apps, schema_editor):
    Route = apps.get_model("ingress", "EventRoute")
    if Route.objects.using(schema_editor.connection.alias).exclude(
        conditions={}, condition_signature="",
    ).exists():
        raise RuntimeError(
            "Remove or explicitly convert all advanced routes before rolling back this migration."
        )


class Migration(migrations.Migration):
    dependencies = [("ingress", "0007_go_managed_connections")]
    shared_operations = [
        migrations.AddField(
            model_name="eventroute", name="conditions",
            field=models.JSONField(default=dict, blank=True),
        ),
        migrations.AddField(
            model_name="eventroute", name="condition_signature",
            field=models.CharField(default="", blank=True, max_length=64, editable=False),
        ),
        migrations.RemoveConstraint(model_name="eventroute", name="uniq_ing_route_selector"),
        migrations.AddConstraint(model_name="eventroute", constraint=models.UniqueConstraint(
            fields=[
                "source", "endpoint", "event_pattern", "match_path", "match_value",
                "condition_signature",
            ],
            name="uniq_ing_route_selector")),
        migrations.RunPython(migrations.RunPython.noop, guard_reverse),
    ]

    operations = [ReconcileTypedRoutes(
        database_operations=shared_operations, state_operations=shared_operations,
    )]
