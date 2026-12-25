"""Retain the reviewed legacy default and development migration identities."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("webhooks", "0021_legacy_overlap_defaults"),
        ("webhooks", "0026_scoped_project_resource_keys"),
    ]

    operations = []
