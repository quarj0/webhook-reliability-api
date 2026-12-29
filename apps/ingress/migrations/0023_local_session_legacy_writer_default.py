from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("ingress", "0022_join_verified_sources_and_main_histories"),
    ]
    operations = [
        migrations.AlterField(
            model_name="localforwardingsession", name="go_preview",
            field=models.BooleanField(default=False, db_default=False),
        ),
    ]
