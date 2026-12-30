"""Join the immutable Studio verifier and paid mTLS authority histories."""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("destinations", "0006_paid_mtls_authority_binding"),
        ("destinations", "0006_studio_verifier"),
    ]

    operations = []
