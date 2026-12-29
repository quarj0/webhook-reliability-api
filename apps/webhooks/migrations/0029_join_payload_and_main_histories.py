from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("webhooks", "0027_join_legacy_defaults_and_scoped_keys"),
        ("webhooks", "0028_project_data_plane_synced_at"),
    ]
    operations = []
