import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("alerts", "0013_django_recovery_authority")]

    operations = [
        migrations.AlterField(
            model_name="recoveryalertoutbox",
            name="sequence",
            field=models.PositiveBigIntegerField(null=True),
        ),
        migrations.AddField(
            model_name="recoveryalertoutbox",
            name="django_notice",
            field=models.OneToOneField(
                null=True, on_delete=django.db.models.deletion.CASCADE,
                to="alerts.djangodestinationrecoverynotice",
            ),
        ),
        migrations.AddConstraint(
            model_name="recoveryalertoutbox",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(sequence__isnull=False, django_notice__isnull=True)
                    | models.Q(sequence__isnull=True, django_notice__isnull=False)
                ),
                name="alert_recovery_source_exactly_one",
            ),
        ),
    ]
