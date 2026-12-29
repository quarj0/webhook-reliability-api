"""Join immutable Team SAML authority and secured historic revocation paths."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("security", "0007_saml_membership_revocation_search_path"),
        ("security", "0007_workspacesamlconfiguration_paid_team_authority"),
        ("controlplane", "0020_join_dormant_auth_paid_security"),
    ]
    operations = []
