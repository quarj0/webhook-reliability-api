from django.db import migrations, models


def refuse_loss_of_default_classification(apps, schema_editor):
    EventRoute = apps.get_model("ingress", "EventRoute")
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(
            'LOCK TABLE "ingress_eventroute" IN ACCESS EXCLUSIVE MODE'
        )
    if EventRoute.objects.using(schema_editor.connection.alias).filter(
        is_source_default=True
    ).exists():
        raise RuntimeError(
            "Remove source-default forwarding records before reversing this migration."
        )


class Migration(migrations.Migration):
    dependencies = [("ingress", "0017_testing_metadata_recovery")]
    operations = [
        migrations.AddField(
            model_name="eventroute",
            name="is_source_default",
            field=models.BooleanField(default=False, db_default=False, editable=False),
        ),
        migrations.AddConstraint(
            model_name="eventroute",
            constraint=models.UniqueConstraint(
                fields=["source"], condition=models.Q(is_source_default=True),
                name="ing_one_source_default",
            ),
        ),
        migrations.AddConstraint(
            model_name="eventroute",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(is_source_default=False)
                    | models.Q(
                        event_pattern="*", match_path="", match_value="", conditions={},
                        condition_pattern="", condition_signature="",
                    )
                ),
                name="ing_source_default_plain_selector",
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, refuse_loss_of_default_classification),
    ]
