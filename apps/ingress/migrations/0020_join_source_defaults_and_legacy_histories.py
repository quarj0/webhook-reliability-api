"""Join the preserved Testing/source-default and production migration branches."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("ingress", "0019_join_legacy_defaults_and_testing_histories"),
        ("ingress", "0019_testing_source_default_forwarding"),
    ]
    operations = []
