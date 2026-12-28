"""Join immutable customer portal and versioned paid mTLS migration histories."""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("destinations", "0008_customer_portal"),
        ("destinations", "0009_versioned_paid_mtls_binding"),
    ]
    operations = []
