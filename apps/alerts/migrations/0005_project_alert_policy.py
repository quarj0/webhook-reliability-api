import django.db.models.deletion
from django.db import migrations, models


def preserve_existing_opt_ins(apps, schema_editor):
    Policy = apps.get_model("alerts", "ProjectAlertPolicy")
    alias = schema_editor.connection.alias
    for name in ("FailureAlertPreference", "RecoveryAlertPreference"):
        Preference = apps.get_model("alerts", name)
        ids = Preference.objects.using(alias).filter(enabled=True).values_list(
            "project_id", flat=True,
        ).iterator(chunk_size=1000)
        batch = []
        for project_id in ids:
            batch.append(Policy(project_id=project_id, included_per_hour=5))
            if len(batch) == 1000:
                Policy.objects.using(alias).bulk_create(batch, ignore_conflicts=True)
                batch.clear()
        if batch:
            Policy.objects.using(alias).bulk_create(batch, ignore_conflicts=True)


class Migration(migrations.Migration):
    dependencies = [
        ("alerts", "0004_failurealertoutbox_go_event_id_and_more"),
        ("webhooks", "0010_outbound_acceptance_receipt"),
    ]
    operations = [
        migrations.CreateModel(
            name="ProjectAlertPolicy",
            fields=[
                ("project", models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE, primary_key=True,
                    serialize=False, to="webhooks.project",
                )),
                ("included_per_hour", models.PositiveSmallIntegerField(default=1)),
            ],
            options={
                "constraints": [models.CheckConstraint(
                    condition=models.Q(included_per_hour__gte=1, included_per_hour__lte=5),
                    name="alert_policy_included_range",
                )],
            },
        ),
        migrations.AddField(
            model_name="failurealertratewindow",
            name="test_reserved",
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(preserve_existing_opt_ins, migrations.RunPython.noop),
    ]
