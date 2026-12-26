"""Retain the reviewed legacy default and development migration identities."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("ingress", "0012_legacy_overlap_defaults"),
        ("ingress", "0018_join_testing_and_production_histories"),
    ]

    operations = []
