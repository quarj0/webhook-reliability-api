from django.db import migrations, models


def install_guard(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("""
        CREATE FUNCTION hookstride_guard_mtls_pending_endpoint()
        RETURNS trigger LANGUAGE plpgsql SET search_path TO pg_catalog AS $$
        BEGIN
            IF (NEW.is_active OR NEW.url IS DISTINCT FROM OLD.url)
               AND EXISTS (
                  SELECT FROM public.destinations_endpointmtlscredential c
                  WHERE c.endpoint_id=OLD.id AND c.activation_requested_at IS NOT NULL
                    AND c.required_at IS NULL
               ) THEN
                RAISE EXCEPTION USING ERRCODE='23514',
                  MESSAGE='mTLS activation pending: destination must remain paused and unchanged';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER hookstride_guard_mtls_pending_endpoint
          BEFORE UPDATE OF is_active,url ON public.webhooks_endpoint
          FOR EACH ROW EXECUTE FUNCTION hookstride_guard_mtls_pending_endpoint();
    """)


def remove_guard(apps, schema_editor):
    credential = apps.get_model("destinations", "EndpointMTLSCredential")
    if credential.objects.using(schema_editor.connection.alias).filter(
        activation_requested_at__isnull=False, required_at__isnull=True,
    ).exists():
        raise RuntimeError("Cannot remove the pending mTLS guard with unresolved activations.")
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("""
            DROP TRIGGER hookstride_guard_mtls_pending_endpoint ON public.webhooks_endpoint;
            DROP FUNCTION hookstride_guard_mtls_pending_endpoint();
        """)


class Migration(migrations.Migration):
    dependencies = [("destinations", "0005_mtls_canonical_enterprise_contract")]
    operations = [
        migrations.AddField(
            model_name="endpointmtlscredential", name="activation_requested_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="endpointmtlscredential", name="activation_last_attempt_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="projectmtlsentitlement", name="outbound_verified_until",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.RunPython(install_guard, remove_guard),
    ]
