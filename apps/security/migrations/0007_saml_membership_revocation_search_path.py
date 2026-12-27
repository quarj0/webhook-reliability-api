"""Pin the historic SAML revocation trigger to its actual membership schema.

The immutable 0003 migration is retained. This forward repair has no grants,
session issuance or customer-facing routes.
"""

from django.db import migrations


def harden_revocation_trigger(apps, editor):
    if editor.connection.vendor == "sqlite":
        # SQLite's trigger resolves the same database table; no search_path.
        return
    if editor.connection.vendor != "postgresql":
        raise RuntimeError("Unsupported SAML membership revocation database")
    editor.execute("""
        DO $upgrade$
        DECLARE
            table_schema text;
            procedure_schema text;
            procedure_name text;
        BEGIN
            SELECT n.nspname, pn.nspname, p.proname
              INTO STRICT table_schema, procedure_schema, procedure_name
              FROM pg_catalog.pg_trigger t
              JOIN pg_catalog.pg_class c ON c.oid=t.tgrelid
              JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
              JOIN pg_catalog.pg_proc p ON p.oid=t.tgfoid
              JOIN pg_catalog.pg_namespace pn ON pn.oid=p.pronamespace
             WHERE t.tgname='hookstride_saml_membership_revocation'
               AND c.relname='controlplane_accountmembership'
               AND NOT t.tgisinternal
               AND p.pronargs=0 AND NOT p.prosecdef
               AND p.prorettype='pg_catalog.trigger'::pg_catalog.regtype;
            IF table_schema <> procedure_schema
               OR procedure_name <> 'hookstride_invalidate_saml_membership'
               OR NOT EXISTS (
                   SELECT 1 FROM pg_catalog.pg_class c
                   JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                   WHERE n.nspname=table_schema
                     AND c.relname='security_workspacesamlbinding'
                     AND c.relkind='r'
               ) THEN
                RAISE EXCEPTION 'Unexpected SAML membership revocation scope';
            END IF;
            EXECUTE pg_catalog.format($function$
                CREATE OR REPLACE FUNCTION %I.hookstride_invalidate_saml_membership()
                RETURNS trigger LANGUAGE plpgsql SECURITY INVOKER
                SET search_path TO pg_catalog AS $body$
                BEGIN
                    EXECUTE pg_catalog.format(
                        'UPDATE %%I.security_workspacesamlbinding '
                        'SET invalidated_at = CURRENT_TIMESTAMP '
                        'WHERE membership_id = $1 AND invalidated_at IS NULL',
                        TG_TABLE_SCHEMA
                    ) USING NEW.id;
                    RETURN NEW;
                END;
                $body$
            $function$, procedure_schema);
        END;
        $upgrade$;
    """, params=None)


class Migration(migrations.Migration):
    dependencies = [
        ("security", "0006_workspacesamlconfiguration_enterprise_contract"),
    ]

    # Never silently restore the unfenced historic search-path behavior.
    operations = [migrations.RunPython(harden_revocation_trigger)]
