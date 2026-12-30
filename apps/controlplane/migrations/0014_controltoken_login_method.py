from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("controlplane", "0013_account_email_change")]

    operations = [
        migrations.AddField(
            model_name="controltoken",
            name="login_method",
            field=models.CharField(
                choices=[
                    ("email_code", "Email code"), ("google", "Google"), ("password", "Password"),
                ],
                editable=False,
                max_length=12,
                null=True,
            ),
        ),
    ]
