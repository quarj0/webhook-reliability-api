"""Add execution environment identity without enabling Testing prematurely."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0017_django_event_admission_fence")]

    operations = [
        migrations.AddField(
            model_name="project",
            name="environment",
            field=models.CharField(
                choices=[("production", "Production"), ("testing", "Testing")],
                db_default="production",
                default="production",
                editable=False,
                max_length=10,
            ),
        ),
        migrations.AddConstraint(
            model_name="project",
            constraint=models.CheckConstraint(
                condition=models.Q(environment="production"),
                name="wh_project_environment_production_only",
            ),
        ),
    ]
