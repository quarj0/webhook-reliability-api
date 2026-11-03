from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0005_event_due_reconciliation_index")]

    operations = [
        migrations.AddField(
            model_name="event",
            name="api_key_name",
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name="event",
            name="api_key_prefix",
            field=models.CharField(blank=True, max_length=16),
        ),
        migrations.AddField(
            model_name="event",
            name="client_user_agent",
            field=models.CharField(blank=True, max_length=240),
        ),
        migrations.AddField(
            model_name="deliveryattempt",
            name="request_method",
            field=models.CharField(blank=True, max_length=8),
        ),
        migrations.AddField(
            model_name="deliveryattempt",
            name="request_url",
            field=models.CharField(blank=True, max_length=600),
        ),
        migrations.AddField(
            model_name="deliveryattempt",
            name="request_headers",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="deliveryattempt",
            name="request_body",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="deliveryattempt",
            name="response_headers",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
