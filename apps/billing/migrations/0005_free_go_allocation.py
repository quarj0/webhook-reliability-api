from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("billing", "0004_usdcheckoutquote")]
    operations = [
        migrations.AlterField(
            model_name="workspacegoallocation", name="subscription",
            field=models.ForeignKey(
                null=True, on_delete=django.db.models.deletion.CASCADE,
                to="controlplane.projectsubscription",
            ),
        ),
        migrations.AlterField(
            model_name="workspacegoallocation", name="source",
            field=models.CharField(
                max_length=4,
                choices=[("free", "Free calendar month"), ("team", "Team prepaid period"),
                         ("flex", "Flex credits")],
            ),
        ),
        migrations.AddConstraint(
            model_name="workspacegoallocation",
            constraint=models.CheckConstraint(
                condition=(models.Q(source="free", subscription__isnull=True)
                           | models.Q(source__in=["flex", "team"], subscription__isnull=False)),
                name="go_escrow_source_subscription",
            ),
        ),
    ]
