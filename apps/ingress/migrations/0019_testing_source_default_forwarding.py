from django.db import migrations, models


def refuse_loss_of_default_classification(apps, schema_editor):
    Route = apps.get_model("ingress", "TestingWorkspaceRoute")
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(
            'LOCK TABLE "ingress_testingworkspaceroute" IN ACCESS EXCLUSIVE MODE'
        )
    if Route.objects.using(schema_editor.connection.alias).filter(is_source_default=True).exists():
        raise RuntimeError("Remove Testing source-default rows before reversing this migration.")


class Migration(migrations.Migration):
    dependencies = [("ingress", "0018_source_default_forwarding")]
    operations = [
        migrations.AddField(
            model_name="testingworkspaceroute",
            name="is_source_default",
            field=models.BooleanField(default=False, db_default=False, editable=False),
        ),
        migrations.AddConstraint(
            model_name="testingworkspaceroute",
            constraint=models.UniqueConstraint(
                fields=["source"], condition=models.Q(is_source_default=True),
                name="testing_one_source_default",
            ),
        ),
        migrations.AddConstraint(
            model_name="testingworkspaceroute",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(is_source_default=False)
                    | models.Q(event_pattern="*", conditions={}, payload_format="envelope",
                               field_map={})
                ),
                name="testing_source_default_plain",
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, refuse_loss_of_default_classification),
    ]
