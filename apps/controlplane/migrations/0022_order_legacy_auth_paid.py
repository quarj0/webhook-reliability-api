from django.db import migrations


class Migration(migrations.Migration):
    # Retain the existing immutable legacy sibling graph. This new empty
    # leaf precedes CLI fences in Django's deterministic fresh forward plan.
    dependencies = [("controlplane", "0020_join_dormant_auth_paid_security")]

    operations = []
