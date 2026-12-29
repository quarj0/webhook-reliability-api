from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("ingress", "0020_join_source_defaults_and_legacy_histories"),
        ("ingress", "0021_local_session_transport"),
    ]
    operations = []
