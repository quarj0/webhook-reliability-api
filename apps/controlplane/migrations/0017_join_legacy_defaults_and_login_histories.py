"""Retain the reviewed legacy default and development migration identities."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("controlplane", "0014_legacy_overlap_defaults"),
        ("controlplane", "0016_user_public_identity"),
    ]

    operations = []
