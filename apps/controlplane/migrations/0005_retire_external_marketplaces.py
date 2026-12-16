from django.db import migrations, models
from django.db.models.deletion import CASCADE


class Migration(migrations.Migration):
    dependencies = [("controlplane", "0004_billing_refunds")]

    operations = [
        migrations.AlterField(
            model_name="billingrecord",
            name="provider",
            field=models.CharField(choices=[("direct", "Direct")], max_length=20),
        ),
        migrations.AlterField(
            model_name="projectsubscription",
            name="provider",
            field=models.CharField(
                choices=[("direct", "Direct"), ("manual", "Manual")], max_length=20
            ),
        ),
        # Retain historical records without a foreign key into active projects.
        # Once the model is removed Django no longer collects its related rows.
        migrations.AlterField(
            model_name="externalconsumeridentity",
            name="project",
            field=models.ForeignKey(
                to="webhooks.project",
                on_delete=CASCADE,
                related_name="external_consumer_identities",
                db_constraint=False,
            ),
        ),
        migrations.AlterModelTable(
            name="externalconsumeridentity", table="controlplane_retired_consumer_identity"
        ),
        migrations.SeparateDatabaseAndState(
            state_operations=[migrations.DeleteModel(name="ExternalConsumerIdentity")],
        ),
    ]
