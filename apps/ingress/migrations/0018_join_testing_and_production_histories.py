"""Join the exact production typed-route history to the Testing history.

Both histories retain their migration identities. Their existing guarded
reconciliation operations converge on the same typed-route schema; Testing
migrations are not replayed or renumbered.
"""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("ingress", "0011_merge_native_setup_and_production_routes"),
        ("ingress", "0017_testing_metadata_recovery"),
    ]

    operations = []
