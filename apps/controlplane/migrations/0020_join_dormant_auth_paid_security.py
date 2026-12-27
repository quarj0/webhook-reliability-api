"""Join immutable paid-security and legacy identity history without renaming IDs."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("controlplane", "0017_join_legacy_defaults_and_login_histories"),
        ("controlplane", "0017_projectsubscription_security_entitlement_epoch"),
    ]
    operations = []
