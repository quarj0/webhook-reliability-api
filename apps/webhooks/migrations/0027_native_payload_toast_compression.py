"""Choose native lossless TOAST compression for new writes, not a table rewrite."""

from django.db import migrations


def configure_compression(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    # These are trusted schema identifiers, not request or customer values.
    fields = (
        ("webhooks_event", "payload",
         "ALTER TABLE webhooks_event ALTER COLUMN payload SET COMPRESSION lz4"),
        ("webhooks_deliveryattempt", "request_body",
         "ALTER TABLE webhooks_deliveryattempt ALTER COLUMN request_body SET COMPRESSION lz4"),
        ("webhooks_deliveryattempt", "response_body",
         "ALTER TABLE webhooks_deliveryattempt ALTER COLUMN response_body SET COMPRESSION lz4"),
        ("ingress_incomingmessage", "payload",
         "ALTER TABLE ingress_incomingmessage ALTER COLUMN payload SET COMPRESSION lz4"),
    )
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("""
            SELECT EXISTS (
                SELECT 1 FROM pg_catalog.pg_settings
                WHERE name = 'default_toast_compression' AND 'lz4' = ANY(enumvals)
            )
        """)
        if not cursor.fetchone()[0]:
            # Native PostgreSQL compression remains enabled where LZ4 is
            # unavailable. Never create an application-level duplicate body.
            return
        cursor.execute("SET LOCAL lock_timeout = '2s'")
        for table, field, statement in fields:
            cursor.execute("""
                SELECT EXISTS (
                    SELECT 1 FROM pg_catalog.pg_attribute
                    WHERE attrelid = %s::regclass AND attname = %s
                      AND NOT attisdropped AND attstorage = 'x' AND attcompression <> 'l'
                )
            """, [table, field])
            if cursor.fetchone()[0]:
                cursor.execute(statement)


class Migration(migrations.Migration):
    dependencies = [
        ("webhooks", "0026_scoped_project_resource_keys"),
        ("ingress", "0017_testing_metadata_recovery"),
    ]
    # Physical encoding is transparent to old application versions and no
    # logical data is removed. Reverse is intentionally a no-op: resetting the
    # policy would not decompress existing tuples or restore earlier tuning.
    operations = [migrations.RunPython(configure_compression, migrations.RunPython.noop)]
