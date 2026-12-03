from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("support", "0007_human_support_channel")]
    operations = [
        migrations.AddField(model_name="supportticket", name="customer_read_at",
                            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="supportticket", name="satisfaction",
                            field=models.PositiveSmallIntegerField(blank=True, null=True)),
    ]
