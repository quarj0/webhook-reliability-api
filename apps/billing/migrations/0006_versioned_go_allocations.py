from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("billing", "0005_free_go_allocation")]
    operations = [
        migrations.AddConstraint(
            model_name="workspacegoallocation",
            constraint=models.UniqueConstraint(
                fields=["workspace", "month"], condition=models.Q(consumed__isnull=True),
                name="go_escrow_open_month",
            ),
        ),
        migrations.RemoveConstraint(
            model_name="workspacegoallocation", name="go_escrow_month",
        ),
    ]
