from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("support", "0006_supportticket_assigned_to")]
    operations = [
        migrations.AddField(model_name="supportticket", name="in_app",
            field=models.BooleanField(default=False)),
        migrations.AddField(model_name="supportticket", name="email_required",
            field=models.BooleanField(default=False)),
        migrations.AddField(model_name="supportticketnote", name="is_customer",
            field=models.BooleanField(default=False)),
    ]
